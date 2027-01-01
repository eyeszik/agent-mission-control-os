from __future__ import annotations

import json
import os
import signal
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Optional

from services.langgraph.graph.agency.build import build_agency_workflow
from services.langgraph.graph.models import AgentRun
from services.langgraph.persistence.analytics import emit_lifecycle_event
from services.langgraph.persistence.approvals import get_approvals_for_run
from services.langgraph.persistence.events import record_event
from services.langgraph.persistence.idempotency import complete_idempotency, fail_idempotency
from services.langgraph.persistence.jobs import (
    LeaseHeartbeat as _LeaseHeartbeat,
    claim_job,
    complete_job,
    expire_stale_leases,
    fail_job,
    get_job,
    renew_job_lease,
    request_job_cancellation,
)
from services.langgraph.persistence.runs import (
    CAMPAIGN_PIPELINE,
    compare_and_set_run_status,
    create_run_record,
    get_run_record,
    update_run_status,
)
from services.langgraph.runtime.execution import (
    ANALYTICS_REPORTED_BLOCKS,
    DELIVERY_BLOCK_DETAIL,
    agency_payload,
    contract_from_metadata,
    delivery_context,
    initial_extracted_data,
    run_and_record_events,
    run_config,
    run_pin,
)

WORKER_ID = f"worker:{socket.gethostname()}:{os.getpid()}"
AGENCY_PIPELINE_NAME = CAMPAIGN_PIPELINE


def _record_run_failure(job: dict, phase: str, exc: Exception, idempotent: bool = True) -> None:
    run_id = str(job["run_id"])
    error_class = type(exc).__name__
    update_run_status(run_id, "failed", {"error": error_class})
    record_event(run_id, job["tenant_id"], job["project_id"], phase, "node_error", safe_payload={"error_class": error_class})
    emit_lifecycle_event(
        job["tenant_id"],
        job["project_id"],
        "agency_run_failed",
        {"pipeline": AGENCY_PIPELINE_NAME, "phase": phase, "error_class": error_class},
        run_id,
    )
    if idempotent:
        scope = (job["payload"] or {}).get("idempotency_scope")
        key = (job["payload"] or {}).get("idempotency_key")
        if scope and key:
            fail_idempotency(scope, key, error_class)


def _fail_exhausted_create(job: dict, exc: Exception) -> None:
    """A create job with no attempts left must not leave its run looking active."""

    record = get_run_record(str(job["run_id"]))
    if record and record["status"] == "running":
        _record_run_failure(job, "create", exc)


def _ensure_run_running(job: dict, metadata: dict) -> Optional[dict]:
    """Move the run record to 'running' (created as 'queued' at submit time), or
    revive a failed retry attempt. Returns the run record, or None if cancelled."""

    run_id = str(job["run_id"])
    record = get_run_record(run_id)
    if record is None:
        record = create_run_record(
            run_id, job["tenant_id"], job["project_id"], AGENCY_PIPELINE_NAME, "queued", metadata
        )
    status = record["status"]
    if status == "cancelled":
        return None
    if status != "running":
        if not compare_and_set_run_status(run_id, status, "running"):
            current = get_run_record(run_id)
            if current is None or current["status"] != "running":
                raise RuntimeError(f"Run {run_id} could not be moved to running")
    return get_run_record(run_id)


def _run_model_from_record(record: dict, metadata: dict) -> AgentRun:
    return AgentRun(
        id=str(record["run_id"]),
        tenant_id=record["tenant_id"],
        project_id=record["project_id"],
        status=record["status"],
        created_at=datetime.fromisoformat(record["created_at"]),
        updated_at=datetime.fromisoformat(record["updated_at"]),
        metadata=metadata,
    )


