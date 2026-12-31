"""``promoted_from`` and ``promoted_by`` say who approved a record, so only a promotion writes them. FICTIONAL data."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence.database import json_param, table, transaction
from test_measured_improvement import SEPTEMBER, conversion

MARKS = ("promoted_by", "promoted_from")
CLAIM = "Conversion rate was 20%"


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "analyst-1")
    return new_project()["project_id"]


def save(pid: str, scope: str, authority: str, body: dict, refs: list[str]):
    return client.post(f"/projects/{pid}/memory", json={"scope": scope, "authority": authority, "subject_key": "conversion",
                                                         "body": body, "source_refs": refs})


@pytest.mark.parametrize("mark", MARKS)
def test_a_claim_cannot_travel_beside_a_verified_figure(pid, mark):
    refs = conversion(pid, SEPTEMBER, 20)
    refused = save(pid, "M5_PERFORMANCE", "VERIFIED_EVIDENCE", {"conversions": 20, mark: CLAIM}, refs)
    assert refused.status_code == 422, f"an unsupported claim was saved as verified: {refused.text}"
    assert mark in refused.text
    assert save(pid, "M5_PERFORMANCE", "VERIFIED_EVIDENCE", {"conversions": 20}, refs).status_code == 201


@pytest.mark.parametrize("mark", MARKS)
@pytest.mark.parametrize("value", ["kate", None, 1])
def test_nobody_can_write_down_an_approval_that_did_not_happen(pid, mark, value):
    refused = save(pid, "M2_PROJECT", "WORKING_CONTEXT", {"tone": "warm", mark: value}, [])
    assert refused.status_code == 422, f"a made-up approval was saved: {refused.text}"
    assert "conversion" not in [record["subject_key"] for record in client.get(f"/projects/{pid}/memory").json()["memory"]]


def test_agency_wide_memory_refuses_them_too(pid):
    body = {"scope": "M0_AGENCY", "authority": "WORKING_CONTEXT", "subject_key": "tone", "body": {"tone": "warm", "promoted_by": "kate"}}
    refused = client.post("/agency-memory", json=body)
    assert refused.status_code == 422 and "promoted_by" in refused.text, f"a made-up approval was saved: {refused.text}"


def test_a_promotion_records_who_approved_what(monkeypatch, pid):
    note = save(pid, "M5_PERFORMANCE", "WORKING_CONTEXT", {"conversions": 20}, conversion(pid, SEPTEMBER, 20)).json()["memory"]
    as_user(monkeypatch, "approver-2")
    promoted = client.post(f"/projects/{pid}/memory/{note['memory_id']}/promote", json={"to_authority": "VERIFIED_EVIDENCE"})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["memory"]["body"] == {"conversions": 20, "promoted_from": note["memory_id"], "promoted_by": "approver-2"}


def test_marks_already_in_a_note_are_replaced_when_it_is_promoted(pid):
    """A note saved before this rule may carry a made-up approver; the promotion's own record wins."""
    note = save(pid, "M5_PERFORMANCE", "WORKING_CONTEXT", {"conversions": 20}, conversion(pid, SEPTEMBER, 20)).json()["memory"]
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('memory_records')} SET body = ? WHERE memory_id = ?",
                   (json_param({"conversions": 20, "promoted_by": CLAIM}), note["memory_id"]))
    promoted = client.post(f"/projects/{pid}/memory/{note['memory_id']}/promote", json={"to_authority": "VERIFIED_EVIDENCE"})
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["memory"]["body"] == {"conversions": 20, "promoted_from": note["memory_id"], "promoted_by": "analyst-1"}
