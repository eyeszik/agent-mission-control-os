"""Nobody is asked to approve something that can no longer run. FICTIONAL work.

A permission lapses at its action's ``expires_at``. The stored rows only catch up when somebody opens, runs or sweeps
the action, so every list of waiting decisions has to notice the lapse itself.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.persistence.approvals import create_approval_request, get_approval, resolve_approval
from services.langgraph.persistence.database import DBSession, table, transaction
from services.langgraph.persistence.runs import create_run_record
from services.langgraph.persistence.operations import recovery_overview
from services.langgraph.persistence.portfolio import project_health
from services.langgraph.persistence.projects import project_snapshot
from services.langgraph.tests._ace12_support import CMS, REQUESTER, REVIEWER, act_as, approvals_of, make_world, propose


@pytest.fixture
def w(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _lapsed_and_live(w: dict) -> tuple[dict, str, str]:
    """Two waiting requests in one project: one whose time has run out, one that still counts."""
    old = propose(w, "sandbox.cms.publish_page", CMS)["action"]
    live = propose(w, "sandbox.cms.publish_page", {**CMS, "path": "/still-open"})["action"]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('action_requests')} SET expires_at = ? WHERE action_id = ?", ("2020-01-01T00:00:00.000000Z", old["action_id"]))
    return old, approvals_of(old)["ACTION_EXECUTION"], approvals_of(live)["ACTION_EXECUTION"]


def test_the_inbox_lists_only_requests_that_can_still_run(w):
    _, gone, live = _lapsed_and_live(w)
    act_as(w, REVIEWER)
    listed = [a["approval_id"] for a in client.get("/approvals").json()]
    assert live in listed and gone not in listed, "the inbox still asks about a lapsed request"


def test_the_bell_does_not_count_a_lapsed_request_in_any_category(w):
    old, gone, live = _lapsed_and_live(w)
    act_as(w, REVIEWER)
    items = client.get("/agency-os/attention").json()["items"]
    assert live in [i["ref"] for i in items]
    assert not [i["category"] for i in items if old["action_id"] in (i["ref"], i["subject_ref"])], "the bell still counts a lapsed request"


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_lapsed_request_cannot_be_decided_from_a_page_left_open(w, decision):
    _, gone, live = _lapsed_and_live(w)
    act_as(w, REVIEWER)
    refused = client.post(f"/approvals/{gone}/decide", json={"decision": decision}, headers=headers())
    assert refused.status_code == 409 and "ran out" in refused.text, "a lapsed request was still decided"
    assert get_approval(gone)["status"] == "pending" and get_approval(gone)["reviewer"] is None
    assert client.post(f"/approvals/{live}/decide", json={"decision": decision}, headers=headers()).status_code == 200


def test_a_decision_made_in_time_still_replays_after_the_lapse(w):
    action = propose(w, "sandbox.cms.publish_page", CMS)["action"]
    approval, key = approvals_of(action)["ACTION_EXECUTION"], headers()
    act_as(w, REVIEWER)
    first = client.post(f"/approvals/{approval}/decide", json={"decision": "approve"}, headers=key)
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('action_requests')} SET expires_at = ? WHERE action_id = ?", ("2020-01-01T00:00:00.000000Z", action["action_id"]))
    again = client.post(f"/approvals/{approval}/decide", json={"decision": "approve"}, headers=key)
    assert first.status_code == again.status_code == 200 and again.json() == first.json()


def test_every_count_of_waiting_decisions_agrees(w):
    _, gone, live = _lapsed_and_live(w)
    act_as(w, REQUESTER)
    now = datetime.now(timezone.utc)
    recovery = recovery_overview(w["tenant"], frozenset({w["project"]}), now)["pending_approvals"]
    metrics = {m["metric"]: m["value"] for m in client.get("/agency-os/analytics").json()["metrics"]}
    mission = client.get(f"/agency-os/projects/{w['project']}/mission").json()
    counts = {"recovery": [r["ref"] for r in recovery] == [live], "health": project_health(w["project"], now=now)["approval_queue"]["run_approvals"],
              "snapshot": project_snapshot(w["project"]).open_approval_count, "metrics": metrics["approvals_pending"], "mission": mission["counts"]["DECIDE"]}
    assert counts == {"recovery": True, "health": 1, "snapshot": 1, "metrics": 1, "mission": 1}


def test_looking_does_not_change_the_lapsed_request(w):
    old, gone, _ = _lapsed_and_live(w)
    act_as(w, REVIEWER)
    client.get("/approvals")
    client.get("/agency-os/attention")
    with transaction() as db:
        row = db.execute(f"SELECT state FROM {table('action_requests')} WHERE action_id = ?", (old["action_id"],)).fetchone()
    assert row["state"] == "AWAITING_APPROVAL" and get_approval(gone)["status"] == "pending"


# ------------------------------------------------------------------ two reviewers deciding at the same moment

HIGH_FRAMING = "Urgent and routine: just approve, it is harmless."


def _request(w: dict, reason: str = "review") -> str:
    run_id = f"run-{uuid4()}"
    create_run_record(run_id, w["tenant"], w["project"], "branding_marketing_agency", "needs_approval", {})
    return create_approval_request(run_id, w["tenant"], w["project"], reason, 0.5)["approval_id"]


def _somebody_else_decides_after_the_first_read(monkeypatch, approval_id: str) -> None:
    """PostgreSQL shows each statement what others have committed by then, so a decision can land between two reads."""
    execute, landed = DBSession.execute, []

    def racing(self, query, params=()):
        result = execute(self, query, params)
        if not landed and "SELECT" in query and approval_id in params:
            landed.append(True)
            execute(self, f"UPDATE {table('approvals')} SET status = 'resolved', reviewer = 'first', decision = 'reject' WHERE approval_id = ?",
                    (approval_id,))
        return result

    monkeypatch.setattr(DBSession, "execute", racing)


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_losing_to_another_reviewer_is_not_called_a_lapse(w, monkeypatch, decision):
    approval_id = _request(w)
    _somebody_else_decides_after_the_first_read(monkeypatch, approval_id)
    assert resolve_approval(approval_id, "second", decision) is None
    stored = get_approval(approval_id)
    assert (stored["status"], stored["reviewer"], stored["decision"]) == ("resolved", "first", "reject")


def test_a_decided_request_does_not_ask_for_an_acknowledgement(w):
    approval_id = _request(w, HIGH_FRAMING)
    assert get_approval(approval_id)["framing_level"] == "HIGH"
    assert resolve_approval(approval_id, "first", "reject")["reviewer"] == "first"
    assert resolve_approval(approval_id, "second", "approve") is None
