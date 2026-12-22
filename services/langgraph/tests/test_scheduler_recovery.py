"""A10: the one scheduler survives a worker dying at any commit boundary.

A crash is a ``BaseException`` at a named boundary (nothing in the pipeline may catch it, as with a killed
process); two tests kill real processes. No real provider exists: live behaviour uses the reviewed-provider
stand-in from the calendar tests, whose ledger outlives the "worker" as a remote system's would.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os import publishing
from services.langgraph.agency.reliability import ProductionTrustKernel
from services.langgraph.app.runtime_support import trust_kernel
from services.langgraph.persistence import project_ops, scheduled_claims
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.runtime import worker
from services.langgraph.tests.test_project_content_calendar import _FakeLive, _live, _scheduled

ROOT = Path(__file__).resolve().parents[3]


class Crash(BaseException):
    """The worker process is gone."""


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    monkeypatch.setattr(publishing._DRY_RUN, "ledger", {})


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _due(monkeypatch) -> tuple[str, dict]:
    pid = new_project()["project_id"]
    return pid, _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))


def _tick(pid: str, name: str = "w2") -> list[dict]:
    return run_scheduler_tick(now=_now(), worker_id=name, project_id=pid)["results"]


def _job(pid: str) -> dict:
    return client.get(f"/projects/{pid}/calendar").json()["jobs"][0]


def _attempts(pid: str) -> list[dict]:
    return client.get(f"/projects/{pid}/publications").json()["attempts"]


def _item_state(pid: str) -> str:
    return client.get(f"/projects/{pid}/content/items").json()["items"][0]["state"]


def _age(pid: str, seconds: int = 7200) -> None:
    """Let the lease run out without waiting for it."""
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('scheduled_jobs')} SET updated_at = ? WHERE project_id = ?",
                   ((_now() - timedelta(seconds=seconds)).isoformat(), pid))


def _crash(*_args, **_kwargs):
    raise Crash


def _die_in_tick(monkeypatch, pid: str, patch) -> None:
    with monkeypatch.context() as patched:
        patch(patched)
        with pytest.raises(Crash):
            _tick(pid, "w1")
    assert _job(pid)["status"] == "ENQUEUED", "the crash left the job claimed"


def _crash_on_delivered(patched) -> None:
    real = project_ops._set_job

    def dying(db, job_id, *, status, **kwargs):
        return _crash() if status == "DELIVERED" else real(db, job_id, status=status, **kwargs)

    patched.setattr(project_ops, "_set_job", dying)


class _DiesInPublish(_FakeLive):
    def publish(self, prepared, *, idempotency_key):
        super().publish(prepared, idempotency_key=idempotency_key) if self.lands else setattr(self, "publish_calls", self.publish_calls + 1)
        raise Crash


# -- every material boundary, against a provider that remembers ---------------


@pytest.mark.parametrize("boundary, phase, patch", [
    ("claimed, not enqueued", "NOT_STARTED", lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash)),
    ("attempt written, not sent", "INTERRUPTED_BEFORE_COMMIT", lambda p: p.setattr(_FakeLive, "validate", _crash)),
    ("sent, not read back", "COMMITTED_WITHOUT_RECEIPT", lambda p: p.setattr(_FakeLive, "verify", _crash)),
    ("verified, outbox open", "VERIFIED", lambda p: p.setattr(ProductionTrustKernel, "mark_outbox_delivered", _crash)),
    ("outbox closed, job open", "VERIFIED", _crash_on_delivered),
])
def test_a_restart_finishes_the_work_and_publishes_once(monkeypatch, boundary, phase, patch):
    pid, _ = _due(monkeypatch)
    provider = _FakeLive()
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, patch)
    _age(pid)
    result = _tick(pid)[0]
    assert (result["status"] in {"DELIVERED", "ALREADY_DELIVERED"}, result["recovered_from"]) == (True, phase), boundary
    assert provider.publish_calls == 1 and len(_attempts(pid)) == 1
    assert (_job(pid)["status"], _attempts(pid)[0]["state"], _item_state(pid)) == ("DELIVERED", "VERIFIED", "VERIFIED")
    assert _tick(pid) == [], "finished work is not picked up again"


def test_a_call_that_landed_before_the_crash_is_adopted_by_read_back(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _DiesInPublish()
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, lambda p: None)
    _age(pid)
    result = _tick(pid)[0]
    assert (result["status"], result["recovered_from"], provider.publish_calls) == ("DELIVERED", "EFFECT_UNCERTAIN", 1)
    kinds = [r["kind"] for r in _attempts(pid)[0]["receipts"]]
    assert kinds == ["dispatch_permit", "observation"], "no execution receipt is invented for a call nobody saw return"


def test_a_call_that_never_landed_is_failed_not_resent(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _DiesInPublish(lands=False)
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, lambda p: None)
    _age(pid)
    assert _tick(pid)[0]["status"] == "FAILED"
    assert (provider.publish_calls, _attempts(pid)[0]["error"], _item_state(pid)) == (1, "READBACK_NOT_FOUND", "SCHEDULED")


def test_a_failed_attempt_is_never_published_again_on_recovery(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _FakeLive(uncertain=True, lands=False)
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "mark_outbox_failed", _crash))
    _age(pid)
    assert _tick(pid)[0]["status"] == "FAILED" and provider.publish_calls == 1


def test_a_dry_run_resumes_after_its_in_memory_ledger_is_gone(monkeypatch):
    pid, _ = _due(monkeypatch)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(publishing.DryRunProvider, "verify", _crash))
    publishing._DRY_RUN.ledger.clear()
    _age(pid)
    assert _tick(pid)[0]["status"] == "DELIVERED"
    assert len(_attempts(pid)) == 1 and _attempts(pid)[0]["state"] == "VERIFIED"


# -- leases and fencing --------------------------------------------------------


def test_work_under_a_live_lease_is_left_alone(monkeypatch):
    pid, _ = _due(monkeypatch)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash))
    _age(pid, 120)
    assert _tick(pid) == [] and _job(pid)["status"] == "ENQUEUED"


def test_a_worker_that_lost_its_lease_cannot_send_or_overwrite(monkeypatch):
    """The first worker stalls before sending; the second takes over and finishes; the first wakes up."""
    pid, _ = _due(monkeypatch)
    provider, seen = _FakeLive(), []
    _live(monkeypatch, provider)

    def stall_then_validate(prepared):
        if not seen:
            seen.append("stalled")
            _age(pid)
            seen.append(_tick(pid, "w2")[0]["status"])
        return []

    provider.validate = stall_then_validate
    assert _tick(pid, "w1")[0]["status"] == "CLAIM_LOST"
    assert (seen[1], provider.publish_calls, _job(pid)["status"]) == ("DELIVERED", 1, "DELIVERED")
    assert _attempts(pid)[0]["state"] == "VERIFIED"
    message = trust_kernel().store.state.outbox[_job(pid)["outbox_message_id"]]
    assert message.status.value == "DELIVERED", "the late worker's failure does not reopen the message"


def test_only_one_of_several_workers_recovers_a_job(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _FakeLive()
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash))
    _age(pid)
    outcomes: list[dict] = []
    threads = [threading.Thread(target=lambda n=n: outcomes.extend(_tick(pid, f"w{n}"))) for n in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert [o["status"] for o in outcomes].count("DELIVERED") == 1 and provider.publish_calls == 1


def test_a_takeover_is_pinned_to_the_row_that_was_read(monkeypatch):
    """Two workers that read the same abandoned row, or one that read it before a late heartbeat: one wins."""
    pid, _ = _due(monkeypatch)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash))
    read = _job(pid)
    seen = {"attempts": read["attempts"], "updated_at": read["updated_at"]}
    _age(pid, 60)
    assert scheduled_claims.reclaim(read["job_id"], **seen) is None, "the row moved after it was read"
    seen["updated_at"] = _job(pid)["updated_at"]
    first = scheduled_claims.reclaim(read["job_id"], **seen)
    assert first == scheduled_claims.Claim(read["job_id"], read["attempts"] + 1)
    assert scheduled_claims.reclaim(read["job_id"], **seen) is None


def test_a_long_provider_call_keeps_its_lease(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider, during = _FakeLive(), []
    _live(monkeypatch, provider)
    monkeypatch.setattr(scheduled_claims, "HEARTBEAT_SECONDS", 0.05)
    publish = provider.publish

    def slow(prepared, *, idempotency_key):
        _age(pid)
        time.sleep(0.6)
        during.extend(_tick(pid, "w2"))
        return publish(prepared, idempotency_key=idempotency_key)

    provider.publish = slow
    assert _tick(pid, "w1")[0]["status"] == "DELIVERED" and during == []


# -- retries, backoff and giving up ---------------------------------------------


def _unreachable(**_kwargs):
    raise ConnectionError("read-back endpoint down")


def test_an_unreadable_outcome_is_retried_with_backoff_by_reading_only(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _FakeLive()
    _live(monkeypatch, provider)
    with monkeypatch.context() as patched:
        patched.setattr(provider, "verify", _unreachable, raising=False)
        assert _tick(pid)[0]["status"] == "RETRY_PENDING"
    assert _job(pid)["block_reasons"] == ["RETRY_PENDING:COMMITTED_WITHOUT_RECEIPT"]
    assert _tick(pid) == [], "backoff has not passed"
    _age(pid, 35)
    assert _tick(pid)[0]["status"] == "DELIVERED" and provider.publish_calls == 1


def test_an_outcome_that_stays_unknown_ends_with_a_recovery_case(monkeypatch):
    pid, _ = _due(monkeypatch)
    provider = _FakeLive()
    provider.verify = _unreachable
    _live(monkeypatch, provider)
    statuses = []
    for _ in range(4):
        statuses += [r["status"] for r in _tick(pid)]
        if _job(pid)["status"] == "ENQUEUED":
            _age(pid)
    assert statuses == ["RETRY_PENDING", "RETRY_PENDING", "FAILED"] and provider.publish_calls == 1
    assert _job(pid)["block_reasons"] == ["RETRIES_EXHAUSTED:COMMITTED_WITHOUT_RECEIPT"]
    assert _attempts(pid)[0]["state"] == "READBACK", "the record does not claim an outcome nobody observed"
    cases = [c for c in trust_kernel().store.state.recovery.values() if c.project_id == pid]
    assert [(c.reason, c.status.value) for c in cases] == [("AMBIGUOUS_EXTERNAL_RESULT", "OPEN")]


def test_a_worker_that_keeps_dying_stops_being_retried(monkeypatch):
    pid, _ = _due(monkeypatch)
    for _ in range(3):
        _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash))
        _age(pid)
    assert _tick(pid)[0]["status"] == "FAILED"
    assert _job(pid)["block_reasons"] == ["RETRIES_EXHAUSTED:NOT_STARTED"] and _attempts(pid) == []


@pytest.mark.parametrize("lands, method, final", [(True, "mark_outbox_delivered", "DELIVERED"), (False, "mark_outbox_failed", "FAILED")])
def test_a_known_outcome_is_closed_however_often_the_worker_died(monkeypatch, lands, method, final):
    """The outbox allows three deliveries; closing work whose outcome is known must not need a fourth."""
    pid, _ = _due(monkeypatch)
    provider = _FakeLive(uncertain=True, lands=lands)
    _live(monkeypatch, provider)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(provider, "prepare", _crash, raising=False))
    _age(pid)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(provider, "prepare", _crash, raising=False))
    _age(pid)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, method, _crash))
    _age(pid)
    assert _tick(pid)[0]["status"] == final
    assert (_job(pid)["status"], provider.publish_calls) == (final, 1)


def test_unsent_work_must_pass_the_gates_again(monkeypatch):
    pid, _ = _due(monkeypatch)
    _die_in_tick(monkeypatch, pid, lambda p: p.setattr(ProductionTrustKernel, "enqueue_outbox", _crash))
    _age(pid)
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "disabled")
    assert _tick(pid)[0]["status"] == "BLOCKED"
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    assert _tick(pid)[0]["status"] == "DELIVERED", "blocked work resumes once the gate opens"


def test_an_uncertain_live_call_is_not_replaced_by_a_dry_run(monkeypatch):
    pid, _ = _due(monkeypatch)
    _live(monkeypatch, _DiesInPublish())
    _die_in_tick(monkeypatch, pid, lambda p: None)
    _age(pid)
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    assert _tick(pid)[0]["status"] == "RETRY_PENDING"
    assert [(a["mode"], a["state"]) for a in _attempts(pid)] == [("LIVE", "EXECUTING")]


# -- one bad or blocked job does not stop the rest -------------------------------


def test_one_broken_job_does_not_stop_the_others(monkeypatch):
    pid, bad = _due(monkeypatch)
    _scheduled(monkeypatch, pid, when=_now() - timedelta(seconds=30))
    real = project_ops._delivery_reasons

    def broken(job, item, *, now):
        if job.job_id == bad["job"]["job_id"]:
            raise ValueError("private detail")
        return real(job, item, now=now)

    monkeypatch.setattr(project_ops, "_delivery_reasons", broken)
    results = _tick(pid)
    assert [r["status"] for r in results] == ["ERROR", "DELIVERED"]
    assert results[0]["error"] == "ValueError" and "private detail" not in str(results)


def test_blocked_jobs_do_not_starve_new_work(monkeypatch):
    pid, _ = _due(monkeypatch)
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "disabled")
    assert _tick(pid)[0]["status"] == "BLOCKED"
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    fresh = _scheduled(monkeypatch, pid, when=_now() - timedelta(seconds=5))["job"]["job_id"]
    first = run_scheduler_tick(now=_now(), worker_id="w", project_id=pid, limit=1)["results"]
    assert [(r["job_id"], r["status"]) for r in first] == [(fresh, "DELIVERED")]


# -- the worker process -----------------------------------------------------------


def test_the_worker_runs_the_scheduler_only_when_asked(monkeypatch):
    pid, _ = _due(monkeypatch)
    assert worker._main(["--once"]) == 0 and _job(pid)["status"] == "PENDING"
    assert worker._main(["--once", "--scheduler"]) == 0 and _job(pid)["status"] == "DELIVERED"


def _worker(*args: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "services.langgraph.runtime.worker", *args], cwd=ROOT,
                            env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


_KILLED_AFTER_SENDING = """
import os
from services.langgraph.agency.project_os import publishing
from services.langgraph.runtime.worker import _main
publishing.DryRunProvider.verify = lambda self, **kw: os.kill(os.getpid(), 9)
_main(["--once", "--scheduler"])
"""


def test_a_killed_worker_process_is_recovered_by_a_new_one(monkeypatch):
    pid, _ = _due(monkeypatch)
    dead = subprocess.run([sys.executable, "-c", _KILLED_AFTER_SENDING], cwd=ROOT, env=dict(os.environ), timeout=120)
    assert dead.returncode == -signal.SIGKILL
    assert (_job(pid)["status"], _attempts(pid)[0]["state"]) == ("ENQUEUED", "READBACK")
    _age(pid)
    proc = _worker("--once", "--scheduler")
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, err
    assert (_job(pid)["status"], len(_attempts(pid)), _attempts(pid)[0]["state"]) == ("DELIVERED", 1, "VERIFIED"), out


def test_the_running_worker_picks_up_due_work_and_stops_cleanly_on_sigterm(monkeypatch):
    pid, _ = _due(monkeypatch)
    proc = _worker("--scheduler", "--poll-interval", "0.2", "--scheduler-interval", "0.2")
    try:
        deadline = time.monotonic() + 60
        while _job(pid)["status"] != "DELIVERED" and time.monotonic() < deadline:
            time.sleep(0.2)
        assert _job(pid)["status"] == "DELIVERED"
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0 and "stopped" in out, err
    finally:
        proc.kill()
