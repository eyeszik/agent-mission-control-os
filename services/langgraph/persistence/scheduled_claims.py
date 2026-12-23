"""Leases, fencing and recovery decisions for claimed ``scheduled_jobs`` rows.

A claimed job is ``ENQUEUED``. Two existing columns make that claim a lease, so no table is added:

- ``attempts`` goes up with every claim, so its value is the fencing token;
- ``updated_at`` is the lease clock: every write made under the claim renews it, and so does the heartbeat.

``hold_claim`` updates the job row first in each write transaction. That checks the token, renews the lease and
locks the row, so a worker that was replaced can neither record progress nor reach the point of sending.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional

from services.langgraph.persistence.database import json_param, table, transaction
from services.langgraph.persistence.jobs import LeaseHeartbeat, default_lease_seconds

logger = logging.getLogger(__name__)

MAX_CLAIMS = 3
RETRY_BACKOFF_S = (30, 120)
HEARTBEAT_SECONDS: Optional[float] = None  # None: a third of the lease

NOT_STARTED = "NOT_STARTED"
INTERRUPTED_BEFORE_COMMIT = "INTERRUPTED_BEFORE_COMMIT"
EFFECT_UNCERTAIN = "EFFECT_UNCERTAIN"
COMMITTED_WITHOUT_RECEIPT = "COMMITTED_WITHOUT_RECEIPT"
VERIFIED = "VERIFIED"
FAILED = "FAILED"

_PHASES = {
    None: NOT_STARTED,
    "SPEC": INTERRUPTED_BEFORE_COMMIT, "VALIDATED": INTERRUPTED_BEFORE_COMMIT,
    "AUTHORIZED": INTERRUPTED_BEFORE_COMMIT, "APPROVED": INTERRUPTED_BEFORE_COMMIT,
    "EXECUTING": EFFECT_UNCERTAIN, "UNCERTAIN": EFFECT_UNCERTAIN,
    "READBACK": COMMITTED_WITHOUT_RECEIPT, "RECONCILED": COMMITTED_WITHOUT_RECEIPT,
    "VERIFIED": VERIFIED, "WITHDRAWING": VERIFIED, "WITHDRAWN": VERIFIED, "WITHDRAWAL_UNCERTAIN": VERIFIED,
    "FAILED": FAILED, "BLOCKED": FAILED,
}
UNSENT = frozenset({NOT_STARTED, INTERRUPTED_BEFORE_COMMIT})
MAYBE_SENT = frozenset({EFFECT_UNCERTAIN, COMMITTED_WITHOUT_RECEIPT})


class ClaimLost(RuntimeError):
    """Another worker holds this job now; nothing more may be written or sent under the old claim."""


@dataclass(frozen=True, slots=True)
class Claim:
    job_id: str
    token: int


def delivery_phase(attempt_state: Optional[str]) -> str:
    """What the stored attempt proves about the external effect."""
    return _PHASES[attempt_state]


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hold_claim(db: Any, claim: Claim) -> None:
    cursor = db.execute(
        f"UPDATE {table('scheduled_jobs')} SET updated_at = ? WHERE job_id = ? AND status = 'ENQUEUED' AND attempts = ?",
        (_iso_now(), claim.job_id, claim.token),
    )
    if cursor.rowcount != 1:
        raise ClaimLost("the job was claimed by another worker")


def _renew(claim: Claim) -> None:
    try:
        with transaction(write=True) as db:
            hold_claim(db, claim)
    except ClaimLost:
        logger.warning("scheduled job %s: lease renewal refused, the claim is no longer held", claim.job_id)


@contextmanager
def heartbeat(claim: Claim) -> Iterator[None]:
    """Keep the lease while a long provider call runs."""
    beat = LeaseHeartbeat(lambda: _renew(claim), HEARTBEAT_SECONDS or max(5.0, default_lease_seconds() / 3))
    try:
        yield
    finally:
        beat.stop()


def is_abandoned(*, updated_at: str, attempts: int, released: bool, at: Optional[datetime] = None) -> bool:
    """A released job waits out its backoff; a claimed one must outlive its lease."""
    wait = RETRY_BACKOFF_S[min(max(attempts, 1), len(RETRY_BACKOFF_S)) - 1] if released else default_lease_seconds()
    last = datetime.fromisoformat(updated_at)
    last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
    return last + timedelta(seconds=wait) <= (at or datetime.now(timezone.utc))


def reclaim(job_id: str, *, attempts: int, updated_at: str) -> Optional[Claim]:
    """Take over an abandoned job. Pinned to the row that was read, so a late heartbeat or a second worker wins."""
    with transaction(write=True) as db:
        cursor = db.execute(
            f"UPDATE {table('scheduled_jobs')} SET attempts = attempts + 1, block_reasons = ?, updated_at = ? "
            f"WHERE job_id = ? AND status = 'ENQUEUED' AND attempts = ? AND updated_at = ?",
            (json_param([]), _iso_now(), job_id, attempts, updated_at),
        )
        return Claim(job_id, attempts + 1) if cursor.rowcount == 1 else None
