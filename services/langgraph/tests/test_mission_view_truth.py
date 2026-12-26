"""The mission view never says something that isn't so: dry runs, decisions not yet applied, refusals and lapsed permissions.

Each case is a real state the owners pass through, reached over real routes. FICTIONAL work.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from _project_os_support import client, export_root, headers, new_project  # noqa: F401
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests import council_support as cs
from services.langgraph.tests import framework_support as fw
from services.langgraph.tests._ace12_support import CMS, REQUESTER, REVIEWER, act_as, approvals_of, decide, propose
from services.langgraph.tests.council_support import council  # noqa: F401
from services.langgraph.tests.framework_support import afw  # noqa: F401
from services.langgraph.tests.test_ace12_agency_os import journey  # noqa: F401
from services.langgraph.tests.test_mission_view import _cells, _item, _view
from services.langgraph.tests.test_project_content_calendar import _scheduled

TASK = "AGM-01-001"


def test_a_dry_run_is_never_called_posted(monkeypatch):
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")
    pid, due = new_project()["project_id"], datetime.now(timezone.utc) + timedelta(hours=1)
    _scheduled(monkeypatch, pid, when=due)
    assert run_scheduler_tick(now=due + timedelta(seconds=1), worker_id="w1", project_id=pid)["results"][0]["status"] == "DELIVERED"
    view = _view({}, pid)
    item = _item(view, "POST")
    assert item["done"] == {"state": "NO", "detail": "Dry run only. Nothing was posted"} and item["checked"]["state"] != "YES"
    assert any(e["text"] == "Dry run finished. Nothing was posted" for e in view["history"])


def test_a_scheduled_reminder_is_not_judged_as_a_post(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=datetime.now(timezone.utc) + timedelta(hours=1))
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('scheduled_jobs')} SET job_kind = 'REFRESH', status = 'DELIVERED' WHERE project_id = ?", (pid,))
    item = _item(_view({}, pid), "POST")
    assert _cells(item) == ["YES", "NOT_NEEDED", "YES", "NOT_NEEDED"], item


def test_a_post_that_failed_is_not_shown_as_due(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=datetime.now(timezone.utc) + timedelta(hours=1))
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('scheduled_jobs')} SET status = 'FAILED' WHERE project_id = ?", (pid,))
    item = _item(_view({}, pid), "POST")
    assert item["done"]["state"] == "PROBLEM" and item["needs"] == "FIX"


def test_an_approved_action_says_run_it_not_decide_it(journey):  # noqa: F811
    action = propose(journey, "sandbox.cms.publish_page", CMS)["action"]
    for approval_id in approvals_of(action).values():
        assert decide(journey, approval_id, REVIEWER) == 200
    act_as(journey, REQUESTER)
    item = _item(_view(journey), "ACTION", action["action_id"])
    assert item["allowed"]["state"] == "YES" and item["needs"] == "CONTINUE", item


def test_a_rejected_action_is_not_still_waiting(journey):  # noqa: F811
    action = propose(journey, "sandbox.cms.publish_page", CMS)["action"]
    assert decide(journey, next(iter(approvals_of(action).values())), REVIEWER, "reject") == 200
    act_as(journey, REQUESTER)
    item = _item(_view(journey), "ACTION", action["action_id"])
    assert item["allowed"]["state"] == "PROBLEM" and item["needs"] is None, item


def test_a_lapsed_action_asks_nobody_to_approve_it(journey):  # noqa: F811
    action = propose(journey, "sandbox.cms.publish_page", CMS)["action"]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('action_requests')} SET expires_at = ? WHERE action_id = ?", ("2020-01-01T00:00:00+00:00", action["action_id"]))
    view = _view(journey)
    item = _item(view, "ACTION", action["action_id"])
    assert item["allowed"] == {"state": "NO", "detail": "The permission ran out"} and item["needs"] is None, item
    assert view["counts"]["DECIDE"] == 0


def _task_awaiting_decision(monkeypatch) -> tuple[str, str, str]:
    project = fw.create_project()
    plan = fw.instantiate(project)["plan"]["plan_id"]
    fw.apply(plan, [(TASK, "REQUIRED", "core")])
    source = fw.evidence(monkeypatch, project, "Interview notes (fictional). Margins are thin on retail orders.")
    for step in ("READY", "ACTIVE"):
        fw.ok(fw.move(plan, TASK, step))
    fw.ok(fw.set_refs(plan, TASK, evidence=[source]))
    fw.ok(fw.move(plan, TASK, "IN_REVIEW"))
    fw.ok(fw.verify(monkeypatch, plan, TASK))
    asked = fw.ok(client.post(f"/agency-framework/plans/{plan}/tasks/{TASK}/request-approval",
                              json={"expected_version": fw.version(plan, TASK)}, headers=fw.key()))
    return project, plan, asked["approval_ref"]


def test_a_decided_task_asks_for_the_decision_to_be_applied_not_for_another_approval(afw, monkeypatch):  # noqa: F811
    for decision, allowed, needs in (("approve", "YES", "CONTINUE"), ("reject", "PROBLEM", "FIX")):
        project, _, approval = _task_awaiting_decision(monkeypatch)
        assert _item(_view({}, project), "TASK", TASK)["allowed"]["state"] == "WAITING"
        fw.ok(fw.decide(monkeypatch, approval, decision))
        view = _view({}, project)
        item = _item(view, "TASK", TASK)
        assert item["allowed"]["state"] == allowed and item["needs"] == needs and item["next"].startswith("Apply the decision"), item
        assert not any(e["text"] == "Comment added" for e in view["history"]), "a framework step was shown as somebody's comment"


def test_a_council_run_reports_the_decision_it_was_given(council, monkeypatch):  # noqa: F811
    project = new_project()["project_id"]
    cs.as_user(monkeypatch, cs.AUTHOR)
    seen = {}
    for decision in ("approve", "reject"):
        mission = cs.gated_mission(monkeypatch, project)
        assert _item(_view({}, project), "COUNCIL", mission["mission_id"])["needs"] == "DECIDE"
        assert cs.decide(monkeypatch, mission["approval"]["approval_id"], decision).status_code == 200
        decided = _item(_view({}, project), "COUNCIL", mission["mission_id"])
        assert client.post(f"/missions/{mission['mission_id']}/resume", headers=cs.key()).status_code == 200
        resumed = _item(_view({}, project), "COUNCIL", mission["mission_id"])
        seen[decision] = (decided["allowed"]["state"], decided["needs"], resumed["allowed"]["state"], resumed["needs"])
    assert seen == {"approve": ("YES", "CONTINUE", "YES", None), "reject": ("PROBLEM", None, "PROBLEM", None)}
