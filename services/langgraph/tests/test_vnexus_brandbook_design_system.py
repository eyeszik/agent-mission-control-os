"""A06: a production brand book ships its design system, compiled from the same approved genome, and proves they agree.

Before this slice the handoff page promised tokens, but none were produced or stored with the book. The DTCG tokens
the experience and website lines compile from a genome (``foundry.tokens.compile_tokens``) were never bound to the
book, so nothing showed that the book and the design system came from the same approved values. Here a production
build:

* compiles DTCG tokens and their CSS from the book's own approved values through the one token compiler;
* stores both through ``foundry.studio.store`` as ``design_token_set`` artifacts that ``depends_on`` the book, and
  reads them back;
* checks that every approved colour role is the token and CSS value and that the approved families lead the font
  stacks, and blocks the book when it is not so (or when no tokens could be produced);
* reports token bytes that changed or were invalidated through Project OS as stale, so approval and release refuse.

Builds here run without the browser (``measure=False``) unless marked: the design system does not depend on layout.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest

from services.langgraph.agency.foundry import tokens as foundry_tokens
from services.langgraph.agency.visual.browser import probe_browser
from services.langgraph.agency.vnexus.brandbook import design_system
from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.agency.vnexus.brandbook.manifest import Mode
from services.langgraph.agency.vnexus.genome import Scope, document_from_flat
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.persistence.projects import invalidate_project_artifacts
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world

NEEDS_BROWSER = pytest.mark.skipif(not probe_browser().get("available", False), reason="NOT_RUN: local Chromium unavailable")
DECIDED = {f"production.brandbook.applicability.{p}": "@not_applicable: not part of this fictional brand's scope"
           for p in ("p17", "p18", "p20", "p21")}
APPROVED = {**FULL_DOC.flatten(), **DECIDED}
ROLES = ("ink", "paper", "accent", "accent_2", "muted")


@pytest.fixture
def world(monkeypatch, tmp_path):
    bookservice.clear_cache()
    w = make_world(monkeypatch, tmp_path)
    w["doc"] = document_from_flat(APPROVED, constraints=list(FULL_DOC.constraints))
    _approve(w, _draft(w, "brand", w["brand"], w["doc"]))
    return w


def _alice(w) -> Principal:
    return Principal(user_id="alice", tenant_id=w["tenant"], allowed_project_ids=frozenset({w["owner"]}), role="editor")


def _build(w, mode: Mode = Mode.PRODUCTION) -> dict:
    return bookservice.build(_alice(w), w["brand"], scope=Scope.BRAND, scope_ref=w["brand"], project_id=w["owner"],
                             mode=mode, measure=False)


def _stored(w, ref: dict) -> bytes:
    from services.langgraph.agency.foundry.studio import observe

    return observe(ref["artifact_id"], bookservice._adapter())[0]


def _design_checks(build: dict) -> list[dict]:
    return [c for c in build["checks"]["blocking"] if c["check"].startswith("design_system")]


def _current(w) -> dict:
    return bookservice.get_build(_alice(w), w["brand"], scope=Scope.BRAND, scope_ref=w["brand"], project_id=w["owner"],
                                 mode=Mode.PRODUCTION)


# --------------------------------------------------------------------------- the gap this slice closes


def test_a_production_book_stores_tokens_compiled_from_its_own_approved_genome(world):
    build = _build(world)
    ds = build["design_system"]
    assert ds["status"] == "PRODUCED" and ds["reason"] is None and _design_checks(build) == []
    doc = json.loads(_stored(world, ds["tokens"]))
    css = _stored(world, ds["css"]).decode()
    for role in ROLES:
        approved = APPROVED[f"visual.color.{role}"].lower()
        assert doc["color"][role]["$value"]["hex"] == approved
        assert f"--amc-color-{role.replace('_', '-')}: {approved};" in css
    assert doc["font"]["display"]["$value"][0] == APPROVED["visual.typography.display"]
    assert doc["font"]["text"]["$value"][0] == APPROVED["visual.typography.body"]
    for ref in (ds["tokens"], ds["css"]):
        head = get_artifact(ref["artifact_id"])
        assert head["artifact_type"] == "design_token_set" and head["status"] not in ("invalidated", "review_required")


def test_the_tokens_are_what_the_website_line_compiles_from_the_same_genome(world):
    """One compiler, one authority: the book's tokens equal what the experience compiler derives from these values."""
    build = _build(world)
    expected = design_system.compile_for(APPROVED, brand_name="Halden & Fen (fictional)", genome_ref=build["genome_ref"],
                                         resolution_hash=build["resolution_hash"], project_id=world["owner"])
    assert json.loads(_stored(world, build["design_system"]["tokens"]))["color"] == expected.doc["color"]
    assert build["design_system"]["source_hash"] == expected.source_hash


