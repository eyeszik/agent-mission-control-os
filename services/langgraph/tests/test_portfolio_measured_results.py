"""The portfolio reports a performance result only when one was measured and confirmed."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from test_measured_improvement import AUGUST, record

UNKNOWN = "UNKNOWN_NO_OBSERVED_METRICS"


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "analyst-1")
    return new_project()["project_id"]


def results(pid: str) -> tuple:
    row = next(row for row in client.get("/portfolio").json()["projects"] if row["project_id"] == pid)
    return row["performance"], row["search_visibility"]


def test_a_note_is_not_an_observed_result(pid):
    note = {"scope": "M5_PERFORMANCE", "authority": "WORKING_CONTEXT", "subject_key": "search.ctr", "body": {"note": "Probably about 90%"}}
    assert client.post(f"/projects/{pid}/memory", json=note).status_code == 201
    assert results(pid) == (UNKNOWN, UNKNOWN)


def test_confirmed_measurements_are_counted(pid):
    record(pid, "search_clicks", 30)
    record(pid, "search_impressions", 1000)
    record(pid, "qualified_leads", 18)
    assert results(pid) == ({"observed_records": 2}, {"observed_records": 1})


def test_unconfirmed_synthetic_and_foreign_numbers_are_not_counted(monkeypatch, pid):
    record(pid, "qualified_leads", 500, AUGUST, source_ref="synthetic://fixture/leads")
    record(new_project()["project_id"], "qualified_leads", 18)
    as_user(monkeypatch, "operator-1", role="operator")
    record(pid, "new_customer_revenue", 900)
    assert results(pid) == (UNKNOWN, UNKNOWN)
