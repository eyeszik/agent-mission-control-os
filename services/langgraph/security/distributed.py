"""Distributed security enforcement: shared halt (ASI10) and JTI replay (ASI03).

Process-local guards cannot span workers. This module provides DB-backed
shared coordination that survives restarts and is enforced across MCP and
local gateway routes via a common ToolExecutionPolicy interface.

For halts, scopes are: global, tenant, agent, job, tool. Each check consults
DB before execution. For JTI, uniqueness is enforced atomically via a
uniqueness constraint / ON CONFLICT, so two workers receiving the same token
concurrently cannot both accept it.

Tables are created lazily at first use on both backends (no migration defines
them yet). The implementation is fail-closed:
if the DB is unavailable, enforcement refuses to proceed without explicit
override.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

_LOG = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Shared halt (ASI10)
# ---------------------------------------------------------------------------

def _ensure_halt_table() -> None:
    from services.langgraph.persistence.database import table, transaction
    # Created lazily on both backends: no migration defines asi10_halts or capability_jtis yet.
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
    except Exception as exc:  # noqa: BLE001 - a role without DDL rights can still use a pre-created table;
        # the read/write that follows fails closed if the table really is missing. Never silent.
        _LOG.warning("asi10_halts could not be ensured: %s", type(exc).__name__)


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
    except Exception as exc:  # noqa: BLE001 - see _ensure_halt_table; the insert below fails closed.
        _LOG.warning("capability_jtis could not be ensured: %s", type(exc).__name__)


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

def session_halt_key(session_key) -> str:
    """The shared ``job`` halt key for one guarded session (``execution_bounds`` session key)."""
    parts = session_key if isinstance(session_key, (tuple, list)) else (session_key,)
    return ":".join(str(p) for p in parts)


class ToolExecutionPolicy:
    """The shared, multi-worker checks every tool call passes through (council gateway, local and MCP).

    Everything here fails closed: an unauthorized call, a shared halt, a replayed capability ``jti`` or a
    cross-tenant resource raises; nothing returns a permissive default.
    """

    def authenticate(self, principal) -> bool:
        return principal is not None and str(principal).strip() != ""

    def authorize(self, principal, tool_id: str, scopes: set[str] | frozenset[str], *,
                  granted: set[str] | frozenset[str] | None) -> bool:
        """True only for an authenticated principal whose granted scopes cover every scope the tool needs."""
        if not self.authenticate(principal) or not tool_id or granted is None:
            return False
        return set(scopes) <= set(granted)

    def check_halt(self, tenant_id: str, agent_id: Optional[str] = None, job_id: Optional[str] = None,
                   tool: Optional[str] = None) -> None:
        hit = check_any_halt(tenant_id=tenant_id, agent_id=agent_id, job_id=job_id, tool=tool)
        if hit:
            raise PermissionError(f"HALTED:{hit['scope']}:{hit['scope_key']}:{hit['reason']}")

    def publish_session_halt(self, session_key, *, reason: str, issuer: str = "asi10") -> dict:
        """Make a session halt raised on this worker binding on every worker (and across restarts)."""
        return set_halt(scope="job", scope_key=session_halt_key(session_key), reason=reason or "halted", issuer=issuer)

    def validate_replay(self, *, jti: str, issuer: str, tenant_id: Optional[str], expires_at: int) -> None:
        import time
        check_and_record_jti(jti=jti, issuer=issuer, tenant_id=tenant_id, expires_at=expires_at, now=int(time.time()))

    def validate_tenant_scope(self, principal_tenant: str, resource_tenant: str) -> None:
        if principal_tenant != resource_tenant:
            raise PermissionError("TENANT_ISOLATION_VIOLATION")
