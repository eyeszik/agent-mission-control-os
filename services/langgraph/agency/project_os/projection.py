"""Where stored artifacts appear in the project workspace, and what may leave it (A07).

Pure policy: no database, no storage, no clock. The relational store stays canonical; a file in a semantic
folder is a copy of one artifact version whose hash is recorded next to it. A delivery package is a copy of
approved versions. Neither grants an approval, publishes anything or is ever read back as authority.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from typing import Any, Iterable, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict

from services.langgraph.agency.actions.safety import UnsafeInput, assert_no_secrets

DiskState = Literal["NOT_WRITTEN", "CURRENT", "OUT_OF_DATE", "EDITED", "UNSAFE_PATH"]
ApprovalFact = Literal["none", "pending", "approved", "rejected"]
PackageScope = Literal["approved", "working"]

# Approvals that decide whether these exact bytes may be released. Choosing a direction, adopting a source or
# approving a spend is a different decision and never clears a file for delivery.
RELEASE_SUBJECTS = frozenset({"CREATIVE_ARTIFACT", "VISUAL_ARTIFACT", "RENDER_ARTIFACT", "MISSION_ARTIFACT", "VNEXUS_BRAND_BOOK"})

# The first matching subtype prefix wins, then the artifact type.
_SUBTYPE_FOLDERS: tuple[tuple[str, str], ...] = (
    ("upload", "01_sources"),
    ("vnexus_brandbook", "04_brand"),
    ("creative_genome", "04_brand"),
    ("logo", "04_brand"),
    ("icon_family", "04_brand"),
    ("motion_identity", "04_brand"),
    ("ucpo.", "09_web_app"),
    ("vnexus_experience", "09_web_app"),
    ("experience_", "09_web_app"),
    ("vnexus_campaign", "13_campaigns"),
)
_TYPE_FOLDERS: dict[str, str] = {
    "research_brief": "02_research", "market_analysis": "02_research", "knowledge_capsule": "02_research",
    "positioning_statement": "03_strategy", "business_model_spec": "03_strategy", "offer_definition": "03_strategy",
    "brand_platform": "04_brand", "naming_candidate": "04_brand", "identity_guidelines": "04_brand",
    "brand_core": "04_brand", "brand_guidelines_doc": "04_brand",
    "product_spec": "05_product", "implementation_plan": "05_product", "automation_spec": "05_product",
    "design_brief": "06_design", "design_token_set": "06_design", "design_system_spec": "06_design",
    "asset_prompt_set": "07_prompts",
    "creative_concept": "08_creative", "media_asset": "08_creative",
    "website_lockup_spec": "09_web_app", "app_build_spec": "09_web_app",
    "copy_variant": "10_content",
    "campaign_package": "13_campaigns", "media_plan": "14_paid_media",
    "measurement_plan": "18_analytics", "qa_report": "19_operations", "release_record": "19_operations",
}
_FALLBACK_FOLDER = "19_operations"

EXTENSIONS: dict[str, str] = {
    "image/svg+xml": "svg", "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/webm": "webm", "audio/mpeg": "mp3", "audio/wav": "wav", "audio/mp4": "m4a",
    "application/pdf": "pdf", "application/json": "json", "application/zip": "zip", "text/vtt": "vtt",
    "text/plain": "txt", "text/markdown": "md", "text/html": "html", "text/css": "css", "text/csv": "csv",
}
_WINDOWS_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))})
_STORE_PREFIX = "foundry-"
_MAX_STEM = 72
MAX_PACKAGE_BYTES = 200 * 1024 * 1024
MANIFEST_NAME = "package-manifest.json"
PACKAGE_SCHEMA = "amc-delivery-package/v2"
CONTEXT_PACKAGE_SCHEMA = "amc-delivery-package/v3"  # also lists generated context files, which an older app would refuse
PACKAGE_SCHEMAS = frozenset({CONTEXT_PACKAGE_SCHEMA, PACKAGE_SCHEMA, "amc-delivery-package/v1"})  # what can be brought back in
IMPORTED = "imported."  # marks the subtype of a file that came from a package
PACKAGE_NOTE = "package-note:"  # marks a source reference that records what counted against that file
RESTORE_STEPS: tuple[str, ...] = (
    "Check each file: its SHA-256 must equal the content_hash listed for its path.",
    "Every file is in its original format and can be used without the app that made this package.",
    "To rebuild the project in Agent Mission Control, open or create a project, choose 'Bring in a package' under its files and select this zip.",
    "Files arrive unapproved. Approvals and licences listed here are statements by the sender and must be recorded again.",
)
_TEXT_TYPES = frozenset({"application/json", "image/svg+xml", "application/xml", "application/javascript"})
PACKAGE_NOTES: dict[str, str] = {
    "approved": "Every file here was approved by a person at exactly this version. This package was not published or sent.",
    "working": "WORKING COPY, NOT A DELIVERY: files may be unapproved, out of date or without rights. See each entry.",
}

CONTEXT_NOTE = " The context files are generated summaries of these files. Nobody approved them, and they are not brought in."


def import_notes(head: dict[str, Any]) -> list[str]:
    """What a package check held against a brought-in file, on arrival or later. Its later versions keep it."""
    if not str(head.get("subtype") or "").startswith(IMPORTED):
        return []
    refs = ((head.get("metadata") or {}).get("v2") or {}).get("source_refs") or []
    return [str(ref).removeprefix(PACKAGE_NOTE) for ref in refs if str(ref).startswith(PACKAGE_NOTE)]


class WorkspaceArtifact(BaseModel):
    """One artifact head, the file that shows it, and whether it may be delivered."""

    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    artifact_key: str
    artifact_type: str
    subtype: Optional[str] = None
    version: int
    version_ref: str
    folder: str
    path: str
    mime_type: str
    content_hash: Optional[str] = None
    dependency_refs: list[str]
    provenance_ref: Optional[str] = None
    status: str
    validation: str
    approval: ApprovalFact
    approval_id: Optional[str] = None
    rights: str
    disk_state: DiskState
    deliverable: bool
    blocked_by: list[str]
    import_notes: list[str]


class SkippedArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_key: str
    reason: str


class MaterializeReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    written: int
    unchanged: int
    removed: int
    edits_kept: list[str]
    skipped: list[SkippedArtifact]


def folder_for(artifact_type: str, subtype: Optional[str]) -> str:
    original = (subtype or "").removeprefix(IMPORTED)
    for prefix, folder in _SUBTYPE_FOLDERS:
        if original.startswith(prefix):
            return folder
    return _TYPE_FOLDERS.get(artifact_type, _FALLBACK_FOLDER)


def file_name(artifact_key: str, mime_type: str, *, distinct: bool = False) -> str:
    """A readable name that is safe on every platform.

    A short digest of the key is added when the name alone could be mistaken for another one: it was cut, it is
    reserved on Windows, or the caller found a second artifact with the same name (``distinct``).
    """
    extension = EXTENSIONS.get(mime_type.split(";")[0].strip().lower(), "bin")
    stem = artifact_key.removeprefix(_STORE_PREFIX).lower().removesuffix(f".{extension}")
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-") or "file"
    if distinct or len(slug) > _MAX_STEM or slug in _WINDOWS_RESERVED:
        slug = f"{slug[:_MAX_STEM].strip('-')}-{hashlib.sha256(artifact_key.encode('utf-8')).hexdigest()[:8]}"
    return f"{slug}.{extension}"


def with_distinct_paths(items: list[WorkspaceArtifact]) -> list[WorkspaceArtifact]:
    """Two artifacts never share a file: every one of a clashing set gets its key's digest."""
    seen = Counter(a.path for a in items)
    return [a if seen[a.path] == 1 else
            a.model_copy(update={"path": f"{a.folder}/{file_name(a.artifact_key, a.mime_type, distinct=True)}"}) for a in items]


