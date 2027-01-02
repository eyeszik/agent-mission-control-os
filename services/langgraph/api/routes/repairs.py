"""Repairs of one project, for the person who decides them (``/projects/{id}/repairs``).

Read only. A decision is made at ``/approvals/{approval_id}/decide``; nothing here submits, runs, approves or applies
a repair.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from services.langgraph.agency.engineering.repair_view import RepairDetail, RepairQueue, repair_detail, repair_queue
from services.langgraph.security.auth import Principal, get_principal

from ._project_common import authorize_project_access, domain_errors

router = APIRouter()


@router.get("/{project_id}/repairs", response_model=RepairQueue)
@domain_errors
def list_repairs(project_id: str, principal: Principal = Depends(get_principal)) -> RepairQueue:
    authorize_project_access(principal, project_id)
    return repair_queue(principal, project_id)


@router.get("/{project_id}/repairs/{job_id}", response_model=RepairDetail)
@domain_errors
def read_repair(project_id: str, job_id: str, principal: Principal = Depends(get_principal)) -> RepairDetail:
    authorize_project_access(principal, project_id)
    try:
        return repair_detail(principal, project_id, job_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
