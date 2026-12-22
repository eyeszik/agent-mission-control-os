"""Marketing method API: catalog, routing preview and method briefs inside one project.

Every route takes the server-derived principal; tenant, project access and the
approved identity are resolved from stored records. Nothing here calls a model or
a provider, and nothing publishes or spends.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from services.langgraph.agency.skills.dispatcher import SkillDispatchError
from services.langgraph.agency.skills.marketing import service
from services.langgraph.agency.skills.marketing.contracts import (
    BriefDetail,
    BriefList,
    BriefRequest,
    BriefView,
    CatalogView,
    RouteRequest,
    RouteView,
)
from services.langgraph.api.routes._project_common import authorize_project_access, domain_errors, storage_adapter
from services.langgraph.persistence.vnexus import VnexusNotFound
from services.langgraph.graph.agency.nodes import GENERATING_STAGES, LIVE_STAGE_ROLE_BINDINGS
from services.langgraph.security.auth import Principal, get_principal

router = APIRouter()
# Only these roles have a pipeline stage that calls a model, so only their briefs can guide a run.
GUIDABLE_ROLES = tuple(sorted({LIVE_STAGE_ROLE_BINDINGS[stage] for stage in GENERATING_STAGES}))


def _blocked(exc: service.MethodBriefBlocked) -> JSONResponse:
    error = {"code": "MARKETING_BRIEF_BLOCKED", "message": exc.message, "status": 409, "details": exc.report}
    return JSONResponse(status_code=409, content={"detail": exc.report, "error": error})


def method_errors(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Domain exceptions of this router, on top of the project-OS mapping."""

    @functools.wraps(handler)
    def mapped(*args: Any, **kwargs: Any) -> Any:
        try:
            return handler(*args, **kwargs)
        except service.MethodBriefBlocked as exc:
            return _blocked(exc)
        except SkillDispatchError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (service.MethodBriefNotFound, VnexusNotFound) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    mapped.__signature__ = inspect.signature(handler)  # type: ignore[attr-defined]
    return domain_errors(mapped)


@router.get("/{project_id}/marketing/methods", response_model=CatalogView)
@method_errors
def methods(project_id: str, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return service.catalog(principal, project_id).model_copy(update={"guidable_roles": list(GUIDABLE_ROLES)})


@router.post("/{project_id}/marketing/route", response_model=RouteView)
@method_errors
def route(project_id: str, req: RouteRequest, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return service.preview_route(principal, project_id, req)


@router.post("/{project_id}/marketing/briefs", response_model=BriefView, status_code=201)
@method_errors
def create_brief(project_id: str, req: BriefRequest, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return service.create_brief(principal, project_id, req, adapter=storage_adapter())


@router.get("/{project_id}/marketing/briefs", response_model=BriefList)
@method_errors
def briefs(project_id: str, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return service.list_briefs(principal, project_id, adapter=storage_adapter())


@router.get("/{project_id}/marketing/briefs/{artifact_id}", response_model=BriefDetail)
@method_errors
def brief(project_id: str, artifact_id: str, principal: Principal = Depends(get_principal)):
    authorize_project_access(principal, project_id)
    return service.get_brief(principal, project_id, artifact_id, adapter=storage_adapter())
