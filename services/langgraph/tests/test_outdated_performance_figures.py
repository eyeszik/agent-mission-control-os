"""A saved figure stops counting as verified once its measurements say something else, and nobody writes their own
promotion record. FICTIONAL data."""

from __future__ import annotations

import pytest

from _project_os_support import TENANT, as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.intake.context import compile_context
from services.langgraph.persistence.database import json_param, table, transaction
from test_measured_improvement import AUGUST, SEPTEMBER, conversion, record
from test_verified_performance_figures import RATE, save, winner


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "analyst-1")
    return new_project()["project_id"]


def resolved(pid: str) -> dict:
    return client.get(f"/projects/{pid}/memory/resolve", params={"subject_key": "conversion"}).json()


def listed(pid: str) -> dict[str, dict]:
    return {r["memory_id"]: r for r in client.get(f"/projects/{pid}/memory", params={"scope": "M5_PERFORMANCE"}).json()["memory"]}


def saved(pid: str, body: dict, refs: list[str], authority: str = "VERIFIED_EVIDENCE") -> str:
    response = save(pid, body, refs, authority)
    assert response.status_code == 201, response.text
    return response.json()["memory"]["memory_id"]


def assert_outdated(pid: str, memory_id: str) -> None:
    found = resolved(pid)
    assert found["winner"] is None or found["winner"]["memory_id"] != memory_id
    assert memory_id in found["stale"]
    assert listed(pid)[memory_id]["outdated"] is True


@pytest.mark.parametrize("body", [{"conversions": 20}, {RATE: 0.02}])
def test_a_corrected_measurement_makes_the_saved_figure_outdated(pid, body):
    memory_id = saved(pid, body, conversion(pid, SEPTEMBER, 20))
    assert listed(pid)[memory_id]["outdated"] is False
    record(pid, "conversions", 30)
    assert_outdated(pid, memory_id)


def test_work_that_needs_the_figure_is_told_it_is_stale(pid):
    saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20))
    record(pid, "conversions", 30)
    capsule, _ = compile_context(tenant_id=TENANT, project_id=pid, subjects={"conversion": "VERIFIED_EVIDENCE"})
    assert "conversion" in capsule.model_dump_json() and "UNRESOLVED_STALE" in _receipt(pid)


def _receipt(pid: str) -> str:
    return compile_context(tenant_id=TENANT, project_id=pid, subjects={"conversion": "VERIFIED_EVIDENCE"})[1].model_dump_json()


def test_the_corrected_figure_replaces_the_outdated_one(pid):
    old = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20))
    new = saved(pid, {"conversions": 30}, [record(pid, "conversions", 30)["evidence_ref"]])
    assert winner(pid)["memory_id"] == new and listed(pid)[old]["status"] == "SUPERSEDED"


def test_an_outdated_figure_does_not_hold_back_a_working_note(pid):
    old = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20))
    assert save(pid, {"note": "looks low"}, [], "WORKING_CONTEXT").json()["status"] == "QUARANTINED"
    record(pid, "conversions", 30)
    note = saved(pid, {"note": "being checked"}, [], "WORKING_CONTEXT")
    assert winner(pid)["memory_id"] == note and listed(pid)[old]["status"] == "SUPERSEDED"


def test_the_same_number_recorded_again_changes_nothing(pid):
    memory_id = saved(pid, {"conversions": 20, RATE: 0.02}, conversion(pid, SEPTEMBER, 20))
    record(pid, "conversions", 20)
    record(pid, "conversions", 30, AUGUST)
    record(pid, "conversions", 30, scope="newsletter")
    assert winner(pid)["memory_id"] == memory_id


def test_a_correction_nobody_has_confirmed_changes_nothing(monkeypatch, pid):
    memory_id = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20))
    as_user(monkeypatch, "helper", role="operator")
    record(pid, "conversions", 30)
    assert winner(pid)["memory_id"] == memory_id


def test_a_measurement_that_no_longer_holds_makes_the_figure_outdated(pid):
    ref = record(pid, "conversions", 20)["evidence_ref"]
    memory_id = saved(pid, {"conversions": 20}, [ref])
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_evidence')} SET epistemic_status = 'conflict' WHERE evidence_id = ?", (ref.split(":", 1)[1],))
    assert_outdated(pid, memory_id)


@pytest.mark.parametrize("body", [{"ctr": 0.4}, {"conversions": 20, "promoted_by": "Conversion rate was 20%"}])
def test_a_figure_saved_before_the_check_existed_is_outdated_too(pid, body):
    memory_id = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20))
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('memory_records')} SET body = ? WHERE memory_id = ?", (json_param(body), memory_id))
    assert_outdated(pid, memory_id)


