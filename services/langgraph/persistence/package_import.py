"""Bring a project package back in: say what it would do, then do exactly that (portable reconstruction).

Every file becomes a new, unapproved artifact of the target project through the ordinary artifact owner. No
content already in the project is changed; a file brought in before may gain a warning. Nothing
the package says about approval or rights is recorded as a fact here.
"""

from __future__ import annotations

import hashlib
from typing import Any

from services.langgraph.agency.project_os.models import ProjectWorkspaceV2
from services.langgraph.agency.project_os.package_import import (
    ImportAction,
    ImportFile,
    ManifestFile,
    OpenedPackage,
    PackageImportReport,
    PackageInspection,
    clean_mime,
    import_key,
    imported_subtype,
    left_out,
    made_from,
    open_package,
    origin_prefix,
    origin_ref,
    plan_hash,
    sender_notes,
    type_mismatch,
)
from services.langgraph.agency.project_os.projection import PACKAGE_NOTE, import_notes, is_media
from services.langgraph.agency.project_os.storage import StorageAdapter, StorageIntegrityError, StoredObject
from services.langgraph.agency.project_os.vocabulary import ActivityType
from services.langgraph.persistence.agency_kernel import ensure_artifact_dependency
from services.langgraph.persistence.approvals import list_approvals_for_subject_refs, mark_approval_stale
from services.langgraph.persistence.database import atomic_transaction, is_postgres
from services.langgraph.persistence.projects import (
    ProjectConflictError,
    add_package_warnings,
    append_project_event,
    create_project_artifact,
    project_artifact_id,
    register_storage_object,
)
from services.langgraph.persistence.workspace_projection import _heads

_MAX_CLAIM = 400
_BEHIND = frozenset({"invalidated", "review_required"})


# --------------------------------------------------------------------------- the plan


def _placement(file: ManifestFile, target: str, heads: dict[str, dict]) -> tuple[ImportAction, str]:
    """The project's own copy wins, then an earlier import; a copy edited here since is left alone."""
    home, earlier = heads.get(file.artifact_id), heads.get(target)
    if home is not None and home.get("content_hash") == file.content_hash:
        return "ALREADY_HERE", file.artifact_id
    if earlier is None:
        return "CREATE", target
    return ("ALREADY_HERE" if earlier.get("content_hash") == file.content_hash else "KEEP_LOCAL"), target


def _other_version_here(file: ManifestFile, source: str, target: str, heads: dict[str, dict]) -> bool:
    prefix = origin_prefix(source, file)
    return file.artifact_id in heads or any(
        str(((h.get("metadata") or {}).get("v2") or {}).get("provenance_ref") or "").startswith(prefix)
        for artifact_id, h in heads.items() if artifact_id != target)


def _planned(package: OpenedPackage, file: ManifestFile, project_id: str, heads: dict[str, dict], packed: set[str]) -> ImportFile:
    source, data = package.manifest.project_id, package.contents.get(file.path, b"")
    action, target = _placement(file, project_artifact_id(project_id, import_key(source, file)), heads)
    notes = ["TYPE_MISMATCH"] if type_mismatch(file, data) else []
    if action == "CREATE":
        notes += sender_notes(file) + (["OTHER_VERSION_HERE"] if _other_version_here(file, source, target, heads) else [])
    elif target != file.artifact_id:  # brought in before; the sender may know more by now
        notes += sender_notes(file)
    return ImportFile(
        path=file.path, artifact_type=file.artifact_type, version=file.version, content_hash=file.content_hash,
        mime_type=clean_mime(file), byte_size=len(data), action=action, target_artifact_id=target,
        claimed_approval=file.approval, claimed_licenses=[claim.license for claim in file.rights_claims],
        missing_dependencies=sorted(set(file.dependency_refs) - packed), notes=notes,
        new_warnings=_new_warnings(file, target, heads) if action != "CREATE" else [])


def _new_warnings(file: ManifestFile, target: str, heads: dict[str, dict]) -> list[str]:
    """What the sender holds against a file brought in before that it does not say here yet. Our own work takes none."""
    if target == file.artifact_id:
        return []
    known = import_notes(heads[target])
    return [note for note in sender_notes(file) if note not in known]


