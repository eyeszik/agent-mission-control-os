"""Nothing scheduled goes out for a client that is leaving or gone, and none of it is left behind at the archive.

Real routes and the real scheduler tick. "Live" is a stand-in provider inside the test; nothing leaves it. FICTIONAL client."""

from __future__ import annotations

import contextlib
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from _project_os_support import TENANT, as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence import actions as adb
from services.langgraph.persistence import project_ops
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests.test_project_content_calendar import _approve, _atom, _FakeLive, _item, _live, _scheduled

SOON = timedelta(hours=1)


@pytest.fixture
def pid(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    return new_project()["project_id"]


@pytest.fixture
def url(pid):
    made = client.post("/agency-os/clients", json={"display_name": f"Halden {uuid4().hex[:8]} (fictional)", "notes": ""}).json()["client"]
    assert client.post(f"/agency-os/clients/{made['client_id']}/projects", json={"project_id": pid}).status_code == 201
    return f"/agency-os/clients/{made['client_id']}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _step(url: str, step: str, **body):
    return client.post(f"{url}/{step}", json=body)


def _leave(url: str) -> None:
    assert _step(url, "offboarding").status_code == 200


def _restore(url: str, seen: str = "OFFBOARDING") -> None:
    seen_at = client.get(url).json()["client"]["updated_at"]
    assert _step(url, "restore", from_status=seen, seen_at=seen_at).status_code == 200


def _tick(pid: str, at: datetime | None = None) -> dict:
    (result,) = run_scheduler_tick(now=at or _now(), worker_id="w", project_id=pid)["results"]
    return result


def _entry(pid: str) -> dict:
    (entry,) = client.get(f"/projects/{pid}/calendar/entries").json()["entries"]
    return entry


def _attempts(pid: str) -> list[dict]:
    return client.get(f"/projects/{pid}/publications").json()["attempts"]


def _cancel(pid: str, job_id: str) -> None:
    assert client.post(f"/projects/{pid}/scheduled-jobs/{job_id}/cancel").status_code == 200


def _verified_refresh(monkeypatch, pid: str) -> str:
    """A published item with a refresh reminder that is due."""
    item_id = _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))["item"]["content_item_id"]
    with monkeypatch.context() as live:
        _live(live, _FakeLive())
        assert _tick(pid)["status"] == "DELIVERED"
    made = client.post(f"/projects/{pid}/content/items/{item_id}/refresh", json={"due_at": (_now() - timedelta(seconds=1)).isoformat()})
    assert made.status_code == 201, made.text
    return made.json()["job"]["job_id"]


@pytest.mark.parametrize("live", [False, True])
def test_a_scheduled_post_is_held_while_its_client_is_leaving(monkeypatch, pid, url, live):
    provider = _FakeLive()
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    if live:
        _live(monkeypatch, provider)
    _leave(url)
    result = _tick(pid)
    assert result["status"] == "BLOCKED", "a post went out for a client that is leaving"
    assert result["reasons"] == _entry(pid)["readiness_reasons"] == ["CLIENT_NOT_ACTIVE:OFFBOARDING"]
    assert _attempts(pid) == [] and provider.publish_calls == 0


def test_a_post_planned_for_later_goes_out_once_the_offboarding_is_cancelled(monkeypatch, pid, url):
    due = _now() + SOON
    _scheduled(monkeypatch, pid, when=due)
    _leave(url)
    _restore(url)
    assert _entry(pid)["readiness"] == "READY" and _tick(pid, due + timedelta(seconds=1))["status"] == "DELIVERED"