def _execute_create_job(job: dict) -> dict:
    payload = job["payload"]
    run_id = str(job["run_id"])
    run_record = _ensure_run_running(job, {"input_data": {"brief": payload["brief"]}})
    if run_record is None:
        return {"run_id": run_id, "status": "cancelled"}

    # Rebuild the graph the run was created with, and seed the same initial state the
    # inline route uses. Both come from the run's persisted metadata via the shared
    # execution core, so a background run cannot execute a different pipeline than an
    # inline one (master pins workflow topology and the delivery contract per run).
    metadata = run_record.get("metadata") or {"input_data": {"brief": payload["brief"]}}
    pin = run_pin(run_record)
    contract = contract_from_metadata(metadata)
    graph = build_agency_workflow(pin.workflow_version)
    config = run_config(run_id)
    run = _run_model_from_record(run_record, metadata)
    initial_state = {
        "run": run,
        "current_node": "start",
        "messages": [],
        "extracted_data": initial_extracted_data(pin, contract),
        "validation_status": "pending",
    }
    state = run_and_record_events(graph, initial_state, config, run)
    agency_data = agency_payload(state)
    record = update_run_status(run_id, "needs_approval", {"agency": agency_data})
    run_approvals = get_approvals_for_run(run_id)
    release_blocked = bool((agency_data.get("qa_report") or {}).get("release_blocked"))
    emit_lifecycle_event(
        job["tenant_id"],
        job["project_id"],
        "agency_run_needs_approval",
        {
            "pipeline": AGENCY_PIPELINE_NAME,
            "status": record["status"],
            "degraded": bool(agency_data.get("degraded")),
            "release_blocked": release_blocked,
        },
        run_id,
    )
    response = {
        "run_id": run_id,
        "status": record["status"],
        "pipeline": AGENCY_PIPELINE_NAME,
        "campaign_package": agency_data.get("campaign_package"),
        "qa_report": agency_data.get("qa_report"),
        "pending_approval": run_approvals[0] if run_approvals else None,
        "degraded": bool(agency_data.get("degraded")),
        "generation_provenance": agency_data.get("generation_provenance", []),
    }
    scope = payload.get("idempotency_scope")
    key = payload.get("idempotency_key")
    if scope and key:
        complete_idempotency(scope, key, response)
    return response


def _execute_resume_job(job: dict) -> dict:
    payload = job["payload"]
    run_id = str(job["run_id"])
    record = get_run_record(run_id)
    if record is None:
        raise RuntimeError(f"Run {run_id} not found for resume job")

    status = record["status"]
    if status == "completed":
        agency_data = (record.get("result") or {}).get("agency", {})
        return {"run_id": run_id, "status": "completed", "delivery": agency_data.get("delivery")}
    if status == "cancelled":
        return {"run_id": run_id, "status": "cancelled"}
    if status == "failed":
        raise RuntimeError(f"Run {run_id} is failed and cannot be resumed by a resume job")

    stored_agency = (record.get("result") or {}).get("agency", {})
    latest = (get_approvals_for_run(run_id) or [None])[0]

    scope = payload.get("idempotency_scope")
    key = payload.get("idempotency_key")

    def _complete_with(result: dict) -> dict:
        if scope and key:
            complete_idempotency(scope, key, result)
        return result

    if status == "delivering":
        # Crash recovery: a previous attempt expired its lease mid-delivery.
        # Delivery was already authorized, so continue without re-running the
        # release guards.
        pass
    else:
        from services.langgraph.agency.kernel.lifecycle import release_guard_failures

        failures = release_guard_failures(delivery_context(stored_agency, latest))
        if failures:
            blocker = failures[0]
            if blocker.code in ANALYTICS_REPORTED_BLOCKS:
                emit_lifecycle_event(
                    record["tenant_id"],
                    record["project_id"],
                    "agency_run_delivery_blocked",
                    {"pipeline": record["pipeline"], "reason": blocker.code},
                    run_id,
                )
            return _complete_with(
                {
                    "run_id": run_id,
                    "status": "needs_approval",
                    "blocked": blocker.code,
                    "detail": DELIVERY_BLOCK_DETAIL[blocker.code](latest),
                }
            )
        if not compare_and_set_run_status(run_id, "needs_approval", "delivering"):
            current = get_run_record(run_id)
            current_status = current["status"] if current else "unknown"
            if current_status == "completed":
                delivery = (current or {}).get("result", {}).get("agency", {}).get("delivery")
                return {"run_id": run_id, "status": "completed", "delivery": delivery}
            raise RuntimeError(f"Run {run_id} status race: {current_status}")

    emit_lifecycle_event(
        record["tenant_id"],
        record["project_id"],
        "agency_run_delivery_started",
        {"pipeline": record["pipeline"], "status": "delivering"},
        run_id,
    )
    try:
        pin = run_pin(record)
        graph = build_agency_workflow(pin.workflow_version)
        config = run_config(run_id)
        run = _run_model_from_record(record, record.get("metadata") or {})
        state = run_and_record_events(graph, None, config, run)
        agency_data = agency_payload(state)
        update_run_status(run_id, "completed", {"agency": agency_data})
        emit_lifecycle_event(
            record["tenant_id"],
            record["project_id"],
            "agency_run_completed",
            {"pipeline": record["pipeline"], "status": "completed"},
            run_id,
        )
        response = {"run_id": run_id, "status": "completed", "delivery": agency_data.get("delivery")}
        return _complete_with(response)
    except Exception:
        _record_run_failure(job, "delivery", Exception("delivery failed"))
        raise


