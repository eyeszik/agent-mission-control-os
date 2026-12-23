"""Taking a published post down again.

The request commits ``WITHDRAWING`` together with one ``WITHDRAW`` job, before any provider is asked. That job runs
through the same scheduler, claim, outbox and recovery as a publication. Only a read-back decides the outcome:

- no longer found: ``WITHDRAWN``;
- still found: back to ``VERIFIED`` with ``WITHDRAWAL_STILL_PUBLIC``, whatever ``remove`` returned;
- cannot tell: ``WITHDRAWAL_UNCERTAIN`` and a recovery case. Later ticks read back again, up to ``MAX_CLAIMS``.

After an interruption the post is looked up first, and removed again only if it is still there. An incident freeze
does not stop a withdrawal: it stops things from going out.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from services.langgraph.agency.project_os.models import ContentItem, PublicationAttempt, PublishedPost, ScheduledJob
from services.langgraph.agency.project_os.publishing import DryRunProvider, PublicationBlocked, PublicationProvider, next_state, resolve_provider
from services.langgraph.agency.project_os.vocabulary import ActivityType, ProviderMode, PublicationState
from services.langgraph.persistence import scheduled_claims as claims
from services.langgraph.persistence.database import json_param, table, transaction
from services.langgraph.persistence.project_ops import (
    _attempt,
    _insert_job,
    _job,
    _now,
    _run_job,
    _send_through_outbox,
    _set_job,
    _write_attempt,
    _write_receipt,
    get_content_item,
    list_content_items,
    list_jobs,
    list_publication_attempts,
    utc_iso,
)
from services.langgraph.persistence.projects import ProjectConflictError, ProjectNotFoundError, _append_event
from services.langgraph.persistence.publication_sandbox import SandboxLedger

TOPIC = "publication.withdraw"
STILL_PUBLIC = "WITHDRAWAL_STILL_PUBLIC"
GONE, PUBLIC, UNKNOWN = "GONE", "PUBLIC", "UNKNOWN"
_STARTABLE = {"VERIFIED", "WITHDRAWAL_UNCERTAIN"}
_SENT_STATES = {"VERIFIED", "WITHDRAWING", "WITHDRAWAL_UNCERTAIN", "WITHDRAWN", "UNCERTAIN"}


# --------------------------------------------------------------------------
# What can be withdrawn
# --------------------------------------------------------------------------


def _provider(attempt: PublicationAttempt, channel: str) -> PublicationProvider:
    """The provider that sent it. A dry run is always in the sandbox; a live post needs that same live provider."""
    if attempt.mode is ProviderMode.DRY_RUN:
        return DryRunProvider(ledger=SandboxLedger(attempt.tenant_id))
    provider = resolve_provider(channel, read_only=True)
    if provider.mode is not attempt.mode or provider.name != attempt.provider:
        raise PublicationBlocked("the provider that published this post is not available")
    return provider


def _state_block(attempt: PublicationAttempt) -> Optional[str]:
    state = attempt.state.value
    if state in _STARTABLE:
        return None if attempt.external_ref else "NO_EXTERNAL_REF"
    return {"WITHDRAWING": "WITHDRAWAL_IN_PROGRESS", "WITHDRAWN": "ALREADY_WITHDRAWN", "UNCERTAIN": "OUTCOME_UNKNOWN"}.get(state, "NOT_PUBLISHED")


def withdrawal_block(attempt: PublicationAttempt, channel: str) -> Optional[str]:
    """Why this post cannot be withdrawn from here, or None. Shown before anyone confirms."""
    blocked = _state_block(attempt)
    if blocked:
        return blocked
    try:
        provider = _provider(attempt, channel)
    except PublicationBlocked:
        return "PROVIDER_UNAVAILABLE"
    return None if getattr(provider, "can_remove", False) else "REMOVAL_NOT_SUPPORTED"


def published_posts(project_id: str) -> list[PublishedPost]:
    """What this project sent, newest first. ``public`` says whether people can still see it."""
    items = {item.content_item_id: item for item in list_content_items(project_id)}
    jobs = list_jobs(project_id)
    channels = {job.job_id: str(job.payload.get("channel") or "") for job in jobs}
    running = {job.payload.get("attempt_id") for job in jobs if job.job_kind.value == "WITHDRAW" and job.status.value in {"PENDING", "ENQUEUED"}}
    posts = []
    for attempt in list_publication_attempts(project_id):
        item = items.get(attempt.content_item_id)
        if item is None or attempt.state.value not in _SENT_STATES:
            continue
        channel = channels.get(attempt.job_id or "") or item.channel
        posts.append(PublishedPost(
            attempt_id=attempt.attempt_id, content_item_id=item.content_item_id, title=item.title, channel=channel, mode=attempt.mode,
            state=attempt.state, public=attempt.mode is ProviderMode.LIVE and attempt.state is not PublicationState.WITHDRAWN,
            error=attempt.error, updated_at=attempt.updated_at,
            withdraw_block="WITHDRAWAL_IN_PROGRESS" if attempt.attempt_id in running else withdrawal_block(attempt, channel),
        ))
    return posts[::-1]


# --------------------------------------------------------------------------
# The request
# --------------------------------------------------------------------------


def _find(db: Any, attempt_id: str) -> Optional[PublicationAttempt]:
    row = db.execute(f"SELECT * FROM {table('publication_attempts')} WHERE attempt_id = ?", (attempt_id,)).fetchone()
    return None if row is None else _attempt(row)


def _find_job(db: Any, job_id: Optional[str]) -> Optional[ScheduledJob]:
    row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
    return None if row is None else _job(row)


def _reload(attempt_id: str) -> PublicationAttempt:
    with transaction() as db:
        found = _find(db, attempt_id)
    if found is None:
        raise ProjectNotFoundError("publication not found in project")
    return found


def _open_job(db: Any, attempt: PublicationAttempt, sent_by: ScheduledJob, channel: str, *, actor: str, reason: str) -> ScheduledJob:
    """One job per accepted request; the attempt row is locked by the caller, so the count cannot race."""
    prefix = f"withdraw:{attempt.attempt_id}:"
    earlier = db.execute(f"SELECT COUNT(*) AS n FROM {table('scheduled_jobs')} WHERE job_kind = 'WITHDRAW' AND idempotency_key LIKE ?",
                         (f"{prefix}%",)).fetchone()
    job_id = _insert_job(
        db, tenant_id=attempt.tenant_id, project_id=attempt.project_id, kind="WITHDRAW", due_at=utc_iso(datetime.now(timezone.utc)),
        idempotency_key=f"{prefix}{int(earlier['n']) + 1}", content_item_id=attempt.content_item_id, slot_id=None,
        payload={"attempt_id": attempt.attempt_id, "version": sent_by.payload.get("version"), "channel": channel, "sent_as": sent_by.job_kind.value,
                 "requested_by": actor, "reason": reason, "look_first": attempt.state is PublicationState.WITHDRAWAL_UNCERTAIN},
    )
    job = _find_job(db, job_id)
    assert job is not None
    return job


def _begin(attempt: PublicationAttempt, channel: str, *, actor: str, reason: str) -> ScheduledJob:
    """Commit the intent. Of two simultaneous requests only one finds the state it expects."""
    with transaction(write=True) as db:
        started = db.execute(
            f"UPDATE {table('publication_attempts')} SET state = ?, error = NULL, updated_at = ? WHERE attempt_id = ? AND state = ? "
            f"AND NOT EXISTS (SELECT 1 FROM {table('scheduled_jobs')} WHERE job_kind = 'WITHDRAW' AND status IN ('PENDING','ENQUEUED') "
            f"AND idempotency_key LIKE ?)",
            (next_state(attempt.state, "WITHDRAWING").value, _now(), attempt.attempt_id, attempt.state.value, f"withdraw:{attempt.attempt_id}:%"),
        )
        if started.rowcount != 1:
            raise ProjectConflictError("a withdrawal of this post is already running")
        sent_by = _find_job(db, attempt.job_id)
        if sent_by is None:
            raise ProjectConflictError("the job that sent this post is missing")
        job = _open_job(db, attempt, sent_by, channel, actor=actor, reason=reason)
        _event(db, attempt, job, ActivityType.WORK_STARTED, actor=actor, withdrawal="REQUESTED", reason=reason)
    return job


def request_withdrawal(*, project_id: str, attempt_id: str, actor: str, reason: str, expected_state: str) -> PublicationAttempt:
    """Take one post down. The caller has already been authorized for the project and the role."""
    with transaction() as db:
        attempt = _find(db, attempt_id)
        sent_by = _find_job(db, attempt.job_id) if attempt else None
    if attempt is None or attempt.project_id != project_id:
        raise ProjectNotFoundError("publication not found in project")
    if attempt.state.value != expected_state:
        raise ProjectConflictError(f"this post changed since you loaded it (now {attempt.state.value})")
    item = get_content_item(attempt.content_item_id)
    channel = str((sent_by.payload.get("channel") if sent_by else None) or (item.channel if item else ""))
    blocked = withdrawal_block(attempt, channel)
    if blocked:
        raise ProjectConflictError(f"this post cannot be withdrawn: {blocked}")
    job = _begin(attempt, channel, actor=actor, reason=reason)
    # From here the scheduler finishes it if this process does not.
    _run_job(lambda: run_withdrawal(job, worker_id="api:withdraw"), job)
    return _reload(attempt_id)


# --------------------------------------------------------------------------
# The work
# --------------------------------------------------------------------------


def run_withdrawal(job: ScheduledJob, *, worker_id: str) -> dict[str, Any]:
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status="ENQUEUED", from_statuses=("PENDING",), outbox_message_id=f"outbox-{job.job_id}",
                        attempt_delta=1, token=job.attempts):
            return {"job_id": job.job_id, "status": "ALREADY_CLAIMED"}
    return _dispatch(job, claims.Claim(job.job_id, job.attempts + 1), worker_id=worker_id)


def recover_withdrawal(job: ScheduledJob, *, worker_id: str) -> dict[str, Any]:
    claim = claims.reclaim(job.job_id, attempts=job.attempts, updated_at=job.updated_at)
    if claim is None:
        return {"job_id": job.job_id, "status": "ALREADY_CLAIMED"}
    found = _reload(job.payload["attempt_id"]).state
    if job.attempts >= claims.MAX_CLAIMS and found in {PublicationState.WITHDRAWING, PublicationState.WITHDRAWAL_UNCERTAIN}:
        return {**_give_up(job, claim), "recovered_from": found.value}
    return {**_dispatch(job, claim, worker_id=worker_id), "recovered_from": found.value}


def _dispatch(job: ScheduledJob, claim: claims.Claim, *, worker_id: str) -> dict[str, Any]:
    item = get_content_item(job.content_item_id or "")
    if item is None:
        raise ProjectNotFoundError("content item not found in project")
    _send_through_outbox(job, item, claim, topic=TOPIC, worker_id=worker_id, handler=lambda: execute_withdrawal(job, item, claim))
    return _settle(job, claim)


def execute_withdrawal(job: ScheduledJob, item: ContentItem, claim: claims.Claim) -> str:
    """The outbox handler. A post that already has its answer is not touched again."""
    attempt = _reload(job.payload["attempt_id"])
    if attempt.state in {PublicationState.WITHDRAWING, PublicationState.WITHDRAWAL_UNCERTAIN}:
        look_first = claim.token > 1 or bool(job.payload.get("look_first"))
        seen, detail = _take_down(attempt, str(job.payload["channel"]), claim, look_first=look_first)
        _record(attempt, job, item, claim, seen, detail)
        attempt = _reload(attempt.attempt_id)
    if attempt.state is not PublicationState.WITHDRAWN:
        raise RuntimeError(attempt.error or "WITHDRAWAL_NOT_CONFIRMED")
    return attempt.attempt_id


def _look(provider: PublicationProvider, attempt: PublicationAttempt) -> tuple[str, dict[str, Any]]:
    try:
        observed = provider.verify(idempotency_key=attempt.idempotency_key)
    except Exception as exc:  # noqa: BLE001 - any fault here means nobody knows; the type is recorded
        return UNKNOWN, {"readback_error": type(exc).__name__}
    return (GONE, {}) if observed is None else (PUBLIC, {"found": observed.external_ref})


def _take_down(attempt: PublicationAttempt, channel: str, claim: claims.Claim, *, look_first: bool) -> tuple[str, dict[str, Any]]:
    """Ask for removal at most once per claim, then read back. What ``remove`` returned is kept but decides nothing."""
    try:
        provider = _provider(attempt, channel)
    except PublicationBlocked:
        return UNKNOWN, {"readback_error": "PROVIDER_UNAVAILABLE"}
    if look_first:
        seen, detail = _look(provider, attempt)
        if seen != PUBLIC:
            return seen, {**detail, "remove_called": False}
    with transaction(write=True) as db:
        claims.hold_claim(db, claim)  # a worker that was replaced must not reach the call
    try:
        returned: Any = bool(provider.remove(attempt.external_ref or ""))
    except Exception as exc:  # noqa: BLE001 - the read-back below decides what happened; the type is recorded
        returned = type(exc).__name__
    seen, detail = _look(provider, attempt)
    return seen, {**detail, "remove_called": True, "remove_returned": returned}


_OUTCOME = {
    GONE: (PublicationState.WITHDRAWN, None, ActivityType.WITHDRAWN),
    PUBLIC: (PublicationState.VERIFIED, STILL_PUBLIC, ActivityType.FAILED),
    UNKNOWN: (PublicationState.WITHDRAWAL_UNCERTAIN, "WITHDRAWAL_OUTCOME_UNKNOWN", ActivityType.RECOVERING),
}


def _record(attempt: PublicationAttempt, job: ScheduledJob, item: ContentItem, claim: claims.Claim, seen: str, detail: Mapping[str, Any]) -> None:
    """Commit the answer whole: fence, state, receipt, item, refresh jobs and event."""
    state, error, event = _OUTCOME[seen]
    with transaction(write=True) as db:
        claims.hold_claim(db, claim)
        _write_attempt(db, attempt.attempt_id, state, error=error)
        _write_receipt(db, attempt, "withdrawal", {
            "job_id": job.job_id, "requested_by": job.payload.get("requested_by"), "reason": job.payload.get("reason"),
            "observation_method": "provider.verify(idempotency_key)", "observed": seen, "matches": seen == GONE, **detail,
        })
        if seen == GONE and attempt.mode is ProviderMode.LIVE and job.payload.get("sent_as") == "PUBLISH":
            _retire(db, attempt, item)
        _event(db, attempt, job, event, actor="system:publisher", withdrawal=state.value, dry_run=attempt.mode is ProviderMode.DRY_RUN)
    _recovery_case(attempt, job, seen)


def _retire(db: Any, attempt: PublicationAttempt, item: ContentItem) -> None:
    """The item is no longer out. REFRESH_DUE is the existing state whose only ways on are rework or the archive."""
    db.execute(
        f"UPDATE {table('content_items')} SET state = 'REFRESH_DUE', updated_at = ? WHERE content_item_id = ? AND state IN ('VERIFIED','MEASURED')",
        (_now(), item.content_item_id),
    )
    db.execute(
        f"UPDATE {table('scheduled_jobs')} SET status = 'CANCELLED', block_reasons = ?, updated_at = ? "
        f"WHERE content_item_id = ? AND job_kind = 'REFRESH' AND status IN ('PENDING','BLOCKED')",
        (json_param(["POST_WITHDRAWN"]), _now(), item.content_item_id),
    )


def _event(db: Any, attempt: PublicationAttempt, job: ScheduledJob, kind: ActivityType, *, actor: str, **payload: Any) -> None:
    _append_event(db, tenant_id=attempt.tenant_id, project_id=attempt.project_id, event_type=kind, actor=actor,
                  subject_ref=f"content:{attempt.content_item_id}:v{job.payload.get('version')}",
                  payload={"attempt_id": attempt.attempt_id, "job_id": job.job_id, **payload})


def _recovery_case(attempt: PublicationAttempt, job: ScheduledJob, seen: str) -> None:
    """Open while nobody can tell; closed by the read-back that settles it."""
    from services.langgraph.agency.reliability.models import RecoveryStatus
    from services.langgraph.app.runtime_support import trust_kernel

    kernel = trust_kernel()
    scope = {"tenant_id": attempt.tenant_id, "project_id": attempt.project_id}
    kernel.bind_project(**scope)
    if seen == UNKNOWN:
        kernel.open_recovery_case(**scope, operation_id=job.job_id, reason="AMBIGUOUS_EXTERNAL_RESULT", idempotency_key=job.idempotency_key)
        return
    prefix = f"withdraw:{attempt.attempt_id}:"
    for case in list(kernel.store.state.recovery.values()):
        if case.status == RecoveryStatus.OPEN and (case.idempotency_key or "").startswith(prefix):
            kernel.resolve_recovery(**scope, recovery_id=case.recovery_id, status=RecoveryStatus.RECONCILED, evidence_refs=(attempt.attempt_id,))


def _settle(job: ScheduledJob, claim: claims.Claim) -> dict[str, Any]:
    """Close the job once the answer is known; otherwise leave it for a later read-back."""
    attempt = _reload(job.payload["attempt_id"])
    if attempt.state in {PublicationState.WITHDRAWING, PublicationState.WITHDRAWAL_UNCERTAIN}:
        if claim.token >= claims.MAX_CLAIMS:
            return _give_up(job, claim)
        status, reasons = "ENQUEUED", [f"RETRY_PENDING:{attempt.state.value}"]
    else:
        gone = attempt.state is PublicationState.WITHDRAWN
        status, reasons = ("DELIVERED", []) if gone else ("FAILED", [attempt.error or STILL_PUBLIC])
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status=status, from_statuses=("ENQUEUED",), reasons=reasons, token=claim.token):
            return {"job_id": job.job_id, "status": "CLAIM_LOST"}
    return {"job_id": job.job_id, "status": attempt.state.value, "attempt_id": attempt.attempt_id}


def _give_up(job: ScheduledJob, claim: claims.Claim) -> dict[str, Any]:
    """No automatic tries left. The post stays unknown until a person asks again, which looks it up first."""
    attempt = _reload(job.payload["attempt_id"])
    state, error, _ = _OUTCOME[UNKNOWN]
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status="FAILED", from_statuses=("ENQUEUED",), reasons=[f"RETRIES_EXHAUSTED:{state.value}"], token=claim.token):
            return {"job_id": job.job_id, "status": "CLAIM_LOST"}
        _write_attempt(db, attempt.attempt_id, state, error=error)
        _event(db, attempt, job, ActivityType.FAILED, actor="system:scheduler", withdrawal=state.value, reason="RETRIES_EXHAUSTED")
    _recovery_case(attempt, job, UNKNOWN)
    return {"job_id": job.job_id, "status": state.value, "attempt_id": attempt.attempt_id}
