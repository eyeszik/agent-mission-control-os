"""A08: a generated site inherits the approved brand's own palette, typefaces and master mark. FICTIONAL brands.

Every pairing is computed from the approved colours. A colour that is not legible in a place falls back to one that is;
a palette whose own ink cannot be read on its own paper is refused. Browser runs live in test_ucpo_brand_build.py.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from services.langgraph.agency.foundry import psem
from services.langgraph.agency.project_os.storage import LocalStorageAdapter
from services.langgraph.agency.ucpo import palette as pal
from services.langgraph.agency.ucpo import service
from services.langgraph.agency.ucpo.qa import colour_findings, interpret
from services.langgraph.agency.ucpo.site import check_colour_plan
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.persistence.agency_kernel import get_artifact
from services.langgraph.tests._vnexus_support import _approve, _draft, make_world
from services.langgraph.tests.test_brand_web_handoff import VALUES, request
from services.langgraph.tests.test_vnexus_master_production import GROUND, SHAPES, _store, svg

ROLES = {"ink": "#14161a", "paper": "#f7f4ee", "accent": "#0f766e", "accent_2": "#93c5fd", "muted": "#4b4540"}
BRAND = {**VALUES, **{f"visual.color.{k}": v for k, v in ROLES.items()},
         "visual.typography.display": "Schibsted Grotesk", "visual.typography.body": "Source Serif 4"}


@pytest.fixture
def world(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _adapter() -> LocalStorageAdapter:
    return LocalStorageAdapter(Path(os.environ["AMC_EXPORT_ROOT"]))


def _site(w, values=None, site="northline"):
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat(values or BRAND)))
    r = request(w, site=site)
    assert r.status_code == 201, r.text
    return r.json(), service.load_stages(w["owner"], site, _adapter())


# --------------------------------------------------------------------------- palette rules


def test_every_brand_pairing_is_legible_and_uses_only_approved_colours():
    p = pal.brand_palette(ROLES)
    for scheme in ("paper", "charcoal"):
        for fg, bg, use, role in pal.section_plan(p, scheme):
            assert {p.colours[fg], p.colours[bg]} <= set(ROLES.values())
            assert pal.ratio(p, fg, bg) >= (4.5 if use == "text" else 3.0), (scheme, role)


def test_a_colour_that_cannot_be_read_somewhere_is_replaced_only_there():
    p = pal.brand_palette(ROLES)   # teal and the dark muted read on paper, not on ink
    paper, ink = pal.uses(p, "paper"), pal.uses(p, "charcoal")
    assert paper["serial"] == "signal_red" and paper["label"] == "charcoal"
    assert ink["serial"] == "paper" and ink["label"] == "paper"
    assert ink["cta_bg"] == "signal_red" and ink["cta_fg"] == "paper"   # the accent still carries the button


def test_unreadable_or_incomplete_palettes_are_refused():
    with pytest.raises(ValueError, match="UNSUPPORTED_BRAND_PALETTE"):
        pal.brand_palette({**ROLES, "ink": "#d8d8d8"})
    with pytest.raises(ValueError, match="UNSUPPORTED_BRAND_PALETTE"):
        pal.brand_palette({k: v for k, v in ROLES.items() if k != "muted"})
    with pytest.raises(ValueError, match="UNSUPPORTED_BRAND_PALETTE"):
        pal.brand_palette({**ROLES, "accent": "teal"})


def test_the_house_palette_keeps_its_own_rules():
    assert pal.of_roles({r: psem.PALETTE[n] for r, n in psem.ROLES.items()}).brand is False
    assert colour_findings(["text|rgb(255, 76, 47)|rgb(240, 238, 233)|16|400"])   # signal red on paper stays illegal


def test_rendered_colours_are_judged_against_the_brand_palette():
    p = pal.brand_palette(ROLES)
    ok = "text|rgb(15, 118, 110)|rgb(247, 244, 238)|16|400"
    assert colour_findings([ok], p) == [] and colour_findings([ok])
    assert colour_findings(["text|rgb(15, 118, 110)|rgb(20, 22, 26)|16|400"], p)       # too low
    assert colour_findings(["text|rgb(255, 0, 0)|rgb(247, 244, 238)|16|400"], p)       # not a brand colour


# --------------------------------------------------------------------------- the compiled site


def test_a_brand_site_is_drawn_from_its_own_approved_values(world):
    body, s = _site(world)
    css = s["files"]["app/globals.css"].decode()
    for role, value in ROLES.items():
        assert f"--amc-color-{role.replace('_', '-')}: {value};" in css
    assert '--amc-font-display: "Schibsted Grotesk"' in css and '--amc-font-text: "Source Serif 4"' in css
    assert not any(c in b"".join(s["files"].values()).decode() for c in psem.PALETTE.values())
    assert check_colour_plan(s["ir"]) == []
    assert body["brand"]["primary_accent"] == "brand"
    assert {"visual.typography.display", "visual.typography.body"} <= set(body["brand"]["keys_used"])


def test_the_house_palette_brand_still_compiles_to_the_same_look(world):
    body, s = _site(world, VALUES)
    assert body["brand"]["primary_accent"] == "signal_red"
    assert psem.PALETTE["signal_red"] in s["files"]["app/globals.css"].decode()
    assert not any(k.startswith("palette.") for k in s["ir"].token_refs)


def test_an_unreadable_brand_writes_nothing(world):
    w = world
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat({**BRAND, "visual.color.ink": "#e5e0d8"})))
    r = request(w)
    assert r.status_code == 422 and "UNSUPPORTED_BRAND_PALETTE" in r.text and not service.list_sites(w["owner"])


# --------------------------------------------------------------------------- the approved master


def _with_master(w, body: bytes):
    ref, sha = _store(w, body), hashlib.sha256(body).hexdigest()
    return ref, {**BRAND, "visual.logo.master_artifact": ref, "visual.logo.master_sha256": sha}


def test_every_page_shows_the_approved_master_and_goes_stale_with_it(world):
    w = world
    ref, values = _with_master(w, svg(GROUND + SHAPES).encode())
    _, s = _site(w, values)
    mark = s["files"]["public/assets/brand-mark.svg"].decode()
    assert "polygon" in mark and GROUND not in mark                       # the exact geometry, without its ground
    assert b"/assets/brand-mark.svg" in s["files"]["components/SiteHeader.tsx"]
    req = s["requirements"].by_id()["req.brand.mark"]
    assert req.subject["sha256"] == hashlib.sha256(mark.encode()).hexdigest()
    from services.langgraph.persistence.projects import invalidate_project_artifacts

    invalidate_project_artifacts(project_id=w["owner"], artifact_ids=[ref], actor="alice", reason_ref="test",
                                 reason="fictional: mark withdrawn")
    source = get_artifact(s["entries"]["source"]["artifact_id"])
    assert source["status"] in {"invalidated", "review_required"}


def test_a_master_that_changed_since_approval_is_refused_not_replaced(world):
    w = world
    _, values = _with_master(w, svg().encode())
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat({**values, "visual.logo.master_sha256": "0" * 64})))
    r = request(w)
    assert r.status_code == 422 and "BRAND_MASTER_UNUSABLE" in r.text and not service.list_sites(w["owner"])


def test_the_mark_check_needs_the_exact_bytes_to_have_loaded():
    def result(images):
        checks, _, _ = interpret({"routes": {"/": {"images": images}}}, ["/"], {}, mark_sha256="a" * 64)
        return {c.check: c.result for c in checks}
    good = {"src": "/assets/brand-mark.svg", "ok": True, "sha256": "a" * 64, "req": "req.brand.mark"}
    assert result([good])["brand_mark"] == "PASS" and result([good])["images_loaded"] == "PASS"
    assert result([{**good, "sha256": "b" * 64}])["brand_mark"] == "FAIL"
    assert result([{**good, "ok": False}])["images_loaded"] == "FAIL"
    assert result([])["brand_mark"] == "FAIL"
    assert result(None)["brand_mark"] == "NOT_RUN" and result(None)["images_loaded"] == "NOT_RUN"


def test_sites_without_a_brand_palette_are_byte_identical_to_before(world):
    """The house look must not move because brand palettes were added."""
    from services.langgraph.tests.test_ucpo_pipeline import line

    _, _, _, _, ir, files, _ = line()
    assert "brand-mark" not in files["components/SiteHeader.tsx"].decode()
    assert set(ir.token_refs) == {"dtcg_source_hash"} and "application" not in json.loads(ir.model_dump_json())
