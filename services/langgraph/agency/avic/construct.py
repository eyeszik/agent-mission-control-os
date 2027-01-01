"""CONSTRUCT: a ``ConstructionRecipe`` -> ``SceneIR``, by running the recipe's operators in order.

The composition: 24 carrier lines cross the poster and share one sine displacement. FREQUENCY is written on them
three letters to a row, not as outlines but as weight: inside a letter a line becomes a heavy band (signal), outside
it stays a hairline (silence). The last line carries the one accent. Every line and letter is a native, editable path.

``measure`` is the matching check. It reads path data back from SVG text and knows only the recipe's numbers, so it
does not trust anything this module computed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Callable, Optional
from xml.etree import ElementTree as ET

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.prompt_compiler import AssetRequirement

from . import glyphs, lettering
from .contracts import (Appearance, BrandIR, Check, CompilationSpec, Composition, DocumentSpec, EvaluationReport, Evidence, Geometry, IntentIR, Refused,
                        PathCommand, Provenance, ReferenceManifest, Result, SceneConstraint, SceneIR, SceneObject)
from .preserve import brief_check, requirements_of
from .recipe import FIELD_BOTTOM, FIELD_TOP, ConstructionRecipe, Region, base_recipe, interpolation_bound

Point = tuple[float, float]
ROWS, COLUMNS = 3, 3
SVG_QUANTUM = 0.01           # the emitter writes two decimals, so a coordinate may move by half of this
MAX_SVG_BYTES = 1_500_000
ACCENT_WIDTH_FACTOR = 5.0


class ConstructionRefused(Refused):
    """The recipe is valid but its geometry would break one of its own rules."""


@dataclass(frozen=True)
class Cell:
    char: str
    index: int
    x: float
    unit: float               # px per glyph unit across


@dataclass(frozen=True)
class Band:
    """One heavy piece of a letter on one carrier: a flat trapezoid until ``displace`` bends it."""
    letter: int
    carrier: int
    top: tuple[float, float]      # x from, x to on the upper edge
    bottom: tuple[float, float]
    half: float                   # half the band height


@dataclass(frozen=True)
class State:
    recipe: ConstructionRecipe
    contours: tuple = ()
    cells: tuple[Cell, ...] = ()
    baselines: tuple[float, ...] = ()
    bands: tuple[Band, ...] = ()
    carriers: tuple[tuple[tuple[Point, ...], ...], ...] = ()       # carrier -> runs of points
    outlines: tuple[tuple[int, tuple[Point, ...]], ...] = ()       # (letter, closed polygon)
    clip: Optional[tuple[float, float, float, float]] = None
    small_text: Optional[dict[str, tuple[lettering.Contour, ...]]] = None   # None: set in the host's font
    notes: tuple[str, ...] = field(default=())


def displacement(recipe: ConstructionRecipe, x: float) -> float:
    p = recipe.parameters
    return p.amplitude * math.sin(2 * math.pi * p.cycles * x / recipe.construction.width + p.phase)


# ------------------------------------------------------------------ operators


def _glyph_authored(s: State) -> State:
    return replace(s, contours=tuple(glyphs.glyph(c) for c in s.recipe.construction.title))


def _type_layout(s: State) -> State:
    c, p = s.recipe.construction, s.recipe.parameters
    cell = (c.width - 2 * p.margin - (COLUMNS - 1) * p.gutter) / COLUMNS
    if cell <= 0:
        raise ConstructionRefused("margins and gutters leave no room for letters")
    return replace(s, cells=tuple(Cell(ch, i, p.margin + (i % COLUMNS) * (cell + p.gutter), cell / glyphs.UNITS_U)
                                  for i, ch in enumerate(c.title)))


def _letter_bands(s: State, cell: Cell, per_row: int, pitch: float) -> list[Band]:
    """A letter's filled intervals on each of its carriers. Slanted sides keep their slant within the band."""
    count, ratio = per_row - 1, s.recipe.parameters.band_ratio
    scale, out = glyphs.UNITS_V / count, []
    for k in range(count + 1):       # the last one is the silent line, reached only by a descender
        upper, lower = (glyphs.spans_at(cell.char, (k + 0.5 + sign * ratio / 2) * scale) for sign in (-1, 1))
        if len(upper) != len(lower):
            upper = lower = glyphs.spans_at(cell.char, (k + 0.5) * scale)
        for a, b in zip(upper, lower):
            out.append(Band(cell.index, (cell.index // COLUMNS) * per_row + k,
                            (cell.x + a[0] * cell.unit, cell.x + a[1] * cell.unit),
                            (cell.x + b[0] * cell.unit, cell.x + b[1] * cell.unit), pitch * ratio / 2))
    return out


def _repeat_linear(s: State) -> State:
    c, p = s.recipe.construction, s.recipe.parameters
    per_row = p.repeats // ROWS
    if per_row < glyphs.UNITS_V + 1:
        raise ConstructionRefused(f"{p.repeats} lines cannot hold {ROWS} rows of letters; at least {ROWS * (glyphs.UNITS_V + 1)} needed")
    top, bottom = FIELD_TOP * c.height, FIELD_BOTTOM * c.height
    pitch = (bottom - top) / (p.repeats - 1)
    bands = [b for cell in s.cells for b in _letter_bands(s, cell, per_row, pitch)]
    return replace(s, baselines=tuple(top + i * pitch for i in range(p.repeats)), bands=tuple(bands))


def _edge(s: State, y: float, x0: float, x1: float) -> list[Point]:
    """A displaced horizontal edge sampled on the carrier grid, plus its two exact ends."""
    n, w = s.recipe.parameters.intervals, s.recipe.construction.width
    first, last = math.floor(x0 * n / w) + 1, math.ceil(x1 * n / w) - 1
    xs = [x0, *(w * i / n for i in range(first, last + 1)), x1]
    return [(x, y + displacement(s.recipe, x)) for x in xs]


def _side(s: State, a: Point, b: Point) -> list[Point]:
    """The interior of a letter band's end, sampled like the edges so that a slanted end bends with the wave."""
    steps = math.ceil(abs(b[0] - a[0]) * s.recipe.parameters.intervals / s.recipe.construction.width)
    flat = [(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps) for i in range(1, steps)]
    return [(x, y + displacement(s.recipe, x)) for x, y in flat]


def _outline(s: State, b: Band) -> tuple[Point, ...]:
    y = s.baselines[b.carrier]
    (tl, tr), (bl, br), up, down = b.top, b.bottom, y - b.half, y + b.half
    return tuple(_edge(s, up, tl, tr) + _side(s, (tr, up), (br, down)) + _edge(s, down, bl, br)[::-1] + _side(s, (bl, down), (tl, up)))


def _displace_sine(s: State) -> State:
    p, w = s.recipe.parameters, s.recipe.construction.width
    bound = interpolation_bound(p.amplitude, p.cycles, p.intervals)
    if bound > p.tolerance:
        raise ConstructionRefused(f"sampling error {bound:.4f}px is over the {p.tolerance}px tolerance")
    grid = [w * i / p.intervals for i in range(p.intervals + 1)]
    carriers = tuple((tuple((x, y + displacement(s.recipe, x)) for x in grid),) for y in s.baselines)
    outlines = tuple((b.letter, _outline(s, b)) for b in s.bands)
    return replace(s, carriers=carriers, outlines=outlines, notes=(*s.notes, f"chord error bound {bound:.6f}px"))


def _touches(a: Point, b: Point, r: Region, pad: float = 0.0) -> bool:
    return (max(a[0], b[0]) + pad > r.x and min(a[0], b[0]) - pad < r.x + r.width and
            max(a[1], b[1]) + pad > r.y and min(a[1], b[1]) - pad < r.y + r.height)


def _cut(run: tuple[Point, ...], regions: tuple[Region, ...], pad: float) -> tuple[tuple[Point, ...], ...]:
    """The parts of a line that stay clear of every region."""
    runs: list[tuple[Point, ...]] = []
    current: list[Point] = [run[0]]
    for a, b in zip(run, run[1:]):
        if any(_touches(a, b, r, pad) for r in regions):
            if len(current) > 1:
                runs.append(tuple(current))
            current = [b]
        else:
            current.append(b)
    return tuple(runs + ([tuple(current)] if len(current) > 1 else []))


def _protect_exclude(s: State) -> State:
    regions = s.recipe.construction.protected_regions
    for letter, poly in s.outlines:
        ys, xs = [y for _, y in poly], [x for x, _ in poly]
        near = [r for r in regions if _touches((min(xs), min(ys)), (max(xs), max(ys)), r)]
        if any(_touches(a, b, r) for r in near for a, b in zip(poly, poly[1:] + poly[:1])) or any(
                _inside(r.x + r.width / 2, r.y + r.height / 2, poly) for r in near):
            raise ConstructionRefused(f"letter {s.recipe.construction.title[letter]!r} would enter a protected region")
    # The accent line is the widest carrier, so its half width is the clearance for all of them.
    pad = s.recipe.parameters.carrier_width * ACCENT_WIDTH_FACTOR / 2
    cut = tuple(tuple(part for run in runs for part in _cut(run, regions, pad)) for runs in s.carriers)
    removed = sum(len(r) for runs in s.carriers for r in runs) - sum(len(r) for runs in cut for r in runs)
    return replace(s, carriers=cut, notes=(*s.notes, f"{removed} carrier points removed by protected regions"))


def _inside(x: float, y: float, poly: tuple[Point, ...]) -> bool:
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _clip_field(s: State) -> State:
    c, m = s.recipe.construction, s.recipe.parameters.margin
    return replace(s, clip=(m, m, c.width - 2 * m, c.height - 2 * m))


def _small_lines(recipe: ConstructionRecipe) -> dict[str, tuple[str, float]]:
    """The two small lines by object id: what they say and the baseline they stand on."""
    c, m = recipe.construction, recipe.parameters.margin
    return {"exact-copy": (c.title, m + 34.0), "parameter-line": (parameter_line(recipe), c.height - m)}


def _text_outline(s: State) -> State:
    return replace(s, small_text={k: lettering.outline(text, s.recipe.parameters.margin, baseline)
                                  for k, (text, baseline) in _small_lines(s.recipe).items()})


Run = Callable[[State], State]
GEOMETRY_OPERATORS: dict[str, Run] = {
    "glyph.authored@1": _glyph_authored, "type.layout@1": _type_layout, "repeat.linear@1": _repeat_linear,
    "displace.sine@1": _displace_sine, "protect.exclude@1": _protect_exclude, "clip.field@1": _clip_field,
    "text.outline@1": _text_outline,
}
SERIALIZER = "scene.serialize@1"


def geometry(recipe: ConstructionRecipe) -> State:
    state = State(recipe=recipe)
    for step in recipe.construction.operator_sequence:
        if step != SERIALIZER:
            state = GEOMETRY_OPERATORS[step](state)
    return state


# ------------------------------------------------------------------ scene.serialize


def _path(runs, *, closed: bool) -> Geometry:
    commands = []
    for run in runs:
        for i, (x, y) in enumerate(run):
            commands.append(PathCommand(op="M" if i == 0 else "L", coords=(round(x, 4), round(y, 4))))
        if closed:
            commands.append(PathCommand(op="Z"))
    return Geometry(primitive="path", path=tuple(commands))


def carrier_id(i: int) -> str:
    return f"carrier-{i:02d}"


def letter_id(i: int, char: str) -> str:
    return f"letter-{i + 1}-{char.lower()}"


def parameter_line(recipe: ConstructionRecipe) -> str:
    p = recipe.parameters
    line = f"{p.cycles} CYCLES / {p.amplitude:g} PX / {p.repeats} LINES"
    return line.upper() if recipe.outlined_text else line      # "1e-05" has a small letter, and only capitals are drawn


# Which brief words each part of the picture answers. Order matters: the first match wins.
_ANSWERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("parameter-line", ("metadata", "annotation", "caption")),
    ("background", ("negative space",)),
    ("carriers", ("repeat", "repetition", "carrier", "line")),
    ("letters", ("displace", "wave", "cycle", "amplitude", "typograph", "letter", "word", "geometry", "interpolation")),
    ("background", ("canvas", "background", "ground")),
)


