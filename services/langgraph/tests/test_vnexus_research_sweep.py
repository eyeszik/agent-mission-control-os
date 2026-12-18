"""A13 follow-up: one tenant-wide sweep instead of one ``research/invalidate`` call per brand.

``POST /vnexus/research/sweep`` runs the unchanged per-brand invalidation
(``apply_research_invalidation``) for every brand of the caller's tenant, so a
research revision anywhere reaches every stored output derived from it in one
call. It needs tenant-wide write access, is idempotent, reports brands it
could not process instead of failing the others, and approves, revokes or
regenerates nothing.

Real API and real approval path; only the public broker is a fixture fetcher.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.vnexus import creative_service
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.persistence import project_research
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.project_knowledge import invalidate_memory
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests.test_vnexus_research_evidence import _as
from services.langgraph.tests.test_vnexus_research_invalidation import (
    REF,
    _approved_with_research,
    _art,
    _decision_id,
    _dependent,
)
from services.langgraph.tests._vnexus_support import make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page


@pytest.fixture
def world(monkeypatch, tmp_path):
    """The per-brand A13 suite's world: one tenant, two projects, a brand, a fixture-only public broker."""
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    w["adapter"] = LocalStorageAdapter(tmp_path / "exports")
    return w


def _sweep():
    return client.post("/vnexus/research/sweep", headers=headers())


def _second_brand(w) -> str:
    """A brand in the tenant's other project with no approved genome: nothing cited, so always CURRENT."""
    brand_id = f"brand-{uuid4().hex[:8]}"
    r = client.post("/vnexus/brands", json={"brand_id": brand_id, "display_name": "Second (fictional)",
                                            "owner_project_id": w["other"]}, headers=headers())
    assert r.status_code == 201, r.text
    return brand_id


def test_sweep_invalidates_every_stale_brand_and_leaves_current_ones_alone(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    child = _dependent(world, art_id)
    second = _second_brand(world)
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])

    r = _sweep()
    assert r.status_code == 200, r.text
    sweep = r.json()["result"]
    assert sweep["status"] == "REGENERATION_REQUIRED" and sweep["checked_brands"] == 2 and sweep["skipped"] == []
    [result] = sweep["results"]  # the current brand is checked but not listed
    assert result["brand_id"] == world["brand"] and second != world["brand"]
    assert result["stale_refs"] == [REF] and result["invalidated"] == sorted([art_id, child])
    assert {get_artifact(a)["status"] for a in (art_id, child)} == {"invalidated"}

    again = _sweep().json()["result"]  # idempotent: research is still stale, but nothing new is written
    assert again["status"] == "REGENERATION_REQUIRED"
    assert again["results"][0]["invalidated"] == [] and again["results"][0]["remediation_requests"] == []


def test_a_current_tenant_sweeps_clean_and_writes_nothing(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    _second_brand(world)
    sweep = _sweep().json()["result"]
    assert sweep == {"status": "CURRENT", "checked_brands": 2, "results": [], "skipped": []}
    assert get_artifact(art_id)["status"] != "invalidated"


def test_only_tenant_wide_writers_may_sweep(world):
    _approved_with_research(world)
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    _as(world, "vera", "viewer")
    assert _sweep().status_code == 403
    as_user(world["mp"], "pat", role="editor", tenant=world["tenant"], projects=world["owner"])
    assert _sweep().status_code == 403  # project-scoped editors cannot reach every brand graph
    _as(world, "alice")
    assert _sweep().json()["result"]["status"] == "REGENERATION_REQUIRED"


def test_another_tenant_sees_and_touches_nothing(world):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    as_user(world["mp"], "mallory", role="editor", tenant=f"tenant-other-{uuid4().hex[:6]}")
    sweep = _sweep().json()["result"]
    assert sweep == {"status": "CURRENT", "checked_brands": 0, "results": [], "skipped": []}
    assert get_artifact(art_id)["status"] != "invalidated"


def test_a_brand_that_cannot_be_processed_is_skipped_and_the_rest_still_run(world, monkeypatch):
    _approved_with_research(world)
    art_id = _art(world, "Launch")["artifact_id"]
    second = _second_brand(world)
    invalidate_memory(memory_id=_decision_id(world), project_id=world["owner"])
    real = creative_service.apply_research_invalidation

    def refuse_second(principal, brand_id):
        if brand_id == second:
            raise PermissionError("access revoked mid-sweep")
        return real(principal, brand_id)

    monkeypatch.setattr(creative_service, "apply_research_invalidation", refuse_second)
    sweep = _sweep().json()["result"]
    assert sweep["status"] == "PARTIAL" and sweep["checked_brands"] == 2
    assert sweep["skipped"] == [{"brand_id": second, "reason": "FORBIDDEN"}]
    assert "access revoked" not in str(sweep)  # exception text never reaches the response
    assert [r["brand_id"] for r in sweep["results"]] == [world["brand"]]
    assert get_artifact(art_id)["status"] == "invalidated"


def test_an_unexpected_error_stops_the_sweep_instead_of_being_reported_as_skipped(world, monkeypatch):
    _second_brand(world)

    def broken(principal, brand_id):
        raise RuntimeError("storage fault")

    monkeypatch.setattr(creative_service, "apply_research_invalidation", broken)
    principal = Principal(user_id="alice", tenant_id=world["tenant"], role="editor", allowed_project_ids=frozenset({"*"}))
    with pytest.raises(RuntimeError, match="storage fault"):
        creative_service.research_sweep(principal)
