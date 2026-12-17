"""Research → strategy → genome lineage: genome versions and campaign plans that
cite project research may only advance when that research resolves.

Real VNEXUS API, real approval path (`/approvals/{id}/decide`), real
KnowledgeOps; only the public broker is replaced by a fixture fetcher.
"""

from __future__ import annotations

import pytest

from services.langgraph.agency.vnexus.genome import GenomeProvenance, document_from_flat
from services.langgraph.persistence import project_research
from services.langgraph.persistence.project_knowledge import invalidate_memory
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page

PROMISE = "strategy.positioning.promise"


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    return w


def _as(w, user, role="editor"):
    as_user(w["mp"], user, role=role, tenant=w["tenant"])


def _evidence(w, project, *, promote=True) -> str:
    """Two independent sources; the corroborated second one can be VERIFIED."""
    _as(w, "alice")
    for url in ("https://lumen.example/", "https://trade.example/buyers"):
        item = client.post(f"/projects/{project}/research/acquire", json={"url": url, "domain": "audience"}).json()["item"]
    if promote:
        _as(w, "kate", "approver")
        assert client.post(f"/projects/{project}/knowledge/{item['item_id']}/review", json={"accept": True}).status_code == 200
        _as(w, "alice")
    return f"knowledge:{item['item_id']}"


def _decision(w, ref, *, approve=True) -> str:
    _as(w, "alice")
    made = client.post(f"/projects/{w['owner']}/strategy/decisions", json={
        "decision_key": "positioning", "statement": "Conservation-grade craft studio", "rationale": "Corroborated buyer research",
        "evidence_refs": [ref]}).json()
    if approve:
        _as(w, "kate", "approver")
        r = client.post(f"/projects/{w['owner']}/memory/{made['memory']['memory_id']}/promote",
                        json={"to_authority": "APPROVED_PROJECT_DECISION"})
        assert r.status_code == 200, r.text
        _as(w, "alice")
        return r.json()["memory"]["memory_id"]
    return made["memory"]["memory_id"]


def _cited_doc(ref: str):
    return document_from_flat(FULL_DOC.flatten(), constraints=list(FULL_DOC.constraints),
                              provenance=[GenomeProvenance(key=PROMISE, kind="IMPORTED", source_ref=ref)])


def _readiness(version):
    return client.get(f"/vnexus/versions/{version['version_id']}/readiness").json()["readiness"]


def test_unverified_research_blocks_submission(world):
    ref = _evidence(world, world["owner"], promote=False)
    draft = _draft(world, "brand", world["brand"], _cited_doc(ref))
    report = _readiness(draft)
    assert report["ready"] is False
    assert [(f["key"], f["status"]) for f in report["evidence_findings"]] == [(PROMISE, "AWAITING_REVIEW")]
    assert client.post(f"/vnexus/versions/{draft['version_id']}/submit", headers=headers()).status_code in {409, 422}


def test_research_to_decision_to_approved_genome(world):
    ref = _evidence(world, world["owner"])
    _decision(world, ref)
    draft = _draft(world, "brand", world["brand"], _cited_doc("strategy.decision:positioning"))
    assert _readiness(draft)["evidence_findings"] == []
    approved = _approve(world, draft, reviewer="bob")
    assert approved["status"] == "APPROVED"
    lineage = client.get(f"/projects/{world['owner']}/strategy/decisions/positioning/lineage").json()
    assert lineage["approved"] and lineage["evidence"][0]["receipt"]["method"] == "PUBLIC_FETCH"


def test_proposals_and_other_projects_research_do_not_count(world):
    foreign = _evidence(world, world["other"])  # verified, but in another project
    _decision(world, _evidence(world, world["owner"], promote=False), approve=False)
    draft = _draft(world, "brand", world["brand"], document_from_flat(
        FULL_DOC.flatten(), constraints=list(FULL_DOC.constraints),
        provenance=[GenomeProvenance(key=PROMISE, kind="IMPORTED", source_ref="strategy.decision:positioning"),
                    GenomeProvenance(key="strategy.audience.primary", kind="IMPORTED", source_ref=foreign)]))
    statuses = {f["key"]: f["status"] for f in _readiness(draft)["evidence_findings"]}
    assert statuses == {PROMISE: "PROPOSED", "strategy.audience.primary": "MISSING"}


def test_decision_invalidated_during_review_sends_the_version_back(world):
    ref = _evidence(world, world["owner"])
    decision_id = _decision(world, ref)
    draft = _draft(world, "brand", world["brand"], _cited_doc("strategy.decision:positioning"))
    submitted = client.post(f"/vnexus/versions/{draft['version_id']}/submit", headers=headers())
    assert submitted.status_code == 200, submitted.text
    invalidate_memory(memory_id=decision_id, project_id=world["owner"])
    _as(world, "bob", "reviewer")
    assert client.post(f"/approvals/{submitted.json()['version']['approval_id']}/decide", json={"decision": "approve"},
                       headers=headers()).status_code == 200
    settled = client.get(f"/vnexus/versions/{draft['version_id']}").json()["version"]
    assert settled["status"] == "DRAFT"
    audit = client.get(f"/vnexus/brands/{world['brand']}/audit").json()
    assert "cited research evidence no longer resolves" in str(audit)


def test_uncited_genomes_are_unchanged(world):
    draft = _draft(world, "brand", world["brand"], FULL_DOC)
    assert _readiness(draft)["evidence_findings"] == [] and _readiness(draft)["ready"]


@pytest.mark.parametrize("verified, status", [(False, 422), (True, 200)])
def test_researched_segments_must_resolve(world, verified, status):
    ref = _evidence(world, world["owner"], promote=verified)
    _approve(world, _draft(world, "brand", world["brand"], FULL_DOC))
    req = {"campaign_ref": f"lumen-{int(verified)}", "objective": "Reach museum specifiers", "channels": ["email"],
           "start": "2026-12-21", "weeks": 1,
           "segments": [{"segment_id": "curators", "name": "Museum curators", "evidence": "RESEARCHED", "evidence_refs": [ref]}]}
    r = client.post(f"/vnexus/brands/{world['brand']}/campaigns",
                    json={"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"], "request": req}, headers=headers())
    assert r.status_code == status, r.text
    if verified:
        assert r.json()["plan"]["segments"][0]["evidence_refs"] == [ref]
    else:
        assert "AWAITING_REVIEW" in r.text