def requirement_targets(intent: IntentIR) -> dict[str, tuple[str, ...]]:
    found: dict[str, list[str]] = {}
    for item in intent.items:
        if item.kind == "hard_requirement" and item.classification.value == "VERIFIED":
            target = next((t for t, words in _ANSWERS if any(w in item.text.lower() for w in words)), None)
            if target:
                found.setdefault(target, []).append(item.item_id)
    return {k: tuple(v) for k, v in found.items()}


def _colours(brand: BrandIR, recipe: ConstructionRecipe) -> dict[str, str]:
    """Ink is the ground here: the PSEM accents fall below 3:1 on paper (``foundry.psem``)."""
    pal, roles = brand.palette, brand.roles
    if recipe.parameters.accent not in {pal[v] for k, v in roles.items() if k.startswith("accent")}:
        raise ConstructionRefused("the accent is not an accent of the brand projection")
    return {"ground": pal[roles["ink"]], "ink": pal[roles["ground"]], "hairline": pal[roles["muted"]], "accent": recipe.parameters.accent}


def _carriers(s: State, col: dict[str, str], refs: tuple[str, ...]) -> list[SceneObject]:
    p, out = s.recipe.parameters, []
    for i, runs in enumerate(s.carriers):
        accent = i == len(s.carriers) - 1
        if not runs:
            raise ConstructionRefused(f"protected regions remove all of line {i + 1}")
        out.append(SceneObject(
            object_id=carrier_id(i), semantic_role="motif", geometry=_path(runs, closed=False).model_copy(update={"clip_to": "field"}),
            appearance=Appearance(fill="none", stroke=col["accent"] if accent else col["hairline"],
                                  stroke_width=p.carrier_width * (ACCENT_WIDTH_FACTOR if accent else 1)), requirement_refs=refs))
    return out


