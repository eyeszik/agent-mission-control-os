"""A13 slice 9: a research revision reaches the *stored* brand book, not only its freshness read.

Slice 5 made brand-book freshness re-resolve the genome's research (``RESEARCH_STALE``) and made
``research/invalidate`` invalidate stored outputs derived from the genome. But the brand book was never
linked into the brand graph, so the plan named no book and the invalidation left its Project OS artifacts
(book, package, PDF, build record, release) untouched: ``invalidated: []``. Here:

* a production build links its book to every approved genome version it read (``production.link_output``),
  so the existing plan, ``research/invalidate`` and the tenant sweep invalidate it and its ``depends_on``
  descendants through the one Project OS invalidation;
* freshness also reads the book artifact's own status (``BOOK_INVALIDATED`` / ``BOOK_REVIEW_REQUIRED``);
* a production build refuses a genome whose cited research went stale, like every other production path;
* a rebuild from a revised, current genome clears the invalidation even when the bytes are identical
  (``foundry.studio.store(refresh_stale=True)``), instead of leaving the head invalidated forever.

Real API and real approval path; only the public broker is a fixture fetcher.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.agency.foundry.studio import store
from services.langgraph.agency.intake.release import artifact_release_verdict
from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.visual.browser import probe_browser
from services.langgraph.agency.vnexus import creative_service
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.agency.vnexus.graph import EdgeKind, NodeKind
from services.langgraph.persistence import project_research
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.project_knowledge import invalidate_memory
from services.langgraph.persistence.projects import invalidate_project_artifacts
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests._vnexus_support import (
    FULL_DOC,
    _approve,
    _draft,
    make_world,
)
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page
from services.langgraph.tests.test_vnexus_research_evidence import _as
from services.langgraph.tests.test_vnexus_research_invalidation import (
    REF,
    _approved_with_research,
    _book_read,
    _decision_id,
    _doc,
    _invalidate,
)

NEEDS_BROWSER = pytest.mark.skipif(not probe_browser().get("available", False), reason="NOT_RUN: local Chromium unavailable")


@pytest.fixture
def world(monkeypatch, tmp_path):
    """The slice 5 world: a brand, its owner project, and research served by a fixture broker."""
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    w["adapter"] = LocalStorageAdapter(tmp_path / "exports")
    return w


def _target(w, scope: str = "brand", scope_ref: str | None = None) -> dict:
    return {"scope": scope, "scope_ref": scope_ref or w["brand"], "project_id": w["owner"]}


def _build(w, mode: str = "PRODUCTION", **target):
    return client.post(f"/vnexus/brands/{w['brand']}/brandbook/builds", json={**(target or _target(w)), "mode": mode},
                       headers={"Idempotency-Key": str(uuid4())})


def _built(w, mode: str = "PRODUCTION", **target) -> dict:
    r = _build(w, mode, **target)
    assert r.status_code == 201, r.text
    return r.json()


def _ids(book: dict) -> dict[str, str]:
    return {"book": book["book"]["artifact_id"], "package": book["package"]["artifact_id"],
            "build": book["build_artifact"]["artifact_id"]}


def _book_nodes(w, artifact_id: str) -> list[tuple[str, str]]:
    """(book node, genome version ref) for every current DERIVED_FROM link of this book artifact."""
    g = creative_service._graph(w["brand"])
    return sorted((e.src_node_id, g.nodes[e.dst_node_id].attributes.get("ref")) for e in g.edges
                  if e.kind is EdgeKind.DERIVED_FROM and e.src_node_id in g.nodes and e.dst_node_id in g.nodes
                  and g.nodes[e.src_node_id].kind is NodeKind.ASSET
                  and g.nodes[e.src_node_id].attributes.get("ref") == artifact_id
                  and g.nodes[e.dst_node_id].kind is NodeKind.GENOME_VERSION)


# --------------------------------------------------------------------------- the gap this slice closes


def test_research_invalidation_reaches_the_stored_book_and_its_descendants(world):
    version, _ = _approved_with_research(world)
    book = _built(world)
    ids = _ids(book)
    assert _book_nodes(world, ids["book"]) == [(_book_nodes(world, ids["book"])[0][0], version["version_id"])]
    plan = client.get(f"/vnexus/brands/{world['brand']}/research/regeneration").json()["plan"]
    assert plan["status"] == "CURRENT"

    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    plan = client.get(f"/vnexus/brands/{world['brand']}/research/regeneration").json()["plan"]
    assert any(a["label"].startswith("brand book ") for a in plan["impact"]["affected"])  # the plan names the book

    result = _invalidate(world).json()["result"]
    assert result["status"] == "REGENERATION_REQUIRED" and result["stale_refs"] == [REF]
    assert set(ids.values()) <= set(result["invalidated"])  # book + package + build record
    assert {get_artifact(a)["status"] for a in ids.values()} == {"invalidated"}

    freshness = _book_read(world, "PRODUCTION")["freshness"]
    assert {"RESEARCH_STALE", f"RESEARCH_STALE:{REF}", "BOOK_INVALIDATED"} <= set(freshness["reasons"])
    head = get_artifact(ids["book"])
    verdict = artifact_release_verdict(simulated=False, verification_passed=True, artifact_id=ids["book"],
                                       verified_version=int(head["version"]), verified_hash=head["content_hash"],
                                       approval_id=None, tenant_id=world["tenant"], project_id=world["owner"])
    assert not verdict.allowed  # an invalidated book is never releasable, through any release path
    assert _invalidate(world).json()["result"]["invalidated"] == []  # idempotent: nothing new


def test_the_tenant_sweep_reaches_the_book_too(world):
    _approved_with_research(world)
    ids = _ids(_built(world))
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    _as(world, "olivia", "owner")
    sweep = client.post("/vnexus/research/sweep", headers=headers()).json()["result"]
    [outcome] = [r for r in sweep["results"] if r["brand_id"] == world["brand"]]
    assert set(ids.values()) <= set(outcome["invalidated"])


# --------------------------------------------------------------------------- production refuses stale research


def test_a_production_book_is_not_rebuilt_from_stale_research_but_preview_still_works(world):
    _approved_with_research(world)
    ids = _ids(_built(world))
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    assert _invalidate(world).status_code == 200
    r = _build(world)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["report"]["evidence_findings"][0]["ref"] == REF
    assert get_artifact(ids["book"])["status"] == "invalidated"  # the refused rebuild cleared nothing
    preview = _build(world, "PREVIEW")  # previews are not deliverables; they stay available for revising the genome
    assert preview.status_code == 201, preview.text


# --------------------------------------------------------------------------- regeneration clears it


def test_regenerating_after_a_genome_revision_clears_the_invalidated_book(world):
    _approved_with_research(world)
    ids = _ids(_built(world))
    stale_version = int(get_artifact(ids["book"])["version"])
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    _invalidate(world)
    revised = _approve(world, _draft(world, "brand", world["brand"], _doc(cited=False)), reviewer="bob")
    _as(world, "alice")

    again = _built(world)
    assert _ids(again)["book"] == ids["book"]  # same book slot, regenerated in place
    head = get_artifact(ids["book"])
    assert head["status"] not in ("invalidated", "review_required") and int(head["version"]) > stale_version
    assert {get_artifact(a)["status"] for a in _ids(again).values()}.isdisjoint({"invalidated", "review_required"})
    freshness = _book_read(world, "PRODUCTION")["freshness"]
    assert not any(r.startswith(("BOOK_INVALIDATED", "RESEARCH_STALE")) for r in freshness["reasons"])
    assert [ref for _, ref in _book_nodes(world, ids["book"])] == [revised["version_id"]]  # superseded link is closed
    assert _invalidate(world).json()["result"]["status"] == "CURRENT"


def test_rebuilding_from_the_same_genome_links_once(world):
    _approved_with_research(world)
    first = _built(world)
    links = _book_nodes(world, first["book"]["artifact_id"])
    _built(world)
    assert _book_nodes(world, first["book"]["artifact_id"]) == links and len(links) == 1


def test_previews_are_not_linked(world):
    _approved_with_research(world)
    preview = _built(world, "PREVIEW")
    assert _book_nodes(world, preview["book"]["artifact_id"]) == []


def test_research_cited_by_a_broader_layer_reaches_a_narrower_scope_book(world):
    brand_version, _ = _approved_with_research(world)
    register = "warm" if FULL_DOC.flatten()["verbal.voice.register"] != "warm" else "plain"  # constrained to plain|warm
    project_version = _approve(world, _draft(world, "project", world["owner"],
                                             document_from_flat({"verbal.voice.register": register})))
    _as(world, "alice")
    book = _built(world, **_target(world, "project", world["owner"]))
    refs = {ref for _, ref in _book_nodes(world, book["book"]["artifact_id"])}
    assert refs == {brand_version["version_id"], project_version["version_id"]}
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    assert book["book"]["artifact_id"] in _invalidate(world).json()["result"]["invalidated"]


@NEEDS_BROWSER
def test_a_measured_book_pdf_is_invalidated_and_regenerated_not_reused(world):
    """With a browser the build is READY_FOR_APPROVAL with a PDF; the PDF follows the book both ways."""
    _approved_with_research(world)
    book = _built(world)
    assert book["status"] == "READY_FOR_APPROVAL" and book["pdf"], book.get("pdf_failure")
    pdf_id = book["pdf"]["artifact_id"]
    target = _target(world)
    approval = client.post(f"/vnexus/brands/{world['brand']}/brandbook/approval", json=target, headers=headers()).json()
    assert approval["status"] == "PENDING"
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    assert pdf_id in _invalidate(world).json()["result"]["invalidated"]
    blocked = client.post(f"/vnexus/brands/{world['brand']}/brandbook/approval", json=target, headers=headers()).json()
    assert blocked["status"] == "BLOCKED" and "BOOK_INVALIDATED" in blocked["reasons"]

    _approve(world, _draft(world, "brand", world["brand"], _doc(cited=False)), reviewer="bob")
    _as(world, "alice")
    again = _built(world)
    assert again["status"] == "READY_FOR_APPROVAL" and again["pdf"]["artifact_id"] == pdf_id
    assert get_artifact(pdf_id)["status"] not in ("invalidated", "review_required")  # re-put, not reused while stale
    assert _book_read(world, "PRODUCTION")["freshness"]["fresh"] is True


# --------------------------------------------------------------------------- store refresh semantics


def _principal(w) -> Principal:
    return Principal(user_id="alice", tenant_id=w["tenant"], allowed_project_ids=frozenset({w["owner"]}), role="editor")


def _put(w, data: bytes, **kw) -> dict:
    return store(_principal(w), w["owner"], "a13-refresh", data, mime="application/json", artifact_type="media_asset",
                 subtype="a13_probe", adapter=w["adapter"], **kw)


def test_store_refresh_is_opt_in_and_only_for_stale_heads(world):
    made = _put(world, b"{}")
    assert _put(world, b"{}", refresh_stale=True)["action"] == "reused_unchanged"  # a current head is never re-versioned
    invalidate_project_artifacts(project_id=world["owner"], artifact_ids=[made["artifact_id"]], actor="alice",
                                 reason_ref="test", reason="upstream changed")
    kept = _put(world, b"{}")
    assert kept["action"] == "reused_unchanged" and get_artifact(made["artifact_id"])["status"] == "invalidated"
    refreshed = _put(world, b"{}", refresh_stale=True)
    assert refreshed["action"] == "revised" and refreshed["version"] == made["version"] + 1
    head = get_artifact(made["artifact_id"])
    assert head["status"] == "draft" and head["content_hash"] == made["content_hash"]
