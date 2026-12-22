"""A09: the content calendar holds validated, editable, executable work.

Everything is driven through the real routes, the real scheduler tick and the real persistence; publication
stays dry-run or disabled throughout.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence import project_ops
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.persistence.projects import invalidate_project_artifacts
from services.langgraph.tests.test_project_content_calendar import CLAIMS, _approve, _atom, _item, _move


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")


def _soon(**delta) -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(**delta)


def _schedule(pid: str, item_id: str, **body):
    return client.post(f"/projects/{pid}/content/items/{item_id}/schedule", json=body)


def _job(monkeypatch, pid: str, when: datetime, **item) -> dict:
    created = _item(pid, _atom(pid)["atom_id"], **item)
    _approve(monkeypatch, pid, created["content_item_id"])
    response = _schedule(pid, created["content_item_id"], scheduled_for=when.isoformat())
    assert response.status_code == 201, response.text
    return response.json()["job"]


def _edit(pid: str, job_id: str, action: str, **body):
    return client.post(f"/projects/{pid}/scheduled-jobs/{job_id}/{action}", json=body)


def _entries(pid: str, **params) -> list[dict]:
    response = client.get(f"/projects/{pid}/calendar/entries", params=params)
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def _slots(pid: str, *, tz: str = "UTC", channel: str = "linkedin") -> list[dict]:
    cal = client.post(f"/projects/{pid}/calendars", json={"name": "Editorial", "timezone": tz}).json()["calendar"]
    body = {"start": _soon(days=1).isoformat(), "horizon_days": 14,
            "cadences": [{"channel": channel, "kind": "social_post", "posts_per_week": 7, "weekdays": list(range(7)), "hour_utc": 9}]}
    return client.post(f"/projects/{pid}/calendars/{cal['calendar_id']}/plan", json=body).json()["slots"]


def _slot_state(pid: str, slot_id: str) -> dict:
    return next(s for s in client.get(f"/projects/{pid}/calendar").json()["slots"] if s["slot_id"] == slot_id)


def _item_state(pid: str, item_id: str) -> str:
    return next(i for i in client.get(f"/projects/{pid}/content/items").json()["items"] if i["content_item_id"] == item_id)["state"]


# -- defects in the existing scheduling path ---------------------------------


def test_scheduling_again_at_a_cancelled_time_produces_live_work(monkeypatch):
    """The idempotency key is item+version+time, so the cancelled row used to be handed back and nothing ever ran."""
    pid = new_project()["project_id"]
    due = _soon(hours=1)
    job = _job(monkeypatch, pid, due)
    item_id = job["content_item_id"]
    assert _move(pid, item_id, "READY").status_code == 200
    again = _schedule(pid, item_id, scheduled_for=due.isoformat()).json()["job"]
    assert again["status"] == "PENDING" and again["block_reasons"] == []
    assert run_scheduler_tick(now=due + timedelta(seconds=1), worker_id="w", project_id=pid)["results"][0]["status"] == "DELIVERED"


def test_a_time_that_already_ran_is_refused_instead_of_silently_reused(monkeypatch):
    pid = new_project()["project_id"]
    due = _soon(minutes=-1)
    job = _job(monkeypatch, pid, due)
    run_scheduler_tick(now=datetime.now(timezone.utc), worker_id="w", project_id=pid)
    assert _move(pid, job["content_item_id"], "READY").status_code == 200
    refused = _schedule(pid, job["content_item_id"], scheduled_for=due.isoformat())
    assert refused.status_code == 409 and "DELIVERED" in refused.json()["detail"]
    assert _item_state(pid, job["content_item_id"]) == "READY"


@pytest.mark.parametrize("offset", [5, -5])
def test_a_time_with_an_offset_is_due_at_its_instant(monkeypatch, offset):
    pid = new_project()["project_id"]
    due = _soon(hours=1)
    job = _job(monkeypatch, pid, due.astimezone(timezone(timedelta(hours=offset))))
    assert job["due_at"] == due.isoformat()
    assert run_scheduler_tick(now=due - timedelta(seconds=1), worker_id="w", project_id=pid)["processed"] == 0
    assert run_scheduler_tick(now=due + timedelta(seconds=1), worker_id="w", project_id=pid)["processed"] == 1


def test_a_plan_started_with_an_offset_still_uses_the_utc_hour():
    pid = new_project()["project_id"]
    cal = client.post(f"/projects/{pid}/calendars", json={"name": "E"}).json()["calendar"]
    slots = client.post(f"/projects/{pid}/calendars/{cal['calendar_id']}/plan", json={
        "start": "2027-01-04T00:00:00+05:00", "horizon_days": 14,
        "cadences": [{"channel": "web", "kind": "article", "posts_per_week": 1, "weekdays": [2], "hour_utc": 9}]}).json()["slots"]
    assert [s["scheduled_for"] for s in slots] == ["2027-01-06T09:00:00+00:00", "2027-01-13T09:00:00+00:00"]


def test_a_slot_only_takes_content_for_its_own_channel(monkeypatch):
    pid = new_project()["project_id"]
    slot = _slots(pid, channel="instagram")[0]
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    refused = _schedule(pid, item["content_item_id"], slot_id=slot["slot_id"])
    assert refused.status_code == 409 and "instagram" in refused.json()["detail"]
    assert _slot_state(pid, slot["slot_id"])["state"] == "open"


def test_calendar_timezone_must_be_a_real_zone():
    pid = new_project()["project_id"]
    for bad in ("Mars/Olympus", "../etc/passwd", ""):
        assert client.post(f"/projects/{pid}/calendars", json={"name": "E", "timezone": bad}).status_code == 422, bad
    assert client.post(f"/projects/{pid}/calendars", json={"name": "E", "timezone": "Europe/Paris"}).status_code == 201


# -- editing -----------------------------------------------------------------


def test_moving_a_pending_job_changes_when_it_runs_and_keeps_its_approval(monkeypatch):
    pid = new_project()["project_id"]
    due, later = _soon(hours=1), _soon(hours=5)
    job = _job(monkeypatch, pid, due)
    moved = _edit(pid, job["job_id"], "move", scheduled_for=later.isoformat(), expected_due_at=job["due_at"])
    assert moved.status_code == 200, moved.text
    assert moved.json()["job"]["due_at"] == later.isoformat() and moved.json()["job"]["idempotency_key"] == job["idempotency_key"]
    assert run_scheduler_tick(now=due + timedelta(minutes=1), worker_id="w", project_id=pid)["processed"] == 0
    assert run_scheduler_tick(now=later + timedelta(minutes=1), worker_id="w", project_id=pid)["results"][0]["status"] == "DELIVERED"
    assert len(client.get(f"/projects/{pid}/publications").json()["attempts"]) == 1


def test_moving_between_slots_frees_the_old_one_for_reuse(monkeypatch):
    pid = new_project()["project_id"]
    first, second, *_ = _slots(pid)
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    job = _schedule(pid, item["content_item_id"], slot_id=first["slot_id"]).json()["job"]
    assert _edit(pid, job["job_id"], "move", slot_id=second["slot_id"], expected_due_at=job["due_at"]).status_code == 200
    assert _slot_state(pid, second["slot_id"])["content_item_id"] == item["content_item_id"]
    freed = _slot_state(pid, first["slot_id"])
    assert freed["state"] == "released" and freed["content_item_id"] is None
    other = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, other["content_item_id"])
    assert _schedule(pid, other["content_item_id"], slot_id=first["slot_id"]).status_code == 201
    taken = _edit(pid, job["job_id"], "move", slot_id=first["slot_id"], expected_due_at=second["scheduled_for"])
    assert taken.status_code == 409


def test_a_move_is_refused_when_it_is_stale_ambiguous_or_in_the_past(monkeypatch):
    pid = new_project()["project_id"]
    job = _job(monkeypatch, pid, _soon(hours=1))
    base = {"expected_due_at": job["due_at"]}
    later = _soon(hours=3)
    assert _edit(pid, job["job_id"], "move", **base, scheduled_for=_soon(hours=-1).isoformat()).status_code == 422
    assert _edit(pid, job["job_id"], "move", **base, scheduled_for=later.replace(tzinfo=None).isoformat()).status_code == 422
    assert _edit(pid, job["job_id"], "move", **base).status_code == 422
    assert _edit(pid, job["job_id"], "move", **base, scheduled_for=later.isoformat(), slot_id="s").status_code == 422
    assert _edit(pid, job["job_id"], "move", **base, scheduled_for=later.isoformat()).status_code == 200
    stale = _edit(pid, job["job_id"], "move", **base, scheduled_for=_soon(hours=4).isoformat())
    assert stale.status_code == 409


def test_a_tick_that_read_the_old_time_cannot_deliver_a_moved_job(monkeypatch):
    pid = new_project()["project_id"]
    due = _soon(hours=1)
    job = _job(monkeypatch, pid, due)
    stale_read = next(j for j in project_ops.list_jobs(pid) if j.job_id == job["job_id"])
    assert _edit(pid, job["job_id"], "move", scheduled_for=_soon(hours=9).isoformat(), expected_due_at=job["due_at"]).status_code == 200
    result = project_ops._run_delivery(stale_read, now=due + timedelta(seconds=1), worker_id="w")
    assert result["status"] == "ALREADY_CLAIMED"
    assert client.get(f"/projects/{pid}/publications").json()["attempts"] == []


def test_cancelling_returns_approved_content_to_ready_and_never_runs(monkeypatch):
    pid = new_project()["project_id"]
    slot = _slots(pid)[0]
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    job = _schedule(pid, item["content_item_id"], slot_id=slot["slot_id"]).json()["job"]
    cancelled = _edit(pid, job["job_id"], "cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["job"]["status"] == "CANCELLED" and cancelled.json()["job"]["block_reasons"] == ["OPERATOR_CANCELLED"]
    assert _item_state(pid, item["content_item_id"]) == "READY"
    assert _slot_state(pid, slot["slot_id"])["state"] == "released"
    assert run_scheduler_tick(now=_soon(days=40), worker_id="w", project_id=pid)["processed"] == 0
    assert _edit(pid, job["job_id"], "cancel").status_code == 409
    # the same slot can be used again, and the work is live
    assert _schedule(pid, item["content_item_id"], slot_id=slot["slot_id"]).json()["job"]["status"] == "PENDING"


def test_delivered_work_cannot_be_moved_or_cancelled(monkeypatch):
    pid = new_project()["project_id"]
    job = _job(monkeypatch, pid, _soon(minutes=-1))
    run_scheduler_tick(now=datetime.now(timezone.utc), worker_id="w", project_id=pid)
    assert _edit(pid, job["job_id"], "cancel").status_code == 409
    assert _edit(pid, job["job_id"], "move", scheduled_for=_soon(hours=1).isoformat(), expected_due_at=job["due_at"]).status_code == 409


def test_edits_and_entries_stay_inside_the_project_and_tenant(monkeypatch):
    pid, other = new_project()["project_id"], new_project()["project_id"]
    job = _job(monkeypatch, pid, _soon(hours=1))
    foreign_slot = _slots(other)[0]
    move = {"expected_due_at": job["due_at"]}
    assert _edit(other, job["job_id"], "cancel").status_code == 404
    assert _edit(other, job["job_id"], "move", **move, scheduled_for=_soon(hours=2).isoformat()).status_code == 404
    assert _edit(pid, job["job_id"], "move", **move, slot_id=foreign_slot["slot_id"]).status_code == 404
    assert _entries(other) == []
    as_user(monkeypatch, "outsider", tenant="tenant-other")
    assert client.get(f"/projects/{pid}/calendar/entries").status_code == 403
    assert _edit(pid, job["job_id"], "cancel").status_code == 403


# -- validated entries -------------------------------------------------------


def test_an_entry_carries_everything_needed_to_judge_the_work(monkeypatch):
    pid = new_project()["project_id"]
    slot = _slots(pid, tz="America/New_York")[0]
    item = _item(pid, _atom(pid)["atom_id"])
    _approve(monkeypatch, pid, item["content_item_id"])
    job = _schedule(pid, item["content_item_id"], slot_id=slot["slot_id"]).json()["job"]
    (entry,) = _entries(pid)
    assert entry["readiness"] == "READY" and entry["readiness_reasons"] == []
    assert entry["publication_mode"] == "DRY_RUN" and entry["publication_state"] is None
    assert entry["artifact_ref"] == f"{item['artifact_id']}:v1" and entry["approval_ref"].endswith(":editor-1")
    assert entry["scheduled_version"] == entry["current_version"] == entry["approved_version"] == 1
    assert entry["idempotency_key"] == job["idempotency_key"] and entry["channel"] == "linkedin"
    assert entry["timezone"] == "America/New_York"
    assert datetime.fromisoformat(entry["local_time"]) == datetime.fromisoformat(entry["due_at"])
    assert datetime.fromisoformat(entry["local_time"]).hour in {4, 5}


def test_readiness_is_what_the_tick_decides(monkeypatch):
    pid = new_project()["project_id"]
    due = _soon(hours=1)
    _job(monkeypatch, pid, due)
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "disabled")
    (entry,) = _entries(pid)
    assert entry["readiness"] == "BLOCKED" and entry["publication_mode"] == "DISABLED"
    result = run_scheduler_tick(now=due + timedelta(seconds=1), worker_id="w", project_id=pid)["results"][0]
    assert result["reasons"] == entry["readiness_reasons"]


def test_readiness_is_judged_at_the_due_time_not_now(monkeypatch):
    pid = new_project()["project_id"]
    atom = _atom(pid)
    item = client.post(f"/projects/{pid}/content/items", json={
        "atom_id": atom["atom_id"], "kind": "social_post", "channel": "linkedin", "evidence_fresh_until": _soon(days=2).isoformat()}).json()["item"]
    _approve(monkeypatch, pid, item["content_item_id"])
    job = _schedule(pid, item["content_item_id"], scheduled_for=_soon(days=1).isoformat()).json()["job"]
    assert _entries(pid)[0]["readiness"] == "READY"
    _edit(pid, job["job_id"], "move", scheduled_for=_soon(days=3).isoformat(), expected_due_at=job["due_at"])
    assert _entries(pid)[0]["readiness_reasons"] == ["EVIDENCE_STALE"]


def test_invalidating_what_content_was_built_from_blocks_its_calendar_entry(monkeypatch):
    pid = new_project()["project_id"]
    book = client.post(f"/projects/{pid}/artifacts", json={"artifact_key": "book", "artifact_type": "creative_concept", "content_text": "book"}).json()["artifact"]
    atom = _atom(pid)
    item = client.post(f"/projects/{pid}/content/items", json={
        "atom_id": atom["atom_id"], "kind": "social_post", "channel": "linkedin", "depends_on": [book["artifact_id"]]}).json()["item"]
    _approve(monkeypatch, pid, item["content_item_id"])
    due = _soon(hours=1)
    _schedule(pid, item["content_item_id"], scheduled_for=due.isoformat())
    (entry,) = _entries(pid)
    assert entry["readiness"] == "READY"
    assert [(d["artifact_id"], d["version_ref"]) for d in entry["dependencies"]] == [(book["artifact_id"], f"{book['artifact_id']}:v1")]
    invalidate_project_artifacts(project_id=pid, artifact_ids=[book["artifact_id"]], actor="t", reason_ref="genome:g1", reason="genome revised")
    (entry,) = _entries(pid)
    assert f"DEPENDENCY_INVALIDATED:{book['artifact_id']}" in entry["readiness_reasons"]
    result = run_scheduler_tick(now=due + timedelta(seconds=1), worker_id="w", project_id=pid)["results"][0]
    assert result["status"] == "BLOCKED" and result["reasons"] == entry["readiness_reasons"]


def test_content_cannot_depend_on_another_projects_artifact():
    pid, other = new_project()["project_id"], new_project()["project_id"]
    foreign = client.post(f"/projects/{other}/artifacts", json={"artifact_key": "b", "artifact_type": "creative_concept", "content_text": "b"}).json()["artifact"]
    atom = client.post(f"/projects/{pid}/content/atoms", json={"title": "t", "claims": CLAIMS}).json()["atom"]
    refused = client.post(f"/projects/{pid}/content/items", json={
        "atom_id": atom["atom_id"], "kind": "article", "channel": "web", "depends_on": [foreign["artifact_id"]]})
    assert refused.status_code == 404
    assert client.get(f"/projects/{pid}/content/items").json()["items"] == []


def test_entries_show_open_work_by_default_and_history_on_request(monkeypatch):
    pid = new_project()["project_id"]
    job = _job(monkeypatch, pid, _soon(hours=1))
    _edit(pid, job["job_id"], "cancel")
    assert _entries(pid) == []
    (closed,) = _entries(pid, include_closed=True)
    assert closed["readiness"] == "CLOSED" and closed["status"] == "CANCELLED"
    assert _entries(pid, include_closed=True, start=_soon(hours=2).isoformat()) == []


def test_a_window_reports_when_it_is_truncated(monkeypatch):
    pid = new_project()["project_id"]
    for hours in (1, 2):
        _job(monkeypatch, pid, _soon(hours=hours))
    body = client.get(f"/projects/{pid}/calendar/entries", params={"limit": 1}).json()
    assert len(body["entries"]) == 1 and body["truncated"] is True
