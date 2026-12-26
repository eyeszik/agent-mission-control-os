"""One view of a project's mission: asked, allowed, done and checked, joined from the owners (U03, U11, J20).

Real routes throughout. FICTIONAL work.
"""

from __future__ import annotations

import hashlib

import pytest

from _project_os_support import client, export_root, headers, new_project  # noqa: F401
from services.langgraph.agency.actions.adapters import adapters
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._ace12_support import CMS, OWNER, REQUESTER, REVIEWER, VIEWER, act_as, approve_all, decide, make_world, propose
from services.langgraph.tests.test_project_content_calendar import _scheduled
from services.langgraph.tests.test_ace12_agency_os import _launch, journey  # noqa: F401

LOGO = "Create an SVG logo mark for the spring collection."
PAGE = CMS


def _view(w, project: str | None = None) -> dict:
    r = client.get(f"/agency-os/projects/{project or w['project']}/mission")
    assert r.status_code == 200, r.text
    return r.json()


def _item(view: dict, kind: str, ref: str | None = None) -> dict:
    return next(i for i in view["items"] if i["kind"] == kind and ref in (None, i["ref"]))


def _cells(item: dict) -> list[str]:
    return [item[c]["state"] for c in ("asked", "allowed", "done", "checked")]


def _row_counts() -> dict[str, int]:
    names = ("project_events", "approvals", "agency_artifacts", "action_requests", "action_transitions", "agency_task_instances", "runs", "memory_records")
    with transaction() as db:
        return {n: db.execute(f"SELECT COUNT(*) AS n FROM {table(n)}").fetchone()["n"] for n in names}


def test_an_empty_project_says_what_to_do_first_and_claims_nothing(monkeypatch, tmp_path):
    view = _view(make_world(monkeypatch, tmp_path))
    assert view["items"] == [] and sum(view["counts"].values()) == 0
    assert view["next_step"] == {"text": "Link this project to a client", "subject": None, "section": "clients"}
    assert view["history_complete"]


def test_a_launched_file_moves_from_waiting_to_allowed_in_every_column(journey):  # noqa: F811
    mission = _launch(journey, LOGO)
    ref, approval = mission["verification"]["artifact_id"], mission["approval"]["approval_id"]
    view = _view(journey)
    assert _cells(_item(view, "FILE", ref)) == ["YES", "WAITING", "YES", "YES"]
    assert _item(view, "FILE", ref)["title"].startswith("media asset ")
    assert view["next_step"]["section"] == "approvals" and view["counts"]["DECIDE"] == 1
    assert decide(journey, approval, REVIEWER) == 200
    act_as(journey, REQUESTER)
    after = _view(journey)
    assert _cells(_item(after, "FILE", ref)) == ["YES", "YES", "YES", "YES"] and after["counts"]["DECIDE"] == 0
    [decided] = [e for e in after["history"] if e["text"] == "Approved"]  # once, though two owners record it
    assert len([e for e in after["history"] if e["text"] == "Approval asked for"]) == 1
    assert decided["actor"] == REVIEWER and decided["subject"].endswith("version 1")


def test_a_file_nobody_asked_for_or_checked_is_not_dressed_up(journey):  # noqa: F811
    item = next(i for i in _view(journey)["items"] if i["title"] == "brand_platform")
    assert _cells(item) == ["NOT_RECORDED", "NO", "YES", "NOT_RECORDED"] and item["needs"] is None


def test_a_check_of_an_older_version_does_not_count_for_the_new_one(journey):  # noqa: F811
    ref = _launch(journey, LOGO)["verification"]["artifact_id"]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_artifacts')} SET version = 2, content_hash = ? WHERE artifact_id = ?",
                   (hashlib.sha256(b"new").hexdigest(), ref))
    item = _item(_view(journey), "FILE", ref)
    assert item["checked"] == {"state": "NO", "detail": "Another version was checked, not this one"}
    assert item["allowed"]["state"] == "NO", "an approval of version 1 was shown for version 2"


def test_an_unknown_outcome_comes_before_everything_else(journey):  # noqa: F811
    _launch(journey, LOGO)
    action = propose(journey, "sandbox.cms.publish_page", PAGE)["action"]
    approve_all(journey, action)
    adapters()["sandbox.cms.publish_page"].fault = "timeout_after_effect"
    try:
        client.post(f"/actions/{action['action_id']}/dispatch")
    finally:
        adapters()["sandbox.cms.publish_page"].fault = None
    view = _view(journey)
    assert view["items"][0]["ref"] == action["action_id"] and view["items"][0]["needs"] == "CHECK_OUTCOME"
    assert _cells(view["items"][0]) == ["YES", "YES", "PROBLEM", "NO"], "an unknown outcome was shown as done or checked"
    assert view["next_step"]["subject"] == "sandbox.cms.publish_page"


