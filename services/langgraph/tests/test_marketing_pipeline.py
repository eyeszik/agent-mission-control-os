"""Opt-in method guidance on the live pipeline, through the real HTTP routes."""

from __future__ import annotations

import json
import os
import uuid

import pytest

from services.langgraph.agency.skills.marketing import context, pipeline, service
from services.langgraph.agency.skills.marketing.router import MAX_METHODS
from services.langgraph.graph.agency.llm import GenerationOutcome
from services.langgraph.persistence.runs import get_run_record
from services.langgraph.tests._project_os_support import as_user, client, new_project

SOURCE = os.environ.get("AMC_MARKETING_SKILLS_SOURCE", "").strip()
MARKER = "Reference procedures chosen by the operator"
TASK = "Write a cold outreach email to prospects."


@pytest.fixture
def projects(monkeypatch, tmp_path):
    """Two projects of one fresh tenant; the caller may work in both."""
    monkeypatch.setenv("AMC_EXPORT_ROOT", str(tmp_path / "exports"))
    monkeypatch.setenv("AMC_OBJECT_STORAGE_BACKEND", "local")
    as_user(monkeypatch, "olivia", role="operator", tenant=f"tenant-mktg-{uuid.uuid4().hex[:8]}")
    return new_project("Guided")["project_id"], new_project("Other")["project_id"]


@pytest.fixture
def prompts(monkeypatch):
    """A provider that answers, so guidance can be applied; records what it saw."""
    seen: dict[str, str] = {}

    def fake_generate(prompt, fallback, **kwargs):
        seen[kwargs["schema_version"]] = prompt
        return GenerationOutcome(data=fallback, mode="PROVIDER_SUCCESS", provider="test-provider", model="test-model",
                                 schema_version=kwargs["schema_version"], prompt_version="test-v1", prompt_hash="0" * 64,
                                 attempts=1, started_at="2026-01-01T00:00:00+00:00",
                                 completed_at="2026-01-01T00:00:01+00:00", fallback_used=False)

    monkeypatch.setattr("services.langgraph.graph.agency.nodes.generate_structured", fake_generate)
    return seen


def _brief(project, role_id="brand_strategist", method_id="marketing-psychology"):
    res = client.post(f"/projects/{project}/marketing/briefs",
                      json={"role_id": role_id, "objective": TASK, "method_ids": [method_id]})
    assert res.status_code == 201, res.text
    return res.json()["artifact_id"]


def _run(project, ids):
    body = {"project_id": project, "brief": {"brand_name": "Northwind", "target_audience": "Ops teams"}}
    if ids is not None:
        body["method_brief_ids"] = ids
    return client.post("/agency/runs", json=body, headers={"Idempotency-Key": str(uuid.uuid4())})


def test_a_run_without_briefs_is_unchanged(projects, prompts):
    run = _run(projects[0], None)
    assert run.status_code == 201, run.text
    assert "method_guidance" not in run.json()
    assert not any(MARKER in prompt for prompt in prompts.values())
    assert pipeline.METADATA_KEY not in get_run_record(run.json()["run_id"])["metadata"]


@pytest.mark.skipif(not SOURCE, reason="set AMC_MARKETING_SKILLS_SOURCE to the pinned archive")
def test_the_brief_guides_only_the_stage_of_its_role(projects, prompts):
    run = _run(projects[0], [_brief(projects[0])])
    assert run.status_code == 201, run.text
    records = run.json()["method_guidance"]
    assert [(r["stage"], r["method_id"], r["status"]) for r in records] == [
        ("brand_strategy", "marketing-psychology", "APPLIED")]
    assert MARKER in prompts["brand-strategy-v1"]
    assert '<procedure method="marketing-psychology">' in prompts["brand-strategy-v1"]
    assert all(MARKER not in text for key, text in prompts.items() if key != "brand-strategy-v1")
    fetched = client.get(f"/agency/runs/{run.json()['run_id']}").json()
    assert fetched["method_guidance"] == records