def _letters(s: State, col: dict[str, str], refs: tuple[str, ...]) -> list[SceneObject]:
    title = s.recipe.construction.title
    return [SceneObject(object_id=letter_id(i, ch), semantic_role="motif",
                        geometry=_path([poly for letter, poly in s.outlines if letter == i], closed=True),
                        appearance=Appearance(fill=col["ink"]), requirement_refs=refs) for i, ch in enumerate(title)]


def _small_text(s: State, object_id: str, colour: str, refs: tuple[str, ...], *, protected: bool) -> SceneObject:
    """One small line: shapes, or for an older recipe text in the host's font."""
    if s.small_text is not None:
        return SceneObject(object_id=object_id, semantic_role="annotation", geometry=_path(s.small_text[object_id], closed=True),
                           appearance=Appearance(fill=colour), requirement_refs=refs, protected=protected)
    text, baseline = _small_lines(s.recipe)[object_id]
    return _text(object_id, text, s.recipe.parameters.margin, baseline, colour, refs, protected=protected)


def _text(object_id: str, text: str, x: float, y: float, colour: str, refs: tuple[str, ...], *, protected: bool) -> SceneObject:
    return SceneObject(object_id=object_id, semantic_role="annotation", geometry=Geometry(primitive="text", params={"x": x, "y": y}),
                       appearance=Appearance(fill=colour, font_size=34.0, font_weight=500, letter_spacing=3.4), text=text,
                       requirement_refs=refs, protected=protected)


