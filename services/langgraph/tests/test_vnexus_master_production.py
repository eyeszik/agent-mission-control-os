"""A05: the selected direction's approved master governs what is produced afterwards.

A frozen direction pins one artifact and its sha256 in the genome. Every deliverable that shows the mark must use
those exact bytes, or be refused; none may fall back to the built-in mark. FICTIONAL brand.
Chromium tests skip with a NOT_RUN reason; they never fake a pass.
"""

from __future__ import annotations

import base64
import hashlib
import sys
from uuid import uuid4

import pytest

from services.langgraph.agency.vnexus import identity
from services.langgraph.agency.vnexus import master as mastermod
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.agency.visual.browser import probe_browser
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import client
from services.langgraph.tests._vnexus_support import FULL_DOC, _approve, _draft, make_world

needs_browser = pytest.mark.skipif(not probe_browser().get("available", False), reason="NOT_RUN: local Chromium unavailable")
INK, PAPER, ACCENT = "#14161a", "#f7f4ee", "#c2410c"
SHAPES = f'<polygon points="20,80 50,15 80,80" fill="{INK}"/><circle cx="50" cy="62" r="9" fill="{ACCENT}"/>'
GROUND = f'<rect width="100" height="100" fill="{PAPER}"/>'


def svg(body: str = SHAPES, view_box: str = "0 0 100 100") -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}">{body}</svg>'


def parsed(text: str) -> mastermod.MasterMark:
    return mastermod.parse(text.encode(), artifact_id="art-1")


@pytest.fixture
def world(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _alice(w) -> Principal:
    return Principal(user_id="alice", tenant_id=w["tenant"], role="editor", allowed_project_ids=frozenset({"*"}))


def _store(w, data: bytes, *, name: str = "test-master", mime: str = "image/svg+xml") -> str:
    from services.langgraph.agency.foundry.studio import store
    from services.langgraph.api.routes._project_common import storage_adapter

    return store(_alice(w), w["owner"], name, data, mime=mime, artifact_type="media_asset", subtype="test_master",
                 adapter=storage_adapter())["artifact_id"]


def _pin(w, data: bytes, **kw) -> dict:
    ref, sha = _store(w, data, **kw), hashlib.sha256(data).hexdigest()
    flat = {**FULL_DOC.flatten(), "visual.logo.master_artifact": ref, "visual.logo.master_sha256": sha}
    v = _approve(w, _draft(w, "brand", w["brand"], document_from_flat(flat, constraints=FULL_DOC.constraints)))
    return {**w, "ref": ref, "sha": sha, "version": v}


def _produce(w, kind: str, body: dict):
    return client.post(f"/vnexus/brands/{w['brand']}/production/{kind}",
                       json={"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"], **body},
                       headers={"Idempotency-Key": str(uuid4())})


def _stored(artifact_id: str) -> bytes:
    from services.langgraph.agency.foundry.studio import observe
    from services.langgraph.api.routes._project_common import storage_adapter

    return observe(artifact_id, storage_adapter())[0]


# --------------------------------------------------------------------------- reading a master


def test_parse_keeps_the_exact_bytes_and_hash():
    m = parsed(svg())
    assert m.svg == svg() and m.sha256 == hashlib.sha256(svg().encode()).hexdigest() and m.view_box == (0, 0, 100, 100)


