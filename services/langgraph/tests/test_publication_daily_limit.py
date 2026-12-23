"""The daily limit belongs to the destination account and holds however many workers run.

No real provider exists: live behaviour uses the reviewed-provider stand-in from the calendar tests.
"""

from __future__ import annotations

import dataclasses
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import partial
from uuid import uuid4

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.app.runtime_support import trust_kernel
from services.langgraph.persistence import project_ops, scheduled_claims
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests import test_project_content_calendar as calendar_tests
from services.langgraph.tests.test_project_content_calendar import LIVE_PROFILE, _FakeLive, _live, _scheduled


class Crash(BaseException):
    """The worker process is gone."""


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _due(monkeypatch) -> str:
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    return pid


def _tick(pid: str) -> dict:
    return run_scheduler_tick(now=_now(), worker_id=f"w-{pid}", project_id=pid)["results"][0]


def _account(monkeypatch, limit: int, provider: _FakeLive | None = None, destination: str | None = None) -> _FakeLive:
    """A provider and account no other test shares."""
    if provider is None:
        provider = _FakeLive()
        provider.name = f"fake-{uuid4().hex[:10]}"
    _live(monkeypatch, provider, profile=dataclasses.replace(
        LIVE_PROFILE, max_per_day=limit, destination_ref=destination or f"account:{provider.name}",
        qualification=dataclasses.replace(LIVE_PROFILE.qualification, provider=provider.name)))
    return provider


def _set_attempts(provider: _FakeLive, column: str, when: datetime) -> None:
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('publication_attempts')} SET {column} = ? WHERE provider = ? AND sent_at IS NOT NULL", (when.isoformat(), provider.name))


def _job(pid: str) -> dict:
    return client.get(f"/projects/{pid}/calendar").json()["jobs"][0]


def _race(monkeypatch, pids: list[str]) -> list[dict]:
    """Every worker passes the early check and is ready to send before any of them may continue."""
    barrier, authorize = threading.Barrier(len(pids), timeout=60), project_ops._authorize

    def together(*args, **kwargs):
        authorize(*args, **kwargs)
        barrier.wait()

    with monkeypatch.context() as patch, ThreadPoolExecutor(len(pids)) as pool:
        patch.setattr(project_ops, "_authorize", together)
        return list(pool.map(_tick, pids))


@pytest.mark.parametrize("limit", [1, 3])
def test_parallel_workers_never_exceed_the_limit(monkeypatch, limit):
    pids = [_due(monkeypatch) for _ in range(8)]
    provider = _account(monkeypatch, limit)
    waiting, sent = pids, 0
    while waiting:
        results = dict(zip(waiting, _race(monkeypatch, waiting)))
        delivered = [pid for pid in waiting if results[pid]["status"] == "DELIVERED"]
        assert len(delivered) == min(limit, len(waiting)), results
        sent += len(delivered)
        assert provider.publish_calls == sent
        waiting = [pid for pid in waiting if pid not in delivered]
        assert all(results[pid]["status"] == "BLOCKED" and results[pid]["reasons"] == [f"RATE_LIMIT_REACHED:{limit}/day"] for pid in waiting)
        _set_attempts(provider, "sent_at", _now() - timedelta(hours=25))
    assert sent == 8


def test_waiting_for_a_place_never_uses_up_a_retry(monkeypatch):
    first, second = _due(monkeypatch), _due(monkeypatch)
    provider = _account(monkeypatch, 1)
    assert _tick(first)["status"] == "DELIVERED"
    with monkeypatch.context() as patch:
        patch.setattr(project_ops, "_rate_limit_reasons", lambda *a, **k: [])
        for _ in range(scheduled_claims.MAX_CLAIMS + 2):
            assert _tick(second)["status"] == "BLOCKED"
    job = _job(second)
    kernel = trust_kernel()
    assert job["attempts"] == 0 and kernel.store.state.outbox[f"outbox-{job['job_id']}"].attempts == 0
    assert not [case for case in kernel.store.state.recovery.values() if case.operation_id == job["job_id"]]
    assert client.get(f"/projects/{second}/content/items").json()["items"][0]["state"] == "SCHEDULED"
    _set_attempts(provider, "sent_at", _now() - timedelta(hours=25))
    assert _tick(second)["status"] == "DELIVERED" and provider.publish_calls == 2


def test_the_window_runs_from_the_send_not_from_the_attempt(monkeypatch):
    first, second = _due(monkeypatch), _due(monkeypatch)
    provider = _account(monkeypatch, 1)
    _tick(first)
    _set_attempts(provider, "created_at", _now() - timedelta(days=3))
    assert _tick(second)["reasons"] == ["RATE_LIMIT_REACHED:1/day"]


def test_a_worker_that_dies_while_sending_keeps_its_place(monkeypatch):
    first, second = _due(monkeypatch), _due(monkeypatch)
    provider = _account(monkeypatch, 1)
    publish = provider.publish

    def die(*args, **kwargs):
        publish(*args, **kwargs)
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(provider, "publish", die)
        with pytest.raises(Crash):
            _tick(first)
    assert _tick(second)["status"] == "BLOCKED"
    monkeypatch.setattr(scheduled_claims, "is_abandoned", lambda *a, **k: True)
    assert _tick(first)["status"] == "DELIVERED" and provider.publish_calls == 1


def test_a_send_that_failed_still_used_a_place(monkeypatch):
    first, second = _due(monkeypatch), _due(monkeypatch)
    provider = _account(monkeypatch, 1)
    with monkeypatch.context() as patch:
        patch.setattr(provider, "publish", lambda *a, **k: (_ for _ in ()).throw(ValueError("rejected")))
        assert _tick(first)["status"] == "FAILED"
    assert _tick(second)["reasons"] == ["RATE_LIMIT_REACHED:1/day"]


def test_accounts_are_counted_apart_and_tenants_together(monkeypatch):
    mine = _due(monkeypatch)
    in_second_tenant = partial(as_user, tenant=f"tenant-{uuid4().hex[:8]}")
    monkeypatch.setattr(calendar_tests, "as_user", in_second_tenant)
    in_second_tenant(monkeypatch, "writer-1")
    theirs, other = _due(monkeypatch), _due(monkeypatch)
    provider = _account(monkeypatch, 1, destination="account:shared")
    assert _tick(mine)["status"] == "DELIVERED"
    assert _tick(theirs)["reasons"] == ["RATE_LIMIT_REACHED:1/day"]
    _account(monkeypatch, 1, provider, destination="account:other")
    assert _tick(other)["status"] == "DELIVERED"


def test_live_is_refused_when_other_tenants_sends_are_hidden(monkeypatch):
    pid = _due(monkeypatch)
    provider = _account(monkeypatch, 5)
    monkeypatch.setattr(project_ops, "rls_mode", lambda: "scoped")
    monkeypatch.setattr(project_ops, "is_postgres", lambda: True)
    assert _tick(pid)["reasons"][0].startswith("RATE_LIMIT_UNVERIFIABLE") and provider.publish_calls == 0


def test_a_dry_run_uses_no_place(monkeypatch):
    pid = _due(monkeypatch)
    assert _tick(pid)["status"] == "DELIVERED"
    with transaction() as db:
        row = db.execute(f"SELECT sent_at, destination_ref FROM {table('publication_attempts')} WHERE project_id = ?", (pid,)).fetchone()
    assert row["sent_at"] is None and row["destination_ref"] is None