def _constraints(recipe: ConstructionRecipe, text_ref: str) -> tuple[SceneConstraint, ...]:
    first_letter, accent = letter_id(0, recipe.construction.title[0]), carrier_id(recipe.parameters.repeats - 1)
    contrast = [("contrast.copy", "exact-copy", 4.5), ("contrast.metadata", "parameter-line", 4.5), ("contrast.letters", first_letter, 4.5),
                ("contrast.carriers", carrier_id(0), 3.0), ("contrast.accent", accent, 3.0)]
    return (SceneConstraint(constraint_id="exact.copy", kind="exact_text", target=("exact-copy",), verification="SVG text == brief",
                            requirement_refs=(text_ref,)),
            SceneConstraint(constraint_id="protected.fixed", kind="protected_geometry", target=("background", "field", "exact-copy"),
                            verification="unchanged between a parent and its variants"),
            SceneConstraint(constraint_id="palette", kind="palette", tolerance=2.3, verification="every colour within dE76 2.3 of the brand"),
            *(SceneConstraint(constraint_id=c, kind="contrast", target=(t, "background"), tolerance=floor,
                              verification="WCAG 2.2 ratio on the ground") for c, t, floor in contrast),
            SceneConstraint(constraint_id="accent.single", kind="single_accent", tolerance=1, verification="one accent colour used"),
            SceneConstraint(constraint_id="profile", kind="profile", verification="no raster in a native profile"))


def base_for(req: AssetRequirement, brand: BrandIR, seed: int = 0) -> ConstructionRecipe:
    """The unmodified pilot recipe for one brief, bound to that brief and brand by hash."""
    return base_recipe(feature_id=req.asset_id, brand_hash=brand.digest(), requirement_hash=canonical_hash(req.model_dump(mode="json")),
                       requirement_refs=tuple(r.requirement_id for r in requirements_of(req)), seed=seed)