def test_preview_builds_ship_no_design_system(world):
    assert _build(world, Mode.PREVIEW)["design_system"] is None


def test_rebuilding_unchanged_reuses_the_tokens_and_a_revised_genome_revises_them(world):
    first = _build(world)["design_system"]
    again = _build(world)["design_system"]
    assert again["tokens"] == first["tokens"] and again["css"] == first["css"]
    revised = document_from_flat({**APPROVED, "visual.color.accent": "#0f766e"}, constraints=list(FULL_DOC.constraints))
    _approve(world, _draft(world, "brand", world["brand"], revised))
    later = _build(world)["design_system"]
    assert later["tokens"]["artifact_id"] == first["tokens"]["artifact_id"]
    assert later["tokens"]["version"] == first["tokens"]["version"] + 1
    assert json.loads(_stored(world, later["tokens"]))["color"]["accent"]["$value"]["hex"] == "#0f766e"


# --------------------------------------------------------------------------- fail closed


def test_tokens_that_disagree_with_the_book_block_production(world, monkeypatch):
    real = foundry_tokens.compile_tokens

    def drifted(genome):
        doc, css, src = real(genome)
        doc["color"]["accent"]["$value"] = {"colorSpace": "srgb", "components": [0, 0, 0], "hex": "#000000"}
        return doc, css.replace("--amc-font-display: \"Schibsted Grotesk\"", "--amc-font-display: Arial"), src

    monkeypatch.setattr(foundry_tokens, "compile_tokens", drifted)
    build = _build(world)
    failed = {c["check"]: c["detail"] for c in _design_checks(build)}
    assert build["status"] == "BLOCKED" and "design_system_colours" in failed and "accent" in failed["design_system_colours"]


def test_a_display_family_that_does_not_lead_the_tokens_blocks_production(world, monkeypatch):
    real = foundry_tokens.compile_tokens

    def reordered(genome):
        doc, css, src = real(genome)
        doc["font"]["display"]["$value"] = list(reversed(doc["font"]["display"]["$value"]))
        return doc, css, src

    monkeypatch.setattr(foundry_tokens, "compile_tokens", reordered)
    assert "design_system_typography" in {c["check"] for c in _design_checks(_build(world))}


def test_no_tokens_without_a_complete_hex_palette_and_never_a_seeded_substitute():
    partial = {k: v for k, v in APPROVED.items() if k != "visual.color.muted"}
    ds = design_system.compile_for(partial, brand_name="X", genome_ref="g", resolution_hash="h", project_id="p")
    assert ds.status == "NOT_PRODUCED" and ds.reason == "PALETTE_INCOMPLETE" and ds.doc is None
    named = design_system.compile_for({**APPROVED, "visual.color.accent": "terracotta"}, brand_name="X", genome_ref="g",
                                      resolution_hash="h", project_id="p")
    assert named.reason == "PALETTE_INCOMPLETE"
    [check] = design_system.agreement(ds, partial)
    assert check["check"] == "design_system_produced" and check["status"] == "FAILED" and check["severity"] == "ERROR"


def test_a_palette_below_the_text_contrast_floor_is_refused_not_compiled():
    grey = {**APPROVED, "visual.color.ink": "#777777", "visual.color.paper": "#888888"}
    ds = design_system.compile_for(grey, brand_name="X", genome_ref="g", resolution_hash="h", project_id="p")
    assert ds.status == "NOT_PRODUCED" and ds.reason == "TOKENS_REFUSED"


def test_a_book_whose_tokens_were_not_produced_is_blocked_and_stores_none(world, monkeypatch):
    monkeypatch.setattr(design_system, "compile_for",
                        lambda *a, **k: design_system.DesignSystem("NOT_PRODUCED", "TOKENS_REFUSED"))
    build = _build(world)
    assert build["status"] == "BLOCKED" and build["design_system"] == {
        "status": "NOT_PRODUCED", "reason": "TOKENS_REFUSED", "tokens": None, "css": None, "source_hash": None}
    assert "design_system_produced" in {c["check"] for c in _design_checks(build)}


# --------------------------------------------------------------------------- stays bound to the book