def test_a_promoted_figure_holds_until_it_is_corrected(pid):
    note = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20), "WORKING_CONTEXT")
    assert client.post(f"/projects/{pid}/memory/{note}/promote", json={"to_authority": "VERIFIED_EVIDENCE"}).status_code == 200
    held = winner(pid)
    assert held["authority"] == "VERIFIED_EVIDENCE" and held["body"]["promoted_by"] == "analyst-1" and held["body"]["promoted_from"] == note
    record(pid, "conversions", 30)
    assert_outdated(pid, held["memory_id"])


def test_the_same_figure_can_be_saved_again_on_new_evidence(pid):
    ref = record(pid, "conversions", 20)["evidence_ref"]
    old = saved(pid, {"conversions": 20}, [ref])
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_evidence')} SET epistemic_status = 'conflict' WHERE evidence_id = ?", (ref.split(":", 1)[1],))
    renewed = record(pid, "conversions", 20)["evidence_ref"]
    assert_outdated(pid, old)
    new = saved(pid, {"conversions": 20}, [renewed])
    held = winner(pid)
    assert held["memory_id"] == new != old and held["source_refs"] == [renewed] and listed(pid)[old]["status"] == "SUPERSEDED"


def test_the_same_number_in_another_period_does_not_keep_a_corrected_figure(pid):
    """August is cited only for its sessions, so August's conversions never supported September's figure."""
    refs = [record(pid, "conversions", 20, SEPTEMBER)["evidence_ref"], record(pid, "eligible_sessions", 1000, AUGUST)["evidence_ref"]]
    memory_id = saved(pid, {"conversions": 20}, refs)
    record(pid, "conversions", 30, SEPTEMBER)
    record(pid, "conversions", 20, AUGUST)
    assert_outdated(pid, memory_id)


@pytest.mark.parametrize("good_until, status", [("2026-01-01T00:00:00+00:00", "ACTIVE"), ("2999-01-01T00:00:00+00:00", "DUPLICATE")])
def test_a_figure_past_its_date_can_be_confirmed_again(pid, good_until, status):
    refs = conversion(pid, SEPTEMBER, 20)
    request = {"scope": "M5_PERFORMANCE", "authority": "VERIFIED_EVIDENCE", "subject_key": "conversion", "body": {"conversions": 20}, "source_refs": refs}
    old = client.post(f"/projects/{pid}/memory", json={**request, "fresh_until": good_until}).json()["memory"]["memory_id"]
    again = client.post(f"/projects/{pid}/memory", json=request).json()
    assert again["status"] == status
    assert winner(pid)["memory_id"] == again["memory"]["memory_id"]
    assert listed(pid)[old]["status"] == ("SUPERSEDED" if status == "ACTIVE" else "ACTIVE")


# -------------------------------------------------------- promotion records


@pytest.mark.parametrize("field", ["promoted_by", "promoted_from"])
@pytest.mark.parametrize("scope", ["M2_PROJECT", "M4_EVIDENCE", "M5_PERFORMANCE"])
def test_nobody_writes_their_own_promotion_record(pid, scope, field):
    refs = conversion(pid, SEPTEMBER, 20)
    authority = "VERIFIED_EVIDENCE" if scope == "M5_PERFORMANCE" else "WORKING_CONTEXT"
    refused = client.post(f"/projects/{pid}/memory", json={"scope": scope, "authority": authority, "subject_key": "conversion",
                                                            "body": {"conversions": 20, field: "someone-else"}, "source_refs": refs})
    assert refused.status_code == 422 and "promot" in refused.text and winner(pid) is None


def test_agency_memory_takes_no_promotion_record_either(pid):
    body = {"scope": "M0_AGENCY", "authority": "WORKING_CONTEXT", "subject_key": f"tip.{pid}", "body": {"tip": "short hooks", "promoted_by": "someone-else"}}
    assert client.post("/agency-memory", json=body).status_code == 422


def test_promotion_replaces_a_promotion_record_forged_earlier(monkeypatch, pid):
    note = saved(pid, {"conversions": 20}, conversion(pid, SEPTEMBER, 20), "WORKING_CONTEXT")
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('memory_records')} SET body = ? WHERE memory_id = ?", (json_param({"conversions": 20, "promoted_by": "someone-else"}), note))
    promoted = client.post(f"/projects/{pid}/memory/{note}/promote", json={"to_authority": "VERIFIED_EVIDENCE"})
    assert promoted.status_code == 200 and promoted.json()["memory"]["body"]["promoted_by"] == "analyst-1"
