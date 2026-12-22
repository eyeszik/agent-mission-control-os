"""Marketing methods inside a project: catalog, routing preview and method briefs.

A **method brief** records which methods apply to an objective, the role that
asked, the approved identity it was resolved against and the hash of each
procedure. It is a Project OS artifact (``knowledge_capsule``) in the one
artifact store, so it gets versions and activity events there. It is input to
later work, not a deliverable: nothing is generated, approved or published here.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterator

from pydantic import ValidationError

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.kernel.roles import ROLE_REGISTRY, get_role
from services.langgraph.agency.project_os.storage import StorageAdapter
from services.langgraph.agency.skills.marketing import context
from services.langgraph.agency.skills.marketing.contracts import (
    BRIEF_SCHEMA,
    BriefDetail,
    BriefDocument,
    BriefList,
    BriefMethod,
    BriefRequest,
    BriefSummary,
    BriefView,
    CatalogView,
    IdentityView,
    MethodView,
    RouteRequest,
    RouteView,
    SelectionView,
)
from services.langgraph.agency.skills.marketing.identity import ServerGrant, server_grant
from services.langgraph.agency.skills.marketing.registry import method_registry
from services.langgraph.agency.skills.marketing.router import RoutingRequest, route_marketing_methods
from services.langgraph.security.auth import Principal
from services.langgraph.security.pii import quarantine_payload
from services.langgraph.security.preprocess import sanitize_deep

BRIEF_SUBTYPE = "marketing_method_brief"
BRIEF_TYPE = "knowledge_capsule"
_LOG = logging.getLogger(__name__)
LIST_LIMIT = 50


class MethodBriefBlocked(ValueError):
    """No brief was written; ``report`` says why in a structured form.

    ``message`` and ``report`` are shown to the caller, so raise sites write them; never pass exception text.
    """

    def __init__(self, message: str, report: dict[str, Any]):
        super().__init__(message)
        self.message = message
        self.report = report


class MethodBriefNotFound(LookupError):
    pass


def catalog(principal: Principal, project_id: str) -> CatalogView:
    server_grant(principal, project_id)
    methods = [MethodView(
        method_id=m.id, category=m.category, capability=m.capability.value, allowed_phases=list(m.allowed_phases),
        required_inputs=list(m.required_inputs), identity_required=m.identity_required,
        roles=sorted(r.role_id for r in ROLE_REGISTRY.values() if m.capability in r.capabilities),
    ) for m in method_registry().values()]
    return CatalogView(methods=methods, source_configured=context.configured_source() is not None)


def _identity_view(grant: ServerGrant, brand_id: str | None) -> IdentityView:
    identity = grant.identity
    return IdentityView(brand_id=brand_id, approved=identity is not None,
                        resolution_hash=identity.resolution_hash if identity else None, gap=grant.identity_gap)


def _route(request: RouteRequest, grant: ServerGrant):
    if request.role_id is not None:
        get_role(request.role_id)  # unknown role: RoleContractError
    inputs = None if request.available_inputs is None else frozenset(request.available_inputs)
    return route_marketing_methods(RoutingRequest(
        objective=request.objective, role_id=request.role_id, phase=request.phase,
        identity_ready=grant.identity is not None, available_inputs=inputs))


def preview_route(principal: Principal, project_id: str, request: RouteRequest) -> RouteView:
    grant = server_grant(principal, project_id, request.brand_id)
    result = _route(request, grant)
    return RouteView(status=result.status, identity=_identity_view(grant, request.brand_id),
                     selected=[SelectionView(**s.__dict__) for s in result.selected])


def _choose(request: BriefRequest, grant: ServerGrant) -> list[str]:
    if request.method_ids:
        unknown = sorted(set(request.method_ids) - set(method_registry()))
        if unknown:
            raise ValueError(f"unknown marketing method(s): {', '.join(unknown)}")
        return sorted(set(request.method_ids))
    result = _route(request, grant)
    if result.status != "SELECTED":
        raise MethodBriefBlocked("no method was selected for this objective", {"status": result.status})
    return list(result.method_ids)  # best match first


def _dispatch(role_id: str, method_id: str, grant: ServerGrant) -> BriefMethod:
    """Through the N3 capability gate; raises ``SkillDispatchError`` for a role without the capability."""
    outcome = context.dispatch_marketing_method(role_id, method_id, {"grant": grant})
    if not outcome.succeeded:
        raise RuntimeError(f"{method_id}: {outcome.error_class}: {outcome.error_message}")
    body = outcome.result
    if body["status"] == "BLOCKED":
        raise MethodBriefBlocked(f"{method_id} needs an approved identity",
                                 {"status": body["reason"], "method_id": method_id, "gap": body["detail"]})
    loaded, contract = body["context"]["procedures"][0], body["context"]["output_contract"][0]
    return BriefMethod(method_id=method_id, capability=method_registry()[method_id].capability.value,
                       artifact_type=contract["artifact_type"], required_inputs=contract["required_inputs"],
                       procedure_status=loaded["status"], procedure_sha256=loaded["sha256"])


def _redacted(request: BriefRequest) -> BriefRequest:
    """The objective is stored, so it gets the same cleanup as a campaign brief."""
    clean = quarantine_payload(sanitize_deep({"objective": request.objective}))
    return request.model_copy(update={"objective": clean["objective"]})


def _artifact_name(project_id: str, request: BriefRequest, methods: list[str]) -> str:
    key = [project_id, request.role_id, methods, request.objective, request.brand_id]
    return f"mktg-{canonical_hash(key)[:24]}"


def create_brief(principal: Principal, project_id: str, request: BriefRequest, *, adapter: StorageAdapter) -> BriefView:
    """Same inputs reuse the artifact; a changed identity or procedure revises it."""
    from services.langgraph.agency.foundry.studio import store

    grant = server_grant(principal, project_id, request.brand_id, write=True)
    request = _redacted(request)
    get_role(request.role_id)
    methods = _choose(request, grant)
    brief = BriefDocument(
        brief_schema=BRIEF_SCHEMA, objective=request.objective, role_id=request.role_id,
        methods=[_dispatch(request.role_id, m, grant) for m in methods],
        identity=_identity_view(grant, request.brand_id), authority="PROCEDURAL_NON_AUTHORITATIVE")
    data = json.dumps(brief.model_dump(mode="json"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    head = store(principal, project_id, _artifact_name(project_id, request, methods), data, mime="application/json",
                 artifact_type=BRIEF_TYPE, subtype=BRIEF_SUBTYPE, adapter=adapter)
    return BriefView(artifact_id=head["artifact_id"], version=head["version"], content_hash=head["content_hash"],
                     action=head["action"], brief=brief)


def _read(artifact_id: str, adapter: StorageAdapter) -> tuple[BriefDocument, dict]:
    from services.langgraph.agency.foundry.studio import observe

    data, head = observe(artifact_id, adapter)
    return BriefDocument.model_validate_json(data), head


def _summary(artifact_id: str, adapter: StorageAdapter) -> BriefSummary:
    brief, head = _read(artifact_id, adapter)
    return BriefSummary(artifact_id=artifact_id, version=int(head["version"]), content_hash=head["content_hash"],
                        status=head["status"], role_id=brief.role_id, objective=brief.objective,
                        method_ids=[m.method_id for m in brief.methods])


def _readable(artifact_ids: list[str], adapter: StorageAdapter) -> Iterator[BriefSummary]:
    """One artifact written outside this module must not hide every other brief."""
    for artifact_id in artifact_ids:
        try:
            yield _summary(artifact_id, adapter)
        except ValidationError as exc:
            _LOG.warning("skipping unreadable method brief %s (%d errors)", artifact_id, exc.error_count())


def list_briefs(principal: Principal, project_id: str, *, adapter: StorageAdapter) -> BriefList:
    """The project's briefs, most recently changed first."""
    from services.langgraph.persistence.projects import list_project_artifacts

    server_grant(principal, project_id)
    rows = list_project_artifacts(project_id, artifact_type=BRIEF_TYPE, limit=1000)
    mine = [a.artifact_id for a in rows if a.subtype == BRIEF_SUBTYPE]
    return BriefList(briefs=list(_readable(mine[:LIST_LIMIT], adapter)))


def _identity_current(principal: Principal, project_id: str, stored: IdentityView) -> bool | None:
    try:
        grant = server_grant(principal, project_id, stored.brand_id)
    except PermissionError:
        return None
    return _identity_view(grant, stored.brand_id).resolution_hash == stored.resolution_hash


def get_brief(principal: Principal, project_id: str, artifact_id: str, *, adapter: StorageAdapter) -> BriefDetail:
    from services.langgraph.persistence.agency_kernel import get_artifact

    server_grant(principal, project_id)
    head = get_artifact(artifact_id)
    if head is None or head["project_id"] != project_id or head.get("subtype") != BRIEF_SUBTYPE:
        raise MethodBriefNotFound(f"method brief {artifact_id} not found")
    brief, head = _read(artifact_id, adapter)
    return BriefDetail(artifact_id=artifact_id, version=int(head["version"]), content_hash=head["content_hash"],
                       identity_current=_identity_current(principal, project_id, brief.identity), brief=brief)
