"""A12: recorded measurements lead to traceable improvement candidates, and learning cannot promote itself."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from _project_os_support import TENANT, as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence.agency_kernel import create_evidence
from services.langgraph.persistence.database import json_param, table, transaction
from services.langgraph.persistence.projects import project_engagement_id

AUGUST = {"window_start": "2026-08-01", "window_end": "2026-08-31"}
SEPTEMBER = {"window_start": "2026-09-01", "window_end": "2026-09-30"}


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "analyst-1")


def record(pid: str, metric: str, value: float, window: dict = SEPTEMBER, *, status: int = 201, **extra) -> dict:
    body = {"metric_input": metric, "value": value, "unit": "count", "source_ref": "ga4:property-7/export-11", "scope": "website",
            "attribution_limits": "Last-click only; consent declines are not counted.", **window, **extra}
    response = client.post(f"/projects/{pid}/measurements", json=body)
    assert response.status_code == status, response.text
    return response.json()


def readings(pid: str) -> dict:
    return client.get(f"/projects/{pid}/measurements").json()


def reading(pid: str, metric_id: str, window: str | None = None) -> dict:
    rows = [r for r in readings(pid)["readings"] if r["metric_id"] == metric_id and (window is None or r["window"] == window)]
    assert len(rows) == 1, rows
    return rows[0]


def conversion(pid: str, window: dict, conversions: int, sessions: int = 1000, **extra) -> list[str]:
    return [record(pid, "conversions", conversions, window, **extra)["evidence_ref"],
            record(pid, "eligible_sessions", sessions, window, **extra)["evidence_ref"]]


def derive(pid: str) -> list[dict]:
    response = client.post(f"/projects/{pid}/improvements/derive")
    assert response.status_code == 200, response.text
    return response.json()["candidates"]


def failed_jobs(pid: str, failed: int, delivered: int, tenant: str = TENANT) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with transaction(write=True) as db:
        for index, status in enumerate(["FAILED"] * failed + ["DELIVERED"] * delivered):
            db.execute(
                f"INSERT INTO {table('scheduled_jobs')} (job_id, tenant_id, project_id, job_kind, due_at, status, idempotency_key, payload, block_reasons, attempts, created_at, updated_at) VALUES (?, ?, ?, 'PUBLISH', ?, ?, ?, ?, ?, 1, ?, ?)",
                (f"job-{uuid4().hex}", tenant, pid, now, status, f"{pid}-{index}", json_param({}), json_param([]), now, now))


def case(pid: str, *, status: str = "verified", source: str = "telemetry:qc") -> str:
    evidence_id = f"case-{uuid4().hex[:16]}"
    create_evidence(evidence_id, project_engagement_id(pid), TENANT, pid, "telemetry", "render acceptance", status, 1.0, source_ref=source)
    return f"evidence:{evidence_id}"


# ------------------------------------------------------------- measurement


def test_a_reading_keeps_its_source_definition_scope_time_and_limits():
    pid = new_project()["project_id"]
    refs = conversion(pid, SEPTEMBER, 40)
    row = reading(pid, "acquisition.conversion_rate")
    assert row["status"] == "MEASURED" and row["value"] == 0.04 and row["kind"] == "MARKETING"
    assert row["window"] == "2026-09-01/2026-09-30" and row["scope"] == "website"
    assert row["sources"] == ["ga4:property-7/export-11"] and sorted(row["evidence_refs"]) == sorted(refs)
    assert "Last-click only" in row["attribution_limits"] and row["definition"] and row["measured_at"]


def test_the_report_names_what_can_be_recorded():
    inputs = readings(new_project()["project_id"])["metric_inputs"]
    assert {"conversions", "search_clicks", "engagements"} <= set(inputs) and inputs == sorted(inputs)


def test_unrecorded_marketing_results_are_not_measured():
    pid = new_project()["project_id"]
    rows = [r for r in readings(pid)["readings"] if r["kind"] == "MARKETING"]
    assert {"acquisition.conversion_rate", "search.click_through_rate", "engagement.rate"} <= {r["metric_id"] for r in rows}
    assert all(r["status"] == "NOT_MEASURED" and r["value"] is None and r["reason"] for r in rows)


def test_operational_telemetry_is_kept_apart_from_marketing_outcomes():
    pid = new_project()["project_id"]
    failed_jobs(pid, failed=1, delivered=3)
    row = reading(pid, "scheduler.failure_rate")
    assert row["kind"] == "OPERATIONAL" and row["value"] == 0.25 and row["status"] == "MEASURED"
    assert "not a marketing" in row["attribution_limits"].lower()
    assert reading(pid, "production.cost")["status"] == "NOT_MEASURED"
    assert reading(pid, "publication.live_confirmed_rate")["status"] == "NOT_MEASURED"


def test_inputs_from_different_windows_are_never_combined():
    pid = new_project()["project_id"]
    record(pid, "conversions", 40, AUGUST)
    record(pid, "eligible_sessions", 1000, SEPTEMBER)
    rows = [r for r in readings(pid)["readings"] if r["metric_id"] == "acquisition.conversion_rate"]
    assert rows and all(r["status"] == "NOT_MEASURED" for r in rows)


def test_inputs_from_different_scopes_are_never_combined():
    pid = new_project()["project_id"]
    record(pid, "conversions", 40)
    record(pid, "eligible_sessions", 1000, scope="landing page")
    assert all(r["status"] == "NOT_MEASURED" for r in readings(pid)["readings"] if r["metric_id"] == "acquisition.conversion_rate")


def test_an_unattested_entry_is_not_a_measurement(monkeypatch):
    pid = new_project()["project_id"]
    as_user(monkeypatch, "operator-1", role="operator")
    assert record(pid, "qualified_leads", 900)["attested"] is False
    row = reading(pid, "acquisition.qualified_leads")
    assert row["status"] == "NOT_MEASURED" and "confirm" in row["reason"]


def test_an_unattested_entry_does_not_replace_a_confirmed_one(monkeypatch):
    pid = new_project()["project_id"]
    record(pid, "qualified_leads", 18)
    as_user(monkeypatch, "operator-1", role="operator")
    record(pid, "qualified_leads", 900)
    assert reading(pid, "acquisition.qualified_leads")["value"] == 18


def test_synthetic_results_are_labelled_and_never_replace_real_ones():
    pid = new_project()["project_id"]
    record(pid, "qualified_leads", 500, AUGUST, source_ref="synthetic://fixture/leads")
    assert reading(pid, "acquisition.qualified_leads", "2026-08-01/2026-08-31")["status"] == "SYNTHETIC"
    record(pid, "qualified_leads", 18)
    record(pid, "qualified_leads", 500, source_ref="synthetic://fixture/leads")
    row = reading(pid, "acquisition.qualified_leads", "2026-09-01/2026-09-30")
    assert row["status"] == "MEASURED" and row["value"] == 18


@pytest.mark.parametrize("bad", [
    {"metric_input": "vibes"}, {"window_start": "2026-10-01", "window_end": "2026-09-01"},
    {"window_end": "2999-01-01"}, {"value": "inf"}, {"value": "nan"}, {"source_ref": ""}, {"attribution_limits": ""},
])
def test_a_measurement_that_cannot_be_checked_is_refused(bad):
    pid = new_project()["project_id"]
    body = {"metric_input": "qualified_leads", "value": 1, "unit": "leads", "source_ref": "crm:export", "scope": "all",
            "attribution_limits": "CRM only", **SEPTEMBER, **bad}
    assert client.post(f"/projects/{pid}/measurements", json=body).status_code == 422


def test_measurements_stay_inside_their_project_and_tenant(monkeypatch):
    pid, other = new_project()["project_id"], new_project()["project_id"]
    record(pid, "qualified_leads", 18)
    assert reading(other, "acquisition.qualified_leads")["status"] == "NOT_MEASURED"
    as_user(monkeypatch, "outsider", tenant="tenant-elsewhere")
    for method, path in (("get", "measurements"), ("post", "improvements/derive"), ("get", "improvements")):
        assert getattr(client, method)(f"/projects/{pid}/{path}").status_code in {403, 404}


# -------------------------------------------------------------- candidates


def test_a_worse_result_becomes_a_candidate_that_names_its_evidence():
    pid = new_project()["project_id"]
    refs = conversion(pid, AUGUST, 60) + conversion(pid, SEPTEMBER, 40)
    [candidate] = derive(pid)
    assert candidate["kind"] == "CAMPAIGN_REVISION" and candidate["status"] == "PROPOSED"
    assert sorted(candidate["evidence_refs"]) == sorted(refs)
    assert "0.06" in candidate["statement"] and "0.04" in candidate["statement"]
    assert "cause" in candidate["limits"].lower()
    assert [b["value"] for b in candidate["basis"]] == [0.06, 0.04]


def test_a_better_result_and_a_single_window_propose_nothing():
    pid = new_project()["project_id"]
    conversion(pid, AUGUST, 40)
    assert derive(pid) == []
    conversion(pid, SEPTEMBER, 60)
    assert derive(pid) == []


def test_a_rising_cost_is_worse():
    pid = new_project()["project_id"]
    for window, spend in ((AUGUST, 100), (SEPTEMBER, 300)):
        record(pid, "acquisition_spend", spend, window)
        record(pid, "qualified_leads", 10, window)
    assert ["acquisition.cost_per_lead"] == [c["basis"][0]["metric_id"] for c in derive(pid)]


def test_synthetic_results_never_propose_a_change():
    pid = new_project()["project_id"]
    conversion(pid, AUGUST, 60, source_ref="synthetic://fixture/ga4")
    conversion(pid, SEPTEMBER, 40)
    assert derive(pid) == []


def test_windows_of_different_length_are_not_compared():
    pid = new_project()["project_id"]
    record(pid, "qualified_leads", 100, AUGUST)
    record(pid, "qualified_leads", 20, {"window_start": "2026-09-01", "window_end": "2026-09-07"})
    assert derive(pid) == []


def test_overlapping_windows_are_not_compared():
    pid = new_project()["project_id"]
    record(pid, "qualified_leads", 100, AUGUST)
    record(pid, "qualified_leads", 20, {"window_start": "2026-08-15", "window_end": "2026-09-14"})
    assert derive(pid) == []


def test_deriving_again_does_not_duplicate_a_candidate():
    pid = new_project()["project_id"]
    conversion(pid, AUGUST, 60)
    conversion(pid, SEPTEMBER, 40)
    first, second = derive(pid), derive(pid)
    assert first == second
    assert len(client.get(f"/projects/{pid}/improvements").json()["candidates"]) == 1


def test_an_open_candidate_goes_away_once_the_result_recovers():
    pid = new_project()["project_id"]
    candidate_with(pid)
    record(pid, "conversions", 90)
    assert derive(pid) == [] and client.get(f"/projects/{pid}/improvements").json()["candidates"] == []


def test_work_mostly_sent_back_proposes_an_optimization():
    pid = new_project()["project_id"]
    with transaction(write=True) as db:
        for index, kind in enumerate(["APPROVED", "REJECTED", "REJECTED"]):
            db.execute(
                f"INSERT INTO {table('project_events')} (event_id, tenant_id, project_id, sequence, event_type, actor, subject_ref, payload, created_at) VALUES (?, ?, ?, ?, ?, 'x', ?, ?, ?)",
                (f"ev-{uuid4().hex}", TENANT, pid, 900 + index, kind, f"content:c{index}:v1", json_param({}), datetime.now(timezone.utc).isoformat()))
    [candidate] = derive(pid)
    assert candidate["kind"] == "OPTIMIZATION" and "67%" in candidate["statement"]


def test_research_that_stopped_holding_proposes_a_refresh():
    pid = new_project()["project_id"]
    question = {"question_id": "demand", "area": "audience", "text": "Is there demand in the region?", "consequential": True}
    made = client.post(f"/projects/{pid}/research/questions", json=question)
    assert made.status_code == 201, made.text
    assert derive(pid) == []
    source = {"source_uri": "https://example.org/report", "domain": "market", "text": "Regional demand for speciality coffee rose in 2026.",
              "rights_class": "OPEN_LICENSE", "method": "IMPORTED", "question_id": "demand"}
    item = client.post(f"/projects/{pid}/research/sources", json=source)
    assert item.status_code == 201, item.text
    assert derive(pid) == []  # waiting for review is not lapsed
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('knowledge_items')} SET status = 'REJECTED' WHERE project_id = ?", (pid,))
    [candidate] = derive(pid)
    assert candidate["kind"] == "RESEARCH_REFRESH" and candidate["evidence_refs"][0].startswith("knowledge:")


def test_a_failing_scheduler_proposes_a_capability_improvement():
    pid = new_project()["project_id"]
    failed_jobs(pid, failed=2, delivered=2)
    [candidate] = derive(pid)
    assert candidate["kind"] == "CAPABILITY_IMPROVEMENT" and candidate["basis"][0]["kind"] == "OPERATIONAL"
    assert candidate["evidence_refs"]


def test_a_person_can_propose_a_design_system_revision_from_measured_evidence():
    pid = new_project()["project_id"]
    ref = record(pid, "engagements", 12)["evidence_ref"]
    body = {"kind": "DESIGN_SYSTEM_REVISION", "statement": "Raise the call-to-action contrast.", "evidence_refs": [ref]}
    made = client.post(f"/projects/{pid}/improvements", json=body)
    assert made.status_code == 201, made.text
    assert made.json()["candidate"]["evidence_refs"] == [ref]


def test_a_proposal_needs_evidence_that_holds_in_this_project(monkeypatch):
    pid, other = new_project()["project_id"], new_project()["project_id"]
    foreign = record(other, "engagements", 12)["evidence_ref"]
    synthetic = record(pid, "engagements", 12, source_ref="synthetic://x")["evidence_ref"]
    as_user(monkeypatch, "operator-1", role="operator")
    unattested = record(pid, "engagements", 12)["evidence_ref"]
    for refs in ([], [foreign], [synthetic], [unattested], ["report:1"], ["evidence:missing"]):
        body = {"kind": "OPTIMIZATION", "statement": "Do the thing", "evidence_refs": refs}
        assert client.post(f"/projects/{pid}/improvements", json=body).status_code == 422, refs


def candidate_with(pid: str) -> dict:
    conversion(pid, AUGUST, 60)
    conversion(pid, SEPTEMBER, 40)
    return derive(pid)[0]


def review(pid: str, candidate: dict, decision: str = "ACCEPT", **extra):
    return client.post(f"/projects/{pid}/improvements/{candidate['candidate_id']}/review",
                       json={"decision": decision, "reason": "Checked against the export", "expected_hash": candidate["content_hash"], **extra})


def test_accepting_a_candidate_changes_no_approved_decision(monkeypatch):
    pid = new_project()["project_id"]
    candidate = candidate_with(pid)
    before = client.get(f"/projects/{pid}/memory", params={"scope": "M2_PROJECT"}).json()
    as_user(monkeypatch, "governor", role="approver")
    accepted = review(pid, candidate)
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()["candidate"]
    assert body["status"] == "ACCEPTED" and body["reviewed_by"] == "governor" and "separate" in body["next_step"].lower()
    assert client.get(f"/projects/{pid}/memory", params={"scope": "M2_PROJECT"}).json() == before


def test_only_an_approver_reviews_a_candidate(monkeypatch):
    pid = new_project()["project_id"]
    candidate = candidate_with(pid)
    as_user(monkeypatch, "operator-1", role="operator")
    assert review(pid, candidate).status_code == 403


def test_a_person_cannot_accept_their_own_proposal(monkeypatch):
    pid = new_project()["project_id"]
    ref = record(pid, "engagements", 12)["evidence_ref"]
    made = client.post(f"/projects/{pid}/improvements", json={"kind": "OPTIMIZATION", "statement": "Shorter captions", "evidence_refs": [ref]}).json()["candidate"]
    assert review(pid, made).status_code == 403
    as_user(monkeypatch, "governor", role="approver")
    assert review(pid, made).status_code == 200


def test_new_evidence_reopens_a_reviewed_candidate(monkeypatch):
    pid = new_project()["project_id"]
    candidate = candidate_with(pid)
    assert review(pid, candidate, "DISMISS").json()["candidate"]["status"] == "DISMISSED"
    assert derive(pid)[0]["status"] == "DISMISSED"
    record(pid, "conversions", 10)
    [changed] = derive(pid)
    assert changed["status"] == "PROPOSED" and changed["content_hash"] != candidate["content_hash"]
    assert review(pid, candidate).status_code == 409


def test_a_candidate_cannot_be_reviewed_after_its_evidence_stops_holding():
    pid = new_project()["project_id"]
    candidate = candidate_with(pid)
    evidence_id = candidate["evidence_refs"][0].split(":", 1)[1]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_evidence')} SET epistemic_status = 'conflict' WHERE evidence_id = ?", (evidence_id,))
    assert review(pid, candidate).status_code == 409


@pytest.mark.parametrize("subject", ["improvement.candidate:x", "improvement.review:x"])
def test_candidates_and_reviews_cannot_be_forged_through_memory(subject):
    pid = new_project()["project_id"]
    body = {"scope": "M6_LEARNING", "authority": "LEARNING_SIGNAL", "subject_key": subject, "body": {"decision": "ACCEPT"}}
    assert client.post(f"/projects/{pid}/memory", json=body).status_code == 409


def test_performance_memory_cannot_claim_verified_evidence_without_a_measurement():
    pid = new_project()["project_id"]
    body = {"scope": "M5_PERFORMANCE", "authority": "VERIFIED_EVIDENCE", "subject_key": "ctr", "body": {"ctr": 0.4}}
    assert client.post(f"/projects/{pid}/memory", json=body).status_code == 422
    ref = record(pid, "engagements", 12)["evidence_ref"]
    assert client.post(f"/projects/{pid}/memory", json={**body, "source_refs": [ref]}).status_code == 422
    assert client.post(f"/projects/{pid}/memory", json={**body, "body": {"engagements": 12}, "source_refs": [ref]}).status_code == 201


# -------------------------------------------------------------- experiments


def experiment(pid: str, sample: int = 100) -> str:
    body = {"hypothesis": "Shorter hooks lift CTR", "target_metric": "ctr", "intervention": "3s hook", "sample_requirement": sample}
    return client.post(f"/projects/{pid}/experiments", json=body).json()["experiment"]["experiment_id"]


def conclude(pid: str, eid: str, ref: str, lift: float = 0.1, sample: int = 500):
    return client.post(f"/projects/{pid}/experiments/{eid}/conclude", json={"sample_size": sample, "lift": lift, "evidence_ref": ref})


def lift_evidence(pid: str, eid: str, lift: float = 0.1, sample: int = 500, **extra) -> str:
    return record(pid, "experiment_lift", lift, unit="ratio", experiment_id=eid, sample_size=sample, **extra)["evidence_ref"]


def test_an_experiment_is_not_adopted_on_a_reference_nobody_can_check():
    pid = new_project()["project_id"]
    done = conclude(pid, experiment(pid), "report:1").json()["experiment"]
    assert done["decision"] == "INCONCLUSIVE" and done["observed_result"]["decision_reason"] == "EVIDENCE_NOT_VERIFIED"


def test_an_experiment_is_adopted_on_its_own_recorded_result():
    pid = new_project()["project_id"]
    eid = experiment(pid)
    done = conclude(pid, eid, lift_evidence(pid, eid)).json()["experiment"]
    assert done["decision"] == "ADOPT"
    [candidate] = derive(pid)
    assert candidate["kind"] == "CAMPAIGN_REVISION" and f"experiment:{eid}" in candidate["evidence_refs"]


@pytest.mark.parametrize("claimed", [{"lift": 0.9}, {"sample": 9000}])
def test_an_experiment_claim_must_match_the_recorded_result(claimed):
    pid = new_project()["project_id"]
    eid = experiment(pid)
    assert conclude(pid, eid, lift_evidence(pid, eid), **claimed).json()["experiment"]["decision"] == "INCONCLUSIVE"


def test_another_experiments_result_does_not_count():
    pid = new_project()["project_id"]
    eid, other = experiment(pid), experiment(pid)
    assert conclude(pid, eid, lift_evidence(pid, other)).json()["experiment"]["decision"] == "INCONCLUSIVE"


def test_a_concluded_experiment_cannot_be_concluded_again():
    pid = new_project()["project_id"]
    eid = experiment(pid)
    ref = lift_evidence(pid, eid)
    assert conclude(pid, eid, ref).status_code == 200
    signals = len(client.get("/learning/signals").json()["signals"])
    assert conclude(pid, eid, ref).status_code == 409
    assert len(client.get("/learning/signals").json()["signals"]) == signals


def test_an_experiments_own_words_never_reach_the_shared_ledger():
    pid = new_project()["project_id"]
    secret = f"launch-{uuid4().hex}"
    body = {"hypothesis": secret, "target_metric": secret, "intervention": secret, "sample_requirement": 1}
    eid = client.post(f"/projects/{pid}/experiments", json=body).json()["experiment"]["experiment_id"]
    assert conclude(pid, eid, "report:1").status_code == 200
    assert secret not in client.get("/learning/signals").text


# ----------------------------------------------------------------- learning


def signal(refs: list[str], observation: str = "Local renders pass review more often", target: str = "routing_ranking") -> dict:
    response = client.post("/learning/signals", json={"observation": observation, "evidence_refs": refs, "target_heuristic": target})
    assert response.status_code == 201, response.text
    return response.json()


def promote(refs: list[str]) -> str:
    response = client.post("/learning/promotions", json={"signal_id": signal(refs)["signal_id"]})
    assert response.status_code == 201, response.text
    return response.json()["promotion"]["promotion_id"]


def advance(promotion: str, **evidence):
    return client.post(f"/learning/promotions/{promotion}/advance", json={"evidence": evidence})


def to_approval(source: str, held_out: list[str]) -> str:
    promotion = promote([case(source)])
    for step in ({"note": "dataset"}, {"note": "baseline"}, {"passed": True}, {"passed": True}, {"passed": True, "held_out_refs": held_out}, {"note": "proposal"}):
        response = advance(promotion, **step)
        assert response.status_code == 200, response.text
    assert response.json()["promotion"]["status"] == "AWAITING_HUMAN_APPROVAL"
    return promotion


@pytest.mark.parametrize("observation", ["Ask jane.doe@client.example about renders", "Call +1 415 555 0134 first", "Acme Launch prefers local renders"])
def test_private_customer_data_never_enters_the_shared_ledger(observation):
    new_project("Acme Launch")
    response = client.post("/learning/signals", json={"observation": observation, "evidence_refs": ["evidence:x"], "target_heuristic": "routing_ranking"})
    assert response.status_code == 422
    assert observation not in response.text


def test_private_customer_data_never_enters_agency_memory():
    new_project("Acme Launch")
    body = {"scope": "M0_AGENCY", "authority": "WORKING_CONTEXT", "subject_key": f"render.{uuid4().hex}"}
    assert client.post("/agency-memory", json={**body, "body": {"tip": "ACME LAUNCH likes blue"}}).status_code == 422
    assert client.post("/agency-memory", json={**body, "body": {"nested": [{"contact": "a@b.example"}]}}).status_code == 422
    assert client.post("/agency-memory", json={**body, "body": {"tip": "Render previews first"}}).status_code == 201


@pytest.mark.parametrize("make", ["free text", "synthetic", "unverified"])
def test_a_signal_cannot_enter_promotion_on_evidence_that_does_not_hold(make):
    pid = new_project()["project_id"]
    ref = {"free text": lambda: "ev:qc", "synthetic": lambda: case(pid, source="synthetic://x"), "unverified": lambda: case(pid, status="unverified")}[make]()
    assert client.post("/learning/promotions", json={"signal_id": signal([ref])["signal_id"]}).status_code == 409


def test_a_test_stage_without_a_result_does_not_pass():
    promotion = promote([case(new_project()["project_id"])])
    assert advance(promotion, note="d").status_code == advance(promotion, note="b").status_code == 200
    for unclear in ({"note": "looks fine"}, {"passed": None}, {"passed": "yes"}, {"passed": 1}):
        assert advance(promotion, **unclear).status_code == 422, unclear
    assert advance(promotion, passed=False).json()["promotion"]["status"] == "REJECTED"


def test_one_project_is_not_proof_that_a_pattern_generalises():
    source, other = new_project()["project_id"], new_project()["project_id"]
    own = case(source)
    promotion = promote([own])
    for step in ({"n": 1}, {"n": 2}, {"passed": True}, {"passed": True}):
        assert advance(promotion, **step).status_code == 200
    same_project = [case(source), case(source)]
    for refs in (None, [], [case(other)], [own, case(other)], same_project, [case(other), "report:2"], [case(other), case(other, source="fixture:x")]):
        evidence = {"passed": True} if refs is None else {"passed": True, "held_out_refs": refs}
        assert advance(promotion, **evidence).status_code == 422, refs
    twice = case(other)
    assert advance(promotion, passed=True, held_out_refs=[twice, twice]).status_code == 422
    assert advance(promotion, passed=True, held_out_refs=[case(other), case(source)]).json()["promotion"]["stage"] == "REGRESSION_COMPARISON"


def test_held_out_cases_come_only_from_projects_the_caller_can_open(monkeypatch):
    source, other = new_project()["project_id"], new_project()["project_id"]
    promotion = promote([case(source)])
    for step in ({"n": 1}, {"n": 2}, {"passed": True}, {"passed": True}):
        advance(promotion, **step)
    refs = [case(other), case(other)]
    as_user(monkeypatch, "analyst-2", projects=source)
    assert advance(promotion, passed=True, held_out_refs=refs).status_code == 422


def test_whoever_ran_the_tests_cannot_approve_the_promotion(monkeypatch):
    promotion = to_approval(new_project()["project_id"], [case(new_project()["project_id"]), case(new_project()["project_id"])])
    assert advance(promotion, approved=True).status_code == 403
    as_user(monkeypatch, "governor", role="approver")
    assert advance(promotion, note="fine").status_code == 422
    done = advance(promotion, approved=True).json()["promotion"]
    assert done["stage"] == "HUMAN_APPROVAL" and done["approved_by"] == "governor"


def test_an_approver_can_refuse_a_promotion(monkeypatch):
    promotion = to_approval(new_project()["project_id"], [case(new_project()["project_id"]), case(new_project()["project_id"])])
    as_user(monkeypatch, "governor", role="approver")
    refused = advance(promotion, approved=False).json()["promotion"]
    assert refused["status"] == "REJECTED" and not refused["approved_by"]


def test_only_an_approver_promotes_or_revokes(monkeypatch):
    promotion = to_approval(new_project()["project_id"], [case(new_project()["project_id"]), case(new_project()["project_id"])])
    as_user(monkeypatch, "governor", role="approver")
    assert advance(promotion, approved=True).status_code == 200
    as_user(monkeypatch, "operator-1", role="operator")
    assert advance(promotion, version="v1").status_code == 403
    as_user(monkeypatch, "governor", role="approver")
    assert advance(promotion, version="v1").json()["promotion"]["status"] == "PROMOTED"
    as_user(monkeypatch, "operator-1", role="operator")
    assert advance(promotion, observed="steady").json()["promotion"]["stage"] == "MONITOR"
    watched = advance(promotion, observed="worse").json()["promotion"]["evidence"]["MONITOR"]
    assert watched["observed"] == "worse" and [entry["observed"] for entry in watched["earlier"]] == ["steady"]
    assert advance(promotion, rollback=True).status_code == 403
    as_user(monkeypatch, "governor", role="approver")
    assert advance(promotion, rollback=True, reason="worse on new cases").json()["promotion"]["status"] == "ROLLED_BACK"


def test_who_recorded_a_stage_comes_from_the_server():
    promotion = promote([case(new_project()["project_id"])])
    body = advance(promotion, note="x", recorded_by="someone-else").json()["promotion"]
    assert body["evidence"]["DATASET"]["recorded_by"] == "analyst-1"


def test_accepting_a_capability_improvement_only_quarantines_a_signal(monkeypatch):
    pid = new_project("Zephyrine Bakery")["project_id"]
    failed_jobs(pid, failed=2, delivered=2)
    [candidate] = derive(pid)
    as_user(monkeypatch, "governor", role="approver")
    response = review(pid, candidate)
    assert response.status_code == 200, response.text
    accepted = response.json()["candidate"]
    ledger = client.get("/learning/signals").json()
    entry = next(s for s in ledger["signals"] if s["id"] == accepted["learning_signal_id"])
    assert entry["status"] == "QUARANTINED" and entry["evidence_refs"] == candidate["evidence_refs"]
    assert "Zephyrine" not in entry["observation"] and pid not in entry["observation"]
    assert ledger["chain_valid"] is True
    again = review(pid, candidate)
    assert again.status_code == 409


def test_a_project_named_with_an_ordinary_word_does_not_block_the_systems_own_wording(monkeypatch):
    tenant = f"tenant-words-{uuid4().hex[:8]}"
    as_user(monkeypatch, "analyst-1", tenant=tenant)
    pid = new_project("Work")["project_id"]
    failed_jobs(pid, failed=1, delivered=1, tenant=tenant)
    [candidate] = derive(pid)
    assert review(pid, candidate).status_code == 200
    assert conclude(pid, experiment(pid), "report:1").status_code == 200


def test_the_post_mortem_reports_recorded_marketing_results():
    pid = new_project()["project_id"]
    path = f"/projects/{pid}/learning/post-mortem"
    assert client.get(path).json()["campaign_performance"] == "UNKNOWN_NO_OBSERVED_METRICS"
    record(pid, "qualified_leads", 18)
    assert client.get(path).json()["campaign_performance"] == "OBSERVED_SEE_MEASUREMENTS"
