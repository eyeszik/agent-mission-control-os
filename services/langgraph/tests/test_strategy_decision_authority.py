"""A strategy decision takes two people: one proposes it, another approves it."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401

APPROVED = "APPROVED_PROJECT_DECISION"
SUBJECT = "strategy.decision:positioning"
CLAIM = "Independent studios compare class prices online before they choose where to book."


def _source(pid: str, uri: str) -> str:
    response = client.post(f"/projects/{pid}/research/sources", json={"method": "IMPORTED", "domain": "market", "source_uri": uri, "text": CLAIM,
                                                                       "rights_declared": "LICENSED", "fetched_at": "2026-12-29T00:00:00+00:00"})
    assert response.status_code == 201, response.text
    return response.json()["item"]["item_id"]


@pytest.fixture()
def world(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "researcher")
    pid = new_project()["project_id"]
    item = _source(pid, "https://example.com/a")
    as_user(monkeypatch, "source-reviewer")
    assert client.post(f"/projects/{pid}/knowledge/{item}/review", json={"accept": True}).status_code == 200
    as_user(monkeypatch, "strategist")
    return pid, f"knowledge:{item}"


def body(ref: str, statement: str = "Lead with transparent class prices.") -> dict:
    return {"statement": statement, "rationale": "Buyers compare prices before booking.", "alternatives": [], "evidence_refs": [ref]}


def propose(pid: str, ref: str) -> str:
    made = client.post(f"/projects/{pid}/strategy/decisions", json={"decision_key": "positioning", **body(ref)})
    assert made.status_code == 201 and made.json()["approval_blockers"] == [], made.text
    return made.json()["memory"]["memory_id"]


def approve(pid: str, memory_id: str):
    return client.post(f"/projects/{pid}/memory/{memory_id}/promote", json={"to_authority": APPROVED})


def write(pid: str, ref: str, **over):
    return client.post(f"/projects/{pid}/memory", json={"scope": "M2_PROJECT", "authority": APPROVED, "subject_key": SUBJECT, "body": body(ref), **over})


def approved(pid: str) -> bool:
    return client.get(f"/projects/{pid}/strategy/decisions/positioning/lineage").json()["approved"]


def test_the_proposer_cannot_approve_their_decision_and_someone_else_can(monkeypatch, world):
    pid, ref = world
    memory_id = propose(pid, ref)
    refused = approve(pid, memory_id)
    assert refused.status_code == 403 and "who proposed a strategy decision cannot approve it" in refused.text
    assert not approved(pid)
    as_user(monkeypatch, "director")
    assert approve(pid, memory_id).status_code == 200
    assert approved(pid)


def test_an_approved_decision_cannot_be_written_without_a_proposal(world):
    pid, ref = world
    refused = write(pid, ref)
    assert refused.status_code == 403 and "cannot approve it" in refused.text
    assert client.get(f"/projects/{pid}/strategy/decisions/positioning/lineage").status_code == 404


def test_an_approved_decision_cannot_be_replaced_by_one_person(monkeypatch, world):
    pid, ref = world
    memory_id = propose(pid, ref)
    as_user(monkeypatch, "director")
    assert approve(pid, memory_id).status_code == 200
    assert write(pid, ref, body=body(ref, "Compete on the lowest price.")).status_code == 403
    lineage = client.get(f"/projects/{pid}/strategy/decisions/positioning/lineage").json()
    assert lineage["decision"]["body"]["statement"] == "Lead with transparent class prices."


def test_a_proposal_written_as_plain_memory_counts_as_proposed_by_its_author(monkeypatch, world):
    pid, ref = world
    made = write(pid, ref, authority="WORKING_CONTEXT")
    assert made.status_code == 201, made.text
    assert approve(pid, made.json()["memory"]["memory_id"]).status_code == 403


def test_repeating_someone_elses_proposal_does_not_make_it_yours(monkeypatch, world):
    pid, ref = world
    first = propose(pid, ref)
    as_user(monkeypatch, "director")
    assert propose(pid, ref) == first
    as_user(monkeypatch, "strategist")
    assert approve(pid, first).status_code == 403


def test_another_projects_decision_is_not_found(monkeypatch, world):
    pid, ref = world
    memory_id = propose(pid, ref)
    as_user(monkeypatch, "director")
    other = new_project()["project_id"]
    assert approve(other, memory_id).status_code == 404
