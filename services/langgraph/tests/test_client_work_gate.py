"""No kind of work starts for a client that is leaving or gone; work already accepted may finish. FICTIONAL client."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.agency.council import service as council
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.runs import update_run_status
from services.langgraph.persistence.vnexus import transition_media_job
from services.langgraph.tests._ace12_support import OWNER, act_as, make_world

ROOT = Path(__file__).resolve().parents[3]
SITE = {"site_id": "halden", "brief": json.loads((ROOT / "sample_ucpo_website.json").read_text())}
RENDER = {"workflow_id": "fixture-workflow", "task_id": "fixture-task", "brief": "Fictional geometric study",
          "scene": {"primitives": [{"kind": "rectangle", "x": 20, "y": 20, "width": 100, "height": 80}]}}
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><title>t</title>'
       '<rect width="64" height="64" fill="#14161a"/></svg>')
MEDIA = {"provider_id": "local.svg", "run": False, "budget_ceiling_minor": 0,
         "request": {"capability": "VECTOR_SVG", "spec": {"svg": SVG}, "width": 64, "height": 64}}
INNOVATION = {"objective": "Improve low-distraction library discovery", "mode": "GENERAL", "provider": "simulated"}
FOUNDRY = {"brief": {"organization": "Halden (fictional)", "offering": "Small-batch stoneware", "business_objective": "Made slowly, used daily",
                     "desired_action": "Join the studio list", "visual_direction": {"swiss_editorial": 0.7, "bauhaus_geometry": 0.3},
                     "deliverable_types": ["genome", "design_tokens"], "seed": 4242}}
TABLES = ("runs", "durable_jobs", "vnexus_media_jobs", "agency_artifacts")


@pytest.fixture
def w(monkeypatch, tmp_path):
    monkeypatch.setenv("COUNCIL_EXECUTION", "inline")
    for name in ("ENABLE_REAL_MODELS", "DEFAULT_MODEL_PROVIDER", "AMC_MCP_SERVERS"):
        monkeypatch.delenv(name, raising=False)
    world = make_world(monkeypatch, tmp_path)
    act_as(world, OWNER)
    client_id = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    assert client.post(f"/agency-os/clients/{client_id}/projects", json={"project_id": world["project"]}).status_code == 201
    idea = client.post("/missions/ideas", headers=headers(), json={
        "project_id": world["project"], "title": "Agent metrics widget", "description": "Real-time metrics for council activity."})
    assert idea.status_code == 201, idea.text
    return {**world, "url": f"/agency-os/clients/{client_id}", "idea": idea.json()["idea_id"]}


def _start(w: dict, kind: str, key: str | None = None):
    project = w["project"]
    path, body = {
        "website": (f"/ucpo/projects/{project}/sites", SITE),
        "render": (f"/foundry/projects/{project}/renders", RENDER),
        "council": ("/missions/dispatch", {"idea_id": w["idea"], "engine": "langgraph", "materialize_scaffold": True}),
        "media": (f"/vnexus/projects/{project}/media-jobs", MEDIA),
        "innovation": (f"/innovation/projects/{project}/runs", INNOVATION),
        "foundry": (f"/foundry/projects/{project}/missions", FOUNDRY),
        "variant": (f"/foundry/projects/{project}/variants", {"dimensions": ["composition"], "seed": 7}),
    }[kind]
    return client.post(path, json=body, headers={"Idempotency-Key": key or uuid4().hex})


def _rows(w: dict) -> dict[str, int]:
    with transaction() as db:
        return {t: db.execute(f"SELECT COUNT(*) AS n FROM {table(t)} WHERE tenant_id = ?", (w["tenant"],)).fetchone()["n"]
                for t in TABLES}


def _leave(w: dict, status: str = "OFFBOARDING") -> None:
    assert client.post(f"{w['url']}/offboarding").status_code == 200
    if status == "ARCHIVED":
        assert client.post(f"{w['url']}/archive").status_code == 200


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
@pytest.mark.parametrize("kind", ["website", "render", "council", "media", "innovation", "foundry", "variant"])
def test_nothing_new_starts_for_an_inactive_client(w, kind, status):
    if kind == "variant":  # a variant needs an earlier mission to vary
        assert _start(w, "foundry").status_code == 201
    _leave(w, status)
    before = _rows(w)
    refused = _start(w, kind)
    assert refused.status_code == 403, f"{kind} work started for an inactive client: {refused.status_code} {refused.text[:200]}"
    assert f"the client is {status}: no new work starts" in refused.text
    assert _rows(w) == before, "a refused request left something behind"


@pytest.mark.parametrize("kind", ["website", "render", "council", "media", "innovation"])
def test_an_active_client_can_start_and_a_repeat_still_answers_after_offboarding(w, kind):
    key = uuid4().hex
    first = _start(w, kind, key)
    assert first.status_code in (201, 202), first.text
    before = _rows(w)
    _leave(w)
    again = _start(w, kind, key)
    assert again.status_code == first.status_code, again.text
    assert _rows(w) == before


def test_a_failed_council_run_is_not_restarted(w):
    mission_id = _start(w, "council").json()["mission_id"]
    update_run_status(mission_id, "failed")
    _leave(w)
    refused = client.post(f"/missions/{mission_id}/retry", headers=headers())
    assert refused.status_code == 403, f"council work started for an inactive client: {refused.status_code}"
    assert council.get_run_record(mission_id)["status"] == "failed"


def test_a_failed_media_job_is_not_restarted(w):
    job = _start(w, "media").json()["job"]
    transition_media_job(job["job_id"], expected_version=job["version"], from_state=job["state"], to_state="FAILED",
                         actor=OWNER, reason="fixture", error="TRANSIENT: fixture")
    _leave(w)
    refused = client.post(f"/vnexus/media-jobs/{job['job_id']}/retry")
    assert refused.status_code == 403, f"media work started for an inactive client: {refused.status_code}"


def test_a_media_job_accepted_before_offboarding_may_finish(w):
    job = _start(w, "media").json()["job"]
    _leave(w)
    assert client.post(f"/vnexus/media-jobs/{job['job_id']}/authorize").status_code == 200


def test_a_local_experiment_does_not_start_but_a_finished_one_still_answers(w):
    def experiment(run: str):
        return client.post(f"{base}/{run}/local-experiment", json={"expected_version": 2})

    base, runs = f"/innovation/projects/{w['project']}/runs", []
    for objective in ("Improve quiet library discovery", "Improve quiet museum discovery"):
        made = client.post(base, json={**INNOVATION, "objective": objective}, headers=headers())
        runs.append(made.json()["run"]["run_id"])
        assert client.post(f"{base}/{runs[-1]}/tick", json={"expected_version": 1}).status_code == 200
    done = experiment(runs[0])
    assert done.status_code == 200 and done.json()["status"] == "COMPLETED", done.text
    _leave(w)
    before = _rows(w)
    again = experiment(runs[0])
    assert again.status_code == 200 and again.json()["fabric_run_id"] == done.json()["fabric_run_id"], again.text
    refused = experiment(runs[1])
    assert refused.status_code == 403, f"experiment work started for an inactive client: {refused.status_code} {refused.text[:200]}"
    assert "no new work starts" in refused.text and _rows(w) == before


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
def test_a_page_extraction_does_not_start(w, monkeypatch, status):
    monkeypatch.setenv("AMC_ENV", "local")
    monkeypatch.setenv("AMC_OBSCURA_ENABLED", "1")
    monkeypatch.setenv("AMC_OBSCURA_RUNTIME_IMAGE", "sha256:" + "a" * 64)
    monkeypatch.setattr("services.langgraph.api.routes.browser.available", lambda: True)
    _leave(w, status)
    before = _rows(w)
    refused = client.post(f"/browser/projects/{w['project']}/extractions", json={"html": "<h1>Fixture</h1>", "source_ref": "fixture:test"})
    assert refused.status_code == 403, f"extraction work started for an inactive client: {refused.status_code} {refused.text[:200]}"
    assert f"the client is {status}: no new work starts" in refused.text and _rows(w) == before
