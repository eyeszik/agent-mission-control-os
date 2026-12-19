"""A13 slice 8: a *revised* strategy decision reaches the genome that cited it.

Slices 3 and 5 react when cited research stops resolving (a decision whose
evidence no longer verifies, a rejected capsule). The most common real change is
different: the decision is revised through the normal route (a new proposal,
promoted by an approver). Its subject still resolves to an APPROVED decision, so
without a pin the genome looked current although its positioning came from the
old decision.

A genome version now pins, at approval, the substance of each decision it cites
(``SUPPORTED_BY.provenance.decision_pin``). A later approved decision that says
something else is ``REVISED``: the regeneration plan, invalidation, the sweep,
production refusal and brand-book freshness all react. A pending proposal, or
re-approving the identical statement, is not a revision.

Real API and real approval path (the decision is revised through
``POST /projects/{id}/strategy/decisions`` and memory promotion, not by editing
rows); only the public broker is a fixture fetcher.
"""

from __future__ import annotations

import pytest

from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.vnexus import creative_service
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.agency.vnexus.graph import Edge, EdgeKind
from services.langgraph.persistence import project_research
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests._vnexus_support import _approve, _draft, make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page
from services.langgraph.tests.test_vnexus_research_evidence import _as, _decision, _evidence
from services.langgraph.tests.test_vnexus_research_invalidation import REF, _art, _book, _book_read, _dependent, _doc, _invalidate

ORIGINAL = "Conservation-grade craft studio"  # the statement _decision() approves


@pytest.fixture
def world(monkeypatch, tmp_path):
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    w["adapter"] = LocalStorageAdapter(tmp_path / "exports")
    return w


def _approved_genome(w) -> str:
    """Verified evidence → approved decision → approved genome citing it. Returns the evidence ref."""
    evidence = _evidence(w, w["owner"])
    _decision(w, evidence)
    _approve(w, _draft(w, "brand", w["brand"], _doc(cited=True)), reviewer="bob")
    _as(w, "alice")
    w["evidence"] = evidence
    return evidence


def _propose(w, statement: str) -> str:
    _as(w, "alice")
    r = client.post(f"/projects/{w['owner']}/strategy/decisions", json={
        "decision_key": "positioning", "statement": statement, "rationale": "Corroborated buyer research",
        "evidence_refs": [w["evidence"]]})
    assert r.status_code == 201, r.text
    return r.json()["memory"]["memory_id"]


def _promote(w, memory_id: str) -> str:
    _as(w, "kate", "approver")
    r = client.post(f"/projects/{w['owner']}/memory/{memory_id}/promote", json={"to_authority": "APPROVED_PROJECT_DECISION"})
    assert r.status_code == 200, r.text
    _as(w, "alice")
    return r.json()["memory"]["memory_id"]


def _revise(w, statement: str = "Everyday heirloom ceramics") -> str:
    return _promote(w, _propose(w, statement))


def _plan(w) -> dict:
    r = client.get(f"/vnexus/brands/{w['brand']}/research/regeneration")
    assert r.status_code == 200, r.text
    return r.json()["plan"]


def _pins(w) -> list[dict]:
    g = creative_service._graph(w["brand"])
    return [e.provenance["decision_pin"] for e, _, _ in creative_service._research_supports(g) if "decision_pin" in e.provenance]


# --------------------------------------------------------------------------- pin recorded at approval


def test_approval_pins_the_decision_it_was_approved_against(world):
    _approved_genome(world)
    [pin] = _pins(world)
    heads = project_research.decision_heads(tenant_id=world["tenant"], project_id=world["owner"], refs=[REF])
    assert pin == heads[REF] and set(pin) == {"memory_id", "substance_hash"}
    assert _plan(world)["status"] == "CURRENT"


# --------------------------------------------------------------------------- a revision reaches every consumer


def test_a_revised_decision_makes_the_plan_regenerate_and_invalidates_derived_outputs(world):
    _approved_genome(world)
    art_id = _art(world, "Launch")["artifact_id"]
    child = _dependent(world, art_id)
    _revise(world)

    plan = _plan(world)
    assert plan["status"] == "REGENERATION_REQUIRED"
    assert [(s["ref"], s["status"]) for s in plan["stale_evidence"]] == [(REF, "REVISED")]
    result = _invalidate(world).json()["result"]
    assert result["stale_refs"] == [REF] and result["invalidated"] == sorted([art_id, child])
    assert {get_artifact(a)["status"] for a in (art_id, child)} == {"invalidated"}
    sweep = client.post("/vnexus/research/sweep", headers=headers()).json()["result"]
    assert [r["brand_id"] for r in sweep["results"]] == [world["brand"]]  # the tenant-wide sweep sees it too


