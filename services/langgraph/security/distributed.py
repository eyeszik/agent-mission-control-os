"""Distributed security enforcement: shared halt (ASI10) and JTI replay (ASI03).

Process-local guards cannot span workers. This module provides DB-backed
shared coordination that survives restarts and is enforced across MCP and
local gateway routes via a common ToolExecutionPolicy interface.

For halts, scopes are: global, tenant, agent, job, tool. Each check consults
DB before execution. For JTI, uniqueness is enforced atomically via a
uniqueness constraint / ON CONFLICT, so two workers receiving the same token
concurrently cannot both accept it.

Tables are created lazily via SQLite migrations (and Postgres equivalents
via Supabase migrations if present). The implementation is fail-closed:
if the DB is unavailable, enforcement refuses to proceed without explicit
override.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional


# ---------------------------------------------------------------------------
# Shared halt (ASI10)
# ---------------------------------------------------------------------------

def _ensure_halt_table() -> None:
    from services.langgraph.persistence.database import table, transaction

    # SQLite path: create if not exists; Postgres uses supabase migration but we ensure idempotently
    try:
        with transaction(write=True) as db:
            db.execute(
                f"""CREATE TABLE IF NOT EXISTS {table('asi10_halts')} (
                    halt_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    scope_key TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    issuer TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    UNIQUE(scope, scope_key)
                )"""
            )
            db.execute(f"CREATE INDEX IF NOT EXISTS idx_asi10_halts_scope ON {table('asi10_halts')}(scope, scope_key)")
    except Exception:
        pass


def set_halt(*, scope: str, scope_key: str, reason: str, issuer: str, expires_at: Optional[str] = None) -> dict:
    _ensure_halt_table()
    from services.langgraph.persistence.database import table, transaction
    halt_id = f"{scope}:{scope_key}"
    now = datetime.now(timezone.utc).isoformat()
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('asi10_halts')} (halt_id, scope, scope_key, reason, issuer, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (halt_id) DO UPDATE SET scope = EXCLUDED.scope, scope_key = EXCLUDED.scope_key, reason = EXCLUDED.reason, issuer = EXCLUDED.issuer, created_at = EXCLUDED.created_at, expires_at = EXCLUDED.expires_at",
            (halt_id, scope, scope_key, reason, issuer, now, expires_at),
        )
    return {"halt_id": halt_id, "scope": scope, "scope_key": scope_key, "reason": reason, "issuer": issuer, "created_at": now}


def clear_halt_shared(*, scope: str, scope_key: str) -> bool:
    _ensure_halt_table()
    from services.langgraph.persistence.database import table, transaction
    halt_id = f"{scope}:{scope_key}"
    with transaction(write=True) as db:
        cur = db.execute(f"DELETE FROM {table('asi10_halts')} WHERE halt_id = ?", (halt_id,))
        return cur.rowcount > 0


def check_halt(*, scope: str, scope_key: str) -> Optional[dict]:
    """Return halt record if active, else None. Checks expiry."""
    _ensure_halt_table()
    from services.langgraph.persistence.database import table, transaction
    halt_id = f"{scope}:{scope_key}"
    now = datetime.now(timezone.utc).isoformat()
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('asi10_halts')} WHERE halt_id = ?", (halt_id,)).fetchone()
    if row is None:
        return None
    rec = dict(row)
    if rec.get("expires_at") and rec["expires_at"] < now:
        clear_halt_shared(scope=scope, scope_key=scope_key)
        return None
    return rec


def check_any_halt(*, global_key: str = "global", tenant_id: Optional[str] = None, agent_id: Optional[str] = None, job_id: Optional[str] = None, tool: Optional[str] = None) -> Optional[dict]:
    """Check halt hierarchy: global → tenant → agent → job → tool. First match wins."""
    checks = [("global", global_key)]
    if tenant_id:
        checks.append(("tenant", tenant_id))
    if agent_id:
        checks.append(("agent", agent_id))
    if job_id:
        checks.append(("job", job_id))
    if tool:
        checks.append(("tool", tool))
    for scope, key in checks:
        hit = check_halt(scope=scope, scope_key=key)
        if hit:
            return hit
    return None


# ---------------------------------------------------------------------------
# Shared JTI (ASI03) - atomic replay protection shared across workers
# ---------------------------------------------------------------------------

def _ensure_jti_table() -> None:
    from services.langgraph.persistence.database import table, transaction
    try:
        with transaction(write=True) as db:
            db.execute(
                f"""CREATE TABLE IF NOT EXISTS {table('capability_jtis')} (
                    jti TEXT PRIMARY KEY,
                    issuer TEXT NOT NULL,
                    tenant_id TEXT,
                    expires_at INTEGER NOT NULL,
                    recorded_at INTEGER NOT NULL
                )"""
            )
            db.execute(f"CREATE INDEX IF NOT EXISTS idx_cap_jtis_expiry ON {table('capability_jtis')}(expires_at)")
    except Exception:
        pass


def check_and_record_jti(*, jti: str, issuer: str, tenant_id: Optional[str], expires_at: int, now: int) -> None:
    """Atomically record JTI; raises ValueError on replay, RuntimeError on saturation."""
    _ensure_jti_table()
    from services.langgraph.persistence.database import is_postgres, table, transaction

    MAX_JTIS = 10000
    with transaction(write=True) as db:
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(hashtext('amc_jti_v1'))")
        # purge expired
        db.execute(f"DELETE FROM {table('capability_jtis')} WHERE expires_at < ?", (now,))
        # check replay
        if db.execute(f"SELECT 1 AS hit FROM {table('capability_jtis')} WHERE jti = ?", (jti,)).fetchone() is not None:
            raise ValueError(f"JTI_REPLAYED:{jti}")
        # saturation check
        live = db.execute(f"SELECT COUNT(*) AS n FROM {table('capability_jtis')} WHERE expires_at >= ?", (now,)).fetchone()["n"]
        if int(live) >= MAX_JTIS:
            raise RuntimeError("VERIFIER_SATURATED")
        cur = db.execute(
            f"INSERT INTO {table('capability_jtis')} (jti, issuer, tenant_id, expires_at, recorded_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(jti) DO NOTHING",
            (jti, issuer, tenant_id, expires_at, now),
        )
        if cur.rowcount != 1:
            raise ValueError(f"JTI_REPLAYED:{jti}")


# ---------------------------------------------------------------------------
# Common execution policy interface (ASI05)
# ---------------------------------------------------------------------------

class ToolExecutionPolicy:
    """Common policy boundary enforced for both MCP and local gateway routes."""

    def authenticate(self, principal) -> bool:
        return principal is not None

    def authorize(self, principal, tool_id: str, scopes: set[str] | frozenset[str],
                  granted_scopes: set[str] | frozenset[str] | None = None) -> bool:
        """The caller's granted scopes must cover every scope the tool needs. No grant, no call (fail closed)."""
        if principal is None or granted_scopes is None:
            return False
        return set(scopes) <= set(granted_scopes)

    def check_halt(self, tenant_id: str, agent_id: Optional[str] = None, job_id: Optional[str] = None, tool: Optional[str] = None) -> None:
        hit = check_any_halt(tenant_id=tenant_id, agent_id=agent_id, job_id=job_id, tool=tool)
        if hit:
            raise PermissionError(f"HALTED:{hit['scope']}:{hit['scope_key']}:{hit['reason']}")

    def validate_replay(self, *, jti: str, issuer: str, tenant_id: Optional[str], expires_at: int) -> None:
        import time
        check_and_record_jti(jti=jti, issuer=issuer, tenant_id=tenant_id, expires_at=expires_at, now=int(time.time()))

    def validate_tenant_scope(self, principal_tenant: str, resource_tenant: str) -> None:
        if principal_tenant != resource_tenant:
            raise PermissionError("TENANT_ISOLATION_VIOLATION")

    # These boundaries are enforced elsewhere. They used to return success without doing anything, which would
    # let a caller believe a check had passed; they now refuse and name the owner instead.
    def acquire_execution_ownership(self, job_id: str, worker_id: str, fencing_token: int) -> None:
        raise NotImplementedError("execution ownership is enforced by claim-token/lease fencing in persistence.jobs "
                                  "and persistence.durable_runs, not by this policy")

    def execute(self, tool, args: dict) -> dict:
        raise NotImplementedError("tools execute only through agency.council.gateway.invoke")

    def validate_result(self, result: dict) -> None:
        raise NotImplementedError("tool results are redacted and audited by agency.council.gateway.invoke")

    def write_audit_event(self, event: dict) -> None:
        raise NotImplementedError("tool audits are written by persistence.council.record_tool_audit")
