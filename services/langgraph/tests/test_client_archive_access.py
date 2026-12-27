"""A client is archived only when all its work is closed, including work the person archiving can't see. FICTIONAL client."""

from __future__ import annotations

from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.persistence.approvals import create_approval_request
from services.langgraph.persistence.runs import create_run_record
from services.langgraph.tests._ace12_support import CMS, FINANCE, OWNER, REQUESTER, REVIEWER, act_as, approvals_of, make_world, propose


@pytest.fixture
def w(monkeypatch, tmp_path):
    """One client with both projects. FINANCE is an admin who, in these tests, can open only the first."""
    world = make_world(monkeypatch, tmp_path)
    act_as(world, OWNER)
    client_id = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    for project in (world["project"], world["other"]):
        assert client.post(f"/agency-os/clients/{client_id}/projects", json={"project_id": project}).status_code == 201
    return {**world, "url": f"/agency-os/clients/{client_id}"}


def _start_as_limited_admin(w: dict) -> None:
    act_as(w, FINANCE, projects=w["project"])
    assert client.post(f"{w['url']}/offboarding").status_code == 200


def _status(w: dict) -> str:
    act_as(w, OWNER)
    return client.get(w["url"]).json()["client"]["status"]


def _hidden_request(w: dict) -> dict:
    act_as(w, REQUESTER)
    return propose(w, "sandbox.cms.publish_page", CMS, project=w["other"])["action"]


def test_open_work_the_admin_cannot_see_still_stops_the_archive(w):
    _hidden_request(w)
    _start_as_limited_admin(w)
    refused = client.post(f"{w['url']}/archive")
    assert refused.status_code == 409, "archived while hidden work was still open"
    assert "projects you can't open" in refused.text and _status(w) == "OFFBOARDING"


def test_the_report_says_so_without_naming_the_hidden_project_or_its_work(w):
    action = _hidden_request(w)
    _start_as_limited_admin(w)
    report = client.get(f"{w['url']}/offboarding")
    body = report.json()
    assert body["can_archive"] is False and len(body["blockers"]) == 1, "the report calls the client ready to archive"
    assert not [x for x in (w["other"], action["action_id"], *approvals_of(action).values()) if x in report.text]
    assert body["projects"] == [w["project"]] and body["open_actions"] == body["pending_approvals"] == []


def test_a_waiting_decision_about_a_file_counts_as_hidden_open_work(w):
    run_id = f"run-{uuid4().hex}"
    create_run_record(run_id, w["tenant"], w["other"], "branding_marketing_agency", "needs_approval", {"initiated_by": REQUESTER})
    create_approval_request(run_id, w["tenant"], w["other"], "Release this logo (fictional)", None, subject_type="MISSION_ARTIFACT")
    _start_as_limited_admin(w)
    assert client.post(f"{w['url']}/archive").status_code == 409, "archived while a hidden decision was waiting"


def test_the_limited_admin_can_archive_once_the_hidden_work_is_closed(w):
    action = _hidden_request(w)
    _start_as_limited_admin(w)
    act_as(w, REVIEWER)
    for approval_id in approvals_of(action).values():
        assert client.post(f"/approvals/{approval_id}/decide", json={"decision": "reject"}, headers=headers()).status_code == 200
    client.get(f"/actions/{action['action_id']}")  # opening it applies the decision
    act_as(w, FINANCE, projects=w["project"])
    assert client.post(f"{w['url']}/archive").status_code == 200 and _status(w) == "ARCHIVED"