@pytest.mark.parametrize("ticked", [True, False])
def test_a_post_that_missed_its_time_waits_for_a_person_after_the_restore(monkeypatch, pid, url, ticked):
    """Whether or not the scheduler ran in between, an old post must not go out the moment the client is back."""
    job_id = _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))["job"]["job_id"]
    _leave(url)
    if ticked:
        _tick(pid)
    _restore(url)
    assert _tick(pid)["reasons"] == _entry(pid)["readiness_reasons"] == ["DUE_BEFORE_CLIENT_RESTORED"] and _attempts(pid) == []
    later = _now() + SOON
    moved = client.post(f"/projects/{pid}/scheduled-jobs/{job_id}/move", json={"expected_due_at": _entry(pid)["due_at"], "scheduled_for": later.isoformat()})
    assert moved.status_code == 200, moved.text
    assert _tick(pid, later + timedelta(seconds=1))["status"] == "DELIVERED"


def test_a_client_that_never_left_changes_nothing(monkeypatch, pid):
    """The post was due before its project was linked, and before the client even existed."""
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    made = client.post("/agency-os/clients", json={"display_name": f"Halden {uuid4().hex[:8]} (fictional)", "notes": ""}).json()["client"]
    client.post(f"/agency-os/clients/{made['client_id']}/projects", json={"project_id": pid})
    assert _tick(pid)["status"] == "DELIVERED"


def test_a_client_that_leaves_just_before_the_send_stops_it(monkeypatch, pid, url):
    """The gates have passed and the post is about to go out. The last look is in the transaction before the call."""
    provider, send = _FakeLive(), project_ops._send
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    _live(monkeypatch, provider)

    def leave_then_send(*args):
        adb.set_client_status(url.rsplit("/", 1)[1], "OFFBOARDING", expected="ACTIVE")
        return send(*args)

    monkeypatch.setattr(project_ops, "_send", leave_then_send)
    result = _tick(pid)
    assert provider.publish_calls == 0, "sent after the client started leaving"
    assert (result["status"], result["reasons"]) == ("BLOCKED", ["CLIENT_NOT_ACTIVE:OFFBOARDING"])


def test_a_client_that_leaves_and_returns_just_before_the_send_still_holds_a_late_post(monkeypatch, pid, url):
    """The client is active again at the last look, but the post is now one that missed its time."""
    provider, send, client_id = _FakeLive(), project_ops._send, url.rsplit("/", 1)[1]
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    _live(monkeypatch, provider)

    def leave_return_then_send(*args):
        adb.set_client_status(client_id, "OFFBOARDING", expected="ACTIVE")
        adb.set_client_status(client_id, "ACTIVE", expected="OFFBOARDING")
        return send(*args)

    monkeypatch.setattr(project_ops, "_send", leave_return_then_send)
    result = _tick(pid)
    assert provider.publish_calls == 0, "a late post went out after the restore"
    assert (result["status"], result["reasons"]) == ("BLOCKED", ["DUE_BEFORE_CLIENT_RESTORED"])


def test_a_refresh_reminder_is_held_and_then_runs(monkeypatch, pid, url):
    _verified_refresh(monkeypatch, pid)
    _leave(url)
    assert _tick(pid)["reasons"] == _entry(pid)["readiness_reasons"] == ["CLIENT_NOT_ACTIVE:OFFBOARDING"]
    _restore(url)
    assert _tick(pid)["status"] == "DELIVERED"


def test_nothing_new_is_scheduled_for_a_client_that_is_leaving(monkeypatch, pid, url):
    item_id = _item(pid, _atom(pid)["atom_id"])["content_item_id"]
    _approve(monkeypatch, pid, item_id)
    _leave(url)
    when, item = (_now() + SOON).isoformat(), f"/projects/{pid}/content/items/{item_id}"
    asked = [client.post(f"{item}/schedule", json={"scheduled_for": when}), client.post(f"{item}/refresh", json={"due_at": when}),
             client.post(f"/projects/{pid}/journeys", json={"journey": "welcome", "steps": [{"content_item_id": item_id, "delay_days": 1}]})]
    assert [r.status_code for r in asked] == [403, 403, 403], [r.text for r in asked]
    with transaction() as db:
        assert db.execute(f"SELECT COUNT(*) AS n FROM {table('scheduled_jobs')} WHERE project_id = ?", (pid,)).fetchone()["n"] == 0
    assert client.get(f"/projects/{pid}/content/items").json()["items"][0]["state"] == "READY"


