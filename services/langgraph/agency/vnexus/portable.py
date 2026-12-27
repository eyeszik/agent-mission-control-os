"""An approved brand leaves in a project package and starts again, pinned, in another project (AC32, J09).

The brand travels as an ordinary file of the package, so its hash, the sender's warnings and the plan are handled by
the package owner. Starting a brand from that file writes a DRAFT with origin ``IMPORT``; it governs nothing until
someone here approves it through the genome's own approval. A later change in the sender's project never reaches it:
a newer version is another file, and starting from that one is another draft of the same brand.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services.langgraph.agency.project_os.projection import IMPORTED, WorkspaceArtifact, file_name, folder_for, import_notes
from services.langgraph.agency.project_os.storage import StorageAdapter, StorageIntegrityError
from services.langgraph.persistence import vnexus as db
from services.langgraph.persistence.database import atomic_transaction, is_postgres
from services.langgraph.security.auth import Principal

from . import service
from .directions.lineage import PREFIX as DIRECTION_PREFIX
from .evidence import RESEARCH_PREFIXES
from .genome import GenomeDocument, GenomeProvenance, ProvenanceKind, Scope

SCHEMA = "amc-vnexus-brand/v1"
SUBTYPE = "vnexus_genome"
IMPORTED_SUBTYPE = f"{IMPORTED}{SUBTYPE}"
ARTIFACT_TYPE = "brand_core"
BRAND_REF = "vnexus-genome:"  # names a packed brand; it is not a stored artifact
_MIME = "application/json"
_MASTER, _SHA = ".master_artifact", ".master_sha256"
_ELSEWHERE = "from-package:"  # a reference that resolved in the sender's project and means nothing here
_UNUSABLE = frozenset({"invalidated", "review_required", "archived"})


class BrandDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str = Field(max_length=300)
    statement: str = Field(max_length=4000)


class BrandFile(BaseModel):
    """One approved brand version as it travels. Its hash is the hash the sender's reviewer approved."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_id: str = Field(alias="schema", pattern=f"^{SCHEMA}$")
    brand_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    display_name: str = Field(min_length=1, max_length=120)
    version_id: str = Field(max_length=120)
    version: int = Field(ge=1)
    content_hash: str = Field(max_length=80)
    document: GenomeDocument
    decisions: list[BrandDecision] = Field(default_factory=list, max_length=500)


# --------------------------------------------------------------------------- leaving


def _decisions(row: dict, document: GenomeDocument) -> list[BrandDecision]:
    """The strategy decisions this version rests on, as they stood when it was approved."""
    from services.langgraph.persistence.project_research import approved_statements

    found = approved_statements(tenant_id=row["tenant_id"], project_id=row["project_id"], as_of=row.get("decided_at") or db.now_iso(),
                                refs=[p.source_ref for p in document.provenance])
    return [BrandDecision(ref=ref, statement=text[:4000]) for ref, text in sorted(found.items())]


