from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from services.langgraph.agency.durable.fsm import BLOCKED, IN_FLIGHT, RunState
from services.langgraph.persistence.database import json_param, normalize_record, table, transaction


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_publication_job(run_id: str, tenant_id: str, project_id: str, provider: str, mode: str, status: str, idempotency_key: str, payload: dict, error: str | None = None) -> dict:
    job_id = str(uuid4())
    now = _now()
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('publication_jobs')} (job_id, run_id, tenant_id, project_id, provider, mode, status, idempotency_key, payload, error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job_id, run_id, tenant_id, project_id, provider, mode, status, idempotency_key, json_param(payload), error, now, now),
        )
        row = db.execute(f"SELECT * FROM {table('publication_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
        return normalize_record(row)


def request_spend_authorization(run_id: str | None, tenant_id: str, project_id: str, provider: str, amount_minor: int, currency: str, requested_by: str, reason: str) -> dict:
    authorization_id = str(uuid4())
    now = _now()
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('spend_authorizations')} (authorization_id, run_id, tenant_id, project_id, provider, amount_minor, currency, status, requested_by, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (authorization_id, run_id, tenant_id, project_id, provider, amount_minor, currency.upper(), requested_by, reason, now),
        )
        row = db.execute(f"SELECT * FROM {table('spend_authorizations')} WHERE authorization_id = ?", (authorization_id,)).fetchone()
        return normalize_record(row)


# ----------------------------------------------------------------------------- recovery view (read only)
# kind: (table, id column, state column, state values, time column, report only when that time has passed).
# Durable states come from the run FSM so the view cannot drift from it. Nothing here claims, retries or
# reconciles: the owners of each state (worker, durable runtime, intent reconciliation, approvals) do that.
_DURABLE_IN_FLIGHT = tuple(sorted(s.value for s in IN_FLIGHT))
_DURABLE_STUCK = tuple(sorted(s.value for s in (*BLOCKED, RunState.DEAD_LETTER, RunState.INCONCLUSIVE)))
RECOVERY_SOURCES: dict[str, tuple[str, str, str, tuple[str, ...], str, bool]] = {
    "interrupted_jobs": ("amc_jobs", "job_id", "status", ("running",), "lease_expires_at", True),
    "dead_letter_jobs": ("amc_jobs", "job_id", "status", ("dead_letter",), "updated_at", False),
    "interrupted_durable_jobs": ("durable_jobs", "job_id", "state", _DURABLE_IN_FLIGHT, "lease_expires_at", True),
    "stuck_durable_jobs": ("durable_jobs", "job_id", "state", _DURABLE_STUCK, "updated_at", False),
    "unconfirmed_intents": ("durable_intents", "idempotency_key", "status", ("UNCONFIRMED",), "created_at", False),
    "failed_outbox": ("outbox_messages", "message_id", "status", ("FAILED",), "created_at", False),
    "pending_approvals": ("approvals", "approval_id", "status", ("pending",), "created_at", False),
}


def _as_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _recovery_rows(db, source: tuple, tenant_id: str, project_ids: frozenset[str] | None, now: datetime) -> list[dict]:
    tbl, id_col, state_col, states, time_col, due_only = source
    sql = (f"SELECT {id_col} AS ref, project_id, {state_col} AS state, {time_col} AS at FROM {table(tbl)} "
           f"WHERE tenant_id = ? AND {state_col} IN ({','.join('?' * len(states))})")
    params: list[object] = [tenant_id, *states]
    if project_ids is not None:
        sql += f" AND project_id IN ({','.join('?' * len(project_ids))})"
        params += sorted(project_ids)
    if tbl == "approvals":  # a request whose permission ran out isn't waiting for anyone
        from services.langgraph.persistence.approvals import not_lapsed

        open_only, moment = not_lapsed(now)
        sql += f" AND {open_only}"
        params += moment
    rows = [dict(row) for row in db.execute(sql + f" ORDER BY {time_col}, {id_col}", tuple(params)).fetchall()]
    if due_only:
        rows = [r for r in rows if (at := _as_datetime(r["at"])) is not None and at <= now]
    return [{"ref": str(r["ref"]), "project_id": r["project_id"], "state": r["state"],
             "since": at.isoformat() if (at := _as_datetime(r["at"])) else None} for r in rows]


def recovery_overview(tenant_id: str, project_ids: frozenset[str] | None, now: datetime | None = None,
                      sources: dict[str, tuple] | None = None) -> dict:
    """{kind: [items]} for one tenant; project_ids=None means every project of the tenant. Read only.

    ``sources`` defaults to RECOVERY_SOURCES; callers add sources whose state sets live in layers this module
    must not import (the action plane's unresolved states, which the route passes in)."""
    now, sources = now or datetime.now(timezone.utc), sources or RECOVERY_SOURCES
    if project_ids is not None and not project_ids:
        return {kind: [] for kind in sources}
    with transaction() as db:
        return {kind: _recovery_rows(db, source, tenant_id, project_ids, now) for kind, source in sources.items()}
