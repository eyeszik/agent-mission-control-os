"""Portfolio, memory, KnowledgeOps, provider routing, growth and learning."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from services.langgraph.agency.project_os.knowledge import SourceDocument
from services.langgraph.agency.project_os.research import DECISION_SUBJECT_PREFIX, AcquisitionMethod, ResearchArea, ResearchQuestion
from services.langgraph.agency.project_os.models import ObservedMetric
from services.langgraph.agency.project_os.reliability import reliability_contracts
from services.langgraph.agency.project_os.router import RouteRequest, route
from services.langgraph.agency.project_os.vocabulary import (
    PROJECT_OS_VERSION,
    CapabilityStatus,
    MemoryAuthority,
    MemoryScope,
    ProviderMode,
    RightsClass,
)
from services.langgraph.api.routes._project_common import authorize_project_access, domain_errors, require_approver
from services.langgraph.persistence.figure_withdrawal import withdraw_figure, withdrawn_figures
from services.langgraph.persistence.portfolio import portfolio_view
from services.langgraph.persistence.project_knowledge import (
    advance_promotion,
    append_learning_signal,
    collect_project_learning,
    conclude_experiment,
    create_experiment,
    get_memory,
    get_promotion,
    guard_strategy_decision,
    knowledge_for_review,
    knowledge_supplier,
    list_experiments,
    list_knowledge,
    list_learning_signals,
    list_memory,
    list_provider_profiles,
    promote_memory,
    promotion_contributors,
    resolve_memory,
    review_knowledge,
    start_promotion,
    upsert_provider_profile,
    write_memory,
)
from services.langgraph.persistence.project_measurement import (
    candidate_for_review,
    derive_candidates,
    has_marketing_results,
    list_candidates,
    measurement_report,
    propose_candidate,
    record_measurement,
    review_candidate,
)
from services.langgraph.persistence.project_research import (
    AcquisitionFailed,
    AcquisitionUnavailable,
    acquire_public_source,
    add_source,
    assert_not_reserved_subject,
    assert_not_source_review,
    decision_lineage,
    define_question,
    import_source,
    link_evidence,
    public_fetch_enabled,
    research_status,
)
from services.langgraph.security.approval_authority import approver_roles, assert_may_decide
from services.langgraph.security.auth import Principal, get_principal

router = APIRouter()

# Writing these authority classes is itself a decision about canon.
_APPROVER_AUTHORITIES = {MemoryAuthority.BRAND_CANON, MemoryAuthority.APPROVED_PROJECT_DECISION}


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return value


class MemoryRequest(BaseModel):
    scope: MemoryScope
    authority: MemoryAuthority
    subject_key: str = Field(min_length=1, max_length=200)
    body: dict[str, Any]
    thread_id: Optional[str] = None
    source_refs: list[str] = Field(default_factory=list)
    fresh_until: Optional[str] = None


class PromoteMemoryRequest(BaseModel):
    to_authority: MemoryAuthority


class KnowledgeRequest(BaseModel):
    domain: str = Field(min_length=1, max_length=60)
    source_uri: str = Field(min_length=1, max_length=2000)
    text: str = Field(min_length=1, max_length=200_000)
    license: Optional[str] = None
    rights_declared: Optional[RightsClass] = None
    published_at: Optional[str] = None
    fetched_at: Optional[str] = None


class ReviewRequest(BaseModel):
    accept: bool


class ProfileRequest(BaseModel):
    provider: str
    model: str
    task: str
    formats: list[str] = Field(min_length=1)
    locality: Literal["local", "cloud"]
    cost_per_unit: ObservedMetric
    latency_p95_ms: ObservedMetric
    acceptance_rate: ObservedMetric
    failure_rate: ObservedMetric
    rights_constraints: list[str] = Field(default_factory=list)
    benchmark_refs: list[str] = Field(default_factory=list)
    last_verified_at: Optional[str] = None
    mode: ProviderMode = ProviderMode.DISABLED


class RouteRequestBody(BaseModel):
    task: str
    output_format: str
    reusable_approved_asset_ref: Optional[str] = None
    deterministic_transform: bool = False
    premium_justification: Optional[str] = None
    max_failure_rate: float = Field(default=0.25, ge=0.0, le=1.0)


class ExperimentRequest(BaseModel):
    hypothesis: str = Field(min_length=1, max_length=1000)
    target_metric: str = Field(min_length=1, max_length=120)
    segment: str = "all"
    intervention: str = Field(min_length=1, max_length=1000)
    asset_refs: list[str] = Field(default_factory=list)
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    sample_requirement: int = Field(ge=1)


class ConcludeRequest(BaseModel):
    sample_size: int = Field(ge=0)
    lift: Optional[float] = None
    evidence_ref: str = Field(min_length=1)
    notes: Optional[str] = None


class SignalRequest(BaseModel):
    observation: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(default_factory=list)
    target_heuristic: str
    run_refs: list[str] = Field(default_factory=list)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class PromotionRequest(BaseModel):
    signal_id: str


class AdvanceRequest(BaseModel):
    evidence: dict[str, Any]


class RecordMeasurementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric_input: str = Field(min_length=1, max_length=64)
    value: float = Field(allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=40)
    window_start: date
    window_end: date
    source_ref: str = Field(min_length=3, max_length=300)
    scope: str = Field(min_length=1, max_length=120)
    attribution_limits: str = Field(min_length=3, max_length=500)
    experiment_id: Optional[str] = Field(default=None, max_length=64)
    sample_size: Optional[int] = Field(default=None, ge=1)


class ProposeImprovementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["OPTIMIZATION", "RESEARCH_REFRESH", "CAMPAIGN_REVISION", "STRATEGY_REVISION", "DESIGN_SYSTEM_REVISION", "CAPABILITY_IMPROVEMENT"]
    statement: str = Field(min_length=3, max_length=1000)
    evidence_refs: list[str] = Field(max_length=50)


class WithdrawFigureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=3, max_length=500)


class ReviewImprovementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["ACCEPT", "DISMISS"]
    reason: str = Field(min_length=3, max_length=500)
    expected_hash: str


# --------------------------------------------------------------------------
# Portfolio + platform status
# --------------------------------------------------------------------------


@router.get("/portfolio")
@domain_errors
def portfolio(principal: Principal = Depends(get_principal)):
    allowed = None if "*" in principal.allowed_project_ids else principal.allowed_project_ids
    return portfolio_view(tenant_id=principal.tenant_id, allowed_project_ids=allowed)


@router.get("/project-os/status")
def project_os_status(principal: Principal = Depends(get_principal)):
    return {
        "version": PROJECT_OS_VERSION,
        "tenant_id": principal.tenant_id,
        "capabilities": {
            "project_workspaces": CapabilityStatus.IMPLEMENTED.value,
            "artifact_graph_v2": CapabilityStatus.IMPLEMENTED.value,
            "object_storage_local": CapabilityStatus.LOCAL_ONLY.value,
            "object_storage_r2": CapabilityStatus.EXTERNAL_ACTIVATION_REQUIRED.value,
            "conversations": CapabilityStatus.IMPLEMENTED.value,
            "content_operations": CapabilityStatus.IMPLEMENTED.value,
            "calendar_scheduler": CapabilityStatus.IMPLEMENTED.value,
            "publication": CapabilityStatus.DRY_RUN_ONLY.value,
            "paid_media": CapabilityStatus.IMPLEMENTED_FAIL_CLOSED.value,
            "memory": CapabilityStatus.IMPLEMENTED.value,
            "knowledge_ops": CapabilityStatus.IMPLEMENTED.value,
            # The restricted broker is wired into KnowledgeOps; it stays off until enabled.
            "knowledge_fetching": (CapabilityStatus.IMPLEMENTED if public_fetch_enabled() else CapabilityStatus.IMPLEMENTED_FAIL_CLOSED).value,
            "video_render": CapabilityStatus.LOCAL_ONLY.value,
            "provider_routing": CapabilityStatus.IMPLEMENTED.value,
            "brand_stewardship": CapabilityStatus.IMPLEMENTED.value,
            "portfolio": CapabilityStatus.IMPLEMENTED.value,
            "learning_governance": CapabilityStatus.IMPLEMENTED.value,
            "crm_sending": CapabilityStatus.DRY_RUN_ONLY.value,
        },
        "reliability": reliability_contracts(),
    }


# --------------------------------------------------------------------------
# Memory
# --------------------------------------------------------------------------


@router.get("/projects/{project_id}/memory")
@domain_errors
def project_memory(project_id: str, scope: Optional[MemoryScope] = None, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"memory": _dump(list_memory(tenant_id=workspace.tenant_id, project_id=project_id, scope=scope.value if scope else None))}


def _takes_two_people(scope: MemoryScope, authority: MemoryAuthority) -> bool:
    """Performance memory is verified by the confirmed measurement it cites, so only M4 evidence needs a reviewer."""
    return authority in _APPROVER_AUTHORITIES or (scope is MemoryScope.M4_EVIDENCE and authority is MemoryAuthority.VERIFIED_EVIDENCE)


def _approved_fact(authority: MemoryAuthority, subject_key: str) -> str:
    if authority is MemoryAuthority.VERIFIED_EVIDENCE:
        return "piece of evidence"
    if authority is MemoryAuthority.BRAND_CANON:
        return "brand canon"
    return "strategy decision" if subject_key.startswith(DECISION_SUBJECT_PREFIX) else "project decision"


def _assert_may_approve_memory(principal: Principal, tenant_id: str, project_id: str, authority: MemoryAuthority, *,
                               scope: MemoryScope, subject_key: str, body: dict[str, Any], proposer: str) -> None:
    """Canon, approved decisions and verified evidence take two people. A strategy decision's evidence is checked first, so that refusal keeps its own answer."""
    if not _takes_two_people(scope, authority):
        return
    guard_strategy_decision(tenant_id=tenant_id, project_id=project_id, authority=authority.value, subject_key=subject_key, body=body)
    assert_may_decide(principal, proposer, "approve", subject=_approved_fact(authority, subject_key), act="proposed")


