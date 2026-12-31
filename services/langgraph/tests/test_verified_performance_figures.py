"""A verified performance figure is the measured one, and the portfolio counts only what was measured."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from test_measured_improvement import AUGUST, case, conversion, reading, record

VERIFIED = "VERIFIED_EVIDENCE"
WINDOW = "2026-09-01/2026-09-30"
RATE = "acquisition.conversion_rate"


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "analyst-1")
    return new_project()["project_id"]


def save(pid: str, metric: str, value: object, refs: list[str], *, authority: str = VERIFIED, subject: str | None = None, **body):
    figure = {"metric": metric, "value": value, "window": WINDOW, "scope": "website", **body}
    return client.post(f"/projects/{pid}/memory", json={"scope": "M5_PERFORMANCE", "authority": authority, "subject_key": subject or metric,
                                                         "body": figure, "source_refs": refs})


def winner(pid: str, subject: str) -> dict | None:
    return client.get(f"/projects/{pid}/memory/resolve", params={"subject_key": subject}).json()["winner"]


def portfolio_row(pid: str) -> dict:
    return next(row for row in client.get("/portfolio").json()["projects"] if row["project_id"] == pid)


def test_a_figure_that_differs_from_its_measurement_is_not_verified(pid):
    ref = record(pid, "engagements", 12)["evidence_ref"]
    refused = save(pid, "engagements", 9000, [ref])
    assert refused.status_code == 422, f"a wrong figure was saved as verified: {refused.text}"
    assert "12" in refused.text and winner(pid, "engagements") is None
    assert save(pid, "engagements", 12, [ref]).status_code == 201


def test_a_calculated_rate_is_checked_against_the_measurements_it_comes_from(pid):
    refs = conversion(pid, {"window_start": "2026-09-01", "window_end": "2026-09-30"}, 40)
    assert save(pid, RATE, 0.4, refs).status_code == 422
    assert save(pid, RATE, 0.04, refs[:1]).status_code == 422            # half of the evidence
    assert save(pid, RATE, reading(pid, RATE)["value"], refs).status_code == 201


@pytest.mark.parametrize("wrong", [
    {"window": "2026-08-01/2026-08-31"}, {"scope": "every channel"}, {"unit": "people"}, {"subject": "sales.cac"},
    {"note": "Engagement tripled."}, {"value": "12"}, {"value": True}, {"value": None}, {"metric": ["engagements"]},
])
def test_a_figure_with_another_meaning_is_not_verified(pid, wrong):
    ref = record(pid, "engagements", 12)["evidence_ref"]
    claim = {"metric": "engagements", "value": 12, "refs": [ref], "subject": "engagements", **wrong}
    refused = save(pid, **claim)
    assert refused.status_code == 422, f"{wrong} was saved as verified: {refused.text}"


def test_evidence_that_is_not_a_measurement_supports_no_figure(pid):
    assert save(pid, "engagements", 12, [case(pid)]).status_code == 422


def test_a_corrected_measurement_replaces_the_old_figure(pid):
    old = record(pid, "engagements", 12)["evidence_ref"]
    new = record(pid, "engagements", 15)["evidence_ref"]
    assert save(pid, "engagements", 12, [old, new]).status_code == 422
    assert save(pid, "engagements", 15, [new]).status_code == 201


def test_promoting_a_note_checks_its_figure_too(pid):
    ref = record(pid, "engagements", 12)["evidence_ref"]
    codes = []
    for value in (9000, 12):
        note = save(pid, "engagements", value, [ref], authority="WORKING_CONTEXT").json()["memory"]
        codes.append(client.post(f"/projects/{pid}/memory/{note['memory_id']}/promote", json={"to_authority": VERIFIED}).status_code)
    assert codes == [422, 200]
    assert winner(pid, "engagements")["body"]["value"] == 12


def test_a_note_is_not_an_observed_result_in_the_portfolio(pid):
    assert save(pid, "search.click_through_rate", 0.9, [], authority="WORKING_CONTEXT", note="A guess").status_code == 201
    row = portfolio_row(pid)
    assert (row["performance"], row["search_visibility"]) == ("UNKNOWN_NO_OBSERVED_METRICS",) * 2


def test_the_portfolio_counts_confirmed_measurements(monkeypatch, pid):
    record(pid, "search_clicks", 30)
    record(pid, "search_impressions", 1000)
    record(pid, "qualified_leads", 18)
    record(pid, "qualified_leads", 500, AUGUST, source_ref="synthetic://fixture/leads")
    as_user(monkeypatch, "operator-1", role="operator")
    record(pid, "new_customer_revenue", 900)
    row = portfolio_row(pid)
    assert row["performance"] == {"observed_records": 2} and row["search_visibility"] == {"observed_records": 1}