def construct_scene(recipe: ConstructionRecipe, intent: IntentIR, brand: BrandIR, refs: ReferenceManifest = ReferenceManifest()) -> SceneIR:
    """Run the whole operator sequence. ``refs`` is recorded by hash only; no reference value reaches the geometry or colour."""
    c, p = recipe.construction, recipe.parameters
    if intent.exact_text != (c.title,):
        raise ConstructionRefused(f"this profile sets exactly one text, {c.title!r}; the brief asks for {list(intent.exact_text)}")
    if (intent.width, intent.height) != (c.width, c.height):
        raise ConstructionRefused(f"this profile is {c.width}x{c.height}; the brief asks for {intent.width}x{intent.height}")
    if recipe.identity.creative_direction_ref != intent.requirement_hash:
        raise ConstructionRefused("the recipe was made for another version of the brief")
    if recipe.identity.brand_version_ref != brand.digest():
        raise ConstructionRefused("the recipe was made for another version of the brand projection")
    s, col, to = geometry(recipe), _colours(brand, recipe), requirement_targets(intent)
    assert s.clip is not None  # set by clip.field, which every valid sequence contains
    text_ref = intent.exact_text_ids()[0]
    x, y, w, h = s.clip
    objects = (
        SceneObject(object_id="background", semantic_role="background", protected=True, requirement_refs=to.get("background", ()),
                    geometry=Geometry(primitive="rect", params={"x": 0, "y": 0, "width": c.width, "height": c.height}),
                    appearance=Appearance(fill=col["ground"])),
        SceneObject(object_id="field", semantic_role="region", protected=True, appearance=Appearance(fill="none"),
                    geometry=Geometry(primitive="rect", params={"x": x, "y": y, "width": w, "height": h})),
        *_carriers(s, col, to.get("carriers", ())), *_letters(s, col, (text_ref, *to.get("letters", ()))),
        _small_text(s, "exact-copy", col["ink"], (text_ref,), protected=True),
        _small_text(s, "parameter-line", col["ink"], to.get("parameter-line", ()), protected=False))
    evidence = (Evidence(source=f"recipe:{recipe.construction_hash[:16]}", observation="; ".join(s.notes),
                         interpretation="geometry computed from the recorded parameters", provenance=Provenance.ARTIST_DEFINED, confidence=1.0),)
    return SceneIR(document=DocumentSpec(width=c.width, height=c.height, output_profile=intent.output_profile, title=c.title,
                                         source_digest=intent.intent_hash),
                   objects=objects, constraints=_constraints(recipe, text_ref), evidence=evidence,
                   composition=Composition(grid_columns=COLUMNS, margin=p.margin, focal_object=letter_id(0, c.title[0]),
                                           negative_space_target=0.5, style_profile=recipe.identity.style_profile_ref),
                   compilation=CompilationSpec(seed=c.seed, brand_hash=brand.digest(), reference_manifest_hash=refs.digest(),
                                               max_svg_bytes=MAX_SVG_BYTES))


# ------------------------------------------------------------------ measured from SVG text


_COMMAND = re.compile(r"([MLZ])\s*(-?[\d.]+)?\s*(-?[\d.]+)?")


def paths(svg_text: str) -> dict[str, list[list[Point]]]:
    """Every path's subpaths by element id, parsed from the SVG itself."""
    out: dict[str, list[list[Point]]] = {}
    for el in ET.fromstring(svg_text).iter("{http://www.w3.org/2000/svg}path"):
        runs: list[list[Point]] = []
        for op, x, y in _COMMAND.findall(el.attrib["d"]):
            if op == "M":
                runs.append([])
            if op != "Z":
                runs[-1].append((float(x), float(y)))
        out[el.attrib["id"]] = runs
    return out


def chord_error(recipe: ConstructionRecipe, run: list[Point]) -> float:
    """Largest vertical gap between a drawn line and the true wave, sampled inside every segment."""
    base = run[0][1] - displacement(recipe, run[0][0])
    worst = 0.0
    for (x0, y0), (x1, y1) in zip(run, run[1:]):
        for t in (0.0, 0.25, 0.5, 0.75):
            worst = max(worst, abs(y0 + t * (y1 - y0) - base - displacement(recipe, x0 + t * (x1 - x0))))
    return worst


