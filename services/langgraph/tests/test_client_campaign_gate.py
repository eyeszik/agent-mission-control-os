"""An offboarded client gets no new campaign, and isn't archived while one is still running. FICTIONAL client."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.api.routes import agency
from services.langgraph.persistence import actions as adb
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.jobs import enqueue_job, request_job_cancellation
from services.langgraph.persistence.runs import create_run_record
from services.langgraph.tests._ace12_support import FINANCE, OWNER, REQUESTER, act_as, make_world

BRIEF = {"brand_name": "Halden (fictional)", "product_or_service": "Ceramic lamps", "campaign_goal": "Launch the spring range",
         "target_audience": "People furnishing a first home"}


@pytest.fixture
def w(monkeypatch, tmp_path):
    """One client with both projects. FINANCE is an admin who, in these tests, can open only the first."""
    monkeypatch.delenv("AMC_EXECUTION_MODE", raising=False)
    world = make_world(monkeypatch, tmp_path)
    act_as(world, OWNER)
    client_id = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    for project in (world["project"], world["other"]):
        assert client.post(f"/agency-os/clients/{client_id}/projects", json={"project_id": project}).status_code == 201
    return {**world, "client_id": client_id, "url": f"/agency-os/clients/{client_id}"}


def _campaign(w: dict, key: str | None = None):
    act_as(w, REQUESTER)
    return client.post("/agency/runs", json={"project_id": w["project"], "brief": BRIEF}, headers={"Idempotency-Key": key or uuid4().hex})


def _runs(w: dict) -> int:
    with transaction() as db:
        return db.execute(f"SELECT COUNT(*) AS n FROM {table('runs')} WHERE tenant_id = ?", (w["tenant"],)).fetchone()["n"]


def _run(w: dict, status: str, *, project: str | None = None, age_minutes: int = 0, job: bool = False) -> tuple[str, str | None]:
    """A campaign run last touched ``age_minutes`` ago, with a background job when asked for."""
    run_id, project = str(uuid4()), project or w["project"]
    create_run_record(run_id, w["tenant"], project, agency.PIPELINE_NAME, status, {"initiated_by": REQUESTER})
    touched = (datetime.now(timezone.utc) - timedelta(minutes=age_minutes)).isoformat()
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('runs')} SET updated_at = ? WHERE run_id = ?", (touched, run_id))
    queued = enqueue_job("agency.create", w["tenant"], project, {"run_id": run_id, "brief": BRIEF}, run_id=run_id) if job else None
    return run_id, queued["job_id"] if queued else None


def _offboard(w: dict, *, limited: bool = False) -> None:
    act_as(w, FINANCE, projects=w["project"] if limited else "*")
    assert client.post(f"{w['url']}/offboarding").status_code == 200


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
def test_no_campaign_starts_for_a_client_that_is_leaving_or_gone(w, status):
    _offboard(w)
    if status == "ARCHIVED":
        assert client.post(f"{w['url']}/archive").status_code == 200
    refused = _campaign(w)
    assert refused.status_code == 403, f"a campaign started for an inactive client: {refused.status_code}"
    assert refused.json()["detail"] == f"the client is {status}: no new work starts" and _runs(w) == 0


def test_a_client_archived_while_the_request_is_in_flight_gets_no_campaign(w):
    real = agency.trust_kernel

    def leave_then_continue():
        if adb.get_client(w["client_id"])["status"] == "ACTIVE":
            adb.set_client_status(w["client_id"], "OFFBOARDING", expected="ACTIVE")
            adb.set_client_status(w["client_id"], "ARCHIVED", expected="OFFBOARDING")
        return real()

    w["mp"].setattr(agency, "trust_kernel", leave_then_continue)
    assert _campaign(w).status_code == 403, "a campaign started for an inactive client in a race"
    assert _runs(w) == 0


def test_an_active_client_can_start_one_and_a_repeat_still_answers_after_offboarding(w):
    key = uuid4().hex
    first = _campaign(w, key)
    assert first.status_code == 201, first.text
    _offboard(w)
    again = _campaign(w, key)
    assert again.status_code == 201 and again.json()["run_id"] == first.json()["run_id"] and _runs(w) == 1


@pytest.mark.parametrize("status", ["queued", "running", "delivering"])
def test_an_unfinished_campaign_stops_the_archive(w, status):
    run_id, _ = _run(w, status)
    _offboard(w)
    refused = client.post(f"{w['url']}/archive")
    assert refused.status_code == 409, "archived while a campaign was unfinished"
    report = client.get(f"{w['url']}/offboarding").json()
    assert report["unfinished_campaigns"] == [run_id] and report["can_archive"] is False
    assert report["blockers"] == ["1 campaign(s) still running must finish"]


def test_a_hidden_campaign_stops_it_too_without_being_named(w):
    run_id, _ = _run(w, "running", project=w["other"])
    _offboard(w, limited=True)
    assert client.post(f"{w['url']}/archive").status_code == 409, "archived while a hidden campaign was unfinished"
    report = client.get(f"{w['url']}/offboarding")
    assert run_id not in report.text and w["other"] not in report.text and report.json()["unfinished_campaigns"] == []


@pytest.mark.parametrize("status", ["queued", "running", "needs_approval"])
def test_a_live_background_job_counts_however_long_it_takes(w, status):
    run_id, _ = _run(w, status, age_minutes=600, job=True)
    _offboard(w)
    assert client.post(f"{w['url']}/archive").status_code == 409, "archived while a background campaign was unfinished"
    assert client.get(f"{w['url']}/offboarding").json()["unfinished_campaigns"] == [run_id]


def test_a_campaign_that_can_never_finish_does_not_trap_the_client(w):
    """A crash leaves a run 'running', and cancelling a job leaves its run 'queued'. Nothing will move either again."""
    _run(w, "running", age_minutes=600)
    _, job_id = _run(w, "queued", age_minutes=600, job=True)
    assert request_job_cancellation(job_id)
    for finished in ("completed", "rejected", "failed", "cancelled"):
        _run(w, finished)
    _offboard(w)
    assert client.post(f"{w['url']}/archive").status_code == 200
