from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from services.langgraph.persistence.database import is_postgres, normalize_record, table, transaction
from services.langgraph.security.approval_framing import HIGH, assess


class FramingAcknowledgementRequired(PermissionError):
    """An approve decision on a summary with high persuasive framing needs an explicit acknowledgement (ASI09)."""


class ApprovalLapsed(RuntimeError):
    """What the request would allow can no longer run, so there is nothing left to decide."""


def not_lapsed(now: Optional[datetime] = None) -> tuple[str, tuple[str, ...]]:
    """SQL condition, with its parameters, that leaves out requests for an action whose permission has run out.

    A lapse reaches the stored rows only when somebody opens, runs or sweeps the action, so ``status = 'pending'`` alone
    doesn't mean a decision is still wanted. Every read of waiting decisions adds this. It writes nothing."""
    from services.langgraph.persistence.actions import iso

    return (f"NOT EXISTS (SELECT 1 FROM {table('action_requests')} lapsed WHERE lapsed.action_id = {table('approvals')}.subject_ref "
            f"AND lapsed.tenant_id = {table('approvals')}.tenant_id AND lapsed.expires_at < ?)", (iso(now or datetime.now(timezone.utc)),))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_approvals_table() -> None:
    if is_postgres():
        return
    with transaction(write=True) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS approvals (
                approval_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                confidence REAL,
                status TEXT DEFAULT 'pending',
                reviewer TEXT,
                decision TEXT,
                created_at TEXT NOT NULL,
                decided_at TEXT
            )
            """
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_approvals_tenant_status ON approvals (tenant_id, status)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_approvals_run_created ON approvals (run_id, created_at DESC)")


init_approvals_table()


def _row_to_dict(row) -> Optional[dict]:
    record = normalize_record(row) if row else None
    if record is not None:
        # Framing codes are stored comma-joined (ASI09). The API contract is a list.
        record["framing_codes"] = [c for c in (record.get("framing_codes") or "").split(",") if c]
    return record


def create_approval_request(
    run_id: str,
    tenant_id: str,
    project_id: str,
    reason: str,
    confidence: Optional[float],
    *,
    subject_type: str = "RUN_RESULT",
    subject_ref: Optional[str] = None,
    subject_version_ref: Optional[str] = None,
    subject_hash: Optional[str] = None,
    authority_ref: str = "human-review",
    policy_version: str = "amc-approval/v1",
    targets: tuple[str, ...] = (),
) -> dict:
    approval_id = str(uuid4())
    framing = assess(reason, targets=targets)  # ASI09: evidence stored with the request, not only logged
    with transaction(write=True) as db:
        db.execute(
            f"""
            INSERT INTO {table('approvals')}
            (approval_id, run_id, tenant_id, project_id, reason, confidence, status, subject_type, subject_ref, subject_version_ref, subject_hash, authority_ref, policy_version, created_at, framing_level, framing_codes)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval_id,
                run_id,
                tenant_id,
                project_id,
                reason,
                confidence,
                subject_type,
                subject_ref or run_id,
                subject_version_ref or run_id,
                subject_hash,
                authority_ref,
                policy_version,
                _now(),
                framing.level,
                framing.codes_text,
            ),
        )
    approval = get_approval(approval_id)
    if approval is None:
        raise RuntimeError("Approval insert succeeded but record could not be read back")
    return approval


def get_approval(approval_id: str) -> Optional[dict]:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('approvals')} WHERE approval_id = ?", (approval_id,)).fetchone()
        return _row_to_dict(row)


def get_approvals(approval_ids: list[str]) -> dict[str, dict]:
    """Several requests by id in one read. An id that does not exist is simply absent."""
    wanted = [approval_id for approval_id in approval_ids if approval_id]
    if not wanted:
        return {}
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('approvals')} WHERE approval_id IN ({', '.join('?' for _ in wanted)})", wanted).fetchall()
    return {row["approval_id"]: row for row in map(_row_to_dict, rows)}


def list_pending_approvals(tenant_id: str, now: Optional[datetime] = None) -> list:
    """Requests somebody can still decide, oldest first."""
    open_only, moment = not_lapsed(now)
    with transaction() as db:
        rows = db.execute(
            f"SELECT * FROM {table('approvals')} WHERE status = 'pending' AND tenant_id = ? AND {open_only} ORDER BY created_at ASC",
            (tenant_id, *moment),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]