def _crossings(poly: list[Point]) -> int:
    """Proper self-intersections of a closed polygon (segments that share an end are not counted)."""
    segs = list(zip(poly, poly[1:] + poly[:1]))

    def side(a: Point, b: Point, c: Point) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    count = 0
    for i, (a, b) in enumerate(segs):
        for c, d in segs[i + 2:]:
            if max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0]):
                continue
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                count += 1
    return count


def _smallest_gap(runs: list[list[Point]]) -> float:
    """Narrowest horizontal opening between two pieces of one letter on the same line (a counter that has not closed)."""
    boxes = [(min(x for x, _ in r), max(x for x, _ in r), sum(y for _, y in r) / len(r)) for r in runs]
    gaps = [b[0] - a[1] for a in boxes for b in boxes if b[0] >= a[1] and abs(a[2] - b[2]) < 60]
    return min(gaps, default=math.inf)


def measure(recipe: ConstructionRecipe, svg_text: str) -> tuple[Check, ...]:
    """Structure and geometry checks on the bytes of the SVG."""
    p, c, found = recipe.parameters, recipe.construction, paths(svg_text)
    checks: list[Check] = []

    def add(name: str, good: bool, detail: str) -> None:
        checks.append(Check(check=f"construction.{name}", level="Q3", result=Result.PASS if good else Result.FAIL, detail=detail[:600]))

    lines = {k: v for k, v in found.items() if k.startswith("carrier-")}
    letters = {k: v for k, v in found.items() if k.startswith("letter-")}
    add("carriers", sorted(lines) == [carrier_id(i) for i in range(p.repeats)], f"{len(lines)} of {p.repeats} lines")
    add("letters", list(letters) == [letter_id(i, ch) for i, ch in enumerate(c.title)] and all(letters.values()),
        f"{len(letters)} letters, {sum(map(len, letters.values()))} bands")
    points = [pt for runs in found.values() for r in runs for pt in r]
    outside = [pt for pt in points if not (0 <= pt[0] <= c.width and 0 <= pt[1] <= c.height)]
    add("bounds", bool(points) and not outside, f"{len(points)} points, {len(outside)} outside the canvas")
    limit = p.tolerance + SVG_QUANTUM
    worst = max((chord_error(recipe, r) for runs in lines.values() for r in runs), default=math.inf)
    add("sampling_error", worst <= limit, f"{worst:.4f}px from the true wave (limit {p.tolerance}px + {SVG_QUANTUM}px rounding)")
    crossed = sum(_crossings(r) for runs in letters.values() for r in runs)
    add("self_intersections", crossed == 0, f"{crossed} crossing edge(s) in letter bands")
    gap = min((_smallest_gap(runs) for runs in letters.values()), default=0.0)
    add("counters_open", gap >= 24, f"narrowest opening {gap:.1f}px (floor 24px)")
    small = lettering.read(svg_text)
    copy = {k for k, line in small.items() if k == "exact-copy" and line.text == c.title}    # the one thing the silence may hold
    intruders = sorted({k for k, runs in found.items() if k not in copy for r in runs for a, b in zip(r, r[1:])
                        if any(_touches(a, b, z) for z in c.protected_regions)})
    add("protected_regions", not intruders, f"inside a protected region: {intruders}" if intruders else
        f"{len(c.protected_regions)} region(s) clear")
    if recipe.outlined_text:
        says = small["parameter-line"].text if "parameter-line" in small else None
        add("parameter_line", says == parameter_line(recipe), f"expected {parameter_line(recipe)!r}, the shapes read {says!r}")
    per_cycle = p.intervals / p.cycles
    add("aliasing", per_cycle >= 8, f"{per_cycle:.1f} samples per cycle (floor 8)")
    return tuple(checks)


def with_construction_checks(report: EvaluationReport, recipe: ConstructionRecipe, req: AssetRequirement, svg_text: str
                             ) -> EvaluationReport:
    """The independent evaluation plus what only a recipe makes checkable: its geometry and the brief's numbers."""
    return report.model_copy(update={"checks": (*report.checks, *measure(recipe, svg_text), brief_check(req, recipe))})


__all__ = ["ConstructionRefused", "base_for", "with_construction_checks", "GEOMETRY_OPERATORS", "SERIALIZER", "carrier_id", "chord_error", "construct_scene", "displacement",
           "geometry", "letter_id", "measure", "parameter_line", "paths", "requirement_targets"]