def test_a_revised_decision_refuses_production_and_stales_the_brand_book(world):
    _approved_genome(world)
    _book(world, "PRODUCTION")
    assert "RESEARCH_STALE" not in _book_read(world, "PRODUCTION")["freshness"]["reasons"]
    _revise(world)

    freshness = _book_read(world, "PRODUCTION")["freshness"]
    assert not freshness["fresh"] and {"RESEARCH_STALE", f"RESEARCH_STALE:{REF}"} <= set(freshness["reasons"])
    r = client.post(f"/vnexus/brands/{world['brand']}/production/art-direction", headers=headers(),
                    json={"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"],
                          "request": {"objective": "Launch", "medium": "POSTER"}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "VNEXUS_BLOCKED"
    assert [(f["ref"], f["status"]) for f in r.json()["detail"]["readiness"]["evidence_findings"]] == [(REF, "REVISED")]


# --------------------------------------------------------------------------- what is not a revision


def test_a_pending_proposal_is_not_a_revision(world):
    _approved_genome(world)
    _book(world, "PRODUCTION")
    _propose(world, "Everyday heirloom ceramics")  # proposed, never promoted: the approved decision is unchanged
    assert _plan(world)["status"] == "CURRENT"
    assert "RESEARCH_STALE" not in _book_read(world, "PRODUCTION")["freshness"]["reasons"]


def test_re_approving_the_identical_statement_is_not_a_revision(world):
    _approved_genome(world)
    [before] = _pins(world)
    new_id = _revise(world, ORIGINAL)  # a new approved record, same substance
    assert new_id != before["memory_id"]
    assert _plan(world)["status"] == "CURRENT"
    art = client.post(f"/vnexus/brands/{world['brand']}/production/art-direction", headers=headers(),
                      json={"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"],
                            "request": {"objective": "Launch", "medium": "POSTER"}})
    assert art.status_code == 200, art.text


def test_re_approving_the_genome_against_the_revised_decision_is_current_again(world):
    _approved_genome(world)
    stale_art = _art(world, "Launch")["artifact_id"]
    _revise(world)
    assert _invalidate(world).json()["result"]["invalidated"] == [stale_art]
    _approve(world, _draft(world, "brand", world["brand"], _doc(cited=True)), reviewer="bob")  # reviewed against the new decision
    _as(world, "alice")
    assert _plan(world)["status"] == "CURRENT"
    fresh = _art(world, "Launch")["artifact_id"]
    assert fresh != stale_art and get_artifact(stale_art)["status"] == "invalidated"


# --------------------------------------------------------------------------- the comparison itself


def _edge(provenance: dict) -> Edge:
    return Edge(edge_id="e", kind=EdgeKind.SUPPORTED_BY, src_node_id="gv", dst_node_id="ev", provenance=provenance, valid_from="t")


def test_only_a_pinned_edge_whose_substance_changed_counts_as_revised():
    pin = {"memory_id": "m1", "substance_hash": "h1"}
    assert creative_service._revised(_edge({"decision_pin": pin}), {"memory_id": "m2", "substance_hash": "h2"})
    assert not creative_service._revised(_edge({"decision_pin": pin}), {"memory_id": "m2", "substance_hash": "h1"})  # same words
    assert not creative_service._revised(_edge({"decision_pin": pin}), None)  # no approved head: reported as MISSING/PROPOSED
    assert not creative_service._revised(_edge({"keys": ["k"]}), {"memory_id": "m2", "substance_hash": "h2"})  # pre-pin edge


def test_promotion_bookkeeping_is_not_substance():
    body = {"statement": "s", "rationale": "r", "evidence_refs": ["knowledge:x"]}
    same = project_research.decision_substance_hash({**body, "promoted_from": "m1", "promoted_by": "kate"})
    assert same == project_research.decision_substance_hash(body)
    assert project_research.decision_substance_hash({**body, "statement": "t"}) != same
    assert project_research.decision_substance_hash({**body, "evidence_refs": ["knowledge:y"]}) != same

