"""What a delivery package from outside contains, and whether it may come in (portable reconstruction).

Pure policy: no database, no storage, no clock. The archive is untrusted input. Its hashes prove that the files
match its own manifest, not who made it, so an approval or licence it states is shown as a claim and never kept as
one. Nothing in a package is unpacked to disk or run; bytes are read in memory after every limit has been checked.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services.langgraph.agency.kernel.ontology import ArtifactType
from services.langgraph.agency.project_os.package_profiles import PackageProfile
from services.langgraph.agency.project_os.projection import (
    IMPORTED,
    MANIFEST_NAME,
    MAX_PACKAGE_BYTES,
    PACKAGE_SCHEMAS,
    PackageScope,
    SkippedArtifact,
    suspected_secret,
)
from services.langgraph.agency.project_os.workspace import slugify

ImportAction = Literal["CREATE", "ALREADY_HERE", "KEEP_LOCAL"]
MAX_FILES = 5000
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_PACKAGE_BYTES + MAX_MANIFEST_BYTES
_ORIGIN = "package:"
_MIME = re.compile(r"[a-z0-9][a-z0-9.+-]{0,80}/[a-z0-9][a-z0-9.+-]{0,80}(; ?charset=[a-z0-9-]{1,20})?")
_SUBTYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,70}")
_BAD_PATH = re.compile(r"[\x00-\x1f\x7f\\:]")
_ARTIFACT_TYPES = frozenset(t.value for t in ArtifactType)
_MAGIC: dict[str, tuple[bytes, ...]] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",), "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",), "application/pdf": (b"%PDF-",), "application/zip": (b"PK\x03\x04", b"PK\x05\x06")}


class PackageUnreadable(ValueError):
    """The upload is not a package this app can read at all."""


class RightsClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    license: str = Field(max_length=200)


class ManifestFile(BaseModel):
    """One entry as the package states it. ``artifact_key`` and ``subtype`` are absent from v1 packages."""

    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1, max_length=400)
    artifact_id: str = Field(min_length=1, max_length=400)
    artifact_type: str = Field(max_length=80)
    subtype: Optional[str] = Field(default=None, max_length=400)
    version: int = Field(ge=1)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    mime_type: str = Field(max_length=200)
    dependency_refs: list[str] = Field(default_factory=list, max_length=MAX_FILES)
    provenance_ref: Optional[str] = None
    status: str = Field(default="", max_length=40)
    approval: str = Field(default="none", max_length=40)
    rights: str = Field(default="", max_length=40)
    rights_claims: list[RightsClaim] = Field(default_factory=list, max_length=50)
    import_notes: list[str] = Field(default_factory=list, max_length=50)


class LeftOut(BaseModel):
    """A file the sender's project had but did not pack, and why."""

    model_config = ConfigDict(extra="ignore")

    artifact_key: str = Field(max_length=400)
    reason: str = Field(max_length=80)


class ContextFile(BaseModel):
    """A generated summary the package carries for people and AI tools. It is checked, never brought in or read."""

    model_config = ConfigDict(extra="ignore")

    path: str = Field(pattern=r"^(START_HERE\.md|ai-context/[A-Za-z0-9_./-]{1,200})$")
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


class PackageManifest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    project_id: str = Field(min_length=1, max_length=200)
    project: str = Field(max_length=400)
    scope: PackageScope
    files: list[ManifestFile] = Field(max_length=MAX_FILES)
    left_out: list[LeftOut] = Field(default_factory=list, max_length=MAX_FILES)
    profile: PackageProfile = "everything"
    context_files: list[ContextFile] = Field(default_factory=list, max_length=100)


class PackageProblem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    code: str


class ImportFile(BaseModel):
    """One file, what importing would do with it, and what the package claims about it."""

    model_config = ConfigDict(extra="forbid")

    path: str
    artifact_type: str
    version: int
    content_hash: str
    mime_type: str
    byte_size: int
    action: ImportAction
    target_artifact_id: str
    claimed_approval: str
    claimed_licenses: list[str]
    missing_dependencies: list[str]
    notes: list[str]
    new_warnings: list[str]  # held against a file that is already here, and not recorded on it yet


