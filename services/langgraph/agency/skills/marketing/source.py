"""Pinned source import for the upstream marketing-skills collection.

The collection (``coreyhaines31/marketingskills`` at a pinned commit, MIT) is
*source evidence*, the same way the RoleOS archive is for
``agency/compiled/role_sources.py``. This module:

* reads the pinned PACI distribution ZIP, or an extracted upstream tree,
  without extracting it and without executing anything in it;
* checks archive bounds, path safety, duplicates, case collisions and
  special entries before any byte is trusted;
* gives every one of the 957 upstream files exactly one
  :class:`Disposition` in a hash-sealed ledger, committed to the repository;
* verifies a candidate source against that committed ledger (git blob SHA-1,
  SHA-256, size, executable mode) so a changed byte is a failed check.

Upstream text is data. Files are screened with the RoleOS injection scanner
and nothing here grants authority: ``authority`` on every record is
descriptive.
"""

from __future__ import annotations

import hashlib
import json
import stat
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Iterator, Mapping

from services.langgraph.agency.compiled.role_sources import scan_for_injection

DATA_DIR = Path(__file__).resolve().parent / "data"
LOCK_PATH = DATA_DIR / "source_lock.json"
LEDGER_PATH = DATA_DIR / "source_disposition.json"
LEDGER_SCHEMA = "amc-marketing-source-disposition/v1"
PACI_UPSTREAM_PREFIX = "PACI_MarketingSkills/projects/marketing-skills/workspace/marketingskills/"

MAX_ENTRIES = 4096
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200.0


class SourceError(RuntimeError):
    """The candidate source cannot be trusted at all (unsafe or unreadable)."""


class Disposition(str, Enum):
    RUNTIME_METHOD = "RUNTIME_METHOD"
    ON_DEMAND_REFERENCE = "ON_DEMAND_REFERENCE"
    REVIEWED_ADAPTER_CANDIDATE = "REVIEWED_ADAPTER_CANDIDATE"
    EVALUATION_FIXTURE = "EVALUATION_FIXTURE"
    TOOLING = "TOOLING"
    UPSTREAM_METADATA = "UPSTREAM_METADATA"
    LICENSE = "LICENSE"
    ARCHIVE_ONLY = "ARCHIVE_ONLY"


class LoadPolicy(str, Enum):
    JIT_ON_SELECTION = "JIT_ON_SELECTION"
    JIT_ON_REQUEST = "JIT_ON_REQUEST"
    REVIEW_ONLY = "REVIEW_ONLY"
    NEVER_EXECUTE = "NEVER_EXECUTE"
    NEVER_LOAD_AS_INSTRUCTION = "NEVER_LOAD_AS_INSTRUCTION"
    RETAIN = "RETAIN"


AUTHORITY_PROCEDURAL = "PROCEDURAL_NON_AUTHORITATIVE"
AUTHORITY_NONE = "NON_AUTHORITATIVE"

_METADATA_FILES = frozenset({
    ".gitignore", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", "README.md", "VERSIONS.md", "partners.json",
})
_METADATA_DIRS = frozenset({".agents", ".claude-plugin", ".codex-plugin", "docs"})
_TOOLING_DIRS = frozenset({"scripts", ".github"})
_EVAL_DIRS = frozenset({"evals", "tests"})


@dataclass(frozen=True)
class SourceFile:
    path: str
    content: bytes
    mode: str  # "100644" | "100755"


# --------------------------------------------------------------------------- hashing


