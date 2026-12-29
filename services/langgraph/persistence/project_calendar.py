"""Editing and reading the content calendar (UALO A09).

No new store and no second scheduler: an entry is a projection of one ``scheduled_jobs`` row, and an edit is a
compare-and-set on it. Only work that has not started (PENDING or BLOCKED) can be edited. Readiness comes from the
same function the scheduler tick uses, evaluated at the moment the job is due.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.langgraph.agency.project_os.calendar import parse_ts
from services.langgraph.agency.project_os.distribution import content_warnings
from services.langgraph.agency.project_os.models import CalendarDependency, CalendarEntry, ContentItem, ScheduledJob
from services.langgraph.agency.project_os.publishing import publication_mode
from services.langgraph.agency.project_os.vocabulary import ActivityType, ProviderMode
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.client_schedule import hold_reasons
from services.langgraph.persistence.database import json_param, normalize_record, table, transaction
from services.langgraph.persistence.project_ops import (
    _delivery_reasons,
    _is_stale_delivery,
    _item_body,
    _job,
    _now,
    available_slot,
    fill_slot,
    get_content_item,
    release_slot,
    upstream_artifacts,
    utc_iso,
)
from services.langgraph.persistence.projects import ProjectConflictError, ProjectNotFoundError, _append_event

EDITABLE = ("PENDING", "BLOCKED")
CLOSED = ("DELIVERED", "CANCELLED")


# --------------------------------------------------------------------------
# Edits
# --------------------------------------------------------------------------


def _editable_job(db: Any, *, project_id: str, job_id: str) -> ScheduledJob:
    row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
    job = _job(row) if row is not None else None
    if job is None or job.project_id != project_id:
        raise ProjectNotFoundError("scheduled job not found in project")
    if job.job_kind.value == "WITHDRAW":
        raise ProjectConflictError("a withdrawal cannot be moved or cancelled")
    if job.status.value not in EDITABLE:
        raise ProjectConflictError(f"only work that has not started can be edited (status={job.status.value})")
    return job


def _explicit_time(scheduled_for: str, *, now: datetime) -> str:
    moment = datetime.fromisoformat(scheduled_for)
    if moment.tzinfo is None:
        raise ValueError("scheduled_for needs a UTC offset")
    if moment <= now:
        raise ValueError("scheduled_for must be in the future")
    return utc_iso(moment)


def _target_time(db: Any, job: ScheduledJob, *, scheduled_for: Optional[str], slot_id: Optional[str], now: datetime) -> str:
    if (scheduled_for is None) == (slot_id is None):
        raise ValueError("give either scheduled_for or slot_id")
    if scheduled_for is not None:
        return _explicit_time(scheduled_for, now=now)
    if job.job_kind.value == "REFRESH":
        raise ProjectConflictError("refresh jobs do not use calendar slots")
    slot = available_slot(db, slot_id=str(slot_id), project_id=job.project_id, channel=str(job.payload.get("channel") or ""))
    return _explicit_time(utc_iso(slot.scheduled_for), now=now)


def move_job(*, project_id: str, job_id: str, actor: str, expected_due_at: str, scheduled_for: Optional[str] = None,
             slot_id: Optional[str] = None, now: Optional[datetime] = None) -> ScheduledJob:
    """Move one job to a chosen time or slot. ``expected_due_at`` is the time the caller was shown."""
    with transaction(write=True) as db:
        job = _editable_job(db, project_id=project_id, job_id=job_id)
        if parse_ts(expected_due_at) != parse_ts(job.due_at):
            raise ProjectConflictError("this job was moved since you loaded it")
        target = _target_time(db, job, scheduled_for=scheduled_for, slot_id=slot_id, now=now or datetime.now(timezone.utc))
        if slot_id:
            fill_slot(db, slot_id, job.content_item_id)
        release_slot(db, job.slot_id)
        moved = db.execute(
            f"UPDATE {table('scheduled_jobs')} SET due_at = ?, slot_id = ?, status = 'PENDING', block_reasons = ?, updated_at = ? "
            f"WHERE job_id = ? AND status IN ('PENDING','BLOCKED') AND due_at = ?",
            (target, slot_id, json_param([]), _now(), job_id, job.due_at),
        )
        if moved.rowcount != 1:
            raise ProjectConflictError("scheduled job changed concurrently")
        _append_event(db, tenant_id=job.tenant_id, project_id=project_id, event_type=ActivityType.SCHEDULED, actor=actor,
                      subject_ref=f"job:{job_id}", payload={"job_id": job_id, "rescheduled_from": job.due_at, "rescheduled_to": target})
        return _job(db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone())


def _return_to_ready(db: Any, job: ScheduledJob) -> None:
    """The approval is still bound to this version, so the content can be scheduled again without a new review."""
    db.execute(
        f"UPDATE {table('content_items')} SET state = 'READY', updated_at = ? WHERE content_item_id = ? AND state = 'SCHEDULED' AND version = ?",
        (_now(), job.content_item_id, job.payload.get("version")),
    )


def cancel_job(*, project_id: str, job_id: str, actor: str) -> ScheduledJob:
    with transaction(write=True) as db:
        job = _editable_job(db, project_id=project_id, job_id=job_id)
        cancelled = db.execute(
            f"UPDATE {table('scheduled_jobs')} SET status = 'CANCELLED', block_reasons = ?, updated_at = ? "
            f"WHERE job_id = ? AND status IN ('PENDING','BLOCKED')",
            (json_param(["OPERATOR_CANCELLED"]), _now(), job_id),
        )
        if cancelled.rowcount != 1:
            raise ProjectConflictError("scheduled job changed concurrently")
        release_slot(db, job.slot_id)
        if job.job_kind.value == "PUBLISH":
            _return_to_ready(db, job)
        _append_event(db, tenant_id=job.tenant_id, project_id=project_id, event_type=ActivityType.SCHEDULED, actor=actor,
                      subject_ref=f"job:{job_id}", payload={"job_id": job_id, "cancelled": True, "was_due_at": job.due_at})
        return _job(db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone())


# --------------------------------------------------------------------------
# Entries
# --------------------------------------------------------------------------


def _window(project_id: str, *, start: Optional[str], end: Optional[str], include_closed: bool, limit: int) -> list[ScheduledJob]:
    # A withdrawal is not scheduled work; it is shown on the post it takes down.
    query = f"SELECT * FROM {table('scheduled_jobs')} WHERE project_id = ? AND job_kind <> 'WITHDRAW'"
    params: list[Any] = [project_id]
    if not include_closed:
        query += f" AND status NOT IN ({','.join('?' for _ in CLOSED)})"
        params += CLOSED
    for bound, operator in ((start, ">="), (end, "<")):
        if bound:
            query += f" AND due_at {operator} ?"
            params.append(utc_iso(bound))
    params.append(limit)
    with transaction() as db:
        return [_job(row) for row in db.execute(f"{query} ORDER BY due_at, job_id LIMIT ?", params).fetchall()]


def _slot_calendars(project_id: str) -> dict[str, tuple[str, str]]:
    """slot id -> (calendar id, timezone), for slots that hold content."""
    with transaction() as db:
        rows = db.execute(
            f"SELECT s.slot_id AS slot_id, c.calendar_id AS calendar_id, c.timezone AS timezone FROM {table('schedule_slots')} s "
            f"JOIN {table('calendars')} c ON c.calendar_id = s.calendar_id WHERE s.project_id = ? AND s.content_item_id IS NOT NULL",
            (project_id,),
        ).fetchall()
    return {r["slot_id"]: (r["calendar_id"], r["timezone"]) for r in map(normalize_record, rows)}


def _publication_states(project_id: str) -> dict[str, str]:
    with transaction() as db:
        rows = db.execute(
            f"SELECT job_id, state FROM {table('publication_attempts')} WHERE project_id = ? ORDER BY created_at", (project_id,)
        ).fetchall()
    return {r["job_id"]: r["state"] for r in map(normalize_record, rows) if r["job_id"]}


def _readiness(job: ScheduledJob, item: Optional[ContentItem], *, now: datetime) -> tuple[str, list[str]]:
    if job.status.value not in EDITABLE:
        return "CLOSED", list(job.block_reasons)
    if job.job_kind.value == "REFRESH":
        current = item is not None and item.version == job.payload.get("version") and item.state.value in {"VERIFIED", "MEASURED"}
        reasons = hold_reasons(job) if current else ["ITEM_NOT_REFRESHABLE"]
    elif item is None or _is_stale_delivery(job, item):
        reasons = ["ITEM_CHANGED_SINCE_SCHEDULING"]
    else:
        reasons = _delivery_reasons(job, item, now=max(now, parse_ts(job.due_at)))
    return ("BLOCKED" if reasons else "READY"), reasons


def _warnings(job: ScheduledJob, item: Optional[ContentItem]) -> tuple[str, ...]:
    """Nothing here stops the work, so it is kept apart from the reasons that do."""
    if item is None or job.status.value not in EDITABLE or job.job_kind.value == "REFRESH":
        return ()
    channel, live = str(job.payload.get("channel") or item.channel), publication_mode() is ProviderMode.LIVE
    return tuple(content_warnings(channel, item.kind.value, _item_body(item.content_item_id), live=live))


def _local(due_at: str, zone: str) -> tuple[str, str]:
    """Calendars created before zones were validated may hold an unknown name; those are shown in UTC, and say so."""
    try:
        return parse_ts(due_at).astimezone(ZoneInfo(zone)).isoformat(), zone
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return utc_iso(due_at), "UTC"


def _content_fields(item: Optional[ContentItem]) -> dict[str, Any]:
    if item is None:
        return {}
    artifact = get_artifact(item.artifact_id) if item.artifact_id else None
    upstream = upstream_artifacts(item.artifact_id) if item.artifact_id else []
    return {
        "campaign_id": item.campaign_id, "title": item.title, "kind": item.kind, "item_state": item.state,
        "current_version": item.version, "approved_version": item.approved_version, "approval_ref": item.approval_ref,
        "evidence_fresh_until": item.evidence_fresh_until,
        "artifact_ref": f"{artifact['artifact_id']}:v{artifact['version']}" if artifact else None,
        "dependencies": tuple(CalendarDependency(artifact_id=d["artifact_id"], version_ref=f"{d['artifact_id']}:v{d['version']}",
                                                 status=d["status"], relationship=d["relationship"]) for d in upstream),
    }


def _entry(job: ScheduledJob, *, now: datetime, calendars: dict[str, tuple[str, str]], publications: dict[str, str]) -> CalendarEntry:
    item = get_content_item(job.content_item_id) if job.content_item_id else None
    calendar_id, zone = calendars.get(job.slot_id or "", (None, "UTC"))
    local_time, shown_zone = _local(job.due_at, zone)
    readiness, reasons = _readiness(job, item, now=now)
    return CalendarEntry(
        job_id=job.job_id, job_kind=job.job_kind, status=job.status, idempotency_key=job.idempotency_key,
        due_at=utc_iso(job.due_at), local_time=local_time, timezone=shown_zone, calendar_id=calendar_id, slot_id=job.slot_id,
        content_item_id=job.content_item_id, channel=job.payload.get("channel") or (item.channel if item else None),
        scheduled_version=job.payload.get("version"), readiness=readiness, readiness_reasons=tuple(reasons),
        warnings=_warnings(job, item),
        publication_mode=publication_mode(), publication_state=publications.get(job.job_id), **_content_fields(item),
    )


def calendar_entries(project_id: str, *, start: Optional[str] = None, end: Optional[str] = None, include_closed: bool = False,
                     limit: int = 100, now: Optional[datetime] = None) -> tuple[list[CalendarEntry], bool]:
    """Scheduled work in due order, and whether more exists than ``limit``."""
    jobs = _window(project_id, start=start, end=end, include_closed=include_closed, limit=limit + 1)
    calendars, publications = _slot_calendars(project_id), _publication_states(project_id)
    moment = now or datetime.now(timezone.utc)
    return [_entry(job, now=moment, calendars=calendars, publications=publications) for job in jobs[:limit]], len(jobs) > limit