@pytest.mark.parametrize("bad, why", [
    (svg('<image href="data:image/png;base64,AA=="/>'), "raster"),
    (svg("<script>1</script>"), "forbidden element"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect width="4" height="4"/></svg>', "viewBox"),
    (svg(view_box="0 0 0 10"), "viewBox"),
    (svg(view_box="0 0 nan 10"), "viewBox"),
    (svg("<title>empty</title>"), "no native shapes"),
    ("not svg", "not well-formed"),
])
def test_a_master_that_cannot_be_drawn_from_is_refused(bad, why):
    with pytest.raises(mastermod.MasterUnusable, match=why):
        parsed(bad)


# --------------------------------------------------------------------------- variants


def test_knockout_drops_only_a_full_bleed_ground():
    kept = f'<rect x="10" y="10" width="20" height="20" fill="{PAPER}"/>'
    out = mastermod.knockout(parsed(svg(GROUND + SHAPES + kept)), PAPER)
    assert GROUND not in out and SHAPES in out and kept in out
    late = svg(SHAPES + GROUND)   # painted last, it is artwork and not a ground
    assert GROUND in mastermod.knockout(parsed(late), PAPER)
    solid = GROUND.replace(PAPER, INK)   # a full-bleed colour that is not paper belongs to the mark
    assert solid in mastermod.knockout(parsed(svg(solid + SHAPES)), PAPER)


def test_knockout_drops_the_ground_tiles_of_a_local_trace():
    tiles = (f'<g id="fidelity-layer" data-role="region"><rect id="r0" x="0" y="0" width="50.5" height="100" fill="{PAPER}" />'
             f'<rect id="r1" x="50" y="0" width="50" height="100" fill="{INK}" /></g>')
    out = mastermod.knockout(parsed(svg(tiles)), PAPER)
    assert 'id="r0"' not in out and 'id="r1"' in out


def test_knockout_trims_the_overlap_a_trace_paints_under_the_next_tile():
    """The tracer widens every tile by half a unit; without the paper tile on top, that overlap would thicken the mark."""
    tiles = (f'<g id="fidelity-layer" data-role="region"><rect id="r0" x="0" y="0" width="50.5" height="100.5" fill="{INK}" />'
             f'<rect id="r1" x="50" y="0" width="50.5" height="100.5" fill="{PAPER}" /></g>')
    out = mastermod.knockout(parsed(svg(tiles)), PAPER)
    assert 'width="50" height="100"' in out and "r1" not in out


def test_inverse_swaps_ink_and_paper_and_keeps_the_accent():
    out = mastermod.recoloured(parsed(svg()), {INK: PAPER, PAPER: INK})
    assert f'fill="{PAPER}"' in out and f'fill="{ACCENT}"' in out and INK not in out


@pytest.mark.parametrize("body", [
    f'<style>.a{{fill:{INK}}}</style><rect class="a" width="9" height="9"/>',
    f'<rect width="9" height="9" style="fill:{INK}"/>',
    f'<rect width="9" height="9" fill="{INK}" style="fill:{ACCENT}"/>',
    f'<rect class="a" width="9" height="9" fill="{INK}"/>',
    '<rect width="9" height="9"/>',
    '<rect width="9" height="9" fill="black"/>',
    f'<linearGradient id="g"><stop stop-color="{INK}"/></linearGradient><rect width="9" height="9" fill="url(#g)"/>',
])
def test_a_recolour_that_would_be_a_guess_is_refused(body):
    with pytest.raises(mastermod.MasterUnusable, match="designer"):
        mastermod.recoloured(parsed(svg(body)), {INK: PAPER})


# --------------------------------------------------------------------------- identity production


def test_the_primary_mark_is_the_approved_master_byte_for_byte(world):
    w = _pin(world, svg().encode())
    r = _produce(w, "identity", {"deliverables": ["logo_lockup"]})
    assert r.status_code == 200, r.text
    lockup = next(o for o in r.json()["outputs"] if o["name"] == "logo-lockup.svg")
    text = _stored(lockup["artifact_id"]).decode()
    assert SHAPES in text and "Halden &amp; Fen (fictional)" in text
    assert "<circle" in text and text.count("<circle") == 1      # the master's own dot, not the built-in ring and dot


def test_variants_come_from_the_master_and_are_checked_on_stored_bytes(world):
    w = _pin(world, svg().encode())
    r = _produce(w, "identity", {"deliverables": ["logo_variants"]})
    assert r.status_code == 200, r.text
    rep = r.json()
    names = {o["name"]: o for o in rep["outputs"]}
    assert set(names) == {"mark-inverse.svg", "mark-one-colour.svg", "lockup-inverse.svg", "wordmark.svg"}
    one = _stored(names["mark-one-colour.svg"]["artifact_id"]).decode()
    assert ACCENT not in one and INK in one and 'points="20,80 50,15 80,80"' in one
    inverse = _stored(names["mark-inverse.svg"]["artifact_id"]).decode()
    assert inverse.count(f'fill="{INK}"') == 1 and f'fill="{PAPER}"' in inverse      # ink is only the ground now
    checks = {(v["output"], v["check"]): v for v in rep["validations"]}
    assert all(checks[(n, "stored_palette")]["status"] == "PASSED" for n in names)
    assert checks[("mark-one-colour.svg", "one_colour_separation")]["status"] == "FAILED"          # two colours became one
    assert checks[("mark-one-colour.svg", "one_colour_separation")]["severity"] == "WARNING"
    assert checks[("mark-inverse.svg", "mark_contrast")]["status"] == "PASSED"
    assert rep["status"] == "VERIFIED"


def test_variants_also_exist_before_any_direction_is_frozen(world):
    _approve(world, _draft(world, "brand", world["brand"], FULL_DOC))
    rep = _produce(world, "identity", {"deliverables": ["logo_variants"]}).json()
    assert rep["master_binding"]["status"] == "NONE" and len(rep["outputs"]) == 4 and rep["status"] == "VERIFIED"


@pytest.mark.parametrize("deliverable", ["logo_mark", "logo_lockup", "logo_variants", "brand_guidelines"])
def test_a_changed_master_blocks_every_deliverable_that_shows_the_mark(world, deliverable):
    w = _pin(world, svg().encode())
    _store(w, svg(f'<rect width="9" height="9" fill="{INK}"/>').encode())           # new head under the same artifact
    r = _produce(w, "identity", {"deliverables": [deliverable]})
    assert r.status_code == 409, r.text
    assert "master" in r.json()["detail"]["message"] and r.json()["detail"]["readiness"]["status"] == "MISMATCH"


def test_a_changed_master_does_not_block_work_without_a_mark(world):
    w = _pin(world, svg().encode())
    _store(w, svg(f'<rect width="9" height="9" fill="{INK}"/>').encode())
    r = _produce(w, "identity", {"deliverables": ["icon_family"]})
    assert r.status_code == 200 and r.json()["status"] == "INCOMPLETE"            # reported, and never VERIFIED


def test_a_raster_master_is_not_replaced_by_the_built_in_mark(world):
    from services.langgraph.tests.test_vnexus_directions import disc_png

    w = _pin(world, disc_png(size=32), mime="image/png")
    r = _produce(w, "identity", {"deliverables": ["logo_lockup"]})
    assert r.status_code == 409 and r.json()["detail"]["readiness"]["status"] == "UNUSABLE"


def test_the_refusal_names_the_problem_without_parser_internals(world):
    w = _pin(world, b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect></svg>')
    detail = _produce(w, "identity", {"deliverables": ["logo_lockup"]}).json()["detail"]["readiness"]["detail"]
    assert "not well-formed SVG" in detail
    assert not any(leak in detail for leak in ("line ", "column", "mismatched", "SVG_MALFORMED"))


@needs_browser
def test_a_logo_is_produced_without_pillow_and_the_png_is_not_claimed(world, monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)                                 # an install without the rendering extra
    w = _pin(world, svg(GROUND + SHAPES).encode())
    r = _produce(w, "identity", {"deliverables": ["logo_mark"]})
    assert r.status_code == 200
    checks = {(c["output"], c["check"]): c["status"] for c in r.json()["validations"]}
    assert checks[("logo-mark.svg", "min_reproduction")] == "PASSED"
    # Nothing here can verify a PNG without Pillow, so that file is refused and the report says why.
    outs = {o["name"]: o for o in r.json()["outputs"]}
    assert r.json()["status"] == "INCOMPLETE" and outs["logo-mark-transparent.png"]["state"] == "FAILED"
    assert outs["logo-mark-transparent.png"]["error"] == "QC: pillow_decode NOT_RUN"


def test_png_measurements_need_no_pillow(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", None)
    from services.langgraph.agency.avic import png

    dot = png.encode(png.Raster(40, 40, bytes(b for y in range(40) for x in range(40)
                                              for b in (20, 22, 26, 255 if 10 <= x < 30 and 10 <= y < 30 else 0))))
    assert identity.transparency(dot)["status"] == "PASSED" and identity.optical_centre(dot)["status"] == "PASSED"


@needs_browser
def test_the_transparent_mark_is_the_stored_master_on_transparency(world):
    w = _pin(world, svg(GROUND + SHAPES).encode())
    rep = _produce(w, "identity", {"deliverables": ["logo_mark"]}).json()
    outs = {o["name"]: o for o in rep["outputs"]}
    assert outs["logo-mark.svg"]["sha256"] == w["sha"]                            # the approved bytes, not a redraw
    checks = {(v["output"], v["check"]): v for v in rep["validations"]}
    assert checks[("logo-mark.svg", "master_bytes")]["status"] == "PASSED"
    assert checks[("logo-mark-transparent.png", "transparency")]["status"] == "PASSED"
    assert checks[("logo-mark-transparent.png", "matches_master")]["status"] == "PASSED"
    assert checks[("logo-mark.svg", "min_reproduction")]["status"] == "PASSED"
    assert rep["status"] == "VERIFIED"


@needs_browser
def test_matches_master_fails_for_another_mark(tmp_path):
    from services.langgraph.agency.visual.browser import rasterize_svg

    other = svg(f'<rect x="5" y="5" width="90" height="30" fill="{INK}"/>')
    shot = rasterize_svg(other, width=128, height=128, out_dir=tmp_path / "a")
    with open(shot["capture"], "rb") as f:
        check = identity.matches_master(f.read(), parsed(svg()), ground=PAPER, work=tmp_path / "b")
    assert check["status"] == "FAILED"


# --------------------------------------------------------------------------- experience and video


def test_the_landing_page_shows_the_approved_master(world):
    w = _pin(world, svg(GROUND + SHAPES).encode())
    r = _produce(w, "experience", {"request": {"target": "LANDING_PAGE", "objective": "Grow the studio list"}})
    assert r.status_code == 200, r.text
    html = _stored(r.json()["stored"]["html"]).decode()
    embedded = base64.b64decode(html.split('class="hero-mark"')[1].split("base64,")[1].split('"')[0]).decode()
    assert SHAPES in embedded and GROUND not in embedded
    assert r.json()["package"]["master_binding"]["sha256"] == w["sha"]


def test_the_video_reveal_draws_the_approved_master(world, monkeypatch):
    from services.langgraph.agency.vnexus import fabric_service

    w = _pin(world, svg().encode())
    seen: list = []
    real = fabric_service.execute

    def spy(*args, **kw):
        seen.append(kw["request"].spec)
        return real(*args, **kw)
    monkeypatch.setattr(fabric_service, "execute", spy)
    r = _produce(w, "video", {"brief": {"objective": "Reveal", "headline": "Made slowly", "width": 320, "height": 180, "fps": 8,
                                        "max_duration_s": 5}})
    assert r.status_code == 200, r.text
    frames = next(s["frames"] for s in seen if "frames" in s)
    assert any(SHAPES in f for f in frames) and not any('stroke-width="18' in f for f in frames)
    assert r.json()["stages"]["asset_plan"]["master_sha256"] == w["sha"]


@pytest.mark.parametrize("kind, body", [
    ("experience", {"request": {"target": "LANDING_PAGE", "objective": "Grow the studio list"}}),
    ("video", {"brief": {"objective": "Reveal", "headline": "Made slowly", "width": 320, "height": 180, "fps": 8}}),
])
def test_a_changed_master_blocks_the_page_and_the_video(world, kind, body):
    w = _pin(world, svg().encode())
    _store(w, svg(f'<rect width="9" height="9" fill="{INK}"/>').encode())
    assert _produce(w, kind, body).status_code == 409


# --------------------------------------------------------------------------- traceability back to the direction


def test_direction_provenance_is_reported_only_for_the_pinned_bytes():
    from services.langgraph.agency.vnexus.directions.lineage import direction_of, with_direction

    keys = ("visual.logo.master_artifact", "visual.logo.master_sha256")
    old = with_direction((), keys, intent_id="vdi-old", candidate_id="vdc-old", sha256="b" * 64)
    now = with_direction(old, keys, intent_id="vdi-new", candidate_id="vdc-new", sha256="a" * 64)
    assert len(now) == 2                                                           # the replaced direction leaves no claim
    assert direction_of(now, keys[0], "a" * 64) == {"intent_id": "vdi-new", "candidate_id": "vdc-new"}
    assert direction_of(now, keys[0], "c" * 64) is None                            # someone re-pinned the master by hand
    assert direction_of((), keys[0], "a" * 64) is None



def _status(artifact_id: str) -> str:
    from services.langgraph.persistence.agency_kernel import get_artifact

    return get_artifact(artifact_id)["status"]


def test_revising_the_master_invalidates_what_was_drawn_from_it(world):
    w = _pin(world, svg().encode())
    rep = _produce(w, "identity", {"deliverables": ["logo_variants", "monogram"]}).json()
    page = _produce(w, "experience", {"request": {"target": "LANDING_PAGE", "objective": "Grow the studio list"}}).json()
    marks = [o["artifact_id"] for o in rep["outputs"] if o["deliverable"] == "logo_variants"] + [page["stored"]["html"]]
    monogram = next(o["artifact_id"] for o in rep["outputs"] if o["deliverable"] == "monogram")
    assert "invalidated" not in {_status(a) for a in (*marks, monogram)}
    _store(w, svg(f'<rect width="9" height="9" fill="{INK}"/>').encode())
    assert {_status(a) for a in marks} == {"invalidated"} and _status(monogram) != "invalidated"


def test_the_ground_colour_comes_from_the_compiled_palette_when_the_genome_sets_none():
    from services.langgraph.agency.vnexus import production
    from services.langgraph.agency.vnexus.bridge import creative_genome
    from services.langgraph.tests.test_vnexus_directions import _projection

    flat = {k: v for k, v in FULL_DOC.flatten().items() if not k.startswith("visual.color.")}
    p = _projection(document_from_flat(flat))
    paper = creative_genome(p.fresh(), project_id="p").palette.roles()["paper"]
    ground = f'<rect width="100" height="100" fill="{paper}"/>'
    assert ground not in production._clear_mark(parsed(svg(ground + SHAPES)), p, "p")