def git_blob_sha(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


# --------------------------------------------------------------------------- safe reading


def _check_member_name(name: str) -> str:
    parts = PurePosixPath(name).parts
    if name.startswith("/") or "\\" in name or ".." in parts or not parts:
        raise SourceError(f"unsafe archive path: {name!r}")
    return name


def _check_zip_bounds(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > MAX_ENTRIES:
        raise SourceError(f"archive has {len(infos)} entries (limit {MAX_ENTRIES})")
    total = 0
    for info in infos:
        if info.file_size > MAX_FILE_BYTES:
            raise SourceError(f"{info.filename}: {info.file_size} bytes exceeds per-file limit")
        if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
            raise SourceError(f"{info.filename}: compression ratio exceeds limit")
        total += info.file_size
    if total > MAX_TOTAL_BYTES:
        raise SourceError(f"archive expands to {total} bytes (limit {MAX_TOTAL_BYTES})")


def _check_unique(names: Iterable[str]) -> None:
    seen: dict[str, str] = {}
    for name in names:
        key = name.lower()
        if key in seen:
            raise SourceError(f"duplicate or case-colliding paths: {seen[key]!r} / {name!r}")
        seen[key] = name


def _zip_mode(info: zipfile.ZipInfo) -> str:
    mode = info.external_attr >> 16
    kind = stat.S_IFMT(mode)
    if kind not in (0, stat.S_IFREG):
        raise SourceError(f"{info.filename}: not a regular file (mode {oct(mode)})")
    return "100755" if mode & 0o111 else "100644"


def _iter_zip(path: Path) -> Iterator[SourceFile]:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        _check_zip_bounds(infos)
        _check_unique(_check_member_name(i.filename) for i in infos)
        for info in sorted(infos, key=lambda item: item.filename):
            if info.is_dir() or not info.filename.startswith(PACI_UPSTREAM_PREFIX):
                continue
            rel = info.filename[len(PACI_UPSTREAM_PREFIX):]
            yield SourceFile(rel, archive.read(info), _zip_mode(info))


def _iter_dir(root: Path) -> Iterator[SourceFile]:
    files = sorted(p for p in root.rglob("*") if not p.is_dir())
    if len(files) > MAX_ENTRIES:
        raise SourceError(f"source tree has {len(files)} files (limit {MAX_ENTRIES})")
    _check_unique(p.relative_to(root).as_posix() for p in files)
    for path in files:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise SourceError(f"{path}: not a regular file")
        if info.st_size > MAX_FILE_BYTES:
            raise SourceError(f"{path}: exceeds per-file limit")
        yield SourceFile(path.relative_to(root).as_posix(), path.read_bytes(), "100755" if info.st_mode & 0o111 else "100644")


def iter_source(source: Path | str) -> Iterator[SourceFile]:
    """Yield every upstream file (path relative to the upstream root), sorted.

    ``source`` is the pinned PACI ZIP or an extracted upstream directory.
    Nothing is extracted to disk and nothing is executed.
    """
    path = Path(source)
    if path.is_file() and zipfile.is_zipfile(path):
        return _iter_zip(path)
    if path.is_dir():
        return _iter_dir(path)
    raise SourceError(f"source not found or not a ZIP/directory: {path}")


# --------------------------------------------------------------------------- classification


def _classify(path: str) -> tuple[Disposition, LoadPolicy, str]:
    parts = PurePosixPath(path).parts
    head = parts[0]
    if path == "LICENSE":
        return Disposition.LICENSE, LoadPolicy.RETAIN, "Upstream MIT license; retained byte-identical with the import."
    if head == "skills" and len(parts) == 3 and parts[2] == "SKILL.md":
        return Disposition.RUNTIME_METHOD, LoadPolicy.JIT_ON_SELECTION, "Method procedure; loaded only when routed and re-hashed."
    if head == "skills" and len(parts) > 3 and parts[2] in {"references", "assets"}:
        return Disposition.ON_DEMAND_REFERENCE, LoadPolicy.JIT_ON_REQUEST, "Method reference; loaded only when explicitly requested."
    if head == "skills" and len(parts) > 3 and parts[2] == "evals":
        return Disposition.EVALUATION_FIXTURE, LoadPolicy.REVIEW_ONLY, "Upstream output-quality eval; AMCOS tests are the executed proof."
    if (head == "skills" and len(parts) > 3 and parts[2] == "scripts") or head in _TOOLING_DIRS or path.startswith("validate-skills"):
        return Disposition.TOOLING, LoadPolicy.NEVER_EXECUTE, "Upstream tooling; never executed by AMCOS."
    if head == "tools":
        return _classify_tool(parts)
    if head in _EVAL_DIRS:
        return Disposition.EVALUATION_FIXTURE, LoadPolicy.REVIEW_ONLY, "Upstream evaluation material; trigger labels feed the frozen routing cases."
    if path in _METADATA_FILES or head in _METADATA_DIRS:
        return Disposition.UPSTREAM_METADATA, LoadPolicy.NEVER_LOAD_AS_INSTRUCTION, "Upstream packaging/agent instructions; data, never instructions."
    return Disposition.ARCHIVE_ONLY, LoadPolicy.REVIEW_ONLY, "Retained in the pinned archive only."


def _classify_tool(parts: tuple[str, ...]) -> tuple[Disposition, LoadPolicy, str]:
    if len(parts) > 2 and parts[1] == "integrations" and parts[-1].endswith(".md"):
        return Disposition.ON_DEMAND_REFERENCE, LoadPolicy.JIT_ON_REQUEST, "Provider reference; describes an API, grants no access to it."
    if len(parts) > 2 and parts[1] in {"clis", "aisa", "composio"}:
        return (Disposition.REVIEWED_ADAPTER_CANDIDATE, LoadPolicy.NEVER_EXECUTE,
                "Vendor client; a candidate for a reviewed adapter, inert until one is installed deliberately.")
    return Disposition.UPSTREAM_METADATA, LoadPolicy.NEVER_LOAD_AS_INSTRUCTION, "Upstream tool registry documentation."


def _skill_id(path: str) -> str | None:
    parts = PurePosixPath(path).parts
    return parts[1] if parts[0] == "skills" and len(parts) > 2 else None


def disposition_record(item: SourceFile) -> dict[str, Any]:
    disposition, policy, note = _classify(item.path)
    flags = scan_for_injection(item.content.decode("utf-8", errors="replace"))
    if flags and policy in {LoadPolicy.JIT_ON_SELECTION, LoadPolicy.JIT_ON_REQUEST}:
        policy, note = LoadPolicy.NEVER_LOAD_AS_INSTRUCTION, "Injection markers found; quarantined from JIT loading."
    return {
        "path": item.path, "sha256": sha256_bytes(item.content), "git_blob_sha": git_blob_sha(item.content),
        "bytes": len(item.content), "mode": item.mode, "skill_id": _skill_id(item.path),
        "disposition": disposition.value, "load_policy": policy.value,
        "authority": AUTHORITY_PROCEDURAL if disposition is Disposition.RUNTIME_METHOD else AUTHORITY_NONE,
        "injection_flags": list(flags), "notes": note,
    }


# --------------------------------------------------------------------------- lock + ledger


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise SourceError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def strict_json_loads(text: str | bytes) -> Any:
    """``json.loads`` that refuses duplicate object keys instead of keeping the last one."""
    return json.loads(text, object_pairs_hook=_unique_keys)


def load_lock(path: Path | str = LOCK_PATH) -> dict[str, Any]:
    return strict_json_loads(Path(path).read_text(encoding="utf-8"))


def _ledger_hash(ledger: Mapping[str, Any]) -> str:
    return canonical_hash({k: v for k, v in ledger.items() if k != "ledger_hash"})


def build_ledger(source: Path | str, lock: Mapping[str, Any] | None = None) -> dict[str, Any]:
    lock = lock or load_lock()
    records = [disposition_record(item) for item in iter_source(source)]
    counts: dict[str, int] = {}
    for record in records:
        counts[record["disposition"]] = counts.get(record["disposition"], 0) + 1
    ledger = {
        "schema": LEDGER_SCHEMA, "upstream_repository": lock["upstream"]["repository"],
        "upstream_commit": lock["upstream"]["commit"], "upstream_release": lock["upstream"]["release"],
        "verified_source_file_count": len(records), "tracked_bytes": sum(r["bytes"] for r in records),
        "counts": dict(sorted(counts.items())), "records": records,
    }
    ledger["ledger_hash"] = _ledger_hash(ledger)
    return ledger


class LedgerIntegrityError(RuntimeError):
    pass


def load_ledger(path: Path | str = LEDGER_PATH) -> dict[str, Any]:
    ledger = strict_json_loads(Path(path).read_text(encoding="utf-8"))
    if ledger.get("schema") != LEDGER_SCHEMA:
        raise LedgerIntegrityError("unexpected marketing source ledger schema")
    if ledger.get("ledger_hash") != _ledger_hash(ledger):
        raise LedgerIntegrityError("marketing source ledger hash mismatch")
    if len(ledger["records"]) != ledger["verified_source_file_count"]:
        raise LedgerIntegrityError("record count != verified_source_file_count")
    return ledger


def render_ledger(ledger: Mapping[str, Any]) -> str:
    """One record per line, so a changed upstream file is a one-line diff."""
    head = json.dumps({k: v for k, v in ledger.items() if k != "records"}, indent=1, sort_keys=True)
    lines = [json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for r in ledger["records"]]
    return head[:-2] + ',\n "records": [\n' + ",\n".join(lines) + "\n ]\n}\n"


# --------------------------------------------------------------------------- verification


def _check(check_id: str, passed: bool, expected: Any, observed: Any) -> dict[str, Any]:
    return {"id": check_id, "status": "PASS" if passed else "FAIL", "expected": expected, "observed": observed}


def _file_mismatches(files: list[SourceFile], trusted: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    problems = []
    for item in files:
        record = trusted.get(item.path)
        if record is None:
            problems.append({"path": item.path, "problem": "unexpected_entry"})
            continue
        fields = {"sha256": sha256_bytes(item.content), "git_blob_sha": git_blob_sha(item.content),
                  "bytes": len(item.content), "mode": item.mode}
        bad = sorted(k for k, v in fields.items() if record[k] != v)
        if bad:
            problems.append({"path": item.path, "problem": "mismatch", "fields": bad})
    return problems


def _archive_digest_check(source: Path, lock: Mapping[str, Any]) -> dict[str, Any]:
    expected = lock["distribution"]["archive_sha256"]
    if not (source.is_file() and zipfile.is_zipfile(source)):
        return {"id": "G01.archive_digest", "status": "NOT_APPLICABLE", "expected": expected,
                "observed": "extracted directory; per-file hashes are the identity check"}
    observed = sha256_file(source)
    return _check("G01.archive_digest", observed == expected, expected, observed)


def verify_source(source: Path | str, ledger: Mapping[str, Any] | None = None,
                  lock: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Verify ``source`` against the committed ledger. Never raises for a
    mismatch; an unsafe source is reported as a FAIL with the reason."""
    lock, ledger = lock or load_lock(), ledger or load_ledger()
    source = Path(source)
    checks = [_archive_digest_check(source, lock)]
    try:
        files = list(iter_source(source))
    except (SourceError, zipfile.BadZipFile, OSError) as exc:
        checks.append(_check("G01.archive_safety", False, "safe, bounded, regular entries", str(exc)))
        return _report(checks)
    checks.append(_check("G01.archive_safety", True, "safe, bounded, regular entries", "ok"))
    checks.extend(_inventory_checks(files, ledger, lock))
    return _report(checks)


def _inventory_checks(files: list[SourceFile], ledger: Mapping[str, Any], lock: Mapping[str, Any]) -> list[dict[str, Any]]:
    trusted = {r["path"]: r for r in ledger["records"]}
    present = {f.path for f in files}
    mismatches = _file_mismatches(files, trusted)
    missing = sorted(set(trusted) - present)
    methods = sorted(f.path for f in files if _classify(f.path)[0] is Disposition.RUNTIME_METHOD)
    license_file = next((f for f in files if f.path == "LICENSE"), None)
    expected_files = lock["upstream"]["tracked_files"]
    return [
        _check("G01.file_count", len(files) == expected_files, expected_files, len(files)),
        _check("G01.tracked_bytes", sum(len(f.content) for f in files) == lock["upstream"]["tracked_bytes"],
               lock["upstream"]["tracked_bytes"], sum(len(f.content) for f in files)),
        _check("G01.file_identity", not mismatches and not missing, "every file matches the ledger",
               {"mismatched": mismatches[:20], "missing": missing[:20]}),
        _check("G01.method_count", len(methods) == lock["upstream"]["primary_skills"], lock["upstream"]["primary_skills"], len(methods)),
        _check("G01.license", license_file is not None and b"MIT License" in license_file.content
               and sha256_bytes(license_file.content) == lock["upstream"]["license_sha256"],
               lock["upstream"]["license_sha256"], sha256_bytes(license_file.content) if license_file else None),
    ]


def _report(checks: list[dict[str, Any]]) -> dict[str, Any]:
    failed = [c["id"] for c in checks if c["status"] == "FAIL"]
    return {"schema": "amc-marketing-source-verification/v1", "status": "FAIL" if failed else "PASS",
            "failed": failed, "checks": checks}