def is_media(mime_type: str) -> bool:
    return mime_type.split("/")[0] in {"image", "video", "audio"}


def suspected_secret(data: bytes, mime_type: str) -> bool:
    """Whether text bytes look like they carry a credential. The match itself is never returned."""
    kind = mime_type.split(";")[0].strip().lower()
    if not kind.startswith("text/") and kind not in _TEXT_TYPES:
        return False
    try:
        assert_no_secrets(data.decode("utf-8", errors="replace"))
    except UnsafeInput:
        return True
    return False


def blockers(*, status: str, approval: str, rights: str, stored: bool) -> list[str]:
    """Every reason these bytes may not be delivered; empty means deliverable."""
    found = [status.upper()] if status in {"invalidated", "review_required", "archived"} else []
    if approval != "approved":
        found.append("REJECTED" if approval == "rejected" else "NOT_APPROVED")
    if rights not in {"OK", "NOT_REQUIRED"}:
        found.append(rights)
    return found if stored else [*found, "NOT_IN_PROJECT_STORAGE"]


def _cell(value: object) -> str:
    return str(value).replace("|", "/").replace("\n", " ")


def status_page(display_name: str, items: Iterable[WorkspaceArtifact]) -> bytes:
    """``PROJECT-STATUS.md``: a readable projection of the same facts, never an authority."""
    lines = [f"# {_cell(display_name)}: status", "", "Generated from the project database. Editing this file changes nothing.", "",
             "| File | Version | Status | Approval | Rights | Ready to deliver |", "|---|---|---|---|---|---|"]
    for a in items:
        ready = "yes" if a.deliverable else ", ".join(a.blocked_by)
        lines.append("| " + " | ".join(_cell(v) for v in (a.path, a.version, a.status, a.approval, a.rights, ready)) + " |")
    return ("\n".join(lines) + "\n").encode("utf-8")


_PACKAGE_FIELDS = ("path", "artifact_id", "artifact_key", "artifact_type", "subtype", "version", "content_hash", "mime_type", "dependency_refs",
                   "provenance_ref", "status", "validation", "approval", "approval_id", "rights", "import_notes")


def package_manifest(*, project_id: str, display_name: str, scope: PackageScope, items: Iterable[WorkspaceArtifact],
                     left_out: Iterable[SkippedArtifact], rights_claims: Mapping[str, list[dict[str, Any]]],
                     profile: str = "everything", context: Iterable[tuple[str, bytes]] = ()) -> bytes:
    generated = [{"path": path, "content_hash": hashlib.sha256(data).hexdigest()} for path, data in context]
    body: dict[str, Any] = {
        "schema": CONTEXT_PACKAGE_SCHEMA if generated else PACKAGE_SCHEMA, "project_id": project_id, "project": display_name, "scope": scope, "profile": profile,
        "note": PACKAGE_NOTES[scope] + (CONTEXT_NOTE if generated else ""), "restore": list(RESTORE_STEPS),
        "files": [{**{k: getattr(a, k) for k in _PACKAGE_FIELDS}, "rights_claims": rights_claims.get(a.artifact_id, [])} for a in items],
        "left_out": [s.model_dump() for s in left_out],
        **({"context_files": generated} if generated else {})}
    return json.dumps(body, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"


def build_zip(files: Iterable[tuple[str, bytes]]) -> bytes:
    """Same files, same bytes: fixed timestamps, modes and order."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in sorted(files):
            info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system, info.external_attr, info.compress_type = 3, 0o644 << 16, zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return buffer.getvalue()
