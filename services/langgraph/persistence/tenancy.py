"""Tenant/project registry rows that tenant-scoped tables reference.

On PostgreSQL every tenant-scoped table has a foreign key to ``amc.tenants`` and
``amc.projects``. Authorization already happened (the caller's membership
allows the project), so the first write for a project records it here, bound to
the authenticated tenant. A project id that already belongs to another tenant is
refused: a project can never be re-bound or shared across tenants by writing
into it.
"""

from __future__ import annotations

from typing import Any

from services.langgraph.persistence.database import is_postgres, table, transaction


class ProjectOwnershipError(PermissionError):
    """The project id is already registered to a different tenant."""


class ClientNotActive(PermissionError):
    """The project's client is being offboarded or is archived."""


def assert_client_active(db: Any, project_id: str) -> None:
    """Refuse new work for a client that is leaving. Call it in the transaction that records the work.

    The client row stays locked until that transaction ends, so offboarding can't start in between (SQLite's
    BEGIN IMMEDIATE already serializes). A project with no client is not restricted."""
    lock = " FOR SHARE OF c" if is_postgres() else ""
    row = db.execute(
        f"SELECT c.status FROM {table('agency_client_projects')} p JOIN {table('agency_clients')} c "
        f"ON c.client_id = p.client_id WHERE p.project_id = ?{lock}",
        (project_id,),
    ).fetchone()
    if row and row["status"] != "ACTIVE":
        raise ClientNotActive(f"the client is {row['status']}: no new work starts")


def require_active_client(project_id: str) -> None:
    """The same rule for work that isn't recorded in a single transaction."""
    with transaction() as db:
        assert_client_active(db, project_id)


def ensure_tenant_project(db: Any, tenant_id: str, project_id: str) -> None:
    """Register (tenant, project) if new; refuse a project owned by another tenant.

    Runs inside the caller's write transaction so the registry row and the
    tenant-scoped row it guards commit together.
    """
    if not tenant_id or not project_id:
        raise ValueError("tenant_id and project_id are required")
    db.execute(
        f"INSERT INTO {table('tenants')} (tenant_id, name) VALUES (?, ?) ON CONFLICT (tenant_id) DO NOTHING",
        (tenant_id, tenant_id),
    )
    db.execute(
        f"INSERT INTO {table('projects')} (project_id, tenant_id, name) VALUES (?, ?, ?) ON CONFLICT (project_id) DO NOTHING",
        (project_id, tenant_id, project_id),
    )
    row = db.execute(f"SELECT tenant_id FROM {table('projects')} WHERE project_id = ?", (project_id,)).fetchone()
    if row is None or row["tenant_id"] != tenant_id:
        raise ProjectOwnershipError("Project is registered to a different tenant")


__all__ = ["ClientNotActive", "ProjectOwnershipError", "assert_client_active", "ensure_tenant_project", "require_active_client"]