def test_changed_token_bytes_make_the_book_stale(world):
    build = _build(world)
    base = bookservice._base(world["brand"], Scope.BRAND, world["brand"], Mode.PRODUCTION)
    bookservice._put(_alice(world), world["owner"], f"{base}-tokens", b'{"color": {}}\n', "tokens")
    current = _current(world)
    assert "DESIGN_SYSTEM_BYTES_CHANGED" in current["freshness"]["reasons"]
    assert current["design_system"]["tokens"]["sha256"] == build["design_system"]["tokens"]["sha256"]  # record unchanged


def test_invalidating_the_book_reaches_its_tokens_and_blocks_approval(world):
    build = _build(world)
    invalidate_project_artifacts(project_id=world["owner"], artifact_ids=[build["book"]["artifact_id"]], actor="alice",
                                 reason_ref=f"test:{uuid4().hex[:6]}", reason="upstream changed")
    assert {get_artifact(r["artifact_id"])["status"] for r in (build["design_system"]["tokens"], build["design_system"]["css"])} \
        == {"invalidated"}
    reasons = _current(world)["freshness"]["reasons"]
    assert "BOOK_INVALIDATED" in reasons and "DESIGN_SYSTEM_INVALIDATED" in reasons


def test_records_from_before_this_slice_have_no_design_system_and_are_not_flagged():
    assert bookservice._design_system_drift({"brand_id": "b", "scope": "brand", "scope_ref": "b", "mode": "PRODUCTION",
                                             "project_id": "p"}) == []


@NEEDS_BROWSER
def test_a_measured_production_book_is_ready_with_its_design_system_and_approval_binds_it(world):
    target = {"scope": "brand", "scope_ref": world["brand"], "project_id": world["owner"]}
    r = client.post(f"/vnexus/brands/{world['brand']}/brandbook/builds", json={**target, "mode": "PRODUCTION"},
                    headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == 201, r.text
    build = r.json()
    assert build["status"] == "READY_FOR_APPROVAL", build["checks"]["blocking"][:3]
    assert build["design_system"]["status"] == "PRODUCED" and build["checks"]["summary"]["FAILED"] == 0
    opened = client.post(f"/vnexus/brands/{world['brand']}/brandbook/approval", json=target, headers=headers()).json()
    assert opened["status"] == "PENDING"
    # Replacing the stored tokens after the build makes the same book unapprovable: the build covers them.
    base = bookservice._base(world["brand"], Scope.BRAND, world["brand"], Mode.PRODUCTION)
    bookservice._put(_alice(world), world["owner"], f"{base}-tokens-css", b":root{}\n", "tokens_css")
    again = client.post(f"/vnexus/brands/{world['brand']}/brandbook/approval", json=target, headers=headers()).json()
    assert again["status"] == "BLOCKED" and "DESIGN_SYSTEM_BYTES_CHANGED" in again["reasons"]


# --------------------------------------------------------------------------- operators can take the tokens away


def _download(w, fmt: str):
    as_user(w["mp"], "alice", role="editor", tenant=w["tenant"], projects=w["owner"])
    return client.get(f"/vnexus/brands/{w['brand']}/brandbook/design-tokens.{fmt}",
                      params={"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"]})


def test_the_current_builds_tokens_and_css_download_as_the_recorded_bytes(world):
    ds = _build(world)["design_system"]
    for fmt, ref in (("json", ds["tokens"]), ("css", ds["css"])):
        r = _download(world, fmt)
        assert r.status_code == 200, r.text
        assert r.content == _stored(world, ref) and r.headers["X-AMC-Content-SHA256"] == ref["sha256"]
        assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_no_download_before_a_production_build(world):
    assert _download(world, "json").status_code == 404


def test_superseded_tokens_are_not_served_once_the_current_build_has_none(world, monkeypatch):
    _build(world)
    assert _download(world, "json").status_code == 200
    monkeypatch.setattr(design_system, "compile_for", lambda *a, **k: design_system.DesignSystem("NOT_PRODUCED", "PALETTE_INCOMPLETE"))
    assert _build(world)["design_system"]["status"] == "NOT_PRODUCED"
    assert {_download(world, fmt).status_code for fmt in ("json", "css")} == {404}


def test_changed_token_bytes_are_refused_not_served(world, monkeypatch):
    _build(world)
    real = bookservice._read
    monkeypatch.setattr(bookservice, "_read", lambda project_id, name: (b"{}", {}) if name.endswith("-tokens") else real(project_id, name))
    assert _download(world, "json").status_code == 409
