"""ACE x AVIC API: brief -> verified native SVG, edits, recovery, approval request and local release. Never publishes.

Every route requires an authenticated principal and resolves the project's recorded tenant. The brand
is the server's projection (``profiles.psem_brand``); a request cannot carry brand, approval or tenant
authority (extra fields are rejected). Writes need an operator role and an ``Idempotency-Key``. An
edit must name the SVG it was made against (``base_svg_sha256``); a stale base is ``409``. Approval
is decided only via ``/approvals/{id}/decide``. Stored SVG is served with a CSP that forbids every
fetch and script, so it is safe to open directly; the UI shows it through ``<img>`` anyway.
"""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi import Path as PathParam
from pydantic import BaseModel, Field, model_validator

from services.langgraph.agency.avic import capabilities as caps
from services.langgraph.agency.avic import observations, package, profiles, render, service, versions
from services.langgraph.agency.prompt_compiler import AssetRequirement
from services.langgraph.api.routes.approvals import ApprovalDecision, decide_approval
from services.langgraph.api.routes._project_common import authorize_project_access, domain_errors, storage_adapter
from services.langgraph.persistence.idempotency import complete_idempotency, fail_idempotency, hash_payload, reserve_idempotency
from services.langgraph.security.auth import Principal, get_principal

router = APIRouter()
OPERATOR_ROLES = {"admin", "operator", "owner", "approver"}
SVG_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
               "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}


class CompileRequest(BaseModel):
    requirement: AssetRequirement
    style_profile: str = Field(min_length=1, max_length=80)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)

    model_config = {"extra": "forbid"}


class EditRequest(BaseModel):
    op: Literal["recolor", "change_text", "set_geometry"]
    args: dict[str, Any]
    base_svg_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    model_config = {"extra": "forbid"}


class ReleaseRequest(BaseModel):
    approval_id: Optional[str] = Field(default=None, max_length=200)

    model_config = {"extra": "forbid"}


Axis = Literal["cycles", "amplitude", "phase", "band_ratio"]
AssetId = Annotated[str, Field(pattern=service.ASSET_ID)]


class CompareRequest(BaseModel):
    """Either another stored construction, or one parameter change to look at before it is made."""
    other_asset_id: Optional[AssetId] = None
    axis: Optional[Axis] = None
    value: Optional[float] = Field(default=None, allow_inf_nan=False)
    locked_axes: Optional[list[Axis]] = Field(default=None, max_length=4)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def one_question(self):
        change = self.axis is not None and self.value is not None
        if (self.other_asset_id is None) == (not change) or (self.axis is None) != (self.value is None):
            raise ValueError("send either other_asset_id, or axis and value")
        return self


class AdjustRequest(BaseModel):
    axis: Axis
    value: float = Field(allow_inf_nan=False)
    base_svg_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    locked_axes: Optional[list[Axis]] = Field(default=None, max_length=4)
    save_as: Optional[AssetId] = None

    model_config = {"extra": "forbid"}


class PackageRequest(BaseModel):
    include: list[AssetId] = Field(default_factory=list, max_length=6)

    model_config = {"extra": "forbid"}


class NoteRequest(BaseModel):
    """Which proof was looked at, where, and what must be true. The author, the placement and every digest
    come from the server. Leave out ``viewing`` when the size is not known yet."""
    svg_version: int = Field(ge=1)
    preview_version: int = Field(ge=1)
    criterion: str = Field(min_length=1, max_length=300)
    element_id: Optional[str] = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    region: observations.Region
    viewing: Optional[observations.Viewing] = None

    model_config = {"extra": "forbid"}


class NoteReviewRequest(BaseModel):
    """The version that was on screen. ``region`` only when the server could not find the marked element,
    ``viewing`` only when the note was pinned without a size."""
    candidate_asset_id: AssetId
    svg_version: int = Field(ge=1)
    element_id: Optional[str] = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    region: Optional[observations.Region] = None
    viewing: Optional[observations.Viewing] = None

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def element_needs_region(self):
        if self.element_id is not None and self.region is None:
            raise ValueError("an element is marked together with its region")
        return self


def _operator(principal: Principal) -> None:
    if principal.role.strip().lower() not in OPERATOR_ROLES:
        raise HTTPException(status_code=403, detail="Changing a visual asset requires an operator role")


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Asset not found in this project")


