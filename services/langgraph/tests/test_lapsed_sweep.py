"""The worker closes actions nobody can approve or run any more, and touches nothing else. FICTIONAL work."""

from __future__ import annotations

import threading

import pytest

from _project_os_support import client, export_root  # noqa: F401
from services.langgraph.agency.actions import gateway
from services.langgraph.persistence import actions as adb
from services.langgraph.persistence.approvals import get_approval
from services.langgraph.persistence.database import table, transaction
from services.langgraph.runtime import worker
from services.langgraph.security.auth import Principal
from services.langgraph.tests._ace12_support import (
    CMS, OWNER, REQUESTER, REVIEWER, SPEND, act_as, approvals_of, approve_all, decide, make_world, propose)

LONG_AGO = "2020-01-01T00:00:00.000000Z"


@pytest.fixture
def w(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _propose(w: dict, path: str = "/lapsed") -> dict:
    return propose(w, "sandbox.cms.publish_page", {**CMS, "path": path})["action"]


def _run_out(action: dict) -> str:
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('action_requests')} SET expires_at = ? WHERE action_id = ?", (LONG_AGO, action["action_id"]))
    return action["action_id"]


def _state(action_id: str) -> str:
    return adb.get_request(action_id)["state"]


def _requester(w: dict) -> Principal:
    return Principal(user_id=REQUESTER, tenant_id=w["tenant"], role="editor", allowed_project_ids=frozenset({"*"}))


