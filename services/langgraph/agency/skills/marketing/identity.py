"""Who is asking, for which project, and which approved brand identity applies.

Everything here is derived on the server from the authenticated ``Principal`` and
stored records. A method dispatch takes the resulting ``ServerGrant`` object, so
a request body (JSON) cannot assert a tenant, a project or an approval: no JSON
value is a ``ServerGrant``.

An identity is approved only when the brand's genome resolves through
``vnexus.production.approved_projection``: an approved layer, no blocking
finding, and cited research that still resolves.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

from services.langgraph.security.auth import Principal


@dataclass(frozen=True)
class ApprovedIdentity:
    brand_id: str
    scope: str
    scope_ref: str
    resolution_hash: str
    values: Mapping[str, Any]

    def as_context(self) -> dict[str, Any]:
        return {"brand_id": self.brand_id, "scope": self.scope, "scope_ref": self.scope_ref,
                "resolution_hash": self.resolution_hash, "values": dict(self.values)}


@dataclass(frozen=True)
class ServerGrant:
    tenant_id: str
    project_id: str
    identity: ApprovedIdentity | None = None
    identity_gap: str | None = None  # why there is no approved identity


def server_grant(principal: Principal, project_id: str, brand_id: str | None = None, *, write: bool = False) -> ServerGrant:
    """Authorize the principal for the project, then resolve the brand's approved identity for it.

    Raises when the principal may not access the project or the brand. An
    unapproved or blocked genome is not an error: the grant records the gap and
    methods that require identity stay blocked.
    """
    from services.langgraph.agency.vnexus import service

    service.authorize(principal, project_id, write=write)
    if not brand_id:
        return ServerGrant(principal.tenant_id, project_id, identity_gap="NO_BRAND_NAMED")
    identity, gap = _resolve(principal, project_id, brand_id)
    return ServerGrant(principal.tenant_id, project_id, identity=identity, identity_gap=gap)


def _resolve(principal: Principal, project_id: str, brand_id: str) -> tuple[ApprovedIdentity | None, str | None]:
    """The brand scope for the brand's own project; that project's scope (which inherits the brand) otherwise."""
    from services.langgraph.agency.vnexus import production, service
    from services.langgraph.agency.vnexus.genome import Scope

    brand = service.brand_for(principal, brand_id)
    own = brand["owner_project_id"] == project_id
    scope, scope_ref = (Scope.BRAND, brand_id) if own else (Scope.PROJECT, project_id)
    try:
        projection, _ = production.approved_projection(principal, brand_id, scope=scope, scope_ref=scope_ref)
    except service.GenomeBlocked as exc:
        return None, str(exc)
    return ApprovedIdentity(brand_id, scope.value, scope_ref, projection.resolution_hash, projection.values), None


def operator_principal() -> Principal:
    """The local operator for command-line use; only in ``AMC_AUTH_MODE=local``, like the loopback API."""
    if os.environ.get("AMC_AUTH_MODE", "").strip().lower() != "local":
        raise ValueError("this command needs AMC_AUTH_MODE=local and the AMC_LOCAL_* operator settings")
    missing = [n for n in ("AMC_LOCAL_USER_ID", "AMC_LOCAL_TENANT_ID", "AMC_LOCAL_PROJECT_IDS")
               if not os.environ.get(n, "").strip()]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    projects = frozenset(p.strip() for p in os.environ["AMC_LOCAL_PROJECT_IDS"].split(",") if p.strip())
    return Principal(user_id=os.environ["AMC_LOCAL_USER_ID"].strip(), tenant_id=os.environ["AMC_LOCAL_TENANT_ID"].strip(),
                     role=os.environ.get("AMC_LOCAL_ROLE", "operator").strip() or "operator",
                     allowed_project_ids=projects)