def test_without_the_source_nothing_is_claimed_as_applied(projects, prompts, monkeypatch):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    run = _run(projects[0], [_brief(projects[0])])
    assert run.status_code == 201, run.text
    assert [r["status"] for r in run.json()["method_guidance"]] == ["SOURCE_UNAVAILABLE"]
    assert MARKER not in prompts["brand-strategy-v1"]


@pytest.mark.skipif(not SOURCE, reason="set AMC_MARKETING_SKILLS_SOURCE to the pinned archive")
def test_a_degraded_stage_does_not_report_the_method_as_applied(projects, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    run = _run(projects[0], [_brief(projects[0])])
    assert run.status_code == 201, run.text
    assert [r["status"] for r in run.json()["method_guidance"]] == ["NOT_APPLIED_DEGRADED"]


def test_a_brief_no_stage_can_use_is_refused_before_a_run_exists(projects, prompts):
    res = _run(projects[0], [_brief(projects[0], "market_researcher", "customer-research")])
    assert res.status_code == 422 and "no generating stage" in res.text
    assert not prompts


def test_an_unknown_or_foreign_brief_is_refused(projects, prompts):
    mine = _brief(projects[0])
    assert _run(projects[0], ["art-missing"]).status_code == 404
    assert _run(projects[1], [mine]).status_code == 404
    assert not prompts


def test_more_briefs_than_the_limit_are_refused(projects):
    assert _run(projects[0], [f"art-{n}" for n in range(pipeline.MAX_BRIEFS + 1)]).status_code == 422


def test_settle_only_downgrades_applied_records():
    records = [{"status": pipeline.APPLIED}, {"status": "SOURCE_UNAVAILABLE"}]
    assert pipeline.settle(records, degraded=False) == records
    assert [r["status"] for r in pipeline.settle(records, degraded=True)] == [
        pipeline.NOT_APPLIED_DEGRADED, "SOURCE_UNAVAILABLE"]


def _hand_written_brief(project, content):
    """A brief written through the generic artifact route, which skips every creation-time check."""
    res = client.post(f"/projects/{project}/artifacts", json={
        "artifact_key": f"hand-{uuid.uuid4().hex[:8]}", "artifact_type": service.BRIEF_TYPE,
        "subtype": service.BRIEF_SUBTYPE, "content_text": content})
    assert res.status_code == 201, res.text
    return res.json()["artifact"]["artifact_id"]


def _claiming(approved):
    """A voiced method with whatever identity claim the writer likes."""
    method = {"method_id": "copywriting", "capability": "copywriting", "artifact_type": "copy_system",
              "required_inputs": [], "procedure_status": "LOADED", "procedure_sha256": None}
    identity = {"brand_id": None, "approved": approved, "resolution_hash": None, "gap": None}
    return json.dumps({"brief_schema": service.BRIEF_SCHEMA, "objective": TASK, "role_id": "copywriter",
                       "methods": [method], "identity": identity, "authority": "PROCEDURAL_NON_AUTHORITATIVE"})


@pytest.mark.parametrize("approved", [False, True])
def test_a_stored_identity_claim_is_not_proof(projects, prompts, approved):
    res = _run(projects[0], [_hand_written_brief(projects[0], _claiming(approved))])
    assert res.status_code == 409, res.text
    assert res.json()["error"]["code"] == "MARKETING_BRIEF_BLOCKED"
    assert not prompts


def test_an_unreadable_brief_does_not_hide_the_others(projects):
    good = _brief(projects[0])
    bad = _hand_written_brief(projects[0], "not a brief")
    listed = client.get(f"/projects/{projects[0]}/marketing/briefs")
    assert listed.status_code == 200, listed.text
    assert [b["artifact_id"] for b in listed.json()["briefs"]] == [good]
    assert _run(projects[0], [bad]).status_code == 422


def test_a_hand_written_brief_cannot_exceed_the_method_limit(projects, prompts):
    brief = json.loads(_claiming(False))
    brief["role_id"] = "brand_strategist"
    brief["methods"] = [dict(brief["methods"][0], method_id="marketing-psychology")] * (MAX_METHODS + 1)
    res = _run(projects[0], [_hand_written_brief(projects[0], json.dumps(brief))])
    assert res.status_code == 422, res.text
    assert not prompts