def _idempotent(principal: Principal, project_id: str, action: str, key: str, payload: dict, run) -> dict:
    scope = f"{principal.tenant_id}:{principal.user_id}:avic.{action}:{project_id}"
    reservation = reserve_idempotency(scope, key, hash_payload(payload))
    if reservation["state"] == "replay":
        return reservation["record"]["result"]
    if reservation["state"] in {"in_progress", "conflict"}:
        raise HTTPException(status_code=409, detail="Idempotency-Key is in use or was reused with different input")
    try:
        result = run()
    except Exception as exc:
        fail_idempotency(scope, key, type(exc).__name__)
        raise
    if result.get("status") == "CONFLICT":  # not recorded: the caller reloads and retries with a new base
        fail_idempotency(scope, key, "CONFLICT")
        raise HTTPException(status_code=409, detail={"status": "CONFLICT", "reasons": result.get("reasons", [])})
    complete_idempotency(scope, key, result)
    return result


@router.get("/capabilities")
def capabilities(principal: Principal = Depends(get_principal)) -> dict:
    state, blockers, _ = render.renderer_state()
    return {"capabilities": [c._asdict() for c in caps.CAPABILITIES], "style_profiles": profiles.catalogue(),
            "renderer": {"name": render.RENDERER, "state": state.value, "blockers": blockers,
                         # Capacity is reported as a static bound, deliberately.
                         # A live free-slot count belongs in telemetry, not in a
                         # contract: it varies per request, so putting it here
                         # would make the recorded response fixture
                         # non-deterministic and turn a contract test into a
                         # race. Diagnostics read render_slots_free() directly.
                         "concurrency": render.RENDER_SLOTS},
            "brand": {"source": "foundry.psem.PALETTE", "palette": dict(profiles.psem_brand().palette)}}


@router.get("/projects/{project_id}/assets")
@domain_errors
def assets(project_id: str, principal: Principal = Depends(get_principal)) -> dict:
    authorize_project_access(principal, project_id)
    return {"assets": service.list_assets(project_id)}


@router.post("/projects/{project_id}/assets", status_code=201)
@domain_errors
def compile_asset(project_id: str, req: CompileRequest, idempotency_key: str = Header(..., alias="Idempotency-Key"),
                  principal: Principal = Depends(get_principal)) -> dict:
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        with tempfile.TemporaryDirectory(prefix="avic-") as work:
            out = service.compile_asset(principal, project_id, req.requirement, brand=profiles.psem_brand(),
                                        style_profile=req.style_profile, adapter=storage_adapter(), work_dir=Path(work),
                                        seed=req.seed)
        return {"asset_id": req.requirement.asset_id, **out}
    return _idempotent(principal, project_id, "compile", idempotency_key, req.model_dump(mode="json"), run)


