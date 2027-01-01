"""A verified performance figure is the number its cited measurements show, not one typed beside them. FICTIONAL data."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from test_measured_improvement import AUGUST, SEPTEMBER, conversion, record

RATE = "acquisition.conversion_rate"


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "analyst-1")
    return new_project()["project_id"]


def save(pid: str, body: dict, refs: list[str], authority: str = "VERIFIED_EVIDENCE"):
    return client.post(f"/projects/{pid}/memory", json={"scope": "M5_PERFORMANCE", "authority": authority, "subject_key": "conversion",
                                                         "body": body, "source_refs": refs})


def winner(pid: str):
    return client.get(f"/projects/{pid}/memory/resolve", params={"subject_key": "conversion"}).json()["winner"]


def refused(pid: str, body: dict, refs: list[str]) -> str:
    response = save(pid, body, refs)
    assert response.status_code == 422, response.text
    assert winner(pid) is None
    return response.text


def test_the_recorded_number_and_the_rate_worked_out_from_it_are_accepted(pid):
    refs = conversion(pid, SEPTEMBER, 20)
    body = {"conversions": 20, RATE: 0.02, "window": "2026-09-01/2026-09-30", "scope": "website"}
    assert save(pid, body, refs).status_code == 201
    assert winner(pid)["body"] == body


@pytest.mark.parametrize("body", [
    {RATE: 0.2}, {"conversions": 200}, {"conversions": 1000}, {"conversions": 20, RATE: 0.2}, {"conversions": "20"},
    {"eligible_sessions": True}, {"conversions": 10**400}, {"conversions": [20]}, {"conversions": {"value": 20}}])
def test_a_figure_the_measurements_do_not_show_is_refused(pid, body):
    refused(pid, body, conversion(pid, SEPTEMBER, 20))


@pytest.mark.parametrize("body", [{}, {"window": "2026-09-01/2026-09-30"}, {"conversions": 20, "ctr": 0.2}, {"conversions": 20, "note": "up 20%"}])
def test_verified_performance_holds_measured_figures_and_nothing_else(pid, body):
    refused(pid, body, conversion(pid, SEPTEMBER, 20))


@pytest.mark.parametrize("claimed", [{"window": "2026-08-01/2026-08-31"}, {"scope": "newsletter"}])
def test_a_true_number_cannot_be_moved_to_another_period_or_place(pid, claimed):
    refused(pid, {"conversions": 20, **claimed}, conversion(pid, SEPTEMBER, 20))


def test_figures_from_different_periods_are_not_combined(pid):
    refs = [record(pid, "conversions", 20, AUGUST)["evidence_ref"], record(pid, "eligible_sessions", 1000, SEPTEMBER)["evidence_ref"]]
    refused(pid, {RATE: 0.02}, refs)
    refused(pid, {"conversions": 20, "eligible_sessions": 1000}, refs)


def test_a_rate_needs_every_measurement_it_is_worked_out_from(pid):
    refs = conversion(pid, SEPTEMBER, 20)
    refused(pid, {RATE: 0.02}, refs[:1])


def test_a_corrected_number_replaces_the_one_it_corrects(pid):
    old = record(pid, "conversions", 200)["evidence_ref"]
    new = record(pid, "conversions", 20)["evidence_ref"]
    refused(pid, {"conversions": 200}, [old])
    refused(pid, {"conversions": 200}, [old, new])
    assert save(pid, {"conversions": 20}, [new]).status_code == 201


def test_unconfirmed_synthetic_and_foreign_measurements_prove_nothing(monkeypatch, pid):
    synthetic = record(pid, "conversions", 20, source_ref="synthetic:demo")["evidence_ref"]
    foreign = record(new_project()["project_id"], "conversions", 20)["evidence_ref"]
    as_user(monkeypatch, "helper", role="operator")
    unconfirmed = record(pid, "conversions", 20)["evidence_ref"]
    for ref in (synthetic, foreign, unconfirmed):
        assert "confirmed measurement" in refused(pid, {"conversions": 20}, [ref])


def test_a_working_note_is_free_text_but_is_checked_when_promoted(pid):
    refs = conversion(pid, SEPTEMBER, 20)
    wrong = save(pid, {RATE: 0.2}, refs, "WORKING_CONTEXT").json()["memory"]["memory_id"]
    promote = lambda memory_id: client.post(f"/projects/{pid}/memory/{memory_id}/promote", json={"to_authority": "VERIFIED_EVIDENCE"})  # noqa: E731
    assert promote(wrong).status_code == 422 and winner(pid)["authority"] == "WORKING_CONTEXT"
    right = save(pid, {RATE: 0.02}, refs, "WORKING_CONTEXT").json()["memory"]["memory_id"]
    assert promote(right).status_code == 200 and winner(pid)["authority"] == "VERIFIED_EVIDENCE"


def test_each_experiments_result_is_checked_on_its_own(pid):
    first, second = (record(pid, "experiment_lift", lift, unit="ratio", experiment_id=name, sample_size=500)["evidence_ref"]
                     for name, lift in (("exp-a", 0.1), ("exp-b", 0.3)))
    refused(pid, {"experiment_lift": 0.3, "experiment_id": "exp-a"}, [first, second])
    assert save(pid, {"experiment_lift": 0.1, "experiment_id": "exp-a"}, [first]).status_code == 201