def bind_approval_subject(
    approval_id: str,
    *,
    subject_hash: str,
    subject_ref: Optional[str] = None,
    subject_version_ref: Optional[str] = None,
    authority_ref: Optional[str] = None,
    policy_version: Optional[str] = None,
) -> Optional[dict]:
    with transaction(write=True) as db:
        cursor = db.execute(
            f"""
            UPDATE {table('approvals')}
            SET subject_hash = ?,
                subject_ref = COALESCE(?, subject_ref),
                subject_version_ref = COALESCE(?, subject_version_ref),
                authority_ref = COALESCE(?, authority_ref),
                policy_version = COALESCE(?, policy_version)
            WHERE approval_id = ?
            """,
            (
                subject_hash,
                subject_ref,
                subject_version_ref,
                authority_ref,
                policy_version,
                approval_id,
            ),
        )
        if cursor.rowcount != 1:
            return None
    return get_approval(approval_id)


def mark_approval_stale(approval_id: str, reason: str) -> Optional[dict]:
    with transaction(write=True) as db:
        cursor = db.execute(
            f"""
            UPDATE {table('approvals')}
            SET status = 'stale',
                stale_reason = ?,
                staled_at = ?
            WHERE approval_id = ? AND status <> 'stale'
            """,
            (reason[:500], _now(), approval_id),
        )
        if cursor.rowcount != 1:
            return get_approval(approval_id)
    return get_approval(approval_id)


def _refuse_undecidable(db, approval_id: str, *, needs_acknowledgement: bool) -> None:
    """Raise when a waiting request can't be decided as asked. Says nothing about one that is missing or already decided.

    Everything is read in one statement. PostgreSQL shows each statement what others have committed by then, so with two
    reads another reviewer's decision landing in between would look like a lapse."""
    open_only, moment = not_lapsed()
    row = db.execute(f"SELECT framing_level, CASE WHEN {open_only} THEN 1 ELSE 0 END AS can_run FROM {table('approvals')} "
                     "WHERE approval_id = ? AND status = 'pending'", (*moment, approval_id)).fetchone()
    if row is None:
        return
    if not row["can_run"]:
        raise ApprovalLapsed("The permission this asked for ran out, so it can no longer be decided. Ask for it again")
    if needs_acknowledgement and row["framing_level"] == HIGH:
        raise FramingAcknowledgementRequired(
            "this summary has high persuasive framing; the reviewer must acknowledge it before approving")


def resolve_approval(approval_id: str, reviewer: str, decision: str, *,
                      framing_acknowledged: bool = False) -> Optional[dict]:
    """The decided request, or None when it is missing or somebody else decided it first."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be 'approve' or 'reject'")
    decided_at = _now()
    with transaction(write=True) as db:
        _refuse_undecidable(db, approval_id, needs_acknowledgement=decision == "approve" and not framing_acknowledged)
        cursor = db.execute(
            f"UPDATE {table('approvals')} SET status = 'resolved', reviewer = ?, decision = ?, decided_at = ? WHERE approval_id = ? AND status = 'pending'",
            (reviewer, decision, decided_at, approval_id),
        )
        if cursor.rowcount != 1:
            return None
        row = db.execute(f"SELECT * FROM {table('approvals')} WHERE approval_id = ?", (approval_id,)).fetchone()
        return _row_to_dict(row)


def get_approvals_for_run(run_id: str) -> list:
    with transaction() as db:
        rows = db.execute(
            f"SELECT * FROM {table('approvals')} WHERE run_id = ? ORDER BY created_at DESC",
            (run_id,),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]


def list_approvals_for_subject_refs(project_id: str, subject_refs: list[str]) -> list[dict]:
    refs = [ref for ref in subject_refs if ref]
    if not refs:
        return []
    placeholders = ", ".join("?" for _ in refs)
    with transaction() as db:
        rows = db.execute(
            f"""
            SELECT * FROM {table('approvals')}
            WHERE project_id = ?
              AND subject_ref IN ({placeholders})
              AND status <> 'stale'
            ORDER BY created_at DESC
            """,
            [project_id, *refs],
        ).fetchall()
    return [_row_to_dict(row) for row in rows]
