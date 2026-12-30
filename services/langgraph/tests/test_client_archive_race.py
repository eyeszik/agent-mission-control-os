"""A client leaving at the same moment work starts: either the work is recorded first, or it is refused. FICTIONAL client.

Each ``between`` test lets the client leave after the first check and before the write, the gap a second request can fall
into on PostgreSQL. The ``waits`` tests hold real transactions open against each other."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as StillWaiting
from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.agency.actions import gateway
from services.langgraph.agency.agency_os import service
from services.langgraph.agency.council import service as council
from services.langgraph.agency.vnexus import fabric_service
from services.langgraph.persistence import actions as adb
from services.langgraph.persistence import approvals, projects
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.runs import create_run_record, get_run_record, update_run_status
from services.langgraph.persistence.tenancy import ClientNotActive, assert_client_active
from services.langgraph.persistence.vnexus import get_media_job, transition_media_job
from services.langgraph.tests._ace12_support import CMS, OWNER, REQUESTER, act_as, propose
from test_client_work_gate import _leave, _start, w  # noqa: F401


def _between(monkeypatch, owner, name: str, leave) -> None:
    """Let the client leave just before ``owner.name`` runs, once."""
    original, left = getattr(owner, name), []

    def first_leave(*args, **kwargs):
        if not left:
            left.append(True)
            leave()
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, first_leave)


def _gone(w: dict, status: str):
    client_id = w["url"].rsplit("/", 1)[1]

    def leave() -> None:
        adb.set_client_status(client_id, "OFFBOARDING", expected="ACTIVE")
        if status == "ARCHIVED":
            adb.set_client_status(client_id, "ARCHIVED", expected="OFFBOARDING")

    return leave


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
def test_an_action_is_refused_when_the_client_leaves_between_check_and_write(w, monkeypatch, status):
    act_as(w, REQUESTER)
    _between(monkeypatch, gateway.db, "insert_request", _gone(w, status))
    refused = propose(w, "sandbox.cms.create_draft", CMS, expect=None)
    assert adb.list_requests(w["tenant"]) == [], f"an action started for a client that is {status}"
    assert refused["error"]["code"] == "CLIENT_NOT_ACTIVE" and status in refused["error"]["message"], refused


def test_a_council_retry_is_refused_when_the_client_leaves_between_check_and_write(w, monkeypatch):
    mission_id = _start(w, "council").json()["mission_id"]
    update_run_status(mission_id, "failed")
    _between(monkeypatch, council, "compare_and_set_run_status", _gone(w, "ARCHIVED"))
    refused = client.post(f"/missions/{mission_id}/retry", headers=headers())
    assert get_run_record(mission_id)["status"] == "failed", "a council run restarted for an archived client"
    assert refused.status_code == 403 and "no new work starts" in refused.text, refused.text


def test_a_media_retry_is_refused_when_the_client_leaves_between_check_and_write(w, monkeypatch):
    job = _start(w, "media").json()["job"]
    transition_media_job(job["job_id"], expected_version=job["version"], from_state=job["state"], to_state="FAILED",
                         actor=OWNER, reason="fixture", error="TRANSIENT: fixture")
    _between(monkeypatch, fabric_service.db, "transition_media_job", _gone(w, "ARCHIVED"))
    refused = client.post(f"/vnexus/media-jobs/{job['job_id']}/retry")
    assert get_media_job(job["job_id"])["state"] == "FAILED", "a media job restarted for an archived client"
    assert refused.status_code == 403 and "no new work starts" in refused.text, refused.text


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
def test_a_project_is_not_linked_when_the_client_leaves_between_check_and_write(w, monkeypatch, status):
    _between(monkeypatch, service.adb, "link_project", _gone(w, status))
    refused = client.post(f"{w['url']}/projects", json={"project_id": w["other"]})
    assert adb.client_for_project(w["other"]) is None, f"a project was linked to a client that is {status}"
    assert refused.status_code == 409 and "new projects cannot be linked" in refused.text, refused.text


def test_a_campaign_that_asks_for_review_during_the_archive_check_still_stops_it(w, monkeypatch):
    """The campaign stops running and leaves a waiting decision. Whichever is read first, one of them must be seen."""
    run_id, read = str(uuid4()), approvals.list_pending_approvals
    create_run_record(run_id, w["tenant"], w["project"], "branding_marketing_agency", "running", {})
    _leave(w)

    def read_then_finish(tenant_id):
        rows = read(tenant_id)
        if get_run_record(run_id)["status"] == "running":
            approvals.create_approval_request(run_id, w["tenant"], w["project"], "Please review", None)
            update_run_status(run_id, "needs_approval")
        return rows

    monkeypatch.setattr(approvals, "list_pending_approvals", read_then_finish)
    refused = client.post(f"{w['url']}/archive")
    assert refused.status_code == 409, "archived with a decision still waiting"


def _status(w: dict) -> str:
    return adb.get_client(w["url"].rsplit("/", 1)[1])["status"]


def test_offboarding_waits_for_work_that_is_being_recorded(w):
    with ThreadPoolExecutor(1) as pool:
        with transaction(write=True) as db:
            assert_client_active(db, w["project"])
            leaving = pool.submit(_gone(w, "OFFBOARDING"))
            with pytest.raises(StillWaiting):
                leaving.result(timeout=0.5)
        leaving.result(timeout=10)
    assert _status(w) == "OFFBOARDING"


def test_work_waits_for_an_offboarding_in_progress_and_is_then_refused(w):
    asking = threading.Event()

    def start() -> None:
        asking.set()
        with transaction(write=True) as db:
            assert_client_active(db, w["project"])

    with ThreadPoolExecutor(1) as pool:
        with transaction(write=True) as db:
            db.execute(f"UPDATE {table('agency_clients')} SET status = 'OFFBOARDING' WHERE client_id = ?", (w["url"].rsplit("/", 1)[1],))
            work = pool.submit(start)
            assert asking.wait(5)
            with pytest.raises(StillWaiting):
                work.result(timeout=0.5)
        with pytest.raises(ClientNotActive, match="OFFBOARDING"):
            work.result(timeout=10)


def test_offboarding_waits_for_work_that_wrote_history_before_it_checks_the_client(w):
    """Creating a website or an Innovation run does this. Taking the two locks in the other order deadlocks PostgreSQL."""
    with ThreadPoolExecutor(1) as pool:
        with transaction(write=True) as db:
            projects._append_event(db, tenant_id=w["tenant"], project_id=w["project"], event_type="COMMENT", actor=OWNER)
            leaving = pool.submit(_gone(w, "OFFBOARDING"))
            with pytest.raises(StillWaiting):
                leaving.result(timeout=0.5)
            assert_client_active(db, w["project"])
        leaving.result(timeout=10)
    assert _status(w) == "OFFBOARDING"


def test_a_status_change_locks_the_history_before_the_client(w, monkeypatch):
    """The same rule, provable on SQLite: the client's row is still untouched when the history is written."""
    seen, append = [], projects._append_event

    def look_then_append(db, **event):
        seen.append(db.execute(f"SELECT status FROM {table('agency_clients')} WHERE client_id = ?",
                               (w["url"].rsplit("/", 1)[1],)).fetchone()["status"])
        return append(db, **event)

    monkeypatch.setattr(projects, "_append_event", look_then_append)
    _gone(w, "OFFBOARDING")()
    assert seen == ["ACTIVE"], "the client was locked before the history"


@pytest.mark.parametrize("status", ["OFFBOARDING", "ACTIVE"])
def test_a_client_restored_during_the_archive_check_is_not_archived(w, monkeypatch, status):
    """The check describes the client as it was. Work accepted after a restore isn't in it, even if the client is leaving again."""
    report, started = service.offboarding_report, []

    def check_then_restore(*args):
        found = report(*args)
        if not started:
            assert client.post(f"{w['url']}/restore", json={"from_status": "OFFBOARDING", "seen_at": found["client"]["updated_at"]}).status_code == 200
            started.append(_start(w, "council").json()["mission_id"])
            if status == "OFFBOARDING":
                _leave(w)
        return found

    _leave(w)
    monkeypatch.setattr(service, "offboarding_report", check_then_restore)
    refused = client.post(f"{w['url']}/archive")
    assert _status(w) == status, "archived on a check made before the client was restored"
    assert refused.status_code == 409 and "has changed since" in refused.text, refused.text
    if status == "OFFBOARDING":  # asking again checks again, and finds the work
        again = client.post(f"{w['url']}/archive")
        assert again.status_code == 409 and "1 Mission Council run(s) must finish" in again.text, again.text