def _note_changed_sources(package: OpenedPackage, files: list[ImportFile], heads: dict[str, dict]) -> None:
    """A new file made from one that was changed, or is already out of date, here would otherwise look current."""
    pairs = list(zip(package.manifest.files, files))
    changed = [f.artifact_id for f, p in pairs if p.action == "KEEP_LOCAL" or
               (p.action == "ALREADY_HERE" and heads[p.target_artifact_id].get("status") in _BEHIND)]
    behind = made_from(package.manifest.files, changed)
    for file, planned in pairs:
        if planned.action == "CREATE" and file.artifact_id in behind:
            planned.notes.append("UPSTREAM_CHANGED_HERE")


def _own_brands(project_id: str) -> dict[str, dict]:
    """The project's own approved brands, which are packed as files but are not stored as one."""
    from services.langgraph.agency.vnexus.portable import brand_files
    from services.langgraph.persistence.projects import get_project_workspace

    workspace = get_project_workspace(project_id)
    brands = brand_files(project_id, workspace.tenant_id) if workspace else []
    return {a.artifact_id: {"artifact_id": a.artifact_id, "content_hash": a.content_hash, "status": a.status} for a, _ in brands}


def _inspect(package: OpenedPackage, project_id: str) -> PackageInspection:
    heads = {**{head["artifact_id"]: head for head in _heads(project_id)}, **_own_brands(project_id)}
    packed = {file.artifact_id for file in package.manifest.files}
    files = [_planned(package, file, project_id, heads, packed) for file in package.manifest.files]
    _note_changed_sources(package, files, heads)
    return PackageInspection(
        package_sha256=package.sha256, plan_hash=plan_hash(package.sha256, project_id, files), importable=not package.problems,
        source_project_id=package.manifest.project_id, source_project=package.manifest.project, scope=package.manifest.scope,
        problems=list(package.problems), files=files, left_out=left_out(package.manifest),
        profile=package.manifest.profile, context_files=[c.path for c in package.manifest.context_files])


def inspect_package(project_id: str, data: bytes) -> PackageInspection:
    """What this package holds and what importing it here would do. Writes nothing."""
    return _inspect(open_package(data), project_id)


# --------------------------------------------------------------------------- the import


def _confirmed(package: OpenedPackage, project_id: str, expected: str) -> PackageInspection:
    seen = _inspect(package, project_id)
    if not seen.importable:
        raise ValueError("this package can't be brought in: " + ", ".join(f"{p.path} ({p.code})" for p in seen.problems[:20]))
    if seen.plan_hash != expected:
        raise ProjectConflictError("the package or the project changed since you checked it; check the package again")
    return seen


def _store(workspace: ProjectWorkspaceV2, file: ImportFile, data: bytes, adapter: StorageAdapter) -> StoredObject:
    stored = adapter.put_bytes(tenant_id=workspace.tenant_id, project_id=workspace.project_id, data=data)
    if hashlib.sha256(adapter.get_bytes(stored.storage_uri)).hexdigest() != file.content_hash:
        raise StorageIntegrityError(f"{file.path} could not be read back as it was packed")
    register_storage_object(tenant_id=workspace.tenant_id, project_id=workspace.project_id, stored=stored, mime_type=file.mime_type)
    return stored


def _v2(package: OpenedPackage, file: ManifestFile, planned: ImportFile) -> dict[str, Any]:
    family = planned.mime_type.split("/")[0]
    claims = [f"package-claim:{file.provenance_ref}"[:_MAX_CLAIM]] if file.provenance_ref else []
    claims += [f"{PACKAGE_NOTE}{note}" for note in planned.notes]
    return {"mime_type": planned.mime_type, "media_type": family if is_media(planned.mime_type) or family == "text" else "data",
            "provenance_ref": origin_ref(package.manifest.project_id, file, package.sha256), "source_refs": claims}