class PackageInspection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_sha256: str
    plan_hash: str
    importable: bool
    authenticity: Literal["NOT_PROVEN"] = "NOT_PROVEN"
    source_project_id: str
    source_project: str
    scope: PackageScope
    problems: list[PackageProblem]
    files: list[ImportFile]
    left_out: list[SkippedArtifact]
    profile: PackageProfile
    context_files: list[str]  # checked against the package's own list; not brought in


class PackageImportReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    package_sha256: str
    created: list[str]
    already_here: int
    kept_local: int
    dependencies_linked: int
    warned: list[str]  # files already here that now carry a warning they did not have
    requests_withdrawn: int  # approval requests that did not show that warning


@dataclass(frozen=True)
class OpenedPackage:
    sha256: str
    manifest: PackageManifest
    contents: dict[str, bytes]
    problems: tuple[PackageProblem, ...]


# --------------------------------------------------------------------------- the archive


def _member_problem(info: zipfile.ZipInfo) -> Optional[str]:
    name, mode = info.orig_filename, info.external_attr >> 16
    if _BAD_PATH.search(name) or any(part in {"", ".", ".."} for part in name.removesuffix("/").split("/")):
        return "UNSAFE_PATH"
    if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
        return "NOT_A_REGULAR_FILE"
    if info.flag_bits & 0x1:
        return "ENCRYPTED"
    return None if info.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED} else "UNSUPPORTED_COMPRESSION"


def _assert_within_limits(infos: list[zipfile.ZipInfo]) -> None:
    """Checked on the declared sizes before anything is expanded; reading never returns more than was declared."""
    if len(infos) > 2 * MAX_FILES:
        raise PackageUnreadable("the package holds too many files")
    if sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
        raise PackageUnreadable(f"the package would expand past the {MAX_PACKAGE_BYTES} byte limit")


def _read_members(archive: zipfile.ZipFile) -> tuple[dict[str, bytes], list[PackageProblem]]:
    infos = archive.infolist()
    _assert_within_limits(infos)
    names = Counter(i.orig_filename.casefold() for i in infos)
    contents: dict[str, bytes] = {}
    problems: list[PackageProblem] = []
    for info in infos:
        code = _member_problem(info) or ("DUPLICATE_PATH" if names[info.orig_filename.casefold()] > 1 else None)
        if code:
            problems.append(PackageProblem(path=_shown(info.orig_filename), code=code))
        elif not info.is_dir():
            contents[info.filename] = archive.read(info)
    return contents, problems


def _shown(path: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in path)[:200]


def _manifest(raw: Optional[bytes]) -> PackageManifest:
    if raw is None:
        raise PackageUnreadable(f"there is no {MANIFEST_NAME} in this file, so it is not a project package")
    if len(raw) > MAX_MANIFEST_BYTES:
        raise PackageUnreadable("the package manifest is too large")
    try:
        body: Any = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise PackageUnreadable("the package manifest is not valid JSON") from exc
    if not isinstance(body, dict) or body.get("schema") not in PACKAGE_SCHEMAS:
        raise PackageUnreadable("this package format is not supported")
    try:
        return PackageManifest.model_validate(body)
    except ValidationError as exc:
        field = ".".join(str(part) for part in exc.errors()[0]["loc"])
        raise PackageUnreadable(f"the package manifest is not valid at {field}") from exc


def open_package(data: bytes) -> OpenedPackage:
    """Read and check an archive. Raises only when it cannot be read; every other fault is a listed problem."""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise PackageUnreadable(f"the package is over the {MAX_PACKAGE_BYTES} byte limit")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            contents, problems = _read_members(archive)
    except PackageUnreadable:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError, OSError) as exc:
        raise PackageUnreadable("this file is not a readable zip package, or it is damaged") from exc
    manifest = _manifest(contents.pop(MANIFEST_NAME, None))
    reported = {p.path for p in problems}
    problems += [p for p in _content_problems(manifest, contents) if p.path not in reported]
    return OpenedPackage(hashlib.sha256(data).hexdigest(), manifest, contents, tuple(problems))


