"""A13 selective regeneration: a research revision reaches the genome it supports and what was produced from it.

An approved genome version that cites project research is linked
GenomeVersion -SUPPORTED_BY-> Evidence in the brand graph. When that research
stops resolving, the regeneration plan names the stale evidence, the genome
version to revise and every output derived from it, and new production from
that genome is refused. Nothing is approved, revoked or regenerated
automatically. Real API, real approval path; only the public broker is a
fixture fetcher (as in test_vnexus_research_evidence).
"""

from __future__ import annotations

import pytest

from services.langgraph.persistence import project_research
from services.langgraph.persistence.project_knowledge import invalidate_memory
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page
from services.langgraph.tests.test_vnexus_research_evidence import PROMISE, _as, _cited_doc, _decision, _evidence


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    return w


def _plan(w) -> dict:
    r = client.get(f"/vnexus/brands/{w['brand']}/research/regeneration")
    assert r.status_code == 200, r.text
    return r.json()["plan"]


def _art(w, objective: str):
    return client.post(f"/vnexus/brands/{w['brand']}/production/art-direction", headers=headers(),
                       json={"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"],
                             "request": {"objective": objective, "medium": "POSTER"}})


def _approved_with_research(w) -> tuple[dict, str]:
    decision_id = _decision(w, _evidence(w, w["owner"]))
    version = _approve(w, _draft(w, "brand", w["brand"], _cited_doc("strategy.decision:positioning")), reviewer="bob")
    _as(w, "alice")
    return version, decision_id


def test_approved_genome_records_the_research_it_cites(world):
    version, _ = _approved_with_research(world)
    graph = client.get(f"/vnexus/brands/{world['brand']}/graph").json()
    gv = next(n for n in graph["nodes"] if n["kind"] == "GenomeVersion" and n["attributes"]["ref"] == version["version_id"])
    ev = next(n for n in graph["nodes"] if n["kind"] == "Evidence")
    assert ev["attributes"] == {"ref": "strategy.decision:positioning", "project_id": world["owner"], "source": "research"}
    edge = next(e for e in graph["edges"] if e["kind"] == "SUPPORTED_BY")
    assert (edge["src_node_id"], edge["dst_node_id"]) == (gv["node_id"], ev["node_id"])
    assert edge["provenance"]["keys"] == [PROMISE]
    assert _plan(world) == {"brand_id": world["brand"], "status": "CURRENT", "checked": 1, "stale_evidence": [],
                            "impact": {"changed": [], "affected": []}}


def test_research_revision_plans_regeneration_and_blocks_new_production(world):
    version, decision_id = _approved_with_research(world)
    produced = _art(world, "Launch")
    assert produced.status_code == 200, produced.text
    art_node = produced.json()["graph_node"]

    invalidate_memory(memory_id=decision_id, project_id=world["owner"])

    plan = _plan(world)
    assert plan["status"] == "REGENERATION_REQUIRED"
    [stale] = plan["stale_evidence"]
    assert (stale["ref"], stale["genome_version_id"], stale["keys"]) == ("strategy.decision:positioning", version["version_id"], [PROMISE])
    assert stale["status"] not in {"VERIFIED", "APPROVED"}
    assert plan["impact"]["changed"] == [stale["genome_version_node_id"]]
    assert art_node in [a["node_id"] for a in plan["impact"]["affected"]]

    blocked = _art(world, "Second launch")
    assert blocked.status_code in {409, 422}, blocked.text
    assert "no longer resolves" in blocked.text
    assert client.get(f"/vnexus/versions/{version['version_id']}").json()["version"]["status"] == "APPROVED"  # nothing revoked


def test_a_revised_genome_clears_the_plan(world):
    _, decision_id = _approved_with_research(world)
    invalidate_memory(memory_id=decision_id, project_id=world["owner"])
    assert _plan(world)["status"] == "REGENERATION_REQUIRED"
    _approve(world, _draft(world, "brand", world["brand"], FULL_DOC), reviewer="bob")
    _as(world, "alice")
    assert _plan(world)["status"] == "CURRENT"
    assert _art(world, "Relaunch").status_code == 200


def test_uncited_genomes_need_no_regeneration(world):
    _approve(world, _draft(world, "brand", world["brand"], FULL_DOC))
    assert _plan(world)["checked"] == 0 and _plan(world)["status"] == "CURRENT"