@router.post("/projects/{project_id}/memory", status_code=201)
@domain_errors
def add_memory(project_id: str, req: MemoryRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    if req.scope is MemoryScope.M0_AGENCY:
        raise HTTPException(status_code=422, detail="agency (M0) memory is written through /agency-memory, not a project")
    if _takes_two_people(req.scope, req.authority):
        require_approver(principal, f"Writing {req.authority.value} memory")
    assert_not_reserved_subject(req.subject_key)
    # Writing one of these directly is proposing and approving it at once.
    _assert_may_approve_memory(principal, workspace.tenant_id, project_id, req.authority, scope=req.scope,
                               subject_key=req.subject_key, body=req.body, proposer=principal.user_id)
    result = write_memory(
        tenant_id=workspace.tenant_id, actor=principal.user_id, scope=req.scope.value, authority=req.authority.value,
        subject_key=req.subject_key, body=req.body, project_id=project_id, thread_id=req.thread_id,
        source_refs=req.source_refs, fresh_until=req.fresh_until,
    )
    return {**result, "memory": _dump(result["memory"])}


@router.get("/projects/{project_id}/memory/resolve")
@domain_errors
def memory_resolve(project_id: str, subject_key: str = Query(min_length=1), principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return resolve_memory(tenant_id=workspace.tenant_id, project_id=project_id, subject_key=subject_key)


@router.get("/projects/{project_id}/memory/withdrawals")
@domain_errors
def memory_withdrawals(project_id: str, principal: Principal = Depends(get_principal)):
    """Figures taken out of use and why, so nobody saves the same number again without knowing."""
    workspace = authorize_project_access(principal, project_id)
    return {"withdrawals": _dump(withdrawn_figures(workspace.tenant_id, project_id))}


@router.post("/projects/{project_id}/memory/{memory_id}/withdraw")
@domain_errors
def memory_withdraw(project_id: str, memory_id: str, req: WithdrawFigureRequest, principal: Principal = Depends(get_principal)):
    """Whoever may save a figure may withdraw one: it only takes a claim away, and the project keeps who did it and why."""
    authorize_project_access(principal, project_id)
    return {"memory": _dump(withdraw_figure(memory_id=memory_id, project_id=project_id, actor=principal.user_id, reason=req.reason))}


@router.post("/projects/{project_id}/memory/{memory_id}/promote")
@domain_errors
def memory_promote(project_id: str, memory_id: str, req: PromoteMemoryRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    require_approver(principal, "Promoting memory")
    record = get_memory(memory_id=memory_id, project_id=project_id)
    assert_not_source_review(record.subject_key)
    _assert_may_approve_memory(principal, workspace.tenant_id, project_id, req.to_authority, scope=record.scope,
                               subject_key=record.subject_key, body=record.body, proposer=record.created_by)
    return {"memory": _dump(promote_memory(memory_id=memory_id, to_authority=req.to_authority.value, actor=principal.user_id, project_id=project_id))}


@router.get("/agency-memory")
@domain_errors
def agency_memory(principal: Principal = Depends(get_principal)):
    return {"memory": _dump(list_memory(tenant_id=principal.tenant_id, project_id=None, scope="M0_AGENCY"))}


@router.post("/agency-memory", status_code=201)
@domain_errors
def add_agency_memory(req: MemoryRequest, principal: Principal = Depends(get_principal)):
    if req.scope is not MemoryScope.M0_AGENCY:
        raise HTTPException(status_code=422, detail="only M0_AGENCY memory is tenant-wide")
    require_approver(principal, "Writing agency-wide memory")
    result = write_memory(tenant_id=principal.tenant_id, actor=principal.user_id, scope=req.scope.value, authority=req.authority.value,
                          subject_key=req.subject_key, body=req.body, source_refs=req.source_refs, fresh_until=req.fresh_until)
    return {**result, "memory": _dump(result["memory"])}


# --------------------------------------------------------------------------
# KnowledgeOps
# --------------------------------------------------------------------------


@router.post("/projects/{project_id}/knowledge", status_code=201)
@domain_errors
def add_knowledge(project_id: str, req: KnowledgeRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    document = SourceDocument(**req.model_dump())
    return {"item": _dump(add_source(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id, document=document))}


@router.get("/projects/{project_id}/knowledge")
@domain_errors
def knowledge(project_id: str, status: Optional[str] = None, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"items": _dump(list_knowledge(tenant_id=workspace.tenant_id, project_id=project_id, status=status))}


@router.post("/projects/{project_id}/knowledge/{item_id}/review")
@domain_errors
def knowledge_review(project_id: str, item_id: str, req: ReviewRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    require_approver(principal, "Reviewing knowledge for promotion")
    scope = {"item_id": item_id, "tenant_id": workspace.tenant_id, "project_id": project_id}
    knowledge_for_review(**scope)
    assert_may_decide(principal, knowledge_supplier(**scope), "approve" if req.accept else "reject", subject="source", act="added")
    return review_knowledge(**scope, reviewer=principal.user_id, accept=req.accept)


# --------------------------------------------------------------------------
# Research execution and strategy evidence lineage
# --------------------------------------------------------------------------

_CLIENT_BROKER_ERRORS = {"URL_REJECTED", "EGRESS_DENIED", "ROBOTS_DENIED"}


class ResearchQuestionRequest(BaseModel):
    question_id: str = Field(min_length=1, max_length=63)
    area: ResearchArea
    text: str = Field(min_length=8, max_length=500)
    consequential: bool = True
    not_applicable_reason: Optional[str] = Field(default=None, max_length=500)


class EvidenceLinkRequest(BaseModel):
    item_id: str = Field(pattern=r"^kn-[0-9a-f]{20}$")


class AcquireRequest(BaseModel):
    url: str = Field(min_length=9, max_length=2048)
    domain: str = Field(min_length=1, max_length=60)
    question_id: Optional[str] = Field(default=None, max_length=63)


class ImportSourceRequest(KnowledgeRequest):
    method: Literal["IMPORTED", "FIXTURE"]
    question_id: Optional[str] = Field(default=None, max_length=63)


class StrategyDecisionRequest(BaseModel):
    decision_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]{0,62}$")
    statement: str = Field(min_length=8, max_length=1000)
    rationale: str = Field(min_length=8, max_length=2000)
    alternatives: list[str] = Field(default_factory=list, max_length=8)
    evidence_refs: list[str] = Field(default_factory=list, max_length=40)


@router.get("/projects/{project_id}/research")
@domain_errors
def research(project_id: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return research_status(tenant_id=workspace.tenant_id, project_id=project_id)


@router.post("/projects/{project_id}/research/questions", status_code=201)
@domain_errors
def research_question(project_id: str, req: ResearchQuestionRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    question = ResearchQuestion(question_id=req.question_id, area=req.area, text=req.text, consequential=req.consequential,
                                not_applicable_reason=req.not_applicable_reason)
    return define_question(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id, question=question)


@router.post("/projects/{project_id}/research/questions/{question_id}/evidence")
@domain_errors
def research_link(project_id: str, question_id: str, req: EvidenceLinkRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return link_evidence(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id,
                         question_id=question_id, item_id=req.item_id)


@router.post("/projects/{project_id}/research/acquire", status_code=201)
@domain_errors
def research_acquire(project_id: str, req: AcquireRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    try:
        return acquire_public_source(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id,
                                     url=req.url, domain=req.domain, question_id=req.question_id)
    except AcquisitionUnavailable as exc:
        raise HTTPException(status_code=503, detail={"status": "PROVIDER_GAP", "reason": str(exc)}) from exc
    except AcquisitionFailed as exc:
        status = 422 if exc.code in _CLIENT_BROKER_ERRORS else 502
        raise HTTPException(status_code=status, detail={"status": "BLOCKED", "code": exc.code}) from exc


@router.post("/projects/{project_id}/research/sources", status_code=201)
@domain_errors
def research_import(project_id: str, req: ImportSourceRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    document = SourceDocument(**req.model_dump(exclude={"method", "question_id"}))
    return import_source(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id, document=document,
                         method=AcquisitionMethod(req.method), question_id=req.question_id)


@router.post("/projects/{project_id}/strategy/decisions", status_code=201)
@domain_errors
def strategy_decision(project_id: str, req: StrategyDecisionRequest, principal: Principal = Depends(get_principal)):
    """A proposal only. Approval is the existing memory promotion by an
    approver, which refuses unless every cited reference is VERIFIED."""
    workspace = authorize_project_access(principal, project_id)
    body = req.model_dump(exclude={"decision_key"})
    result = write_memory(tenant_id=workspace.tenant_id, actor=principal.user_id, scope="M2_PROJECT", authority="WORKING_CONTEXT",
                          subject_key=f"{DECISION_SUBJECT_PREFIX}{req.decision_key}", body=body, project_id=project_id,
                          source_refs=req.evidence_refs)
    lineage = decision_lineage(tenant_id=workspace.tenant_id, project_id=project_id, decision_key=req.decision_key)
    return {"status": result["status"], "memory": _dump(result["memory"]), "approval_blockers": lineage["approval_blockers"]}


@router.get("/projects/{project_id}/strategy/decisions/{decision_key}/lineage")
@domain_errors
def strategy_lineage(project_id: str, decision_key: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return decision_lineage(tenant_id=workspace.tenant_id, project_id=project_id, decision_key=decision_key)


# --------------------------------------------------------------------------
# Provider routing
# --------------------------------------------------------------------------


@router.get("/providers/profiles")
@domain_errors
def profiles(task: Optional[str] = None, principal: Principal = Depends(get_principal)):
    return {"profiles": _dump(list_provider_profiles(principal.tenant_id, task=task))}


@router.post("/providers/profiles", status_code=201)
@domain_errors
def add_profile(req: ProfileRequest, principal: Principal = Depends(get_principal)):
    require_approver(principal, "Registering provider profiles")
    if req.mode is ProviderMode.LIVE:
        raise HTTPException(status_code=409, detail="profiles cannot be registered LIVE; provider activation is a reviewed code change")
    return {"profile": _dump(upsert_provider_profile(tenant_id=principal.tenant_id, profile=req.model_dump(mode="json")))}


@router.post("/providers/route")
@domain_errors
def route_task(req: RouteRequestBody, principal: Principal = Depends(get_principal)):
    return route(RouteRequest(**req.model_dump()), list_provider_profiles(principal.tenant_id, task=req.task))


# --------------------------------------------------------------------------
# Growth experiments
# --------------------------------------------------------------------------


@router.get("/projects/{project_id}/experiments")
@domain_errors
def experiments(project_id: str, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return {"experiments": _dump(list_experiments(project_id))}


@router.post("/projects/{project_id}/experiments", status_code=201)
@domain_errors
def add_experiment(project_id: str, req: ExperimentRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"experiment": _dump(create_experiment(tenant_id=workspace.tenant_id, project_id=project_id, spec=req.model_dump()))}


@router.post("/projects/{project_id}/experiments/{experiment_id}/conclude")
@domain_errors
def conclude(project_id: str, experiment_id: str, req: ConcludeRequest, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return {"experiment": _dump(conclude_experiment(project_id=project_id, experiment_id=experiment_id, observed=req.model_dump(), actor=principal.user_id))}


# --------------------------------------------------------------------------
# Learning
# --------------------------------------------------------------------------


@router.get("/learning/signals")
@domain_errors
def signals(principal: Principal = Depends(get_principal)):
    return list_learning_signals(principal.tenant_id)


@router.post("/learning/signals", status_code=201)
@domain_errors
def add_signal(req: SignalRequest, principal: Principal = Depends(get_principal)):
    return append_learning_signal(tenant_id=principal.tenant_id, observation=req.observation, evidence_refs=req.evidence_refs,
                                  target_heuristic=req.target_heuristic, run_refs=req.run_refs, confidence=req.confidence)


@router.post("/learning/promotions", status_code=201)
@domain_errors
def new_promotion(req: PromotionRequest, principal: Principal = Depends(get_principal)):
    return {"promotion": start_promotion(tenant_id=principal.tenant_id, signal_id=req.signal_id, actor=principal.user_id)}


@router.post("/learning/promotions/{promotion_id}/advance")
@domain_errors
def advance(promotion_id: str, req: AdvanceRequest, principal: Principal = Depends(get_principal)):
    current = get_promotion(tenant_id=principal.tenant_id, promotion_id=promotion_id)
    if current["status"] == "AWAITING_HUMAN_APPROVAL":
        decision = "approve" if req.evidence.get("approved") is not False else "reject"
        for contributor in promotion_contributors(current):
            assert_may_decide(principal, contributor, decision, subject="learning promotion")
    return {"promotion": advance_promotion(
        tenant_id=principal.tenant_id, promotion_id=promotion_id, evidence=req.evidence, actor=principal.user_id,
        actor_is_approver=principal.role.strip().lower() in approver_roles(), can_open=lambda project_id: _can_open(principal, project_id))}


def _can_open(principal: Principal, project_id: str) -> bool:
    try:
        authorize_project_access(principal, project_id)
    except HTTPException:
        return False
    return True


@router.get("/projects/{project_id}/learning/post-mortem")
@domain_errors
def post_mortem(project_id: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    report = collect_project_learning(project_id)
    if has_marketing_results(workspace.tenant_id, project_id):
        report["campaign_performance"] = "OBSERVED_SEE_MEASUREMENTS"
    return report


# --------------------------------------------------------------------------
# Measurements and improvement candidates (A12)
# --------------------------------------------------------------------------


@router.get("/projects/{project_id}/measurements")
@domain_errors
def measurements(project_id: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    report = measurement_report(workspace.tenant_id, project_id)
    return {**report, "readings": _dump(report["readings"])}


@router.post("/projects/{project_id}/measurements", status_code=201)
@domain_errors
def add_measurement(project_id: str, req: RecordMeasurementRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return record_measurement(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id,
                              attested=principal.role.strip().lower() in approver_roles(), spec=req.model_dump())


@router.get("/projects/{project_id}/improvements")
@domain_errors
def improvements(project_id: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"candidates": _dump(list_candidates(workspace.tenant_id, project_id))}


@router.post("/projects/{project_id}/improvements/derive")
@domain_errors
def derive_improvements(project_id: str, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"candidates": _dump(derive_candidates(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id))}


@router.post("/projects/{project_id}/improvements", status_code=201)
@domain_errors
def propose_improvement(project_id: str, req: ProposeImprovementRequest, principal: Principal = Depends(get_principal)):
    workspace = authorize_project_access(principal, project_id)
    return {"candidate": _dump(propose_candidate(tenant_id=workspace.tenant_id, project_id=project_id, actor=principal.user_id, **req.model_dump()))}


@router.post("/projects/{project_id}/improvements/{candidate_id}/review")
@domain_errors
def review_improvement(project_id: str, candidate_id: str, req: ReviewImprovementRequest, principal: Principal = Depends(get_principal)):
    """An approver accepts or dismisses a candidate. Accepting changes nothing the candidate is about."""
    workspace = authorize_project_access(principal, project_id)
    require_approver(principal, "Reviewing an improvement")
    item = candidate_for_review(workspace.tenant_id, project_id, candidate_id, req.expected_hash)
    accept = req.decision == "ACCEPT"
    assert_may_decide(principal, item.proposed_by, "approve" if accept else "reject", subject="proposal")
    return {"candidate": _dump(review_candidate(tenant_id=workspace.tenant_id, item=item, reviewer=principal.user_id, accept=accept, reason=req.reason))}