def handle_job(job: dict) -> str:
    """Execute one claimed job under its lease. Returns the terminal outcome."""

    outcome = "unknown"
    from services.langgraph.persistence.jobs import default_lease_seconds

    lease_seconds = default_lease_seconds()
    heartbeat = _LeaseHeartbeat(lambda: renew_job_lease(job["job_id"], job["claim_token"]), max(5.0, lease_seconds / 3))
    try:
        # Cancellation fence: the job may have been cancelled between claim and
        # execution start; only the live lease holder may honor it.
        current = get_job(job["job_id"])
        if current is None or current["status"] != "running":
            return "skipped"
        if job["kind"] == "agency.create":
            result = _execute_create_job(current)
            outcome = "completed"
        elif job["kind"] == "agency.resume":
            result = _execute_resume_job(current)
            outcome = "completed"
        else:
            outcome = fail_job(job["job_id"], job["claim_token"], f"unsupported kind {job['kind']}")
            return outcome
        complete_job(job["job_id"], job["claim_token"], result)
        return outcome
    except Exception as exc:
        failure_outcome = fail_job(job["job_id"], job["claim_token"], f"{type(exc).__name__}: {exc}")
        if failure_outcome == "dead_letter" and job["run_id"]:
            if job["kind"] == "agency.create":
                _fail_exhausted_create(job, exc)
            emit_lifecycle_event(
                job["tenant_id"],
                job["project_id"],
                "agency_job_dead_lettered",
                {"kind": job["kind"], "run_id": str(job["run_id"]), "attempt": job.get("attempt_count")},
                str(job["run_id"]) if job.get("run_id") else None,
            )
        return failure_outcome
    finally:
        heartbeat.stop()


def poll_once(kind: Optional[str] = None) -> int:
    """Release expired leases, then execute every claimable job until the queue
    is empty or a claim race is lost. Returns the number of jobs attempted."""

    expire_stale_leases()
    attempted = 0
    while True:
        job = claim_job(kind=kind)
        if job is None:
            break
        attempted += 1
        handle_job(job)
    return attempted


def run_scheduler_once() -> dict:
    """One pass of the project scheduler: recover abandoned jobs, then deliver due ones.

    Prints one JSON line when something other than an already-blocked job was handled. Publication mode and every
    release gate still apply; running the scheduler grants no authority to publish.
    """
    from services.langgraph.persistence.project_ops import run_scheduler_tick

    tick = run_scheduler_tick(now=datetime.now(timezone.utc), worker_id=WORKER_ID)
    handled = [{"job_id": r["job_id"], "status": r["status"]} for r in tick["results"] if r["status"] != "BLOCKED"]
    if handled:
        print(json.dumps({"scheduler_tick": tick["tick_at"], "worker": WORKER_ID, "results": handled}, sort_keys=True), flush=True)
    return tick


