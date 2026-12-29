"""Project workspace over stored artifacts (A07): list, write copies, serve one file, build a delivery package.

Every fact comes from the database and every byte from hash-verified project storage. Files on disk are compared
with those facts and replaced; they are never read back into the project.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

from services.langgraph.agency.project_os.models import ProjectWorkspaceV2
from services.langgraph.agency.project_os.context_files import context_files
from services.langgraph.agency.project_os.package_profiles import PROFILES, PackageProfile, select
from services.langgraph.agency.project_os.projection import (
    MANIFEST_NAME,
    MAX_PACKAGE_BYTES,
    RELEASE_SUBJECTS,
    MaterializeReport,
    PackageScope,
    SkippedArtifact,
    WorkspaceArtifact,
    blockers,
    build_zip,
    file_name,
    folder_for,
    import_notes,
    is_media,
    package_manifest,
    status_page,
    suspected_secret,
    with_distinct_paths,
)
from services.langgraph.agency.project_os.storage import StorageAdapter, StorageIntegrityError, assert_scoped, scoped_bytes
from services.langgraph.agency.project_os.vocabulary import ActivityType
from services.langgraph.agency.project_os.workspace import (
    WorkspacePathError,
    _write_bytes_atomic,
    folder_path,
    sha256_file,
    system_path,
)
from services.langgraph.persistence.agency_kernel import _row_to_record
from services.langgraph.persistence.approvals import list_approvals_for_subject_refs
from services.langgraph.persistence.database import normalize_record, table, transaction
from services.langgraph.persistence.projects import (
    ProjectConflictError,
    append_project_event,
    list_asset_rights,
    rights_state,
)

_REF_CHUNK = 400


# --------------------------------------------------------------------------- facts


def _heads(project_id: str) -> list[dict]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('agency_artifacts')} WHERE project_id = ? ORDER BY artifact_id", (project_id,)).fetchall()
    return [_row_to_record(row, "agency_artifacts") for row in rows]


def _dependencies(project_id: str) -> dict[str, list[str]]:
    with transaction() as db:
        rows = db.execute(
            f"SELECT d.artifact_id AS artifact_id, d.depends_on_artifact_id AS upstream FROM {table('artifact_dependencies')} d "
            f"JOIN {table('agency_artifacts')} a ON a.artifact_id = d.artifact_id WHERE a.project_id = ? "
            "ORDER BY d.artifact_id, d.depends_on_artifact_id", (project_id,)).fetchall()
    found: dict[str, list[str]] = defaultdict(list)
    for row in map(normalize_record, rows):
        found[row["artifact_id"]].append(row["upstream"])
    return found


def _release_approvals(project_id: str, artifact_ids: list[str]) -> dict[tuple[str, str, str], dict]:
    """The newest release decision per exact (artifact, version, hash)."""
    found: dict[tuple[str, str, str], dict] = {}
    for start in range(0, len(artifact_ids), _REF_CHUNK):
        for row in list_approvals_for_subject_refs(project_id, artifact_ids[start:start + _REF_CHUNK]):  # newest first
            if row["subject_type"] in RELEASE_SUBJECTS:
                found.setdefault((row["subject_ref"], str(row["subject_version_ref"]), row["subject_hash"]), row)
    return found


def _approval_fact(row: Optional[dict]) -> str:
    if row is None:
        return "none"
    if row["status"] != "resolved":
        return "pending"
    return "approved" if row["decision"] == "approve" else "rejected"


def _rights_fact(records: list, mime_type: str) -> str:
    if not records:
        return "RIGHTS_MISSING" if is_media(mime_type) else "NOT_REQUIRED"
    state = rights_state(records)
    return "OK" if state["ok"] else str(state["reason"])


def _in_project_storage(head: dict) -> bool:
    try:
        assert_scoped(head.get("content_location"), tenant_id=head["tenant_id"], project_id=head["project_id"])
    except StorageIntegrityError:
        return False
    return True


def _validation_fact(head: dict) -> str:
    recorded = head.get("validation") or {}
    return str(recorded.get("status") or recorded.get("state") or "RECORDED") if recorded else "NOT_RECORDED"


def _describe(head: dict, *, approval: Optional[dict], rights: list, upstream: list[str]) -> WorkspaceArtifact:
    metadata = head.get("metadata") or {}
    v2, key = metadata.get("v2") or {}, str(metadata.get("artifact_key") or head["artifact_id"])
    mime = str(v2.get("mime_type") or "application/octet-stream")
    folder = folder_for(head["artifact_type"], head.get("subtype"))
    facts = {"status": str(head["status"]), "approval": _approval_fact(approval), "rights": _rights_fact(rights, mime)}
    blocked = blockers(**facts, stored=bool(head.get("content_hash")) and _in_project_storage(head))
    return WorkspaceArtifact(
        artifact_id=head["artifact_id"], artifact_key=key, artifact_type=head["artifact_type"], subtype=head.get("subtype"),
        version=int(head["version"]), version_ref=f"{head['artifact_id']}:v{head['version']}", folder=folder,
        path=f"{folder}/{file_name(key, mime)}", mime_type=mime, content_hash=head.get("content_hash"), dependency_refs=upstream,
        provenance_ref=v2.get("provenance_ref"), validation=_validation_fact(head), disk_state="NOT_WRITTEN",
        approval_id=approval["approval_id"] if approval else None, deliverable=not blocked, blocked_by=blocked,
        import_notes=import_notes(head), **facts)


def _described(project_id: str) -> list[tuple[dict, WorkspaceArtifact]]:
    heads = _heads(project_id)
    approvals, upstream = _release_approvals(project_id, [h["artifact_id"] for h in heads]), _dependencies(project_id)
    rights: dict[str, list] = defaultdict(list)
    for record in list_asset_rights(project_id):
        rights[record.artifact_id].append(record)
    items = [_describe(h, approval=approvals.get((h["artifact_id"], str(h["version"]), h.get("content_hash"))),
                       rights=rights[h["artifact_id"]], upstream=upstream.get(h["artifact_id"], [])) for h in heads]
    return sorted(zip(heads, with_distinct_paths(items)), key=lambda pair: pair[1].path)


# --------------------------------------------------------------------------- files on disk


def described_files(project_id: str) -> list[tuple[dict, WorkspaceArtifact]]:
    """Every stored file with its delivery facts. The caller must have authorized the project."""
    return _described(project_id)


def _target(root: Path, path: str) -> Path:
    folder, _, name = path.partition("/")
    return folder_path(root, folder, name)


def _index_file(root: Path) -> Path:
    return system_path(root, "manifests", "workspace-index.json")


def _written(root: Path) -> dict[str, str]:
    """path -> hash we last wrote. The index is only a hint about our own files; a damaged one means 'unknown'."""
    try:
        files = json.loads(_index_file(root).read_text(encoding="utf-8"))["files"]
        return {str(path): str(entry["content_hash"]) for path, entry in files.items()}
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _disk_state(root: Path, item: WorkspaceArtifact, written: dict[str, str]) -> str:
    try:
        target = _target(root, item.path)
    except WorkspacePathError:
        return "UNSAFE_PATH"
    if not target.is_file():
        return "NOT_WRITTEN"
    on_disk = sha256_file(target)
    if on_disk == item.content_hash:
        return "CURRENT"
    return "OUT_OF_DATE" if written.get(item.path) == on_disk else "EDITED"


def workspace_artifacts(project_id: str, root: Path) -> list[WorkspaceArtifact]:
    written = _written(root)
    return [item.model_copy(update={"disk_state": _disk_state(root, item, written)}) for _, item in _described(project_id)]


# --------------------------------------------------------------------------- bytes


def head_bytes(head: dict, adapter: StorageAdapter) -> bytes:
    """The bytes of this head, from its own project, matching its recorded hash."""
    data = scoped_bytes(adapter, head.get("content_location"), tenant_id=head["tenant_id"], project_id=head["project_id"])
    if hashlib.sha256(data).hexdigest() != head.get("content_hash"):
        raise StorageIntegrityError("stored bytes do not match the recorded hash")
    return data


def _exportable(head: dict, item: WorkspaceArtifact, adapter: StorageAdapter) -> tuple[Optional[bytes], str]:
    """Bytes that may be copied out of storage, or why not. The suspected secret itself is never repeated."""
    try:
        data = head_bytes(head, adapter)
    except StorageIntegrityError:
        return None, "BYTES_DO_NOT_MATCH_HASH" if _in_project_storage(head) else "NOT_IN_PROJECT_STORAGE"
    return (None, "SECRET_SUSPECTED") if suspected_secret(data, item.mime_type) else (data, "")


def delivery_check(project_id: str, artifact_id: str, adapter: StorageAdapter) -> tuple[Optional[WorkspaceArtifact], list[str]]:
    """One file as it is now, and everything that stops its delivery, its stored bytes included. The caller must have authorized the project."""
    found = next(((head, item) for head, item in _described(project_id) if item.artifact_id == artifact_id), None)
    if found is None:
        return None, []
    head, item = found
    if item.blocked_by:
        return item, list(item.blocked_by)
    _, reason = _exportable(head, item, adapter)
    return item, [reason] if reason else []


# --------------------------------------------------------------------------- materialize


def _set_aside(root: Path, path: Path) -> str:
    """Keep a file someone edited, under its content hash, instead of overwriting it."""
    kept = folder_path(root, "21_archive", f"edited-{sha256_file(path)[:12]}-{path.name}")
    kept.parent.mkdir(parents=True, exist_ok=True)
    path.replace(kept)
    return kept.relative_to(root).as_posix()


def _remove_superseded(root: Path, written: dict[str, str], wanted: set[str], report: dict[str, Any]) -> None:
    """Take away our own older copies (an artifact whose name or folder changed); anything edited is kept."""
    for path, content_hash in written.items():
        if path in wanted:
            continue
        target = _target(root, path)
        if not target.is_file():
            continue
        if sha256_file(target) == content_hash:
            target.unlink()
            report["removed"] += 1
        else:
            report["edits_kept"].append(_set_aside(root, target))


def _write_one(root: Path, item: WorkspaceArtifact, data: bytes, written: dict[str, str], report: dict[str, Any]) -> None:
    state = _disk_state(root, item, written)
    if state == "CURRENT":
        report["unchanged"] += 1
        return
    target = _target(root, item.path)  # raises for a path that leaves the project
    if state == "EDITED":
        report["edits_kept"].append(_set_aside(root, target))
    _write_bytes_atomic(target, data)
    report["written"] += 1


def _write_index(root: Path, items: list[WorkspaceArtifact]) -> None:
    files = {a.path: a.model_dump(exclude={"disk_state", "path"}) for a in items}
    body = {"schema": "amc-workspace-index/v1", "authority": "relational store is canonical", "files": files}
    _write_bytes_atomic(_index_file(root), json.dumps(body, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n")


def materialize_workspace(workspace: ProjectWorkspaceV2, root: Path, adapter: StorageAdapter) -> MaterializeReport:
    """Write every stored artifact head into its semantic folder. Safe to repeat."""
    report: dict[str, Any] = {"written": 0, "unchanged": 0, "removed": 0, "edits_kept": [], "skipped": []}
    written, shown = _written(root), []
    described = _described(workspace.project_id)
    for head, item in described:
        data, reason = _exportable(head, item, adapter)
        if data is None:
            report["skipped"].append(SkippedArtifact(artifact_key=item.artifact_key, reason=reason))
            continue
        _write_one(root, item, data, written, report)
        shown.append(item)
    _remove_superseded(root, written, {a.path for a in shown}, report)
    _write_index(root, shown)
    _write_bytes_atomic(folder_path(root, "00_admin", "PROJECT-STATUS.md"),
                        status_page(workspace.display_name, [item for _, item in described]))
    return MaterializeReport(**report)


# --------------------------------------------------------------------------- delivery package


def _collect(pairs: list[tuple[dict, WorkspaceArtifact]], adapter: StorageAdapter) \
        -> tuple[list[tuple[WorkspaceArtifact, bytes]], list[SkippedArtifact]]:
    packed: list[tuple[WorkspaceArtifact, bytes]] = []
    left_out: list[SkippedArtifact] = []
    total = 0
    for head, item in pairs:
        data, reason = _exportable(head, item, adapter)
        if data is None:
            left_out.append(SkippedArtifact(artifact_key=item.artifact_key, reason=reason))
            continue
        total += len(data)
        if total > MAX_PACKAGE_BYTES:
            raise ValueError(f"the package is over the {MAX_PACKAGE_BYTES} byte limit; download files one at a time")
        packed.append((item, data))
    return packed, left_out


def _assert_complete(packed: list, left_out: list[SkippedArtifact]) -> None:
    """A delivery never quietly misses an approved file."""
    if left_out:
        raise ProjectConflictError("approved files can't be packed: " + ", ".join(f"{s.artifact_key} ({s.reason})" for s in left_out))
    if not packed:
        raise ProjectConflictError("nothing in this project is approved and cleared for delivery yet")


_CLAIM_FIELDS = ("license", "territory", "usage_scope", "attribution", "expires_at", "status")


def _rights_claims(project_id: str) -> dict[str, list[dict[str, Any]]]:
    """The licences recorded for each artifact, as the package states them to whoever receives it."""
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in list_asset_rights(project_id):
        found[record.artifact_id].append({field: getattr(record, field) for field in _CLAIM_FIELDS})
    return found


def _held(workspace: ProjectWorkspaceV2, profile: PackageProfile) -> list[tuple[Optional[dict], WorkspaceArtifact, Optional[bytes]]]:
    """Every file this package type holds, approved or not: stored heads, then the brands this project owns with their bytes."""
    from services.langgraph.agency.vnexus.portable import brand_files

    described, brands = _described(workspace.project_id), brand_files(workspace.project_id, workspace.tenant_id)
    placed = with_distinct_paths([a for _, a in described] + [a for a, _ in brands])
    sources = [(head, None) for head, _ in described] + [(None, data) for _, data in brands]
    wanted = select(profile, placed)
    return [(head, item, data) for (head, data), item in zip(sources, placed) if item.artifact_id in wanted]


def _packed(held: list, adapter: StorageAdapter) -> tuple[list[tuple[WorkspaceArtifact, bytes]], list[SkippedArtifact]]:
    packed, left_out = _collect([(head, item) for head, item, _ in held if head is not None], adapter)
    for head, item, data in held:
        if head is None and suspected_secret(data, item.mime_type):
            left_out.append(SkippedArtifact(artifact_key=item.artifact_key, reason="SECRET_SUSPECTED"))
        elif head is None:
            packed.append((item, data))
    return packed, left_out


def _contents(workspace: ProjectWorkspaceV2, adapter: StorageAdapter, scope: PackageScope, profile: PackageProfile) \
        -> tuple[list[tuple[WorkspaceArtifact, bytes]], list[SkippedArtifact]]:
    held = _held(workspace, profile)
    if not held and profile != "everything":
        raise ProjectConflictError(f"this project has nothing for a {PROFILES[profile].label.lower()} package yet: it holds {PROFILES[profile].holds}")
    packed, left_out = _packed([h for h in held if scope == "working" or h[1].deliverable], adapter)
    if scope == "approved":
        _assert_complete(packed, left_out)
    return packed, left_out


def build_package(workspace: ProjectWorkspaceV2, adapter: StorageAdapter, *, scope: PackageScope, actor: str,
                  profile: PackageProfile = "everything") -> bytes:
    """A zip of approved versions, or a labelled working copy. Building one releases and sends nothing."""
    packed, left_out = _contents(workspace, adapter, scope, profile)
    context = context_files(packed, left_out, project=workspace.display_name, scope=scope, profile=profile)
    manifest = package_manifest(project_id=workspace.project_id, display_name=workspace.display_name, scope=scope,
                                items=[a for a, _ in packed], left_out=left_out,
                                rights_claims=_rights_claims(workspace.project_id), profile=profile, context=context)
    body = build_zip([(MANIFEST_NAME, manifest), *((a.path, data) for a, data in packed), *context])
    append_project_event(tenant_id=workspace.tenant_id, project_id=workspace.project_id, event_type=ActivityType.MESSAGE, actor=actor,
                         payload={"body": f"Exported a {scope} package of {len(packed)} files", "export_scope": scope, "export_profile": profile,
                                  "file_count": len(packed), "package_sha256": hashlib.sha256(body).hexdigest()})
    return body