def _bytes(brand: dict, row: dict, document: GenomeDocument) -> bytes:
    body = BrandFile(schema=SCHEMA, brand_id=brand["brand_id"], display_name=brand["display_name"], version_id=row["version_id"],
                     version=row["version"], content_hash=row["content_hash"], document=document, decisions=_decisions(row, document))
    return json.dumps(body.model_dump(mode="json", by_alias=True), indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n"


def _master_refs(document: GenomeDocument) -> dict[str, tuple[str, Optional[str]]]:
    """Each pinned logo file: its genome key, the file's id and the hash the genome pins."""
    flat = document.flatten()
    pinned = {key: flat.get(f"{key.removesuffix(_MASTER)}{_SHA}") for key, value in flat.items()
              if key.endswith(_MASTER) and isinstance(value, str) and value}
    return {key: (str(flat[key]), sha.lower() if isinstance(sha, str) else None) for key, sha in pinned.items()}


def _item(brand: dict, row: dict, document: GenomeDocument, data: bytes, *, current: bool) -> WorkspaceArtifact:
    key, artifact_id = f"brand-{brand['brand_id']}", f"{BRAND_REF}{brand['brand_id']}"
    folder = folder_for(ARTIFACT_TYPE, SUBTYPE)
    return WorkspaceArtifact(
        artifact_id=artifact_id, artifact_key=key, artifact_type=ARTIFACT_TYPE, subtype=SUBTYPE, version=row["version"],
        version_ref=f"{artifact_id}:v{row['version']}", folder=folder, path=f"{folder}/{file_name(key, _MIME)}", mime_type=_MIME,
        content_hash=hashlib.sha256(data).hexdigest(), dependency_refs=sorted({ref for ref, _ in _master_refs(document).values()}),
        provenance_ref=f"vnexus:{row['version_id']}", status="approved" if current else "review_required", validation="NOT_RECORDED",
        approval="approved", approval_id=row.get("approval_id"), rights="NOT_REQUIRED", disk_state="NOT_WRITTEN",
        deliverable=current, blocked_by=[] if current else ["REVIEW_REQUIRED"], import_notes=[])


def settle_brands(principal: Principal, project_id: str) -> None:
    """Apply decisions already made, so a package never carries the version before the one just approved."""
    for brand in (b for b in db.list_brands(principal.tenant_id) if b["owner_project_id"] == project_id):
        for row in db.list_versions(brand["brand_id"], scope=Scope.BRAND.value, scope_ref=brand["brand_id"], statuses=["IN_REVIEW"]):
            try:
                service.settle_version(principal, row["version_id"])
            except db.VnexusConflict:
                continue  # someone else applied the same decision first


def brand_files(project_id: str, tenant_id: str) -> list[tuple[WorkspaceArtifact, bytes]]:
    """The approved brand-wide version of every brand this project owns. One that rests on changed research says so."""
    from .production import research_findings

    found = []
    for brand in (b for b in db.list_brands(tenant_id) if b["owner_project_id"] == project_id):
        row = db.approved_version(brand["brand_id"], Scope.BRAND.value, brand["brand_id"])
        if row is None:
            continue
        layers = service.layers_for(brand["brand_id"], Scope.BRAND, brand["brand_id"])
        document = layers[-1].document
        data = _bytes(brand, row, document)
        found.append((_item(brand, row, document, data, current=not research_findings(layers)), data))
    return found


# --------------------------------------------------------------------------- arriving


def _source_project(head: dict) -> str:
    ref = str(((head.get("metadata") or {}).get("v2") or {}).get("provenance_ref") or "")
    return ref.removeprefix("package:").split("/", 1)[0]


def _brand_head(project_id: str, artifact_id: str) -> dict:
    """The file exactly as it was brought in. Changing the brand is what the draft is for, not the file."""
    from services.langgraph.persistence.agency_kernel import get_artifact
    from services.langgraph.persistence.projects import artifact_history

    head = get_artifact(artifact_id)
    if head is None or head["project_id"] != project_id:
        raise db.VnexusNotFound(f"file {artifact_id} not found in this project")
    if head.get("subtype") != IMPORTED_SUBTYPE:
        raise ValueError("this file is not a brand from a package")
    if head["status"] in _UNUSABLE:
        raise db.VnexusConflict("this brand file is archived, or its logo file changed here; bring in the package's current version")
    if head["content_hash"] != artifact_history(project_id, artifact_id)[0].content_hash:
        raise db.VnexusConflict("this brand file was changed here, so it is no longer the version that was approved; restore its first version")
    return head


def _read(head: dict, adapter: StorageAdapter) -> BrandFile:
    from services.langgraph.persistence.workspace_projection import head_bytes

    try:
        brand = BrandFile.model_validate_json(head_bytes(head, adapter))
    except ValidationError as exc:
        raise ValueError(f"this brand file can't be read: {'.'.join(str(p) for p in exc.errors()[0]['loc']) or 'format'}") from exc
    if brand.document.content_hash != brand.content_hash:
        raise ValueError("this brand file does not match the version it says was approved")
    return brand


def _local_masters(brand: BrandFile, head: dict) -> dict[str, str]:
    """Where each pinned logo file is in this project. Only the same bytes count."""
    from services.langgraph.persistence.workspace_projection import _heads

    usable = [h for h in _heads(head["project_id"]) if h["status"] not in _UNUSABLE]
    here, missing = {}, []
    for key, (ref, sha) in _master_refs(brand.document).items():
        origin = f"package:{_source_project(head)}/{ref}@v"
        match = next((h["artifact_id"] for h in usable if (h.get("content_hash") == sha if sha else str(
            ((h.get("metadata") or {}).get("v2") or {}).get("provenance_ref") or "").startswith(origin))), None)
        here[key] = match or ""
        missing += [] if match else [key]
    if missing:
        raise db.VnexusConflict(f"the logo file this brand is pinned to is not in this project ({', '.join(missing)}); "
                                "bring in a package that contains it, such as a working copy")
    return here


def _claim(entry: GenomeProvenance, source: str, said: dict[str, str]) -> GenomeProvenance:
    """Research and directions stay in the sender's project; here they are its statement, not evidence."""
    if not entry.source_ref.startswith((*RESEARCH_PREFIXES, DIRECTION_PREFIX)):
        return entry
    note = f"{source}: {said[entry.source_ref]}" if entry.source_ref in said else entry.note
    return GenomeProvenance(key=entry.key, kind=ProvenanceKind.IMPORTED, source_ref=f"{_ELSEWHERE}{entry.source_ref}"[:300], note=note[:300])


def _adapted(brand: BrandFile, head: dict) -> GenomeDocument:
    """The same values and rules, naming this project's copy of the logo and making no research claim it can't support."""
    from .genome import document_from_flat

    said = {d.ref: d.statement for d in brand.decisions}
    return document_from_flat({**brand.document.flatten(), **_local_masters(brand, head)}, constraints=brand.document.constraints,
                              provenance=[_claim(p, _source_project(head), said) for p in brand.document.provenance])


def local_brand_id(project_id: str, source_project: str, brand_id: str) -> str:
    """One brand here per brand there, whichever of its versions arrives."""
    digest = hashlib.sha256(json.dumps([project_id, source_project, brand_id]).encode("utf-8")).hexdigest()[:10]
    return f"{brand_id[:50].strip('-')}-{digest}"


def _started(project_id: str, artifact_id: str, brand_id: str) -> Optional[dict]:
    """The version already started from this file. A rejected one is final, so it does not stand in the way of another try."""
    return next((v for v in reversed(db.list_versions(brand_id, scope=Scope.BRAND.value, scope_ref=brand_id))
                 if v["origin"] == "IMPORT" and v["origin_ref"] == artifact_id and v["project_id"] == project_id
                 and v["status"] != "REJECTED"), None)


def _refuse_own(project_id: str, head: dict, file: BrandFile) -> None:
    own = db.get_brand(file.brand_id) if _source_project(head) == project_id else None
    if own is not None and own["owner_project_id"] == project_id:
        raise db.VnexusConflict("this project already has this brand; to go back to an earlier version, use Versions in VNEXUS Studio")


def start_brand(principal: Principal, project_id: str, artifact_id: str, adapter: StorageAdapter) -> dict[str, Any]:
    """A draft of this brand here, pinned to the version in the file. Repeating it returns the same draft."""
    service.authorize(principal, project_id, write=True)
    with atomic_transaction() as conn:
        if is_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-package-import|{project_id}",))
        head = _brand_head(project_id, artifact_id)
        file = _read(head, adapter)
        _refuse_own(project_id, head, file)
        brand_id = local_brand_id(project_id, _source_project(head), file.brand_id)
        brand = db.get_brand(brand_id) or service.create_brand(
            principal, brand_id=brand_id, display_name=file.display_name, owner_project_id=project_id)
        version = _started(project_id, artifact_id, brand_id)
        created = version is None
        if version is None:
            version = _draft(principal, brand, artifact_id, _adapted(file, head))
    return {"brand": brand, "version": version, "created": created, "source_project_id": _source_project(head), "source_version": file.version}


def _draft(principal: Principal, brand: dict, artifact_id: str, document: GenomeDocument) -> dict:
    current = db.approved_version(brand["brand_id"], Scope.BRAND.value, brand["brand_id"])
    return db.create_version(
        tenant_id=brand["tenant_id"], brand_id=brand["brand_id"], scope=Scope.BRAND.value, scope_ref=brand["brand_id"],
        project_id=brand["owner_project_id"], document=document.model_dump(mode="json"), content_hash=document.content_hash,
        actor=principal.user_id, origin="IMPORT", origin_ref=artifact_id, parent_version_id=current["version_id"] if current else None)


# --------------------------------------------------------------------------- what the reviewer is told


def review_note(row: dict) -> str:
    """Where a draft came from, whether it is still that version, and what counts against it. Empty for our own work."""
    from services.langgraph.agency.project_os.package_import import NOTE_TEXT
    from services.langgraph.persistence.agency_kernel import get_artifact

    from .brandbook.service import _adapter

    head = get_artifact(row["origin_ref"]) if row.get("origin") == "IMPORT" and row.get("origin_ref") else None
    if head is None or head["project_id"] != row["project_id"]:
        return ""
    try:
        file = _read(_brand_head(row["project_id"], head["artifact_id"]), _adapter())
        state = "unchanged since" if _adapted(file, head).content_hash == row["content_hash"] else "edited here since"
        told = f"It came from project {_source_project(head)}, version {file.version}, {state}."
    except (ValueError, LookupError, StorageIntegrityError):
        told = f"It came from project {_source_project(head)}. The file it came from has changed or is not usable here any more."
    against = "; ".join(NOTE_TEXT.get(note, note) for note in import_notes(head))
    claims = sum(1 for p in GenomeDocument.model_validate(row["document"]).provenance if p.source_ref.startswith(_ELSEWHERE))
    rests = f" {claims} of its values rest on research or decisions that were not checked here." if claims else ""
    return f" {told} No approval from there counts here.{rests}" + (f" Package check: {against}." if against else "")


def reopen_reviews(project_id: str, artifact_ids: Iterable[str]) -> int:
    """Send a brand back to draft when its file gained a warning after its approval was asked for."""
    from services.langgraph.persistence.approvals import get_approval, mark_approval_stale

    reopened = 0
    for row in db.imported_versions(project_id, list(artifact_ids), status="IN_REVIEW"):
        approval = get_approval(row["approval_id"]) if row.get("approval_id") else None
        if approval is None or approval.get("status") != "pending":
            continue  # already decided: that decision stands
        mark_approval_stale(approval["approval_id"], "a package check found a new warning about this brand; ask again")
        db.transition_version(row["version_id"], from_status="IN_REVIEW", to_status="DRAFT", actor="system", action="withdraw",
                              detail={"approval_id": approval["approval_id"], "reason": "new warning from the sender"})
        reopened += 1
    return reopened


__all__ = ["BRAND_REF", "BrandFile", "IMPORTED_SUBTYPE", "SUBTYPE", "brand_files", "local_brand_id", "reopen_reviews", "review_note", "settle_brands",
           "start_brand"]