def test_scheduling_and_offboarding_at_the_same_moment_do_not_deadlock(monkeypatch, pid, url):
    """Both write the project's history and lock the client, so both must do it in that order. PostgreSQL stops one if not."""
    item_id, append = _item(pid, _atom(pid)["atom_id"])["content_item_id"], project_ops._append_event
    _approve(monkeypatch, pid, item_id)
    with ThreadPoolExecutor(1) as pool:
        leaving = []

        def leave_then_append(*args, **event):
            leaving.append(pool.submit(adb.set_client_status, url.rsplit("/", 1)[1], "OFFBOARDING", expected="ACTIVE"))
            with contextlib.suppress(StillWaiting):
                leaving[0].result(timeout=0.5)
            return append(*args, **event)

        monkeypatch.setattr(project_ops, "_append_event", leave_then_append)
        asked = client.post(f"/projects/{pid}/content/items/{item_id}/schedule", json={"scheduled_for": (_now() + SOON).isoformat()})
        assert leaving[0].result(timeout=10)["status"] == "OFFBOARDING"
    assert asked.status_code in (201, 403), asked.text


def test_scheduling_writes_history_before_it_locks_the_client(monkeypatch, pid, url):
    """The same rule, provable on SQLite."""
    item_id, order = _item(pid, _atom(pid)["atom_id"])["content_item_id"], []
    _approve(monkeypatch, pid, item_id)
    for name in ("_append_event", "assert_client_active"):
        real = getattr(project_ops, name)
        monkeypatch.setattr(project_ops, name, lambda *a, _n=name, _r=real, **k: (order.append(_n), _r(*a, **k))[1])
    assert client.post(f"/projects/{pid}/content/items/{item_id}/schedule", json={"scheduled_for": (_now() + SOON).isoformat()}).status_code == 201
    assert order == ["_append_event", "assert_client_active"], "the client was locked before the history"


def test_scheduled_work_stops_the_archive_until_it_is_cancelled(monkeypatch, pid, url):
    job_id = _scheduled(monkeypatch, pid, when=_now() + SOON)["job"]["job_id"]
    _leave(url)
    refused = _step(url, "archive")
    assert refused.status_code == 409, "archived with a post still scheduled"
    report = client.get(f"{url}/offboarding").json()
    assert report["scheduled_work"] == [job_id] and "1 scheduled calendar item(s) must be cancelled" in report["blockers"]
    _cancel(pid, job_id)
    assert _step(url, "archive").status_code == 200
    _restore(url, "ARCHIVED")
    assert run_scheduler_tick(now=_now() + 2 * SOON, worker_id="w", project_id=pid)["processed"] == 0


def test_hidden_scheduled_work_stops_the_archive_without_being_named(monkeypatch, pid, url):
    job_id, seen = _scheduled(monkeypatch, pid, when=_now() + SOON)["job"]["job_id"], new_project()["project_id"]
    assert _step(url, "projects", project_id=seen).status_code == 201
    _leave(url)
    as_user(monkeypatch, "admin-2", tenant=TENANT, projects=seen)
    assert _step(url, "archive").status_code == 409
    report = client.get(f"{url}/offboarding")
    assert job_id not in report.text and pid not in report.text and "projects you can't open" in report.text


def test_a_post_can_still_be_taken_down_for_a_client_that_is_leaving(monkeypatch, pid, url):
    _scheduled(monkeypatch, pid, when=_now() - timedelta(minutes=1))
    assert _tick(pid)["status"] == "DELIVERED"
    _leave(url)
    post = client.get(f"/projects/{pid}/publications").json()["posts"][0]
    done = client.post(f"/projects/{pid}/publications/{post['attempt_id']}/withdraw", json={"reason": "wrong price", "expected_state": post["state"]})
    assert done.status_code == 200 and done.json()["post"]["state"] == "WITHDRAWN", done.text
