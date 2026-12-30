"""Evidence is marked verified by review, never by the person who wrote it down."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401

VERIFIED = "VERIFIED_EVIDENCE"
SUBJECT = "interview.buyers"
CLAIM = "Independent studios compare class prices online before they choose where to book."


@pytest.fixture()
def pid(monkeypatch, export_root) -> str:  # noqa: F811
    as_user(monkeypatch, "researcher")
    return new_project()["project_id"]


def write(pid: str, authority: str = "WORKING_CONTEXT", subject: str = SUBJECT):
    return client.post(f"/projects/{pid}/memory", json={"scope": "M4_EVIDENCE", "authority": authority, "subject_key": subject,
                                                         "body": {"claims": [CLAIM]}, "source_refs": ["interview:2026-12-29"]})


def verify(pid: str, memory_id: str):
    return client.post(f"/projects/{pid}/memory/{memory_id}/promote", json={"to_authority": VERIFIED})


def winner(pid: str, subject: str = SUBJECT) -> dict:
    return client.get(f"/projects/{pid}/memory/resolve", params={"subject_key": subject}).json()["winner"]


@pytest.mark.parametrize("role", ["operator", "admin"])
def test_nobody_saves_evidence_as_already_verified(monkeypatch, pid, role):
    as_user(monkeypatch, "member", role=role)
    refused = write(pid, VERIFIED)
    assert refused.status_code == 403, refused.text
    assert winner(pid) is None


def test_the_author_cannot_verify_their_evidence_and_another_approver_can(monkeypatch, pid):
    memory_id = write(pid).json()["memory"]["memory_id"]
    refused = verify(pid, memory_id)
    assert refused.status_code == 403 and "who proposed a piece of evidence cannot approve it" in refused.text
    as_user(monkeypatch, "operator-1", role="operator")
    assert verify(pid, memory_id).status_code == 403
    assert winner(pid)["authority"] == "WORKING_CONTEXT"
    as_user(monkeypatch, "lead")
    assert verify(pid, memory_id).status_code == 200
    assert winner(pid)["authority"] == VERIFIED


@pytest.mark.parametrize("who", ["researcher", "lead"])
def test_a_source_too_weak_to_be_verified_is_not_verified_by_promoting_its_record(monkeypatch, pid, who):
    made = client.post(f"/projects/{pid}/research/sources", json={"method": "IMPORTED", "domain": "market", "source_uri": "https://example.com/a",
                                                                   "text": CLAIM, "fetched_at": "2026-12-29T00:00:00+00:00"})
    item = made.json()["item"]
    assert made.status_code == 201 and item["evidence_score"] < 0.6
    as_user(monkeypatch, "reviewer")
    accepted = client.post(f"/projects/{pid}/knowledge/{item['item_id']}/review", json={"accept": True}).json()["memory"]
    assert accepted["authority"] == "WORKING_CONTEXT"
    as_user(monkeypatch, who)
    refused = verify(pid, accepted["memory_id"])
    assert refused.status_code == 409 and "source review" in refused.text
    assert winner(pid, accepted["subject_key"])["authority"] == "WORKING_CONTEXT"


def test_a_source_review_record_cannot_be_written_as_plain_memory(pid):
    refused = write(pid, subject="knowledge:market:kn-00000000000000000000")
    assert refused.status_code == 409 and "source review" in refused.text


def test_a_strong_source_is_still_verified_by_its_review(monkeypatch, pid):
    item = client.post(f"/projects/{pid}/research/sources", json={"method": "IMPORTED", "domain": "market", "source_uri": "https://example.com/b", "text": CLAIM,
                                                                   "rights_declared": "LICENSED", "fetched_at": "2026-12-29T00:00:00+00:00"}).json()["item"]
    as_user(monkeypatch, "reviewer")
    accepted = client.post(f"/projects/{pid}/knowledge/{item['item_id']}/review", json={"accept": True})
    assert accepted.json()["memory"]["authority"] == VERIFIED, accepted.text