def test_every_waiting_decision_has_exactly_one_line(journey):  # noqa: F811
    from services.langgraph.persistence.approvals import create_approval_request, list_pending_approvals

    _launch(journey, LOGO)
    propose(journey, "sandbox.cms.publish_page", PAGE)
    run = list_pending_approvals(journey["tenant"])[0]["run_id"]
    create_approval_request(run, journey["tenant"], journey["project"], "Approve the brand", None, subject_type="VNEXUS_GENOME", subject_ref="gv-1",
                            subject_hash="0" * 64)
    waiting = [a for a in list_pending_approvals(journey["tenant"]) if a["project_id"] == journey["project"]]
    view = _view(journey)
    assert view["counts"]["DECIDE"] == len(waiting) == 3
    assert _item(view, "DECISION")["title"] == "Approve the brand"


def _required_task(w, ref: str) -> tuple[str, str]:
    act_as(w, OWNER)
    r = client.post("/agency-framework/plans", json={"project_id": w["project"]}, headers=headers())
    assert r.status_code == 201, r.text
    plan = r.json()["plan"]["plan_id"] if "plan" in r.json() else r.json()["plan_id"]
    task = "AGM-01-001"
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_task_instances')} SET applicability = 'REQUIRED', state = 'VERIFIED', artifact_refs = ? "
                   "WHERE plan_id = ? AND task_id = ?", (f'["{ref}"]', plan, task))
    act_as(w, REQUESTER)
    return plan, task


def test_a_checked_task_resting_on_a_replaced_file_is_reported(journey):  # noqa: F811
    file = next(i for i in _view(journey)["items"] if i["title"] == "brand_platform")
    _, task = _required_task(journey, f"artifact:{file['ref']}@v1")
    before = _view(journey)
    assert _item(before, "TASK", task)["checked"]["state"] == "YES" and _item(before, "FILE", file["ref"])["asked"]["detail"] == f"Used by {task}"
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_artifacts')} SET version = 2 WHERE artifact_id = ?", (file["ref"],))
    item = _item(_view(journey), "TASK", task)
    assert item["checked"]["state"] == "PROBLEM" and "older version of brand_platform" in item["checked"]["detail"] and item["needs"] == "FIX"


def test_age_never_hides_unfinished_work_and_a_cut_list_says_so(journey, monkeypatch):  # noqa: F811
    from services.langgraph.agency.agency_os import mission_view as mv

    waiting = propose(journey, "sandbox.cms.publish_page", PAGE)["action"]
    assert _view(journey)["items_complete"]
    monkeypatch.setattr(mv, "_READ", 1)
    newer = propose(journey, "sandbox.cms.publish_page", {**PAGE, "path": "/newer"}, key="newer-action-1")["action"]
    assert client.post(f"/actions/{newer['action_id']}/cancel", json={"reason": "not needed"}).status_code == 200
    view = _view(journey)
    assert _item(view, "ACTION", waiting["action_id"])["needs"] == "DECIDE" and view["items_complete"] is False


def test_a_scheduled_post_is_waiting_until_it_is_read_back(monkeypatch):
    from datetime import datetime, timedelta, timezone

    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=datetime.now(timezone.utc) + timedelta(days=400))
    item = _item(_view({}, pid), "POST")
    assert _cells(item) == ["YES", "YES", "WAITING", "NO"] and item["section"] == "workspace"


def test_looking_changes_nothing(journey):  # noqa: F811
    _launch(journey, LOGO)
    before = _row_counts()
    first, second = _view(journey), _view(journey)
    assert _row_counts() == before
    assert {k: v for k, v in first.items() if k != "computed_at"} == {k: v for k, v in second.items() if k != "computed_at"}


def test_history_is_newest_first_across_owners_and_says_when_it_is_cut(journey):  # noqa: F811
    from services.langgraph.agency.project_os.vocabulary import ActivityType
    from services.langgraph.persistence.projects import append_project_event

    propose(journey, "sandbox.cms.publish_page", PAGE)
    view = _view(journey)
    times = [e["at"].replace("Z", "+00:00") for e in view["history"]]
    assert times == sorted(times, reverse=True) and {"PROJECT", "ACTION", "APPROVAL"} <= {e["source"] for e in view["history"]}
    for n in range(61):
        append_project_event(tenant_id=journey["tenant"], project_id=journey["project"], event_type=ActivityType.MESSAGE, actor="alice",
                             payload={"body": f"note {n}"})
    cut = _view(journey)
    assert cut["history"][0]["text"] == "note 60" and len(cut["history"]) == 60 and cut["history_complete"] is False


def test_nothing_crosses_into_another_project_or_tenant(journey):  # noqa: F811
    _launch(journey, LOGO)
    propose(journey, "sandbox.cms.publish_page", PAGE)
    other = _view(journey, journey["other"])
    assert other["items"] == [] and all(e["source"] == "PROJECT" for e in other["history"])
    act_as(journey, REQUESTER, tenant="tenant-someone-else")
    assert client.get(f"/agency-os/projects/{journey['project']}/mission").status_code in (403, 404)
    act_as(journey, REQUESTER, projects=journey["other"])
    assert client.get(f"/agency-os/projects/{journey['project']}/mission").status_code == 403


def test_a_viewer_may_look(journey):  # noqa: F811
    act_as(journey, VIEWER)
    assert _view(journey)["project_id"] == journey["project"]