@router.get("/projects/{project_id}/assets/{asset_id}")
@domain_errors
def inspect(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> dict:
    authorize_project_access(principal, project_id)
    try:
        return service.inspect_asset(principal, project_id, asset_id, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


def _bytes(principal: Principal, project_id: str, asset_id: str, stage: str) -> bytes:
    authorize_project_access(principal, project_id)
    try:
        return service.read_stage_bytes(principal, project_id, asset_id, stage, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


@router.get("/projects/{project_id}/assets/{asset_id}/master.svg")
@domain_errors
def master_svg(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> Response:
    data = _bytes(principal, project_id, asset_id, "svg")
    return Response(data, media_type="image/svg+xml",
                    headers={**SVG_HEADERS, "X-AMC-Content-SHA256": hashlib.sha256(data).hexdigest()})


@router.get("/projects/{project_id}/assets/{asset_id}/preview.png")
@domain_errors
def preview_png(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> Response:
    data = _bytes(principal, project_id, asset_id, "preview")
    return Response(data, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                                           "X-AMC-Content-SHA256": hashlib.sha256(data).hexdigest()})


@router.post("/projects/{project_id}/assets/{asset_id}/edits")
@domain_errors
def edit(project_id: str, asset_id: str, req: EditRequest, idempotency_key: str = Header(..., alias="Idempotency-Key"),
         principal: Principal = Depends(get_principal)) -> dict:
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        with tempfile.TemporaryDirectory(prefix="avic-") as work:
            try:
                return service.edit_asset(principal, project_id, asset_id, op=req.op, args=req.args, adapter=storage_adapter(),
                                          work_dir=Path(work), base_svg_sha256=req.base_svg_sha256)
            except LookupError:
                raise _not_found() from None
            except KeyError as exc:
                raise HTTPException(status_code=422, detail=f"missing edit argument {exc}") from None
    return _idempotent(principal, project_id, f"edit.{asset_id}", idempotency_key, req.model_dump(mode="json"), run)


@router.post("/projects/{project_id}/assets/{asset_id}/recompile")
@domain_errors
def recompile(project_id: str, asset_id: str, idempotency_key: str = Header(..., alias="Idempotency-Key"),
              principal: Principal = Depends(get_principal)) -> dict:
    """Re-derive svg, preview, evaluation and provenance from the stored scene (recovery after a crash or conflict)."""
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        with tempfile.TemporaryDirectory(prefix="avic-") as work:
            try:
                return service.recompile_asset(principal, project_id, asset_id, adapter=storage_adapter(), work_dir=Path(work))
            except LookupError:
                raise _not_found() from None
    return _idempotent(principal, project_id, f"recompile.{asset_id}", idempotency_key, {"asset_id": asset_id}, run)


@router.post("/projects/{project_id}/assets/{asset_id}/approval")
@domain_errors
def request_approval(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> dict:
    """Open (or reuse) the pending approval bound to the current SVG hash. Decided only via /approvals/{id}/decide."""
    authorize_project_access(principal, project_id)
    _operator(principal)
    try:
        return service.request_approval(principal, project_id, asset_id, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


@router.post("/projects/{project_id}/assets/{asset_id}/release")
@domain_errors
def release(project_id: str, asset_id: str, req: ReleaseRequest, principal: Principal = Depends(get_principal)) -> dict:
    """Seal a local release record. No external effect; blocked unless verified, current and approved."""
    authorize_project_access(principal, project_id)
    _operator(principal)
    try:
        return service.release_local(principal, project_id, asset_id, approval_id=req.approval_id, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


# ------------------------------------------------------------------ constructions (assets built from a recipe)


def _axes(value: Optional[list[str]]) -> Optional[tuple[str, ...]]:
    return None if value is None else tuple(value)


@router.get("/projects/{project_id}/assets/{asset_id}/construction")
@domain_errors
def construction(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> dict:
    """Parameters, operators and the recorded origin of every region; ``construction`` is null for other assets."""
    authorize_project_access(principal, project_id)
    try:
        return versions.describe(principal, project_id, asset_id, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


@router.post("/projects/{project_id}/assets/{asset_id}/compare")
@domain_errors
def compare(project_id: str, asset_id: str, req: CompareRequest, principal: Principal = Depends(get_principal)) -> dict:
    """Measured differences with a stored alternative, or with one parameter changed. Renders and stores nothing."""
    authorize_project_access(principal, project_id)
    _operator(principal)
    try:
        if req.other_asset_id is not None:
            return versions.compare_assets(principal, project_id, asset_id, req.other_asset_id, adapter=storage_adapter())
        return versions.preview_change(principal, project_id, asset_id, axis=str(req.axis), value=req.value, adapter=storage_adapter(),
                                       locked_axes=_axes(req.locked_axes))
    except LookupError:
        raise _not_found() from None


@router.post("/projects/{project_id}/assets/{asset_id}/adjust")
@domain_errors
def adjust(project_id: str, asset_id: str, req: AdjustRequest, idempotency_key: str = Header(..., alias="Idempotency-Key"),
           principal: Principal = Depends(get_principal)) -> dict:
    """Change one parameter: a new version of this asset, or a new asset (``save_as``). Carries no approval over."""
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        with tempfile.TemporaryDirectory(prefix="avic-") as work:
            try:
                return versions.adjust(principal, project_id, asset_id, axis=req.axis, value=req.value, save_as=req.save_as,
                                       base_svg_sha256=req.base_svg_sha256, locked_axes=_axes(req.locked_axes),
                                       adapter=storage_adapter(), work_dir=Path(work))
            except LookupError:
                raise _not_found() from None
    return _idempotent(principal, project_id, f"adjust.{asset_id}", idempotency_key, req.model_dump(mode="json"), run)


@router.post("/projects/{project_id}/assets/{asset_id}/reconstruct")
@domain_errors
def reconstruct(project_id: str, asset_id: str, idempotency_key: str = Header(..., alias="Idempotency-Key"),
                principal: Principal = Depends(get_principal)) -> dict:
    """Rebuild the asset in another process from its recipe alone and store the receipt."""
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        with tempfile.TemporaryDirectory(prefix="avic-") as work:
            try:
                return versions.reconstruct(principal, project_id, asset_id, adapter=storage_adapter(), work_dir=Path(work))
            except LookupError:
                raise _not_found() from None
    return _idempotent(principal, project_id, f"reconstruct.{asset_id}", idempotency_key, {"asset_id": asset_id}, run)


@router.post("/projects/{project_id}/assets/{asset_id}/package")
@domain_errors
def export_package(project_id: str, asset_id: str, req: PackageRequest, principal: Principal = Depends(get_principal)) -> Response:
    """A verified ZIP for local download, or 409 with everything that is missing. Nothing is sent anywhere."""
    authorize_project_access(principal, project_id)
    _operator(principal)
    try:
        data, summary = versions.export_archive(principal, project_id, asset_id, adapter=storage_adapter(), include=tuple(req.include))
    except LookupError:
        raise _not_found() from None
    except package.PackageRefused as exc:
        raise HTTPException(status_code=409, detail=f"The package is not complete. {exc}") from None
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{asset_id}.zip"', "X-AMC-Content-SHA256": summary["sha256"],
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


# ------------------------------------------------------------------ visual notes


NoteId = Annotated[str, PathParam(pattern=r"^[a-f0-9]{64}$")]


@router.get("/projects/{project_id}/assets/{asset_id}/proofs/{svg_version}/{preview_version}/preview.png")
@domain_errors
def exact_proof(project_id: str, asset_id: str, svg_version: int, preview_version: int,
                principal: Principal = Depends(get_principal)) -> Response:
    """The preview of one exact recorded version, re-hashed as it is read. 404 rather than another version."""
    authorize_project_access(principal, project_id)
    try:
        data = observations.proof_bytes(principal, project_id, asset_id, svg_version, preview_version, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None
    return Response(data, media_type="image/png", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                                           "X-AMC-Content-SHA256": hashlib.sha256(data).hexdigest()})


@router.get("/projects/{project_id}/assets/{asset_id}/notes")
@domain_errors
def notes(project_id: str, asset_id: str, principal: Principal = Depends(get_principal)) -> dict:
    """Recorded proofs of this asset, notes pinned on them, and what became of each note."""
    authorize_project_access(principal, project_id)
    try:
        return observations.overview(principal, project_id, asset_id, adapter=storage_adapter())
    except LookupError:
        raise _not_found() from None


def _note_write(principal: Principal, project_id: str, action: str, key: str, payload: dict, call) -> dict:
    authorize_project_access(principal, project_id)
    _operator(principal)

    def run() -> dict:
        try:
            return call()
        except LookupError:
            raise _not_found() from None
    return _idempotent(principal, project_id, action, key, payload, run)


@router.post("/projects/{project_id}/assets/{asset_id}/notes", status_code=201)
@domain_errors
def create_note(project_id: str, asset_id: str, req: NoteRequest, idempotency_key: str = Header(..., alias="Idempotency-Key"),
                principal: Principal = Depends(get_principal)) -> dict:
    """Pin a criterion to one exact proof and a place on it."""
    return _note_write(principal, project_id, f"note.{asset_id}", idempotency_key, req.model_dump(mode="json"), lambda: observations.create(
        principal, project_id, asset_id, svg_version=req.svg_version, preview_version=req.preview_version, criterion=req.criterion,
        element_id=req.element_id, region=req.region, viewing=req.viewing, adapter=storage_adapter()))


@router.post("/projects/{project_id}/assets/{asset_id}/notes/{note_id}/reviews")
@domain_errors
def review_note(project_id: str, asset_id: str, note_id: NoteId, req: NoteReviewRequest,
                idempotency_key: str = Header(..., alias="Idempotency-Key"), principal: Principal = Depends(get_principal)) -> dict:
    """Ask whether the latest version meets a note. 409 if a newer version exists;
    ``CLARIFICATION_NEEDED`` until the size in the placement is known."""
    return _note_write(principal, project_id, f"note-review.{note_id}", idempotency_key, req.model_dump(mode="json"),
                       lambda: observations.open_review(
                           principal, project_id, asset_id, note_id, candidate_asset_id=req.candidate_asset_id, svg_version=req.svg_version,
                           element_id=req.element_id, region=req.region, viewing=req.viewing, adapter=storage_adapter()))


@router.post("/projects/{project_id}/assets/{asset_id}/notes/{note_id}/reviews/{review_id}/ai-verdict")
@domain_errors
def ai_verdict(project_id: str, asset_id: str, note_id: NoteId, review_id: NoteId,
               idempotency_key: str = Header(..., alias="Idempotency-Key"), principal: Principal = Depends(get_principal)) -> dict:
    """Let the AI reviewer decide this one review. It decides through the approval route's handler, under its own identity."""
    def decide(approval_id: str, decision: str, agent: Principal) -> None:
        decide_approval(approval_id, ApprovalDecision(decision=decision), idempotency_key=f"avic-ai-{idempotency_key}", principal=agent)
    return _note_write(principal, project_id, f"note-verdict.{review_id}", idempotency_key, {"review_id": review_id},
                       lambda: observations.ai_verdict(principal, project_id, asset_id, note_id, review_id, adapter=storage_adapter(),
                                                       decide=decide))


__all__ = ["router"]
