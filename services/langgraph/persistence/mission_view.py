"""Newest-first reads for the mission view. Nothing here writes, and every query is held to one tenant and project."""

from __future__ import annotations

from typing import Any

from services.langgraph.persistence.database import decode_json, normalize_record, table, transaction


def _rows(query: str, params: tuple[Any, ...]) -> list[dict]:
    with transaction() as db:
        return [normalize_record(row) for row in db.execute(query, params).fetchall()]


def recent_events(tenant_id: str, project_id: str, limit: int) -> list[dict]:
    rows = _rows(f"SELECT * FROM {table('project_events')} WHERE tenant_id = ? AND project_id = ? ORDER BY sequence DESC LIMIT ?",
                 (tenant_id, project_id, limit))
    return [{**row, "payload": decode_json(row.get("payload"), {})} for row in rows]


def verification_events(tenant_id: str, project_id: str, limit: int) -> list[dict]:
    """The intake runner's own check of a stored file, passed or failed, newest first."""
    rows = _rows(f"SELECT * FROM {table('project_events')} WHERE tenant_id = ? AND project_id = ? AND event_type IN ('VERIFIED', 'FAILED') "
                 "ORDER BY sequence DESC LIMIT ?", (tenant_id, project_id, limit))
    return [event for event in ({**row, "payload": decode_json(row.get("payload"), {})} for row in rows) if event["payload"].get("verification")]


def recent_approvals(tenant_id: str, project_id: str, limit: int) -> list[dict]:
    """Waiting decisions always come first, so a limit can never hide one behind history."""
    from services.langgraph.persistence.approvals import not_lapsed

    open_only, moment = not_lapsed()
    return _rows(f"SELECT * FROM {table('approvals')} WHERE tenant_id = ? AND project_id = ? AND (status <> 'pending' OR {open_only}) "
                 "ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, created_at DESC, approval_id LIMIT ?", (tenant_id, project_id, *moment, limit))


def recent_transitions(tenant_id: str, project_id: str, limit: int) -> list[dict]:
    return _rows(f"SELECT t.entry_id AS entry_id, t.action_id AS action_id, t.to_state AS to_state, t.actor AS actor, t.created_at AS created_at, "
                 f"r.capability_id AS capability_id FROM {table('action_transitions')} t JOIN {table('action_requests')} r ON r.action_id = t.action_id "
                 "WHERE r.tenant_id = ? AND r.project_id = ? ORDER BY t.entry_id DESC LIMIT ?", (tenant_id, project_id, limit))


def dry_run_jobs(tenant_id: str, project_id: str) -> set[str]:
    """Jobs whose newest delivery attempt was only a dry run. Its state still reads VERIFIED, so the mode has to be read too."""
    rows = _rows(f"SELECT job_id, mode FROM {table('publication_attempts')} WHERE tenant_id = ? AND project_id = ? ORDER BY created_at",
                 (tenant_id, project_id))
    return {job for job, mode in {r["job_id"]: r["mode"] for r in rows}.items() if mode == "DRY_RUN"}


def council_ideas(tenant_id: str, project_id: str) -> dict[str, str]:
    return {r["idea_id"]: r["title"] for r in _rows(
        f"SELECT idea_id, title FROM {table('council_ideas')} WHERE tenant_id = ? AND project_id = ?", (tenant_id, project_id))}


__all__ = ["council_ideas", "dry_run_jobs", "recent_approvals", "recent_events", "recent_transitions", "verification_events"]