def sweep_lapsed_once() -> list[str]:
    """Close actions whose permission ran out, so they stop counting as open work. Prints one JSON line when it closed any."""
    from services.langgraph.agency.actions.gateway import sweep_lapsed

    closed = sweep_lapsed()
    if closed:
        print(json.dumps({"expired_actions": closed, "worker": WORKER_ID}, sort_keys=True), flush=True)
    return closed


def repair_once() -> list[dict]:
    """One pass over due self-healing repairs. Does nothing unless ``AMC_REPAIR_MODE=local``, and never delivers a repair."""
    from services.langgraph.agency.engineering.repair import run_once

    results = run_once(WORKER_ID)
    if results:
        print(json.dumps({"repairs": results, "worker": WORKER_ID}, sort_keys=True), flush=True)
    return results


def run_worker_loop(poll_interval: float = 2.0, max_jobs: Optional[int] = None, *, scheduler_interval: Optional[float] = None,
                    stop: Optional[threading.Event] = None) -> None:
    """Long-running worker loop. ``scheduler_interval`` also runs the project scheduler, and closes lapsed actions, that often.

    Setting ``stop`` ends the loop after the work in hand; after abrupt
    termination, lease expiry recovery guarantees correctness."""

    stop = stop or threading.Event()
    processed, next_tick = 0, 0.0
    while not stop.is_set() and (max_jobs is None or processed < max_jobs):
        if scheduler_interval is not None and time.monotonic() >= next_tick:
            run_scheduler_once()
            sweep_lapsed_once()
            repair_once()
            next_tick = time.monotonic() + scheduler_interval
        if stop.is_set():
            break
        attempted = poll_once()
        processed += attempted
        if attempted == 0:
            stop.wait(poll_interval)


def cancel_job(job_id: str) -> bool:
    return request_job_cancellation(job_id)


def cancel_job_report(job_id: str) -> dict:
    """Request cancellation and say exactly what happened.

    ``cancelled`` from ``queued`` means no worker ever ran it. From ``running`` it means the record is cancelled
    and the lease holder's result is refused by the claim-token fence (``complete_job`` only updates a running
    job); work it already did is not undone. A terminal or unknown job is not changed.
    """
    before = get_job(job_id)
    if before is None:
        return {"job_id": job_id, "outcome": "NOT_FOUND"}
    changed = request_job_cancellation(job_id)
    after = get_job(job_id) or {}
    outcome = "CANCELLED" if changed else "NOT_CANCELLABLE"
    return {"job_id": job_id, "outcome": outcome, "status_before": before["status"],
            "status_after": after.get("status"), "completed_effects_rolled_back": False}


def _stop_on_signal() -> threading.Event:
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    return stop


def _main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="AMC durable execution worker")
    parser.add_argument("--once", action="store_true", help="drain the queue then exit")
    parser.add_argument("--max-jobs", type=int, default=None)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--scheduler", action="store_true",
                        help="also run the project scheduler (scheduled_jobs): recover abandoned jobs and deliver due ones; "
                             "and close actions whose permission ran out")
    parser.add_argument("--scheduler-interval", type=float, default=30.0, help="seconds between scheduler passes")
    parser.add_argument("--cancel", metavar="JOB_ID", help="cancel one queued or running job, print the outcome and exit")
    args = parser.parse_args(argv)
    if args.cancel:
        report = cancel_job_report(args.cancel)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["outcome"] == "CANCELLED" else 1
    if args.once:
        print(f"drained {poll_once()} jobs")
        if args.scheduler:
            print(f"scheduler processed {run_scheduler_once()['processed']} jobs")
            print(f"closed {len(sweep_lapsed_once())} lapsed actions")
            repair_once()
    else:
        run_worker_loop(poll_interval=args.poll_interval, max_jobs=args.max_jobs, stop=_stop_on_signal(),
                        scheduler_interval=args.scheduler_interval if args.scheduler else None)
        print("worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
