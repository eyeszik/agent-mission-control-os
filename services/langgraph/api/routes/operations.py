from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from services.langgraph.agency.skills import skill_registry_snapshot
from services.langgraph.integrations.paid_media import request_spend_authorization, spend_execution_available
from services.langgraph.integrations.publication import prepare_publication
from services.langgraph.persistence.analytics import emit_lifecycle_event
from services.langgraph.agency.actions.governance import UNRESOLVED_STATES
from services.langgraph.persistence.operations import RECOVERY_SOURCES, recovery_overview
from services.langgraph.persistence.runs import get_run_record
from services.langgraph.security.auth import Principal, authorize_project, authorize_resource, get_principal

router = APIRouter()


class PublicationPreviewRequest(BaseModel):
    run_id: str
    provider: str = Field(min_length=1, max_length=80)
    payload: dict


class SpendAuthorizationRequest(BaseModel):
    project_id: str
    run_id: str | None = None
    provider: str = Field(min_length=1, max_length=80)
    amount_minor: int = Field(ge=0)
    currency: str = Field(min_length=3, max_length=3)
    reason: str = Field(min_length=1, max_length=500)


RecoveryKind = Literal["interrupted_jobs", "dead_letter_jobs", "interrupted_durable_jobs", "stuck_durable_jobs",
                       "unconfirmed_intents", "failed_outbox", "pending_approvals", "unresolved_actions"]
# What the owner of each state does next. The view only reports; it never claims, retries or decides.
RECOVERY_ACTIONS: dict[str, str] = {
    "interrupted_jobs": "Lease expired while running: the worker re-claims it on its next poll. Confirm a worker is running.",
    "dead_letter_jobs": "Attempts exhausted: read the recorded error and fix the cause before enqueuing a new job.",
    "interrupted_durable_jobs": "Lease expired in flight: the job is claimable only into RECONCILING, never straight back to RUNNING.",
    "stuck_durable_jobs": "Blocked, dead-lettered or inconclusive: resolve the recorded reason before it is rescheduled.",
    "unconfirmed_intents": "External outcome unknown: reconcile against a provider receipt before any retry. Never assume it failed.",
    "failed_outbox": "Delivery failed after bounded attempts: inspect it and redeliver deliberately.",
    "pending_approvals": "Waiting for a human decision on /approvals/{approval_id}/decide.",
    "unresolved_actions": "Action plane outcome unknown or under reconciliation: work it in GET /actions/recovery.",
}
# The action plane owns its own recovery workbench (GET /actions/recovery); this view only counts and points to it.
ACTION_RECOVERY_SOURCE = ("action_requests", "action_id", "state", tuple(sorted(UNRESOLVED_STATES)), "updated_at", False)
RECOVERY_ITEM_LIMIT = 20


class RecoveryItem(BaseModel):
    ref: str
    project_id: str
    state: str
    since: str | None


class RecoverySignal(BaseModel):
    kind: RecoveryKind
    count: int = Field(ge=0)
    items: list[RecoveryItem] = Field(max_length=RECOVERY_ITEM_LIMIT)
    action: str


class RecoveryOverview(BaseModel):
    tenant_id: str
    project_id: str | None
    observed_at: str
    evidence: Literal["OBSERVED_STATE_ONLY"] = "OBSERVED_STATE_ONLY"
    attention_required: bool
    signals: list[RecoverySignal]


def _recovery_scope(principal: Principal, project_id: str | None) -> frozenset[str] | None:
    if project_id is not None:
        authorize_project(principal, project_id)
        return frozenset({project_id})
    return None if "*" in principal.allowed_project_ids else frozenset(principal.allowed_project_ids)


@router.get("/recovery", response_model=RecoveryOverview)
def recovery(project_id: str | None = None, principal: Principal = Depends(get_principal)):
    """Read-only: what needs recovery attention for this tenant. Observed state, not verified recoverability."""
    observed = recovery_overview(principal.tenant_id, _recovery_scope(principal, project_id),
                                 sources={**RECOVERY_SOURCES, "unresolved_actions": ACTION_RECOVERY_SOURCE})
    signals = [RecoverySignal(kind=kind, count=len(items), items=items[:RECOVERY_ITEM_LIMIT],
                              action=RECOVERY_ACTIONS[kind]) for kind, items in observed.items()]
    return RecoveryOverview(tenant_id=principal.tenant_id, project_id=project_id,
                            observed_at=datetime.now(timezone.utc).isoformat(),
                            attention_required=any(s.count for s in signals), signals=signals)


@router.get("/capabilities")
def capabilities(principal: Principal = Depends(get_principal)):
    return {
        "tenant_id": principal.tenant_id,
        "publication": {"live": False, "dry_run": True},
        "paid_media": {"live_spend": spend_execution_available(), "authorization_ledger": True},
        "analytics": {"source": "amc_first_party", "ingestion": True},
        "skills": skill_registry_snapshot(),
    }


@router.post("/publications/preview", status_code=201)
def publication_preview(
    req: PublicationPreviewRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    principal: Principal = Depends(get_principal),
):
    run = get_run_record(req.run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    authorize_resource(principal, run["tenant_id"], run["project_id"])
    job = prepare_publication(
        req.run_id,
        principal.tenant_id,
        run["project_id"],
        req.provider,
        req.payload,
        idempotency_key,
    )
    emit_lifecycle_event(
        principal.tenant_id,
        run["project_id"],
        "publication_previewed",
        {
            "provider": req.provider,
            "mode": job.get("mode"),
            "status": job.get("status"),
        },
        req.run_id,
    )
    return job


@router.post("/spend/authorizations", status_code=201)
def create_spend_authorization(req: SpendAuthorizationRequest, principal: Principal = Depends(get_principal)):
    authorize_project(principal, req.project_id)
    if req.run_id:
        run = get_run_record(req.run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        authorize_resource(principal, run["tenant_id"], run["project_id"])
        if run["project_id"] != req.project_id:
            raise HTTPException(status_code=409, detail="run_id and project_id do not match")
    authorization = request_spend_authorization(
        req.run_id,
        principal.tenant_id,
        req.project_id,
        req.provider,
        req.amount_minor,
        req.currency,
        principal.user_id,
        req.reason,
    )
    emit_lifecycle_event(
        principal.tenant_id,
        req.project_id,
        "spend_authorization_requested",
        {
            "provider": req.provider,
            "authorization_id": authorization.get("authorization_id"),
            "amount_minor": req.amount_minor,
            "currency": req.currency.upper(),
            "status": authorization.get("status"),
        },
        req.run_id,
    )
    return authorization
