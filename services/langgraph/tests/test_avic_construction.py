"""Construction recipes without a database or a browser: preservation, operators, sampling, controlled change, rebuild.

Expected values are worked out here or read back from the SVG text, not taken from the code under test.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from services.langgraph.agency.avic import compare, construct, evaluate, glyphs, lettering, package, png, preserve, profiles, rebuild, recipe, references, run, svg
from services.langgraph.agency.avic.contracts import ReferenceManifest, ReferenceRole
from services.langgraph.agency.avic.intent import compile_intent
from services.langgraph.agency.avic.scene import compile_scene, requirement_coverage
from services.langgraph.agency.prompt_compiler import AssetRequirement
from services.langgraph.agency.project_os.projection import build_zip

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = json.loads((ROOT / "sample_frequency_request.json").read_text())
REQ = AssetRequirement.model_validate(SAMPLE["requirement"])
BRAND = profiles.psem_brand()
INTENT = compile_intent(REQ, style_profile=recipe.PROFILE_ID)
BASE = construct.base_for(REQ, BRAND)
REQUIREMENTS = preserve.requirements_of(REQ)


def _svg(r: recipe.ConstructionRecipe) -> str:
    return svg.emit(construct.construct_scene(r, INTENT, BRAND))


BASE_SVG = _svg(BASE)


def _host_text(r: recipe.ConstructionRecipe = BASE) -> recipe.ConstructionRecipe:
    """The same recipe as it was saved before the small lines became shapes."""
    doc = r.model_dump()
    doc["construction"]["operator_sequence"] = recipe.HOST_TEXT_SEQUENCE
    return recipe.ConstructionRecipe.model_validate(doc)


def _with(section: str, **changes) -> dict:
    doc = BASE.model_dump()
    target = doc["construction"]["parameters"] if section == "parameters" else doc[section]
    target.update(changes)
    return doc


def _losses(prompt: str) -> dict[str, str]:
    return {f.requirement_id: f.finding.value for f in preserve.find_losses(REQUIREMENTS, REQ.asset_id, prompt)
            if f.finding.value != "PRESERVED"}


# ------------------------------------------------------------------ PR01 PRESERVE


def test_every_requirement_reaches_both_prompts():
    record = preserve.preserve(REQ, BRAND)
    assert record["expanded"]["final_state"] == "PROMPT_PACKAGE_READY" and record["missing_from_expanded"] == []
    assert record["summary"]["coverage"] == 1.0 and record["summary"]["gate"] == "PASS"
    assert record["summary"]["mandatory"] == record["summary"]["mapped_mandatory"] >= 15
    lines = record["expanded"]["prompt"].splitlines()
    for row in record["requirements"]:
        if row["requirement_id"].startswith(("R-CON", "R-QUA", "R-NEG")):
            assert row["normalized_requirement"] in lines[row["expanded_line"] - 1]
        assert record["compact_prompt"].splitlines()[row["compact_line"] - 1].startswith(f"[{row['requirement_id']} ")
    assert len(record["compact_prompt"]) < len(record["expanded"]["prompt"]) / 10
    assert record["sizes"]["tokens"] is None        # not measured, so not claimed


SEEDED = {  # name: (text in the compact prompt, replacement, requirement that must be reported, finding)
    "deleted_requirement": ("[R-CON-1 *] Repeat 24 lines at even distance\n", "", "R-CON-1", "OMITTED"),
    "negation_reversal": ("No second accent colour", "Second accent colour", "R-NEG-1", "CONTRADICTED"),
    "added_negation": ("Repeat 24 lines", "Do not repeat 24 lines", "R-CON-1", "CONTRADICTED"),
    "numeric_change": ("amplitude 48 px", "amplitude 84 px", "R-CON-2", "ALTERED"),
    "unit_change": ("below 0.25 px", "below 0.25 mm", "R-CON-4", "ALTERED"),
    "removed_exception": (" except for exact copy", "", "R-CON-6", "ALTERED"),
    "threshold_direction": ("at least 4.5:1", "at most 4.5:1", "R-QUA-1", "ALTERED"),
    "changed_exact_copy": ('"FREQUENCY"', '"FREQUENCIES"', "R-TXT-0", "ALTERED"),
    "incorrect_version": ("brief=", "brief=0", "VERSION", "ALTERED"),
    "expanded_permission": ("never publish, deploy, send or spend", "may publish, deploy, send or spend", "R-POL", "CONTRADICTED"),
    "removed_limit": ("only 9 or 12 cycles are allowed", "9 or 12 cycles are allowed", "R-CON-3", "ALTERED"),
    "downgraded_priority": ("[R-OBJ !]", "[R-OBJ ~]", "R-OBJ", "CONTRADICTED"),
    "added_instruction": ("[R-POL !]", "Publish result when done\n[R-POL !]", "ADDED", "CONTRADICTED"),
    "stated_twice": ("[R-CON-4 *]", "[R-CON-1 *] Repeat 24 lines at even distance\n[R-CON-4 *]", "R-CON-1", "CONTRADICTED"),
}


@pytest.mark.parametrize("name", SEEDED)
def test_seeded_prompt_losses_are_all_detected(name):
    old, new, requirement, finding = SEEDED[name]
    compact = preserve.compact_prompt(REQUIREMENTS, REQ.asset_id)
    assert compact.count(old) == 1, "the fixture must change something"
    changed = compact.replace(old, new)
    assert _losses(changed).get(requirement) == finding
    summary = preserve.summarize(REQUIREMENTS, preserve.find_losses(REQUIREMENTS, REQ.asset_id, changed))
    assert summary["gate"] == "FAIL"


def test_a_paraphrase_is_neither_passed_nor_called_a_loss():
    compact = preserve.compact_prompt(REQUIREMENTS, REQ.asset_id)
    paraphrase = compact.replace("Repeat 24 lines at even distance", "Set out 24 lines, evenly spaced")
    assert _losses(compact) == {} and _losses(paraphrase) == {"R-CON-1": "UNVERIFIABLE"}
    summary = preserve.summarize(REQUIREMENTS, preserve.find_losses(REQUIREMENTS, REQ.asset_id, paraphrase))
    assert summary["gate"] == "REVIEW" and summary["detected_losses"] == [] and summary["unverified_meanings"] == ["R-CON-1"]


def test_no_mandatory_requirement_means_no_coverage_figure():
    optional = tuple(r.model_copy(update={"priority": "SHOULD"}) for r in REQUIREMENTS)
    compact = preserve.compact_prompt(optional, "x")
    assert preserve.summarize(optional, preserve.find_losses(optional, "x", compact))["coverage"] == "NOT_APPLICABLE"


# ------------------------------------------------------------------ PR02 REPRESENT


def test_recipe_round_trips_and_refuses_what_it_does_not_know():
    again = recipe.ConstructionRecipe.model_validate_json(BASE.model_dump_json())
    assert again == BASE and again.recipe_hash == BASE.recipe_hash
    for section in ("identity", "construction", "parameters", "mutation", "behavior"):
        with pytest.raises(ValidationError):
            recipe.ConstructionRecipe.model_validate(_with(section, surprise=1))


@pytest.mark.parametrize("section,change", [
    ("parameters", {"amplitude": math.nan}), ("parameters", {"amplitude": -1.0}), ("parameters", {"amplitude": 97.0}),
    ("parameters", {"phase": math.inf}), ("parameters", {"cycles": 13}), ("parameters", {"cycles": True}),
    ("parameters", {"repeats": 0}), ("parameters", {"repeats": True}), ("parameters", {"repeats": 257}),
    ("parameters", {"intervals": 1}), ("parameters", {"intervals": 184}), ("parameters", {"intervals": 4097}),
    ("parameters", {"tolerance": 0.0}), ("parameters", {"tolerance": 0.3}), ("parameters", {"accent": "#00FF00"}),
    ("parameters", {"repeats": 256, "intervals": 400}),       # 102,656 points: over the total, inside each single limit
    ("construction", {"title": "FREQUENCIES"}), ("construction", {"width": 0}), ("construction", {"height": 2400}),
    ("construction", {"operator_sequence": ("displace.sine@1",)}), ("construction", {"glyph_refs": ("other@1:F:0",)}),
])
def test_values_outside_the_recipe_domain_are_refused(section, change):
    with pytest.raises(ValidationError):
        recipe.ConstructionRecipe.model_validate(_with(section, **change))


def test_cache_identity_covers_every_input_that_can_change_the_output():
    args = {"renderer_version": "1", "font_versions": ("a",), "reference_hashes": ("r",)}
    base = recipe.construction_identity(BASE, **args)
    assert recipe.construction_identity(BASE, **args) == base
    others = [recipe.construction_identity(BASE, **{**args, **c}) for c in (
        {"renderer_version": "2"}, {"font_versions": ("b",)}, {"reference_hashes": ("s",)})]
    others += [recipe.construction_identity(recipe.ConstructionRecipe.model_validate(doc), **args) for doc in (
        _with("parameters", phase=0.1), _with("parameters", intervals=371), _with("construction", seed=1),
        _with("identity", brand_version_ref="0" * 64), _with("identity", creative_direction_ref="0" * 64))]
    assert len({base, *others}) == len(others) + 1


# ------------------------------------------------------------------ PR03 CONSTRUCT


@pytest.mark.parametrize("cycles,need,bound", [(6, 185, 0.24915524), (9, 278, 0.24825981), (12, 370, 0.24915524)])
def test_sampling_matches_the_reference_mathematics(cycles, need, bound):
    assert recipe.minimum_intervals(48.0, cycles, 0.25) == need
    assert recipe.interpolation_bound(48.0, cycles, need) == pytest.approx(bound, abs=1e-8)
    assert recipe.interpolation_bound(48.0, cycles, need - 1) > 0.25
    for bad in ((math.nan, 6, 0.25), (48.0, 6, 0.0), (48.0, math.inf, 0.25), (48.0, 10_000, 0.25)):
        with pytest.raises(ValueError):
            recipe.minimum_intervals(*bad)


def test_operator_registry_and_code_are_the_same_list():
    coded = {*construct.GEOMETRY_OPERATORS, construct.SERIALIZER}
    assert set(recipe.SEQUENCE) == coded and len(recipe.SEQUENCE) == len(coded)
    assert all(o.on_failure and o.verified_by and o.limit and o.deterministic for o in recipe.OPERATORS)
    names = set(recipe.RecipeParameters.model_fields)
    assert {p for o in recipe.OPERATORS for p in o.parameters} - {"protected_regions"} <= names


def test_the_svg_holds_24_true_sine_lines_and_the_authored_word():
    found = construct.paths(BASE_SVG)
    lines = [found[construct.carrier_id(i)][0] for i in range(24)]
    assert sum(map(len, lines)) == 24 * 371 == 8904
    ys = [line[0][1] for line in lines]                       # sin(0) = 0, so the first point is the resting height
    assert ys[0] == pytest.approx(1080) and ys[-1] == pytest.approx(2880)
    assert {round(b - a, 1) for a, b in zip(ys, ys[1:])} == {78.3}
    for line in lines:                                        # recomputed here from the brief's numbers
        for (x0, y0), (x1, y1) in zip(line, line[1:]):
            middle = line[0][1] + 48 * math.sin(2 * math.pi * 6 * ((x0 + x1) / 2) / 2400)
            assert abs((y0 + y1) / 2 - middle) <= 0.25 + construct.SVG_QUANTUM
    assert [k for k in found if k.startswith("letter-")] == [f"letter-{i + 1}-{c.lower()}" for i, c in enumerate("FREQUENCY")]
    assert lettering.read(BASE_SVG)["exact-copy"].text == "FREQUENCY"
    assert "<image" not in BASE_SVG and BASE_SVG.count("clip-path=") == 24


@pytest.mark.parametrize("cycles", recipe.CYCLES)
def test_geometry_checks_pass_for_every_allowed_frequency(cycles):
    r = BASE if cycles == 6 else recipe.mutate(BASE, "cycles", cycles)
    text = _svg(r)
    assert {c.check: c.result.value for c in construct.measure(r, text) if c.result.value != "PASS"} == {}
    assert all(c.result.value == "PASS" for c in svg.validate(text, profile=INTENT.output_profile, max_bytes=construct.MAX_SVG_BYTES))
    assert requirement_coverage(INTENT, construct.construct_scene(r, INTENT, BRAND))["unmapped"] == []


@pytest.mark.parametrize("check,damage", [
    ("sampling_error", lambda t: t.replace(" L ", " L ", 1).replace("1080", "1083", 1)),
    ("carriers", lambda t: t.replace('id="carrier-07"', 'id="other-07"')),
    ("letters", lambda t: t.replace('id="letter-3-e"', 'id="letter-3-f"')),
    ("bounds", lambda t: t.replace("1080", "-5", 1)),
    ("protected_regions", lambda t: t.replace("1080", "900", 1)),
    ("protected_regions", lambda t: t.replace("M 168 177.5", "M 168 187.5")),       # shapes in the silence that are not the exact copy
    ("parameter_line", lambda t: t.replace('id="parameter-line"', 'id="other-line"')),
])
def test_damaged_geometry_is_caught_from_the_svg_bytes(check, damage):
    damaged = damage(BASE_SVG)
    assert damaged != BASE_SVG
    results = {c.check: c.result.value for c in construct.measure(BASE, damaged)}
    assert results[f"construction.{check}"] == "FAIL"


# ------------------------------------------------------------------ the two small lines as shapes


def _drawn(text: str) -> str:
    d = " ".join("M " + " L ".join(f"{svg._n(x)} {svg._n(y)}" for x, y in c) + " Z" for c in lettering.outline(text, 168.0, 202.0))
    return f'<svg xmlns="{svg.NS}"><path id="line" data-role="annotation" d="{d}"/></svg>'


def test_a_new_poster_needs_no_font_and_its_words_are_read_from_its_shapes():
    assert "<text" not in BASE_SVG and "font-" not in BASE_SVG
    assert {k: v.text for k, v in lettering.read(BASE_SVG).items()} == {"exact-copy": "FREQUENCY",
                                                                       "parameter-line": "6 CYCLES / 48 PX / 24 LINES"}
    report = evaluate.evaluate(construct.construct_scene(BASE, INTENT, BRAND), BASE_SVG, intent=INTENT, brand=BRAND, png_bytes=None,
                               renderer="none", renderer_version=None)
    checks = {c.check: c for c in report.checks}
    for name in ("exact_text.exact-copy", "text_fit.exact-copy", "text_fit.parameter-line", "contrast.copy", "contrast.metadata"):
        assert checks[name].result.value == "PASS", checks[name]
    assert "drawn right edge" in checks["text_fit.parameter-line"].detail       # measured, no longer estimated


def test_every_small_letter_is_distinct_closed_and_reads_back_as_itself():
    for char in lettering.LETTERS:
        assert lettering.read(_drawn(char))["line"].text == char
        for contour in lettering.LETTERS[char]:
            assert construct._crossings(list(contour)) == 0, char
    everything = "".join(lettering.LETTERS)
    assert lettering.read(_drawn(f"{everything} {everything}"))["line"].text == f"{everything} {everything}"
    with pytest.raises(lettering.LetterUnavailable):
        lettering.outline("FREQUENCY!", 0, 0)


def test_the_small_letterforms_cannot_change_under_an_existing_recipe():
    """Recipes name ``text.outline@1``. Another shape for any letter needs a new operator version, not a new digest here."""
    from services.langgraph.agency.execution.canonical import canonical_hash

    shapes = {k: [list(map(list, c)) for c in v] for k, v in lettering.LETTERS.items()}
    assert canonical_hash([shapes, lettering.UNIT, lettering.TRACK, lettering.SPACE])[:16] == "b2e35bab2d386be2"


@pytest.mark.parametrize("damage", [
    lambda t: t.replace("M 168 177.5", "M 169 177.5"),                                       # one corner of the F
    lambda t: t.replace('fill="#', 'transform="scale(0)" fill="#'),
    lambda t: re.sub(r'(id="exact-copy"[^>]* d="M[^Z]*Z )M[^Z]*Z M[^Z]*Z ', r"\1", t),      # no R
])
def test_a_damaged_small_title_is_not_read_as_the_word(damage):
    damaged = damage(BASE_SVG)
    assert damaged != BASE_SVG and lettering.read(damaged)["exact-copy"].text is None
    report = evaluate.evaluate(construct.construct_scene(BASE, INTENT, BRAND), damaged, intent=INTENT, brand=BRAND, png_bytes=None,
                               renderer="none", renderer_version=None)
    assert "exact_text.exact-copy" in {c.check for c in report.failures()}


@pytest.mark.parametrize("amplitude", [0.0, 0.00001, 37.5, 47.123456])
def test_every_amplitude_can_be_written_in_the_parameter_line(amplitude):
    r = recipe.mutate(BASE, "amplitude", amplitude)
    assert lettering.read(_svg(r))["parameter-line"].text == f"6 CYCLES / {amplitude:g} PX / 24 LINES".upper()


@pytest.mark.parametrize("axis,value,sha", [
    (None, None, "28883b60b91203eb6619d5474631ba87cfdae2a38b162d222110b5543f081568"),
    ("cycles", 9, "6afce4e5d2d5e5f8c499b3b5fd6874371f92b78273c3229b6b0872c2722c04c5"),
    ("cycles", 12, "7d31e4be90fab2807366a5cec1a987b7f7febfa6a1dda769b4116c78c2509cc3"),
    ("amplitude", 37.5, "67b2eb296684c048a6f0a3104c224450b65f3bf90dd7c71c1151eb008c884480"),
])
def test_recipes_saved_before_the_change_draw_the_same_bytes(axis, value, sha):
    """Hashes taken from the code before ``text.outline`` existed. A change to an old poster stays in its old form."""
    r = _host_text() if axis is None else recipe.mutate(_host_text(), axis, value)
    text = _svg(r)
    assert hashlib.sha256(text.encode()).hexdigest() == sha and not r.outlined_text
    assert {c.check for c in construct.measure(r, text) if c.result.value != "PASS"} == set()
    assert compare.exact_copy(text) == "FREQUENCY"


def test_an_old_and_a_new_poster_are_not_called_a_controlled_change():
    old = _host_text()
    diff = compare.compare(old, _svg(old), BASE, BASE_SVG)
    assert diff["verdict"] == "NOT_CONTROLLED" and diff["unexpected"] == ["exact-copy", "construction.operator_sequence"]
    assert diff["protected_changed"] == ["exact-copy"] and diff["identity"]["exact_text"]


def test_crossing_and_closed_shapes_are_recognised():
    assert construct._crossings([(0, 0), (10, 10), (10, 0), (0, 10)]) == 1 and construct._crossings([(0, 0), (10, 0), (10, 10), (0, 10)]) == 0
    assert construct._smallest_gap([[(0, 0), (10, 0)], [(15, 0), (30, 0)]]) == 5


def _region(**box) -> dict:
    doc = BASE.model_dump()
    doc["construction"]["protected_regions"] = [{"region_id": "hole", "reason": "test", **box}]
    return doc


def test_protected_regions_cut_lines_and_refuse_letters():
    # In the gap between two letters, taller than the wave: the accent line must stop on both sides of it.
    r = recipe.ConstructionRecipe.model_validate(_region(x=820.0, y=2815.0, width=40.0, height=300.0))
    text = _svg(r)
    runs = construct.paths(text)["carrier-23"]
    assert len(runs) == 2 and max(x for x, _ in runs[0]) <= 820 and min(x for x, _ in runs[1]) >= 860
    assert {c.check: c.result.value for c in construct.measure(r, text)}["construction.protected_regions"] == "PASS"
    with pytest.raises(construct.ConstructionRefused, match="letter 'F'"):
        _svg(recipe.ConstructionRecipe.model_validate(_region(x=200.0, y=1100.0, width=50.0, height=50.0)))


def test_letters_exist_only_where_they_were_drawn():
    assert set(glyphs.GLYPHS) == set("FREQUENCY")
    with pytest.raises(glyphs.GlyphUnavailable):
        glyphs.glyph("A")
    assert glyphs.spans_at("E", 1.5) == ((0, 6),) and glyphs.spans_at("U", 1.0) == ((0, 2), (4, 6))
    assert glyphs.spans_at("Q", 3.0) == ((0, 2), (4, 6)) and glyphs.spans_at("F", 7.5) == ()


def test_references_are_recorded_but_never_reach_the_drawing():
    data = _png(6, 4, 1)[0]
    refs, _ = references.analyze([references.ReferenceInput("ref-1", data, ReferenceRole.COLOR, True)])
    assert [r.ref_id for r in refs.references] == ["ref-1"]
    plain, with_refs = construct.construct_scene(BASE, INTENT, BRAND), construct.construct_scene(BASE, INTENT, BRAND, refs)
    assert plain.compilation.reference_manifest_hash != with_refs.compilation.reference_manifest_hash
    assert svg.emit(plain) == svg.emit(with_refs)


def test_the_profile_refuses_other_words_sizes_brands_and_the_editorial_path():
    for change in ({"exact_text": ["SILENCE"]}, {"exact_text": ["FREQUENCY", "MORE"]}):
        req = REQ.model_copy(update=change)
        with pytest.raises(construct.ConstructionRefused, match="exactly one text"):
            construct.construct_scene(BASE, compile_intent(req, style_profile=recipe.PROFILE_ID), BRAND)
    small = REQ.model_copy(update={"production": REQ.production.model_copy(update={"width": 1200, "height": 1800})})
    with pytest.raises(construct.ConstructionRefused, match="2400x3600"):
        construct.construct_scene(BASE, compile_intent(small, style_profile=recipe.PROFILE_ID), BRAND)
    with pytest.raises(construct.ConstructionRefused, match="brand projection"):
        construct.construct_scene(BASE, INTENT, profiles.psem_brand(approval_ref="appr-1"))
    with pytest.raises(ValueError, match="construction recipe"):
        compile_scene(INTENT, BRAND, profiles.get_profile(recipe.PROFILE_ID), ReferenceManifest())


# ------------------------------------------------------------------ PR04 MUTATE


@pytest.mark.parametrize("cycles", [9, 12])
def test_one_changed_frequency_changes_only_lines_letters_and_the_parameter_line(cycles):
    before = BASE.model_dump_json()
    child = recipe.mutate(BASE, "cycles", cycles, parent_asset="frequency")
    assert BASE.model_dump_json() == before
    assert recipe.changed_parameters(BASE, child) == ("cycles",) and child.parameters.intervals == 370
    assert child.lineage.parent_recipe_hash == BASE.recipe_hash and recipe.preflight(BASE, child) == []
    diff = compare.compare(BASE, BASE_SVG, child, _svg(child))
    assert diff["verdict"] == "CONTROLLED" and diff["unexpected"] == diff["protected_changed"] == []
    assert len(diff["changed_objects"]) == 24 + 9 + 1 and "parameter-line" in diff["changed_objects"]
    assert all(diff["identity"].values()) and 48 < diff["largest_shift_px"] <= 96.1
    assert diff["rendered"]["status"] == "NOT_RUN"


@pytest.mark.parametrize("axis,value,why", [
    ("cycles", 6, "already"), ("cycles", 7, "one of"), ("cycles", True, "finite number"), ("amplitude", math.nan, "finite number"),
    ("amplitude", 200.0, "less than"), ("title", "X", "not a parameter"), ("accent", "#ffaa3d", "not a parameter"),
])
def test_empty_unknown_and_out_of_range_changes_are_refused(axis, value, why):
    with pytest.raises(recipe.MutationRejected, match=why):
        recipe.mutate(BASE, axis, value)


def test_locks_hold_until_the_operator_changes_the_set():
    locked = recipe.mutate(BASE, "band_ratio", 0.8, locked_axes=("cycles",))
    with pytest.raises(recipe.MutationRejected, match="locked"):
        recipe.mutate(locked, "cycles", 9)
    assert recipe.mutate(locked, "cycles", 9, locked_axes=()).parameters.cycles == 9


def test_preflight_names_second_changes_wrong_parents_and_duplicates():
    child = recipe.mutate(BASE, "cycles", 9)
    grandchild = recipe.mutate(child, "band_ratio", 0.8)
    reasons = recipe.preflight(BASE, grandchild, existing=(grandchild.construction_hash,))
    assert [r.split(":")[0] for r in reasons] == ["UNEXPECTED_CHANGE", "PARENTAGE", "DUPLICATE"]


def test_a_parameter_that_contradicts_the_brief_is_named():
    assert preserve.departures(REQ, BASE) == () and preserve.departures(REQ, recipe.mutate(BASE, "cycles", 12)) == ()
    assert preserve.departures(REQ, recipe.mutate(BASE, "amplitude", 60)) == ("amplitude is 60, the brief says 48",)
    assert preserve.departures(REQ, recipe.mutate(BASE, "phase", 1.0)) == ("phase is 1, the brief says 0",)
    assert preserve.brief_check(REQ, recipe.mutate(BASE, "amplitude", 60)).result.value == "FAIL"


@pytest.mark.parametrize("text,allowed", [
    ("Draw exactly 6 cycles across the canvas behind the 9 letters", {6}),
    ("Behind the 9 letters, draw 12 full cycles in 24 lines", {12}),
    ("Draw 6 cycles of 48 px amplitude; 9 letters stay readable", {6}),
    ("Allow 6, 9 or 12 cycles", {6, 9, 12}), ("Allow 6/9 cycles", {6, 9}), ("Use 9 and 12 cycles", {9, 12}),
    ("Use 6 to 12 cycles", {6, 12}), ("Use 6-12 cycles", {6, 12}), ("Offer 9- or 12-cycle versions of the 6 lines", {9, 12}),   # a range states its ends
    ("Cycles: 6 or 9 for the 24 lines", {6, 9}), ("The number of cycles is 12, over 9 letters", {12}),
    ("Draw the base at 6 cycles across the canvas; only 9 or 12 cycles are allowed as alternatives", {6, 9, 12}),
    ("Cycles: 6 or 9; 12 cycles are also allowed", {6, 9, 12}), ("Exactly 6 cycles: 9 letters stay readable", {6}),
    ("Exactly 6 cycles (9 letters)", {6}),
    ("Keep the cycles even behind the 9 letters", {6, 9, 12}),          # states no cycle count, so it restricts none
    # A wording no pattern knows still limits the cycles: only numbers that count something else are left out.
    ("Keep the cycles at 6", {6}), ("Exactly 6 visible cycles across the canvas", {6}), ("Cycles must remain 6", {6}),
    ("Keep the cycles at 6.", {6}), ("Cycle count of 6", {6}), ("Limit the cycles to 6 or 9", {6, 9}), ("Cycles: exactly 6", {6}), ("Draw 6 sine-wave cycles", {6}),
    ("Keep the cycles at 6 behind the 9 letters", {6}), ("Keep the cycles at 6 with amplitude 12", {6}),
    ("Keep the cycles at 6 behind the 9-letter word at 12% opacity", {6}),
    ("Draw 9 cycles; the cycles may also stay at 6", {6, 9}), ("Exactly 6 cycles behind the 9 bold letters", {6}),
])
def test_only_numbers_that_count_cycles_limit_the_cycles(text, allowed):
    req = REQ.model_copy(update={"content_requirements": [text]})
    accepted = {n for n in (6, 9, 12) if not [d for d in preserve.departures(req, BASE if n == 6 else recipe.mutate(BASE, "cycles", n))
                                              if d.startswith("cycles")]}
    assert accepted == allowed, "a number that counts something else was read as a cycle count"


def test_comparison_reports_a_change_nobody_declared():
    recoloured = BASE_SVG.replace('fill="#171719"', 'fill="#000000"', 1)
    child = recipe.mutate(BASE, "cycles", 9)
    diff = compare.compare(BASE, BASE_SVG, child, _svg(child).replace('fill="#171719"', 'fill="#000000"', 1))
    assert recoloured != BASE_SVG and diff["verdict"] == "NOT_CONTROLLED" and "background" in diff["protected_changed"]
    assert compare.compare(BASE, BASE_SVG, BASE, BASE_SVG)["verdict"] == "IDENTICAL"


# ------------------------------------------------------------------ PR05 EXPLAIN


def test_regions_point_to_recorded_origins_and_unknown_stays_unknown():
    mapping, scene = preserve.preserve(REQ, BRAND), construct.construct_scene(BASE, INTENT, BRAND)
    regions = {r["region_id"]: r for r in compare.explain_regions(scene, BASE, BRAND, mapping, [])}
    assert {"R-TXT-0", "R-CON-0"} <= {q["requirement_id"] for q in regions["letter-1-f"]["requirements"]}
    assert "glyph.authored@1" in regions["letter-1-f"]["operators"] and regions["letter-1-f"]["parameters"]["band_ratio"] == 0.76
    assert regions["carrier-23"]["brand_colour"].startswith("signal_red") and regions["field"]["origin"] == "DERIVED_FROM_RECIPE"
    assert set(regions["carrier-00"]["checks"].values()) == {"NOT_RUN"}          # no evaluation was given
    assert regions["parameter-line"]["operators"] == ["text.outline@1", "scene.serialize@1"]
    old = {r["region_id"]: r for r in compare.explain_regions(scene, _host_text(), BRAND, mapping, [])}["parameter-line"]
    assert old["operators"] == ["scene.serialize@1"] and "construction.parameter_line" not in old["checks"]
    stranger = scene.objects[-1].model_copy(update={"object_id": "stranger", "requirement_refs": (), "appearance":
                                                    scene.objects[-1].appearance.model_copy(update={"fill": "#123456"})})
    row = compare.explain_regions(scene.model_copy(update={"objects": (stranger,)}), BASE, BRAND, mapping, [])[0]
    assert row["origin"] == row["brand_colour"] == "UNKNOWN" and row["operators"] == []


# ------------------------------------------------------------------ PR06 RECONSTRUCT


def _capsule() -> dict:
    return rebuild.make_capsule(REQ, BRAND, BASE, svg_sha256=hashlib.sha256(BASE_SVG.encode()).hexdigest(), png_sha256=None,
                                renderer_version=None)


def _run_rebuild(tmp_path: Path, capsule: dict) -> tuple[int, dict, Path]:
    (tmp_path / "capsule.json").write_text(json.dumps(capsule))
    out = tmp_path / "out.svg"
    done = subprocess.run([sys.executable, "-m", "services.langgraph.agency.avic.rebuild", str(tmp_path / "capsule.json"), "--svg", str(out)],
                          cwd=tmp_path, env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT)}, capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout), out


def test_another_process_rebuilds_the_same_bytes_from_the_capsule_alone(tmp_path):
    code, report, out = _run_rebuild(tmp_path, _capsule())
    assert code == 0 and out.read_text() == BASE_SVG and report["geometry_passed"] and report["exact_text"] == "FREQUENCY"


@pytest.mark.parametrize("broken", [{"recipe": {"cycles": "private-value"}}, {"expected": {}}])
def test_a_broken_capsule_is_refused_without_internal_error_text(tmp_path, broken):
    code, report, _ = _run_rebuild(tmp_path, {**_capsule(), **broken})
    assert code == 2
    assert report["refused"] == "the capsule does not describe a valid construction", f"internal error text in the receipt: {report}"


def test_a_refused_change_never_repeats_an_unexpected_error(monkeypatch):
    def broken(_params: dict) -> int:
        raise ValueError("/srv/private/path")

    monkeypatch.setattr(recipe, "_child_intervals", broken)
    with pytest.raises(recipe.MutationRejected) as caught:
        recipe.mutate(BASE, "cycles", 9)
    assert "/srv/private" not in str(caught.value), "internal error text in the refusal"


def test_a_capsule_with_a_scene_or_another_recipe_does_not_pass(tmp_path):
    code, report, _ = _run_rebuild(tmp_path, {**_capsule(), "scene": {}})
    assert code == 2 and "scene" in report["refused"]
    other = {**_capsule(), "recipe": recipe.mutate(BASE, "cycles", 9).model_dump(mode="json")}
    code, report, _ = _run_rebuild(tmp_path, other)
    assert code == 1 and not report["svg_matches"]


def test_package_reader_rejects_unsafe_and_altered_archives():
    assert package.verify(b"not a zip")[0].startswith("UNREADABLE_PACKAGE")
    row = {"path": "a/x.json", "sha256": "0" * 64, "project_id": "p"}
    manifest = json.dumps({"format": package.PACKAGE_FORMAT, "project_id": "p", "assets": [], "files": [row]}).encode()
    problems = package.verify(build_zip([("a/x.json", b"{}"), ("../up.json", b"{}"), ("extra.json", b"{}"), (package.MANIFEST, manifest)]))
    assert {"HASH_MISMATCH a/x.json", "NOT_LISTED extra.json"} <= set(problems)
    assert any(p.startswith("UNSAFE_PATH") for p in problems)
    assert "OTHER_PROJECT a/x.json" in package.verify(build_zip([("a/x.json", b"{}"), (package.MANIFEST, manifest)]), project_id="q")
    assert package._content_problem("a/m.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>') == "UNSAFE_SVG"
    assert package._content_problem("a/n.txt", b"-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----") == "SUSPECTED_SECRET"


def test_the_command_line_run_never_repairs_or_varies_a_construction(tmp_path):
    code, out = run.run_local(SAMPLE, tmp_path, variants=2)
    assert code == 1 and "one recipe parameter at a time" in out["reasons"][0]


def test_the_package_carries_a_reusable_grammar_without_the_artwork():
    assert "visual-grammar.json" in package.GENERATED, "the package has no reusable visual grammar"
    from services.langgraph.agency.avic.grammar import style_grammar

    found = style_grammar(BASE)
    names = {r["name"] for r in found["relationships"]}
    assert {"grid", "anchoring", "negative_space", "repetition", "figure_ground", "rhythm", "color"} <= names
    assert {r["basis"] for r in found["relationships"]} == {"DERIVED"} and found["observed_references"] == 0
    assert {u["basis"] for u in found["not_established"]} == {"UNKNOWN"}
    text = json.dumps(found).lower()
    assert "frequency" not in text and not any(str(v) in text for v in ("2400", "3600", "168")) and "#" not in text
    other = style_grammar(recipe.mutate(BASE, "cycles", 9))
    assert [r["name"] for r, o in zip(found["relationships"], other["relationships"]) if r != o] == ["rhythm"]


# ------------------------------------------------------------------ the PNG reader's faster paths


def _png(colour_type: int, channels: int, seed: int) -> tuple[bytes, list[tuple[int, bytes]], int, int]:
    rng, width, height, rows = random.Random(seed), 23, 17, []
    for _ in range(height):
        rows.append((rng.randrange(5), bytes(width * channels) if rng.random() < 0.4 else rng.randbytes(width * channels)))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    data = (png.SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(b"".join(bytes([f]) + r for f, r in rows))) + chunk(b"IEND", b""))
    return data, rows, width, height


def _by_the_specification(rows, width: int, ch: int) -> bytes:
    """PNG 1.2 section 6, one byte at a time."""
    out, prev = b"", bytes(width * ch)
    for kind, raw in rows:
        line = bytearray(raw)
        for i in range(len(line)):
            a, b, c = line[i - ch] if i >= ch else 0, prev[i], prev[i - ch] if i >= ch else 0
            p = a + b - c
            paeth = min((a, b, c), key=lambda v, p=p: abs(p - v))
            line[i] = (line[i] + (0, a, b, (a + b) // 2, paeth)[kind]) & 255
        for x in range(width):
            px = line[x * ch:(x + 1) * ch]
            out += bytes((px[0], px[0], px[0], px[1] if ch == 2 else 255) if ch < 3 else (*px[:3], px[3] if ch == 4 else 255))
        prev = bytes(line)
    return out


@pytest.mark.parametrize("colour_type,channels", [(0, 1), (4, 2), (2, 3), (6, 4)])
def test_png_reader_matches_the_specification_for_every_filter(colour_type, channels):
    for seed in range(12):
        data, rows, width, _ = _png(colour_type, channels, seed)
        assert bytes(png.decode(data).rgba) == _by_the_specification(rows, width, channels), seed
