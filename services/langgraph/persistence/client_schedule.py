"""What a client's status means for work that is already in the calendar.

Scheduled work is accepted long before it runs, so refusing new work is not enough: the status is asked again when the
work is due, and once more in full, with the client row locked, in the transaction before a post is sent.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from services.langgraph.agency.project_os.calendar import parse_ts
from services.langgraph.agency.project_os.models import ScheduledJob
from services.langgraph.persistence.database import is_postgres, normalize_record, table, transaction

NOT_ACTIVE = "CLIENT_NOT_ACTIVE"
MISSED = "DUE_BEFORE_CLIENT_RESTORED"


def _client(db: Any, project_id: str, *, lock: bool = False) -> Optional[dict[str, Any]]:
    row = db.execute(
        f"SELECT c.status AS status, c.created_at AS created_at, c.updated_at AS updated_at, p.linked_at AS linked_at "
        f"FROM {table('agency_client_projects')} p JOIN {table('agency_clients')} c ON c.client_id = p.client_id "
        f"WHERE p.project_id = ?{' FOR SHARE OF c' if lock and is_postgres() else ''}",
        (project_id,),
    ).fetchone()
    return normalize_record(row) if row else None


def _missed(job: ScheduledJob, client: dict[str, Any]) -> bool:
    """Planned before the client was restored, for a time before that too. ``updated_at`` changes only with the status."""
    created, restored, linked = (parse_ts(str(client[name])) for name in ("created_at", "updated_at", "linked_at"))
    return restored > max(created, linked) and max(parse_ts(job.due_at), parse_ts(job.created_at)) <= restored


def _reasons(job: ScheduledJob, client: Optional[dict[str, Any]]) -> list[str]:
    if client is None:
        return []
    if client["status"] != "ACTIVE":
        return [f"{NOT_ACTIVE}:{client['status']}"]
    return [MISSED] if job.job_kind.value != "REFRESH" and _missed(job, client) else []


def hold_reasons(job: ScheduledJob) -> list[str]:
    """Why this job may not run for its client. A post that missed its time waits for a person to choose a new one."""
    with transaction() as db:
        return _reasons(job, _client(db, job.project_id))


def defer_if_held(db: Any, job: ScheduledJob) -> None:
    """The same question, last asked before a post is sent. The client can't change until this transaction has committed."""
    from services.langgraph.agency.reliability.outbox import DeliveryDeferred

    reasons = _reasons(job, _client(db, job.project_id, lock=True))
    if reasons:
        raise DeliveryDeferred(reasons[0])


def scheduled_work(tenant_id: str, project_ids: Iterable[str]) -> list[str]:
    """Calendar work that has not ended. A post being taken down is not counted: it should finish, and can't be cancelled."""
    ids = list(project_ids)
    if not ids:
        return []
    with transaction() as db:
        rows = db.execute(
            f"SELECT job_id FROM {table('scheduled_jobs')} WHERE tenant_id = ? AND project_id IN ({','.join('?' for _ in ids)}) "
            f"AND job_kind <> 'WITHDRAW' AND status IN ('PENDING','BLOCKED','ENQUEUED') ORDER BY due_at, job_id",
            (tenant_id, *ids),
        ).fetchall()
    return [normalize_record(row)["job_id"] for row in rows]


__all__ = ["MISSED", "NOT_ACTIVE", "defer_if_held", "hold_reasons", "scheduled_work"]
