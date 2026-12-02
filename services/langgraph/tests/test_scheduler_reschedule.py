"""Operator-triggered reschedule of a BLOCKED delivery job to the next open calendar slot.

This is the deliberate, human-in-the-loop wiring of adaptive_reschedule. The scheduler never reschedules on
its own: with publication fail-closed, every delivery job ends up BLOCKED, so auto-sliding would churn the
whole calendar. These tests drive the real route and the real scheduler/slot persistence.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from _project_os_support import client, new_project  # noqa: F401
from services.langgraph.persistence.project_ops import run_scheduler_tick

from services.langgraph.tests.test_project_content_calendar import _approve, _atom, _item


def _plan_future_linkedin_slots(pid: str) -> str:
    cal = client.post(f"/projects/{pid}/calendars", json={"name": "ops"}).json()["calendar"]
    start = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0)
    body = {"start": start.isoformat(), "horizon_days": 30,
            "cadences": [{"channel": "linkedin", "kind": "social_post", "posts_per_week": 5,
                          "weekdays": [0, 1, 2, 3, 4], "hour_utc": 9}]}
    created = client.post(f"/projects/{pid}/calendars/{cal['calendar_id']}/plan", json=body).json()
    assert created["created_slots"] > 0, created
    return cal["calendar_id"]


def _blocked_job(monkeypatch, pid: str) -> dict:
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    when = datetime.now(timezone.utc) - timedelta(minutes=1)
    job = client.post(f"/projects/{pid}/content/items/{item['content_item_id']}/schedule",
                      json={"scheduled_for": when.isoformat()}).json()["job"]
    result = run_scheduler_tick(now=datetime.now(timezone.utc), worker_id="w", project_id=pid)["results"][0]
    assert result["status"] == "BLOCKED", result
    return job


def test_an_operator_moves_a_blocked_job_to_the_next_open_slot(monkeypatch):
    pid = new_project()["project_id"]
    _plan_future_linkedin_slots(pid)
    job = _blocked_job(monkeypatch, pid)
    resp = client.post(f"/projects/{pid}/scheduled-jobs/{job['job_id']}/reschedule")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["rescheduled"] is True and body["reason"] is None
    assert body["job"]["status"] == "PENDING"
    assert body["new_due_at"] > body["previous_due_at"], body
    assert body["job"]["due_at"] == body["new_due_at"]
    assert body["job"]["block_reasons"] == []
    # the chosen slot is now filled (no longer open)
    slots = client.get(f"/projects/{pid}/calendar").json()["slots"]
    chosen = [s for s in slots if s["scheduled_for"] == body["new_due_at"]]
    assert chosen and chosen[0]["state"] == "filled", chosen


def test_rescheduling_without_any_open_slot_reports_it_and_leaves_the_job_blocked(monkeypatch):
    pid = new_project()["project_id"]  # no calendar planned -> no open slots
    job = _blocked_job(monkeypatch, pid)
    body = client.post(f"/projects/{pid}/scheduled-jobs/{job['job_id']}/reschedule").json()
    assert body["rescheduled"] is False
    assert body["new_due_at"] is None and body["reason"].startswith("NO_OPEN_SLOT")
    assert body["job"]["status"] == "BLOCKED"


def test_only_a_blocked_job_can_be_rescheduled(monkeypatch):
    pid = new_project()["project_id"]
    _plan_future_linkedin_slots(pid)
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    future = datetime.now(timezone.utc) + timedelta(hours=2)
    job = client.post(f"/projects/{pid}/content/items/{item['content_item_id']}/schedule",
                      json={"scheduled_for": future.isoformat()}).json()["job"]  # PENDING, not blocked
    resp = client.post(f"/projects/{pid}/scheduled-jobs/{job['job_id']}/reschedule")
    assert resp.status_code == 409, resp.text


def test_an_unknown_job_is_not_found(monkeypatch):
    pid = new_project()["project_id"]
    assert client.post(f"/projects/{pid}/scheduled-jobs/job-does-not-exist/reschedule").status_code == 404


def test_a_job_from_another_project_is_not_reachable(monkeypatch):
    pid = new_project()["project_id"]
    other = new_project()["project_id"]
    _plan_future_linkedin_slots(pid)
    job = _blocked_job(monkeypatch, pid)
    assert client.post(f"/projects/{other}/scheduled-jobs/{job['job_id']}/reschedule").status_code == 404
