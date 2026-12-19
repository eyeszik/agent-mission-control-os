"""A13 slice 5: a research revision reaches the brand book and the stored (Foundry) outputs, not only new production.

Slice 3 made the regeneration plan and refused *new* production from a genome
whose cited research stopped resolving. Here the existing outputs react too:

* the brand book's freshness re-resolves the genome's research on every read,
  so approval and release of a book built from that genome are refused
  (``RESEARCH_STALE``) though the genome itself did not change;
* ``POST /vnexus/brands/{id}/research/invalidate`` turns the plan into the
  existing Project OS dependency invalidation: every stored output derived
  from that genome version, and its hard descendants, become ``invalidated``
  with one edit request each, so release refuses them until they are
  regenerated. It is idempotent and approves, revokes or regenerates nothing.

Real API and real approval path; only the public broker is a fixture fetcher.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.agency.intake.release import artifact_release_verdict
from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.agency.vnexus.genome import GenomeProvenance, document_from_flat
from services.langgraph.persistence import project_research
from services.langgraph.persistence.agency_kernel import add_artifact_dependency, get_artifact
from services.langgraph.persistence.project_knowledge import invalidate_memory
from services.langgraph.persistence.projects import create_project_artifact, invalidate_project_artifacts, list_project_events
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page
from services.langgraph.tests.test_vnexus_research_evidence import PROMISE, _as, _decision, _evidence

REF = "strategy.decision:positioning"
DECIDED = {f"production.brandbook.applicability.{p}": "@not_applicable: not part of this fictional brand's scope"
           for p in ("p17", "p18", "p20", "p21")}


@pytest.fixture
def world(monkeypatch, tmp_path):
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    w["adapter"] = LocalStorageAdapter(tmp_path / "exports")
    return w


def _doc(cited: bool):
    provenance = [GenomeProvenance(key=PROMISE, kind="IMPORTED", source_ref=REF)] if cited else []
    return document_from_flat({**FULL_DOC.flatten(), **DECIDED}, constraints=list(FULL_DOC.constraints), provenance=provenance)


def _approved_with_research(w) -> tuple[dict, str]:
    decision_id = _decision(w, _evidence(w, w["owner"]))
    version = _approve(w, _draft(w, "brand", w["brand"], _doc(cited=True)), reviewer="bob")
    _as(w, "alice")
    return version, decision_id


def _art(w, objective: str) -> dict:
    r = client.post(f"/vnexus/brands/{w['brand']}/production/art-direction", headers=headers(),
                    json={"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"],
                          "request": {"objective": objective, "medium": "POSTER"}})
    assert r.status_code == 200, r.text
    return r.json()


def _invalidate(w):
    return client.post(f"/vnexus/brands/{w['brand']}/research/invalidate", headers=headers())


def _dependent(w, upstream_id: str) -> str:
    """A downstream deliverable stored with depends_on, as foundry ``studio.store`` writes them."""
    made = create_project_artifact(tenant_id=w["tenant"], project_id=w["owner"], actor="alice",
                                   artifact_key=f"poster-copy-{uuid4().hex[:6]}", artifact_type="media_asset",
                                   adapter=w["adapter"], content_text="poster copy", depends_on=(upstream_id,))
    return made.artifact_id


def _book(w, mode: str) -> dict:
    target = {"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"]}
    r = client.post(f"/vnexus/brands/{w['brand']}/brandbook/builds", json={**target, "mode": mode},
                    headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == 201, r.text
    return r.json()


def _book_read(w, mode: str) -> dict:
    r = client.get(f"/vnexus/brands/{w['brand']}/brandbook/builds/current",
                   params={"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"], "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- stored outputs (Foundry store)


def test_stale_research_invalidates_derived_outputs_and_their_descendants(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    child = _dependent(world, art_id)
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])

    r = _invalidate(world)
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert result["status"] == "REGENERATION_REQUIRED" and result["stale_refs"] == [REF]
    assert result["invalidated"] == sorted([art_id, child]) and len(result["remediation_requests"]) == 2
    assert {get_artifact(a)["status"] for a in (art_id, child)} == {"invalidated"}
    event = [e for e in list_project_events(world["owner"], limit=500) if e.event_type.value == "ARTIFACT_UPDATED"][-1]
    assert event.payload["change_kind"] == "upstream_invalidated" and event.subject_ref == f"vnexus-research:{world['brand']}"

    head = get_artifact(art_id)
    verdict = artifact_release_verdict(simulated=False, verification_passed=True, artifact_id=art_id,
                                       verified_version=int(head["version"]), verified_hash=head["content_hash"],
                                       approval_id=None, tenant_id=world["tenant"], project_id=world["owner"])
    assert not verdict.allowed  # an invalidated head is never releasable

    again = _invalidate(world).json()["result"]
    assert again["invalidated"] == [] and again["remediation_requests"] == []  # idempotent: nothing new


def test_soft_dependents_are_flagged_for_review_not_invalidated(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    soft = create_project_artifact(tenant_id=world["tenant"], project_id=world["owner"], actor="alice",
                                   artifact_key="campaign-notes", artifact_type="media_asset", adapter=world["adapter"],
                                   content_text="campaign notes").artifact_id
    add_artifact_dependency(soft, art_id, "soft")
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    result = _invalidate(world).json()["result"]
    assert result["invalidated"] == [art_id] and result["review_required"] == [soft]
    assert get_artifact(soft)["status"] == "review_required"
    assert len(result["remediation_requests"]) == 1  # edit requests only for invalidated outputs


def test_a_current_plan_writes_nothing_and_viewers_cannot_invalidate(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    result = _invalidate(world).json()["result"]
    assert result == {"brand_id": world["brand"], "status": "CURRENT", "stale_refs": [], "invalidated": [],
                      "review_required": [], "remediation_requests": []}
    assert get_artifact(art_id)["status"] != "invalidated"
    _as(world, "vera", "viewer")
    assert _invalidate(world).status_code == 403


def test_regeneration_after_a_genome_revision_is_clean_and_the_stale_output_stays_invalidated(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    assert _invalidate(world).json()["result"]["invalidated"] == [art_id]
    _approve(world, _draft(world, "brand", world["brand"], _doc(cited=False)), reviewer="bob")
    _as(world, "alice")
    regenerated = _art(world, "Launch")["artifact_id"]
    # Art direction is keyed by the genome it read, so regeneration is a new output; the stale one stays invalidated.
    assert regenerated != art_id and get_artifact(regenerated)["status"] != "invalidated"
    assert get_artifact(art_id)["status"] == "invalidated"
    assert _invalidate(world).json()["result"]["status"] == "CURRENT"


def test_persistence_refuses_roots_from_another_project(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    with pytest.raises(LookupError):
        invalidate_project_artifacts(project_id=world["other"], artifact_ids=[art_id], actor="alice",
                                     reason_ref="test", reason="cross-project")
    assert get_artifact(art_id)["status"] != "invalidated"


# --------------------------------------------------------------------------- brand book freshness


def test_brand_book_goes_stale_when_its_genome_research_stops_resolving(world):
    _approved_with_research(world)
    _book(world, "PRODUCTION")
    assert "RESEARCH_STALE" not in _book_read(world, "PRODUCTION")["freshness"]["reasons"]

    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])

    freshness = _book_read(world, "PRODUCTION")["freshness"]
    assert not freshness["fresh"] and "GENOME_CHANGED" not in freshness["reasons"]
    assert {"RESEARCH_STALE", f"RESEARCH_STALE:{REF}"} <= set(freshness["reasons"])
    target = {"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"]}
    approval = client.post(f"/vnexus/brands/{world['brand']}/brandbook/approval", json=target, headers=headers()).json()
    assert approval["status"] == "BLOCKED" and "RESEARCH_STALE" in approval["reasons"]
    release = client.post(f"/vnexus/brands/{world['brand']}/brandbook/release", json={**target, "approval_id": None},
                          headers=headers()).json()
    assert release["status"] == "BLOCKED" and "RESEARCH_STALE" in release["reasons"]


def _decision_id(w) -> str:
    """The approved strategy decision the genome cites (the active M2 record for its subject)."""
    from services.langgraph.persistence.project_knowledge import list_memory

    [record] = [r for r in list_memory(tenant_id=w["tenant"], project_id=w["owner"], status="ACTIVE")
                if r.subject_key == REF and r.authority == "APPROVED_PROJECT_DECISION"]
    return record.memory_id