def _create(workspace: ProjectWorkspaceV2, package: OpenedPackage, plan: PackageInspection, stored: dict[str, StoredObject],
            adapter: StorageAdapter, actor: str) -> list[str]:
    created: list[str] = []
    for file, planned in zip(package.manifest.files, plan.files):
        if planned.action != "CREATE":
            continue
        create_project_artifact(
            tenant_id=workspace.tenant_id, project_id=workspace.project_id, actor=actor,
            artifact_key=import_key(package.manifest.project_id, file), artifact_type=file.artifact_type, adapter=adapter,
            content_hash=file.content_hash, storage_uri=stored[file.path].storage_uri, subtype=imported_subtype(file),
            v2=_v2(package, file, planned))
        created.append(planned.target_artifact_id)
    return created


def _link(package: OpenedPackage, plan: PackageInspection, created: list[str]) -> int:
    """The package's own dependency edges, between the artifacts its files became. Existing artifacts gain none."""
    from services.langgraph.agency.vnexus.portable import BRAND_REF

    here = {file.artifact_id: planned.target_artifact_id for file, planned in zip(package.manifest.files, plan.files)}
    edges = [(here[file.artifact_id], here[ref]) for file in package.manifest.files for ref in sorted(set(file.dependency_refs))
             if ref in here and here[file.artifact_id] in created and not here[ref].startswith(BRAND_REF)]
    for artifact_id, upstream in edges:
        ensure_artifact_dependency(artifact_id, upstream)
    return len(edges)


def _warn(plan: PackageInspection, project_id: str) -> tuple[list[str], int]:
    """Put each new warning on its file, and withdraw the requests that were opened without it."""
    from services.langgraph.agency.vnexus.portable import reopen_reviews

    warned = [f for f in plan.files if f.new_warnings]
    for file in warned:
        add_package_warnings(project_id, file.target_artifact_id, file.new_warnings)
    waiting = [a for f in warned for a in list_approvals_for_subject_refs(project_id, [f.target_artifact_id]) if a["status"] == "pending"]
    for approval in waiting:
        mark_approval_stale(approval["approval_id"], "a package check found a new warning about this file; ask again")
    ids = [f.target_artifact_id for f in warned]
    return ids, len(waiting) + reopen_reviews(project_id, ids)


def _record(workspace: ProjectWorkspaceV2, package: OpenedPackage, created: list[str], warned: list[str], actor: str) -> None:
    body = f"Brought in {len(created)} files from a package. None of them is approved here."
    if warned:
        body += f" {len(warned)} files that were already here now carry a warning from the sender."
    append_project_event(
        tenant_id=workspace.tenant_id, project_id=workspace.project_id, event_type=ActivityType.MESSAGE, actor=actor,
        payload={"body": body, "warned": warned,
                 "package_sha256": package.sha256, "source_project_id": package.manifest.project_id, "file_count": len(created)})


def import_package(workspace: ProjectWorkspaceV2, data: bytes, adapter: StorageAdapter, *, expected_plan: str,
                   actor: str) -> PackageImportReport:
    """Carry out the plan the person was shown, all of it or none of it. Repeating it later creates nothing new."""
    package, project_id = open_package(data), workspace.project_id
    first = _confirmed(package, project_id, expected_plan)
    stored = {f.path: _store(workspace, f, package.contents[f.path], adapter) for f in first.files if f.action == "CREATE"}
    with atomic_transaction() as db:
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-package-import|{project_id}",))
        plan = _confirmed(package, project_id, expected_plan)  # again under the lock: another import may have won
        created = _create(workspace, package, plan, stored, adapter, actor)
        linked = _link(package, plan, created)
        warned, withdrawn = _warn(plan, project_id)
        if created or warned:
            _record(workspace, package, created, warned, actor)
    counts = [f.action for f in plan.files]
    return PackageImportReport(package_sha256=package.sha256, created=created, already_here=counts.count("ALREADY_HERE"),
                               kept_local=counts.count("KEEP_LOCAL"), dependencies_linked=linked, warned=warned,
                               requests_withdrawn=withdrawn)
