"""COMPARE and EXPLAIN: what changed between two constructions, and where each part of one came from.

Differences are measured on the two SVG documents and the two previews. The declared change (the recipes) is only
used to say whether what was measured is what was meant.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from xml.etree import ElementTree as ET

from . import lettering, png, svg
from .construct import carrier_id, letter_id, paths
from .contracts import BrandIR, SceneIR
from .recipe import PARAMETERS, ConstructionRecipe, changed_parameters

UNITS = {p.name: p.unit for p in PARAMETERS} | {"intervals": "steps per canvas width"}
UNKNOWN = "UNKNOWN"
PIXEL_THRESHOLD = 12        # per channel, on the reduced previews; well above the renderer's own noise of 2


def _may_change(recipe: ConstructionRecipe) -> set[str]:
    """Objects a parameter change is allowed to alter: the lines, the letters and the line that prints the parameters."""
    c = recipe.construction
    return ({carrier_id(i) for i in range(recipe.parameters.repeats)} | {letter_id(i, ch) for i, ch in enumerate(c.title)} |
            {"parameter-line"})


def _shift(a: str, b: str) -> float:
    """Largest vertical move of a carrier point that both drawings share."""
    pa, pb, worst = paths(a), paths(b), 0.0
    for name in pa.keys() & pb.keys():
        if name.startswith("carrier-"):
            other = {x: y for run in pb[name] for x, y in run}
            worst = max([worst, *(abs(y - other[x]) for run in pa[name] for x, y in run if x in other)])
    return round(worst, 2)


def _signatures(text: str) -> dict[str, Any]:
    """Every attribute, colour included, and the text of each element that has an id."""
    return {el.attrib["id"]: (sorted(el.attrib.items()), "".join(el.itertext()) if el.tag.endswith("}text") else "")
            for el in ET.fromstring(text).iter() if "id" in el.attrib}


def exact_copy(svg_text: str) -> Optional[str]:
    """The small title as the SVG shows it, whether it is text or shapes. ``None``: missing or unreadable."""
    line = lettering.read(svg_text).get("exact-copy")
    return line.text if line else svg.text_content(svg_text).get("exact-copy")


def rendered_difference(a: Optional[bytes], b: Optional[bytes]) -> dict[str, Any]:
    if not a or not b:
        return {"status": "NOT_RUN", "changed_ratio": None, "detail": "a preview is missing on one side"}
    ra, rb = png.downsample(png.decode(a), 600), png.downsample(png.decode(b), 600)
    if (ra.width, ra.height) != (rb.width, rb.height):
        return {"status": "FAIL", "changed_ratio": None, "detail": "the previews have different proportions"}
    changed = sum(any(abs(ra.rgba[i + k] - rb.rgba[i + k]) > PIXEL_THRESHOLD for k in range(3)) for i in range(0, len(ra.rgba), 4))
    ratio = round(changed / (ra.width * ra.height), 4)
    return {"status": "MEASURED", "changed_ratio": ratio, "detail": f"{ratio:.1%} of the picture differs, measured at {ra.width}x{ra.height}"}


def _declared(parent: ConstructionRecipe, child: ConstructionRecipe) -> list[dict[str, Any]]:
    a, b = parent.parameters.model_dump(), child.parameters.model_dump()
    return [{"parameter": k, "before": a.get(k), "after": b.get(k), "unit": UNITS.get(k, "")} for k in changed_parameters(parent, child)]


def compare(parent: ConstructionRecipe, parent_svg: str, child: ConstructionRecipe, child_svg: str, *, parent_png: Optional[bytes] = None,
            child_png: Optional[bytes] = None) -> dict[str, Any]:
    sa, sb = _signatures(parent_svg), _signatures(child_svg)
    moved = sorted(k for k in sa.keys() | sb.keys() if sa.get(k) != sb.get(k))
    unexpected = [k for k in moved if k not in _may_change(parent) | _may_change(child)]
    declared = _declared(parent, child)
    unexpected += [d["parameter"] for d in declared if d["parameter"].startswith("construction.")]
    protected = [k for k in ("background", "field", "exact-copy") if sa.get(k) != sb.get(k)]
    colours = [set(re.findall(r"#[0-9a-fA-F]{6}", t)) for t in (parent_svg, child_svg)]
    axes = [d for d in declared if d["parameter"] != "intervals"]
    controlled = len(axes) == 1 and bool(moved) and not unexpected and not protected
    return {
        "declared": declared, "changed_objects": moved, "unchanged_objects": len(sa.keys() & sb.keys()) - len(set(moved) & sa.keys() & sb.keys()),
        "largest_shift_px": _shift(parent_svg, child_svg), "unexpected": unexpected, "protected_changed": protected,
        "identity": {"exact_text": exact_copy(parent_svg) is not None and exact_copy(parent_svg) == exact_copy(child_svg),
                     "palette": colours[0] == colours[1],
                     "canvas": (parent.construction.width, parent.construction.height) == (child.construction.width, child.construction.height),
                     "letterforms": parent.construction.glyph_refs == child.construction.glyph_refs},
        "rendered": rendered_difference(parent_png, child_png),
        "resources": {"svg_bytes": [len(parent_svg.encode()), len(child_svg.encode())], "objects": [len(sa), len(sb)]},
        "verdict": "CONTROLLED" if controlled else "IDENTICAL" if not moved and not declared else "NOT_CONTROLLED"}


# ------------------------------------------------------------------ explain


_CARRIER_OPS = ("repeat.linear", "displace.sine", "protect.exclude", "clip.field", "scene.serialize")
_LETTER_OPS = ("glyph.authored", "type.layout", "repeat.linear", "displace.sine", "protect.exclude", "scene.serialize")
_KINDS: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]] = {   # operators, parameters, evaluation checks
    "carrier": (_CARRIER_OPS, ("repeats", "amplitude", "cycles", "phase", "intervals", "tolerance", "carrier_width", "margin"),
                ("construction.carriers", "construction.sampling_error", "construction.protected_regions", "contrast.carriers")),
    "letter": (_LETTER_OPS, ("amplitude", "cycles", "phase", "band_ratio", "margin", "gutter", "intervals"),
               ("construction.letters", "construction.self_intersections", "construction.counters_open", "contrast.letters")),
    "exact-copy": (("text.outline", "scene.serialize"), ("margin",), ("exact_text.exact-copy", "text_fit.exact-copy", "contrast.copy")),
    "parameter-line": (("text.outline", "scene.serialize"), ("cycles", "amplitude", "repeats", "margin"),
                       ("construction.parameter_line", "text_fit.parameter-line", "contrast.metadata")),
    "background": (("scene.serialize",), (), ("palette", "dimensions")),
    "field": (("clip.field",), ("margin",), ("margin_bands",)),
}


def brief_reference(item_id: str) -> Optional[str]:
    """Intent item id -> requirement id: ``req.content.3`` -> ``R-CON-3``, ``text.0`` -> ``R-TXT-0``."""
    m = re.fullmatch(r"(req\.content|text)\.(\d+)", item_id)
    return f"R-{'CON' if m.group(1) == 'req.content' else 'TXT'}-{m.group(2)}" if m else None


def _kind(object_id: str) -> str:
    return object_id if object_id in _KINDS else object_id.split("-")[0]


def explain_regions(scene: SceneIR, recipe: ConstructionRecipe, brand: BrandIR, mapping: dict[str, Any],
                    checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The recorded origin of every object. Nothing recorded is reported as UNKNOWN, never guessed."""
    by_id = {r["requirement_id"]: r for r in mapping.get("requirements", [])}
    results = {c["check"]: c["result"] for c in checks}
    names = {v: k for k, v in brand.palette.items()}
    params, out = recipe.parameters.model_dump(), []
    versions = dict(step.split("@") for step in recipe.construction.operator_sequence)
    for o in scene.objects:
        operators, used, relevant = _KINDS.get(_kind(o.object_id), ((), (), ()))
        if not recipe.outlined_text:       # this check reads shapes, so it does not exist for text in a font
            relevant = tuple(c for c in relevant if c != "construction.parameter_line")
        requirements = [by_id[r] for r in (brief_reference(i) for i in o.requirement_refs) if r in by_id]
        colour = o.appearance.fill if o.appearance.fill not in (None, "none") else o.appearance.stroke
        out.append({
            "region_id": o.object_id, "protected": o.protected,
            "requirements": [{"requirement_id": r["requirement_id"], "text": r["normalized_requirement"], "origin": r["evidence_class"],
                              "compact_line": r["compact_line"], "expanded_line": r["expanded_line"]} for r in requirements],
            "origin": "USER_REQUIREMENT" if requirements else "DERIVED_FROM_RECIPE" if operators else UNKNOWN,
            "brand_colour": f"{names[colour]} {colour}" if colour in names else UNKNOWN if colour and colour != "none" else "none",
            "operators": [f"{i}@{versions[i]}" for i in operators if i in versions], "parameters": {k: params[k] for k in used},
            "checks": {c: results.get(c, "NOT_RUN") for c in relevant}})
    return out


__all__ = ["brief_reference", "compare", "exact_copy", "explain_regions", "rendered_difference"]
