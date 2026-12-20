"""A13: the decision a genome was approved against comes from decision history, not from "now".

Two gaps left by slice 8 (``decision_pin``):

1. Pins were read when the approval was *recorded*. Versions settle lazily, so a
   decision revised after the reviewer decided but before settlement was pinned as
   if it had been reviewed, and the revision was never reported.
2. ``SUPPORTED_BY`` edges recorded before pins existed carry none, so a later
   revision of their decision was invisible to the plan, invalidation, the sweep,
   production and brand-book freshness.

Decision memory is append-only (each revision or promotion is a new row with its
own ``created_at``), and a genome can only be approved while its cited decision
resolves APPROVED. So the decision it was approved against is the latest approved
row for that subject created at or before the version's ``decided_at``. Both gaps
use that one reconstruction. Nothing is guessed: with no approved row at that
time, nothing is pinned and nothing is reported as revised.

Real API and approval path; the legacy (pre-pin) edge is produced by stripping the
pin from the stored provenance, which is exactly the shape older rows have.
"""

from __future__ import annotations

import json

import pytest

from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.vnexus import creative_service
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.persistence import project_research
from services.langgraph.persistence import vnexus as vdb
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._project_os_support import client, headers
from services.langgraph.tests.test_vnexus_research_invalidation import REF, _art, _book, _book_read, _invalidate
from services.langgraph.tests._vnexus_support import make_world
from services.langgraph.tests.test_project_research import PAGE_A, PAGE_B, _page
from services.langgraph.tests.test_vnexus_research_revision import _approved_genome, _pins, _plan, _revise

EARLY = "2000-01-01T00:00:00.000000Z"


@pytest.fixture
def world(monkeypatch, tmp_path):
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    pages = {"https://lumen.example/": PAGE_A, "https://trade.example/buyers": PAGE_B}
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(pages[url], url))
    w["adapter"] = LocalStorageAdapter(tmp_path / "exports")
    return w


def _strip_pins(w) -> None:
    """Make every research edge of the brand look like it was written before pins existed."""
    g = creative_service._graph(w["brand"])
    with transaction(write=True) as db:
        for edge, _, _ in creative_service._research_supports(g):
            provenance = {k: v for k, v in edge.provenance.items() if k != "decision_pin"}
            db.execute(f"UPDATE {table('vnexus_graph_edges')} SET provenance = ? WHERE edge_id = ?",
                       (json.dumps(provenance), edge.edge_id))
    assert _pins(w) == []


def _approved_version(w) -> dict:
    g = creative_service._graph(w["brand"])
    [(_, gv, _)] = creative_service._research_supports(g)
    return vdb.get_version(gv.attributes["ref"])


# --------------------------------------------------------------------------- history lookup


def test_the_head_as_of_a_moment_is_the_decision_then_in_force(world):
    _approved_genome(world)
    [original] = _pins(world)
    version = _approved_version(world)
    _revise(world)
    tenant, project = world["tenant"], world["owner"]
    now = project_research.decision_heads(tenant_id=tenant, project_id=project, refs=[REF])
    then = project_research.decision_heads(tenant_id=tenant, project_id=project, refs=[REF], as_of=version["decided_at"])
    assert then[REF] == original and now[REF] != original
    assert project_research.decision_heads(tenant_id=tenant, project_id=project, refs=[REF], as_of=EARLY) == {}


def test_timestamps_in_either_format_compare_as_instants():
    a = project_research._instant("2026-12-20T00:00:00.000001Z")
    b = project_research._instant("2026-12-20T00:00:00.000001+00:00")
    assert a == b and project_research._instant("2026-12-19T23:59:59+00:00") < a
    assert project_research._instant("2026-12-20 00:00:00.000001+00:00") == a  # str() of a driver datetime
    assert project_research._instant(a) == a


# --------------------------------------------------------------------------- gap 1: pin what the reviewer decided against


def test_approval_pins_the_decision_in_force_when_the_reviewer_decided(world):
    _approved_genome(world)
    [original] = _pins(world)
    version = _approved_version(world)
    _revise(world)  # lands after the reviewer decided, before a (lazy) settlement would record the pin
    assert creative_service._decision_pins(version) == {REF: original}
    assert creative_service._decision_pins({**version, "decided_at": None})[REF] != original  # no decision time: current head


# --------------------------------------------------------------------------- gap 2: legacy edges without a pin


def test_a_legacy_edge_detects_a_later_revision_through_every_consumer(world):
    _approved_genome(world)
    art_id = _art(world, "Launch")["artifact_id"]
    _book(world, "PRODUCTION")
    _strip_pins(world)
    assert _plan(world)["status"] == "CURRENT"  # nothing changed yet: reconstruction does not invent a finding
    _revise(world)

    plan = _plan(world)
    assert [(s["ref"], s["status"]) for s in plan["stale_evidence"]] == [(REF, "REVISED")]
    assert {"RESEARCH_STALE", f"RESEARCH_STALE:{REF}"} <= set(_book_read(world, "PRODUCTION")["freshness"]["reasons"])
    r = client.post(f"/vnexus/brands/{world['brand']}/production/art-direction", headers=headers(),
                    json={"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"],
                          "request": {"objective": "Launch", "medium": "POSTER"}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "VNEXUS_BLOCKED"
    invalidated = _invalidate(world).json()["result"]["invalidated"]
    assert art_id in invalidated
    # the production book read above is linked to the genome (slice 9), so it is reached too
    assert any("-book-" in a for a in invalidated)
    assert get_artifact(art_id)["status"] == "invalidated"


def test_a_legacy_edge_with_no_decision_in_force_at_approval_is_never_reported(world, monkeypatch):
    _approved_genome(world)
    _strip_pins(world)
    _revise(world)
    real = vdb.get_version
    monkeypatch.setattr(vdb, "get_version", lambda vid: {**real(vid), "decided_at": EARLY} if real(vid) else None)
    assert _plan(world)["status"] == "CURRENT"  # no recoverable pin: no guess, no finding


def test_a_legacy_edge_re_approved_with_identical_words_is_not_a_revision(world):
    _approved_genome(world)
    _strip_pins(world)
    _revise(world, "Conservation-grade craft studio")
    assert _plan(world)["status"] == "CURRENT"


@pytest.mark.parametrize("stored", [True, False])
def test_a_stored_pin_always_wins_over_reconstruction(world, stored):
    _approved_genome(world)
    if not stored:
        _strip_pins(world)
    g = creative_service._graph(world["brand"])
    supports = creative_service._research_supports(g)
    pins = creative_service._effective_pins(world["tenant"], supports)
    [(edge, _, _)] = supports
    assert pins[edge.edge_id] == (edge.provenance["decision_pin"] if stored else _pins_from_history(world))


def _pins_from_history(w) -> dict:
    version = _approved_version(w)
    return project_research.decision_heads(tenant_id=w["tenant"], project_id=w["owner"], refs=[REF],
                                           as_of=version["decided_at"])[REF]