def _reserved(w: dict) -> dict:
    """An approved spend whose budget is set aside, just before its dispatch takes it."""
    action = propose(w, "sandbox.ads.commit_spend", SPEND)["action"]
    approve_all(w, action)
    row = gateway.settle(action["action_id"])
    assert row["state"] == "AUTHORIZED"
    now = gateway._now(None)
    kept = adb.reserve_budget(tenant_id=w["tenant"], project_id=w["project"], client_id=None, action_id=row["action_id"], currency="USD",
                              amount_minor=SPEND["amount_minor"], expires_at=gateway.datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00")), now=now)
    return gateway._move(row, gateway.ActionState.RESERVED, actor="test", reason="budget reserved",
                         updates={"budget_reservation_id": kept["reservation_id"]})


def test_a_lapsed_action_stops_blocking_the_archive(w):
    act_as(w, OWNER)
    made = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    url = f"/agency-os/clients/{made}"
    assert client.post(f"{url}/projects", json={"project_id": w["project"]}).status_code == 201
    action = _propose(w)
    gone = _run_out(action)
    assert client.post(f"{url}/offboarding").status_code == 200
    assert client.post(f"{url}/archive").status_code == 409, "the gap this closes: a dead action holds the client"
    worker.sweep_lapsed_once()
    assert client.post(f"{url}/archive").status_code == 200, client.get(f"{url}/offboarding").text
    assert _state(gone) == "EXPIRED" and get_approval(approvals_of(action)["ACTION_EXECUTION"])["status"] == "stale"
    assert adb.verify_transition_chain(gone)["intact"]


def test_one_pass_covers_every_tenant(monkeypatch, tmp_path):
    gone = [_run_out(_propose(make_world(monkeypatch, tmp_path))) for _ in range(2)]
    assert set(gone) <= set(worker.sweep_lapsed_once())


def test_an_action_with_time_left_is_untouched(w):
    waiting = _propose(w)
    before = adb.get_request(waiting["action_id"])
    worker.sweep_lapsed_once()
    assert adb.get_request(waiting["action_id"]) == before
    assert get_approval(approvals_of(waiting)["ACTION_EXECUTION"])["status"] == "pending"


def test_an_approved_action_that_ran_out_is_closed_not_sent(w):
    action = _propose(w)
    approve_all(w, action)
    gone = _run_out(action)
    worker.sweep_lapsed_once()
    assert _state(gone) == "EXPIRED"
    with transaction() as db:
        sent = db.execute(f"SELECT COUNT(*) AS n FROM {table('action_sandbox_effects')} WHERE tenant_id = ?", (w["tenant"],)).fetchone()
    assert sent["n"] == 0


def test_a_rejected_action_is_not_recorded_as_expired(w):
    """A decision reaches the action in a later step, which may come after its time ran out."""
    action = _propose(w)
    assert decide(w, approvals_of(action)["ACTION_EXECUTION"], REVIEWER, "reject") == 200
    gone = _run_out(action)
    assert gone not in gateway.expire_due(w["tenant"])
    assert _state(gone) == "REJECTED"


def test_a_lapsed_reservation_releases_its_budget(w):
    row = _reserved(w)
    _run_out(row)
    worker.sweep_lapsed_once()
    assert _state(row["action_id"]) == "EXPIRED"
    assert adb.get_reservation(row["budget_reservation_id"])["status"] == "EXPIRED"


def test_an_action_that_started_meanwhile_keeps_its_budget(w, monkeypatch):
    """The sweep read it as waiting, then a dispatch took it."""
    row = _reserved(w)
    _run_out(row)
    seen = adb.get_request(row["action_id"])
    monkeypatch.setattr(adb, "expiring_before", lambda *a, **k: [seen])
    gateway._move(seen, gateway.ActionState.DISPATCHING, actor="other-worker", reason="lease taken")
    assert gateway.expire_due(w["tenant"]) == []
    assert adb.get_reservation(row["budget_reservation_id"])["status"] == "RESERVED", "a running action lost its budget"


@pytest.mark.parametrize("step", ["settle_reservation", "stale_open_approvals"])
def test_a_crash_halfway_leaves_nothing_half_closed(w, monkeypatch, step):
    """The state and the budget are saved together, so the next pass can finish the work."""
    row = _reserved(w)
    _run_out(row)

    def crash(*_, **__):
        raise RuntimeError("fixture: the worker died here")

    with monkeypatch.context() as broken:
        broken.setattr(adb if step == "settle_reservation" else gateway.broker, step, crash)
        worker.sweep_lapsed_once()
    assert _state(row["action_id"]) == "RESERVED", "closed, but its budget is still set aside and no pass returns to it"
    assert adb.get_reservation(row["budget_reservation_id"])["status"] == "RESERVED"
    assert row["action_id"] in worker.sweep_lapsed_once()
    assert adb.get_reservation(row["budget_reservation_id"])["status"] == "EXPIRED"


@pytest.mark.parametrize("ending", ["cancel", "blocked"])
def test_ending_an_action_that_just_started_leaves_its_budget(w, monkeypatch, ending):
    """A person cancels it, or a second dispatch finds it blocked, at the moment another worker takes it."""
    row = _reserved(w)
    seen = adb.get_request(row["action_id"])
    gateway._move(seen, gateway.ActionState.DISPATCHING, actor="other-worker", reason="lease taken")
    monkeypatch.setattr(adb, "get_request", lambda _: seen)
    monkeypatch.setattr(gateway, "preflight", lambda *_, **__: ([], ["DEPENDENCY_DRIFT"]))
    with pytest.raises(adb.ActionConflict):
        if ending == "cancel":
            gateway.cancel(_requester(w), row["action_id"], reason="changed my mind")
        else:
            gateway.dispatch(_requester(w), row["action_id"])
    assert adb.get_reservation(row["budget_reservation_id"])["status"] == "RESERVED", "a running action lost its budget"


def test_one_bad_record_does_not_stop_the_others(w, monkeypatch, caplog):
    bad, good = _run_out(_propose(w, "/bad")), _run_out(_propose(w, "/good"))
    settle = gateway.settle

    def broken(action_id, **kwargs):
        if action_id == bad:
            raise RuntimeError("fixture")
        return settle(action_id, **kwargs)

    monkeypatch.setattr(gateway, "settle", broken)
    assert good in worker.sweep_lapsed_once() and _state(bad) == "AWAITING_APPROVAL"
    assert bad in caplog.text


def test_a_running_worker_sweeps_only_with_its_scheduler(w):
    gone, stop = _run_out(_propose(w)), threading.Event()
    timer = threading.Timer(1.0, stop.set)
    timer.start()
    worker.run_worker_loop(poll_interval=0.1, stop=stop)
    assert _state(gone) == "AWAITING_APPROVAL"
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    worker.run_worker_loop(poll_interval=0.1, scheduler_interval=60, stop=stop)
    assert _state(gone) == "EXPIRED"