# --------------------------------------------------------------------------- the files against the manifest


def _file_problem(file: ManifestFile, data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return "MISSING"
    if hashlib.sha256(data).hexdigest() != file.content_hash:
        return "HASH_MISMATCH"
    if file.artifact_type not in _ARTIFACT_TYPES:
        return "UNKNOWN_ARTIFACT_TYPE"
    return "SECRET_SUSPECTED" if suspected_secret(data, file.mime_type) else None


def _repeated(values: Iterable[str]) -> set[str]:
    return {value for value, count in Counter(values).items() if count > 1}


def _needed_by(files: Iterable[ManifestFile]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for file in files:
        for ref in set(file.dependency_refs):
            found.setdefault(ref, []).append(file.artifact_id)
    return found


def _in_cycle(files: list[ManifestFile]) -> set[str]:
    """Ids left once every file whose dependencies are settled is taken away: a cycle and whatever needs it."""
    ids = {f.artifact_id for f in files}
    waiting = {f.artifact_id: set(f.dependency_refs) & ids for f in files}
    needed_by = _needed_by(files)
    ready = [artifact_id for artifact_id, upstream in waiting.items() if not upstream]
    while ready:
        settled = ready.pop()
        del waiting[settled]
        for dependent in needed_by.get(settled, []):
            waiting[dependent].discard(settled)
            if not waiting[dependent]:
                ready.append(dependent)
    return set(waiting)


def _content_problems(manifest: PackageManifest, contents: dict[str, bytes]) -> list[PackageProblem]:
    files = manifest.files
    twice = _repeated([f.path for f in files] + [c.path for c in manifest.context_files])
    same_id = _repeated(f.artifact_id for f in files)
    cyclic = _in_cycle(files) if not same_id else set()
    found: list[PackageProblem] = []
    for file in files:
        code = ("DECLARED_TWICE" if file.path in twice or file.artifact_id in same_id
                else "DEPENDENCY_CYCLE" if file.artifact_id in cyclic else _file_problem(file, contents.get(file.path)))
        if code:
            found.append(PackageProblem(path=_shown(file.path), code=code))
    for page in manifest.context_files:
        data = contents.get(page.path)
        code = ("DECLARED_TWICE" if page.path in twice else "MISSING" if data is None
                else "HASH_MISMATCH" if hashlib.sha256(data).hexdigest() != page.content_hash else None)
        if code:
            found.append(PackageProblem(path=_shown(page.path), code=code))
    undeclared = sorted(set(contents) - {f.path for f in files} - {c.path for c in manifest.context_files})
    return found + [PackageProblem(path=_shown(path), code="NOT_IN_MANIFEST") for path in undeclared]


# --------------------------------------------------------------------------- what a file becomes here

_SENDER_NOTES: tuple[tuple[str, frozenset[str], str], ...] = (
    ("approval", frozenset({"rejected"}), "SENDER_REJECTED"),
    ("status", frozenset({"invalidated", "review_required"}), "SENDER_OUT_OF_DATE"),
    ("status", frozenset({"archived"}), "SENDER_ARCHIVED"),
    ("rights", frozenset({"RIGHTS_EXPIRED"}), "SENDER_RIGHTS_EXPIRED"),
)


# The words the app uses for each note (`NOTE_TEXT` in PackageImport.tsx); a test keeps the two the same.
NOTE_TEXT: dict[str, str] = {
    "OTHER_VERSION_HERE": "another version of it is already here and stays",
    "TYPE_MISMATCH": "its content does not look like the type it states",
    "UPSTREAM_CHANGED_HERE": "it was made from an older version of a file you changed here",
    "SENDER_REJECTED": "a reviewer rejected it in the sender’s project",
    "SENDER_OUT_OF_DATE": "something it was made from had changed in the sender’s project",
    "SENDER_ARCHIVED": "it was archived in the sender’s project",
    "SENDER_RIGHTS_EXPIRED": "its usage rights had expired in the sender’s project",
    "EARLIER_REJECTED": "a reviewer rejected it in an earlier project",
    "EARLIER_OUT_OF_DATE": "something it was made from had changed in an earlier project",
    "EARLIER_ARCHIVED": "it was archived in an earlier project",
    "EARLIER_RIGHTS_EXPIRED": "its usage rights had expired in an earlier project",
}


def approval_reason(notes: Iterable[str]) -> str:
    """What the approver of a brought-in file has to know before deciding."""
    known = "; ".join(NOTE_TEXT.get(note, note) for note in notes)
    asked = "File brought in from another project requires human visual, brand and accessibility review. No approval from there counts here."
    return f"{asked} Package check: {known}." if known else asked


# What a note the file already carried means one project later. Notes about the sender's own copies do not travel.
_CARRIED: dict[str, str] = {
    "UPSTREAM_CHANGED_HERE": "EARLIER_OUT_OF_DATE",
    **{f"{who}_{what}": f"EARLIER_{what}" for who in ("SENDER", "EARLIER") for what in ("REJECTED", "OUT_OF_DATE", "ARCHIVED", "RIGHTS_EXPIRED")},
}


def sender_notes(file: ManifestFile) -> list[str]:
    """What the sender's project, or one before it, held against this file. It arrives as new work, so nothing else would say."""
    carried = {_CARRIED[note] for note in file.import_notes if note in _CARRIED}
    return [note for field, values, note in _SENDER_NOTES if getattr(file, field) in values] + sorted(carried)


def left_out(manifest: PackageManifest) -> list[SkippedArtifact]:
    return [SkippedArtifact(artifact_key=_shown(f.artifact_key), reason=_shown(f.reason)) for f in manifest.left_out]


def made_from(files: Iterable[ManifestFile], changed: Iterable[str]) -> set[str]:
    """Every packed file made from one of ``changed``, directly or through other packed files."""
    needed_by = _needed_by(files)
    found: set[str] = set()
    queue = list(changed)
    while queue:
        fresh = [ref for ref in needed_by.get(queue.pop(), []) if ref not in found]
        found.update(fresh)
        queue.extend(fresh)
    return found


def clean_mime(file: ManifestFile) -> str:
    value = file.mime_type.strip().lower()
    return value if _MIME.fullmatch(value) else "application/octet-stream"


def imported_subtype(file: ManifestFile) -> str:
    """Marked, so no part of the app takes an imported file for one it made itself (a build record, a proof)."""
    original = (file.subtype or "").removeprefix(IMPORTED)
    return f"{IMPORTED}{original}" if _SUBTYPE.fullmatch(original) else f"{IMPORTED}file"


def import_key(source_project: str, file: ManifestFile) -> str:
    """One key per exact source version: bringing it in twice is one artifact, and a newer version never overwrites."""
    identity = json.dumps([source_project, file.artifact_id, file.version, file.content_hash])
    stem = slugify(file.path.rsplit("/", 1)[-1].rsplit(".", 1)[0], fallback="file")[:40].strip("-")
    return f"import-{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}-{stem}"


def origin_prefix(source_project: str, file: ManifestFile) -> str:
    return f"{_ORIGIN}{source_project}/{file.artifact_id}@v"


def origin_ref(source_project: str, file: ManifestFile, package_sha256: str) -> str:
    return f"{origin_prefix(source_project, file)}{file.version}#{package_sha256}"


def type_mismatch(file: ManifestFile, data: bytes) -> bool:
    expected = _MAGIC.get(clean_mime(file))
    return expected is not None and not data.startswith(expected)


def plan_hash(package_sha256: str, project_id: str, files: Iterable[ImportFile]) -> str:
    plan = [package_sha256, project_id, [[f.path, f.action, f.target_artifact_id, f.notes, f.new_warnings] for f in files]]
    return hashlib.sha256(json.dumps(plan, separators=(",", ":")).encode("utf-8")).hexdigest()
