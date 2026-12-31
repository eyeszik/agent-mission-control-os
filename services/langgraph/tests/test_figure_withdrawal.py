"""A saved figure can be taken out of use without a new number, and the project keeps who did it and why. FICTIONAL data."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from test_measured_improvement import SEPTEMBER, conversion
from test_verified_performance_figures import RATE, pid, save, winner  # noqa: F401

WHY = "The export counted test orders"
BODY = {RATE: 0.02, "window": "2026-09-01/2026-09-30", "scope": "website"}


@pytest.fixture()
def refs(pid) -> list[str]:  # noqa: F811
    return conversion(pid, SEPTEMBER, 20)


@pytest.fixture()
def figure(pid, refs) -> str:  # noqa: F811
    return save(pid, BODY, refs).json()["memory"]["memory_id"]


def withdraw(pid: str, memory_id: str, reason: str = WHY):  # noqa: F811
    return client.post(f"/projects/{pid}/memory/{memory_id}/withdraw", json={"reason": reason})


def withdrawals(pid: str) -> list[dict]:  # noqa: F811
    events = client.get(f"/projects/{pid}/events", params={"limit": 200}).json()["events"]
    return [e for e in events if e["payload"].get("kind") == "performance.figure_withdrawn"]


def test_a_withdrawn_figure_is_no_longer_used_and_the_record_says_who_and_why(monkeypatch, pid, figure):  # noqa: F811
    as_user(monkeypatch, "analyst-2")
    response = withdraw(pid, figure, f"  {WHY} ")
    assert response.status_code == 200, response.text
    assert response.json()["memory"]["status"] == "INVALIDATED"
    assert winner(pid) is None
    [event] = withdrawals(pid)
    assert (event["actor"], event["subject_ref"], event["payload"]["reason"]) == ("analyst-2", figure, WHY)
    [kept] = client.get(f"/projects/{pid}/memory", params={"scope": "M5_PERFORMANCE"}).json()["memory"]
    assert (kept["memory_id"], kept["body"], kept["created_by"]) == (figure, BODY, "analyst-1")


def test_the_project_history_says_which_figure_and_why(pid, figure):  # noqa: F811
    withdraw(pid, figure)
    history = client.get(f"/agency-os/projects/{pid}/mission").json()["history"]
    assert f"Saved figure withdrawn (acquisition.conversion_rate 0.02, 2026-09-01/2026-09-30, website): {WHY}" in [h["text"] for h in history]


def test_the_figure_it_had_replaced_does_not_come_back(pid, figure):  # noqa: F811
    newer = save(pid, {RATE: 0.03}, conversion(pid, SEPTEMBER, 30)).json()["memory"]["memory_id"]
    assert withdraw(pid, figure).status_code == 409
    assert winner(pid)["memory_id"] == newer
    assert withdraw(pid, newer).status_code == 200
    assert winner(pid) is None


def test_it_is_withdrawn_once(pid, figure):  # noqa: F811
    start = threading.Barrier(4)

    def press(_: int) -> int:
        start.wait(timeout=10)
        return withdraw(pid, figure).status_code

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(press, range(4))) == [200, 409, 409, 409]
    assert len(withdrawals(pid)) == 1


def test_a_right_number_can_be_saved_again(pid, refs, figure):  # noqa: F811
    withdraw(pid, figure)
    again = save(pid, BODY, refs).json()
    assert again["status"] == "ACTIVE" and again["memory"]["memory_id"] != figure
    assert winner(pid)["memory_id"] == again["memory"]["memory_id"]


@pytest.mark.parametrize("reason", ["", "  a  ", "x" * 501])
def test_a_reason_is_required(pid, figure, reason):  # noqa: F811
    assert withdraw(pid, figure, reason).status_code == 422
    assert winner(pid)["memory_id"] == figure and withdrawals(pid) == []


def test_only_a_verified_figure_can_be_withdrawn_this_way(pid):  # noqa: F811
    note = client.post(f"/projects/{pid}/memory", json={"scope": "M2_PROJECT", "authority": "WORKING_CONTEXT", "subject_key": "plan",
                                                         "body": {"a": 1}}).json()["memory"]["memory_id"]
    assert withdraw(pid, note).status_code == 422
    assert withdraw(pid, "mem-none").status_code == 404


def test_another_project_or_tenant_cannot_withdraw_it(monkeypatch, pid, figure):  # noqa: F811
    assert withdraw(new_project("Other")["project_id"], figure).status_code == 404
    as_user(monkeypatch, "outsider", tenant="tenant-other")
    assert withdraw(pid, figure).status_code == 403
    as_user(monkeypatch, "analyst-1")
    assert winner(pid)["memory_id"] == figure


def test_nothing_is_withdrawn_when_the_reason_cannot_be_recorded(monkeypatch, pid, figure):  # noqa: F811
    from services.langgraph.persistence import figure_withdrawal

    def fail(*_args, **_kwargs):
        raise RuntimeError("history is unavailable")

    monkeypatch.setattr(figure_withdrawal, "append_project_event", fail)
    with pytest.raises(RuntimeError):
        withdraw(pid, figure)
    assert winner(pid)["memory_id"] == figure
