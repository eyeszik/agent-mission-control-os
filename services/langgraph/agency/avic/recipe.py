"""Construction recipe: the typed, versioned parameters an AVIC scene can be rebuilt from (EDS, reference contract).

A recipe references the brief, brand, profile and glyphs by id or hash; it holds none of their authority. It is
strict (unknown fields refused), frozen, and hashed with AMC-CANON-1 like every AVIC record. ``SceneIR`` is
unchanged: a recipe compiles *to* a scene (``construct.py``), so scenes that have no recipe keep their exact hashes.

Coordinates: origin top left, x right, y down, unit px. Values outside a parameter's domain are refused, never clamped.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Optional

from pydantic import Field, ValidationError, model_validator

from services.langgraph.agency.execution.canonical import canonical_hash

from . import glyphs
from .contracts import COMPILER_VERSION, POLICY_VERSION, SCHEMA_VERSION, Hash, Ident, Refused, Strict

RECIPE_SCHEMA = "amc-avic-recipe/1"
PROFILE_ID = "contemporary-typographic-poster"
TITLE, WIDTH, HEIGHT = "FREQUENCY", 2400, 3600
FIELD_TOP, FIELD_BOTTOM = 0.30, 0.80        # carrier baselines run evenly between these fractions of the height
ACCENTS = ("#ff4c2f", "#ffaa3d")            # the two PSEM accents; one per composition
CYCLES = (6, 9, 12)
MAX_INTERVALS, MAX_POINTS, MAX_AMPLITUDE, MAX_REPEATS = 4096, 100_000, 96.0, 256


# ------------------------------------------------------------------ sampling maths


def interpolation_bound(amplitude: float, cycles: float, intervals: int) -> float:
    """Largest distance between ``A sin(2 pi f t)`` and its chords over ``intervals`` equal steps: |A| (2 pi f / N)^2 / 8."""
    return abs(amplitude) * (2 * math.pi * cycles / intervals) ** 2 / 8


def minimum_intervals(amplitude: float, cycles: float, tolerance: float) -> int:
    """Fewest equal steps that keep the chord error within ``tolerance`` px."""
    if not all(math.isfinite(v) for v in (amplitude, cycles, tolerance)) or tolerance <= 0:
        raise Refused("amplitude, cycles and tolerance must be finite, and tolerance positive")
    n = max(1, math.ceil(2 * math.pi * abs(cycles) * math.sqrt(abs(amplitude) / (8 * tolerance))))
    if n > MAX_INTERVALS:
        raise Refused(f"{n} intervals needed, more than the {MAX_INTERVALS} allowed")
    return n


# ------------------------------------------------------------------ operators


@dataclass(frozen=True)
class Operator:
    """What an operator promises. ``construct.py`` holds the code; a test proves both lists are the same."""
    operator_id: str
    version: str
    takes: str
    gives: str
    parameters: tuple[str, ...]
    protected_regions: str
    limit: str
    on_failure: str
    verified_by: str
    deterministic: bool = True


OPERATORS: tuple[Operator, ...] = (
    Operator("glyph.authored", "1", "copy string", "contours in glyph units", (), "none drawn yet", "9 glyphs",
             "refuses a character with no authored glyph", "glyph digest in glyph_refs"),
    Operator("type.layout", "1", "contours", "cells in px (affine scale and translate, fixed gutter)", ("gutter", "margin"),
             "none drawn yet", "3 rows of 3", "refuses a cell outside the canvas", "cells inside the field"),
    Operator("repeat.linear", "1", "cells", "carrier baselines and flat letter bands", ("repeats", "band_ratio"),
             "none drawn yet", f"{MAX_REPEATS} carriers", "refuses more rows than the carriers can hold",
             "carrier count and spacing read from the SVG"),
    Operator("displace.sine", "1", "flat geometry", "y' = y + A sin(2 pi f x / W + phase)",
             ("amplitude", "cycles", "phase", "intervals", "tolerance"), "checked by protect.exclude",
             f"{MAX_POINTS} carrier points", "refuses sampling coarser than the tolerance", "chord error measured from the SVG"),
    Operator("protect.exclude", "1", "displaced geometry", "geometry with nothing inside a protected region", ("protected_regions",),
             "carriers are cut at the region; a letter band inside one is refused", "8 regions",
             "refuses a letter that would enter a region", "point-in-region test on the SVG"),
    Operator("clip.field", "1", "geometry", "carriers clipped to the margins by a native clipPath", ("margin",), "unchanged",
             "one clip", "refuses an empty field", "clip-path resolves in the SVG"),
    Operator("text.outline", "1", "the title and the parameter line", "closed contours of the two small text lines, in px",
             ("margin", "cycles", "amplitude", "repeats"), "the small title is the one thing allowed in the silent region",
             "26 characters", "refuses a character with no authored shape", "words read back from the path data in the SVG"),
    Operator("scene.serialize", "1", "geometry", "SceneIR with one editable path per carrier and per letter", ("accent", "carrier_width"),
             "region recorded as protected", "400 objects", "SceneIR validation error", "SceneIR replay emits the same SVG"),
)
SEQUENCE = tuple(f"{o.operator_id}@{o.version}" for o in OPERATORS)
OUTLINED_TEXT = "text.outline@1"
# Posters made before text.outline set their small lines in the host's font. Their recipes stay valid and draw the same bytes.
HOST_TEXT_SEQUENCE = tuple(s for s in SEQUENCE if s != OUTLINED_TEXT)


# ------------------------------------------------------------------ the recipe


Pos = Annotated[float, Field(allow_inf_nan=False, gt=0, strict=True)]


class Region(Strict):
    """A rectangle nothing may enter (px, origin top left)."""
    region_id: Ident
    x: Annotated[float, Field(allow_inf_nan=False, ge=0)]
    y: Annotated[float, Field(allow_inf_nan=False, ge=0)]
    width: Pos
    height: Pos
    reason: str = Field(min_length=1, max_length=200)


class RecipeIdentity(Strict):
    feature_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")   # the brief's asset_id
    schema_version: Literal["amc-avic-recipe/1"] = RECIPE_SCHEMA
    brand_version_ref: Hash
    creative_direction_ref: Hash                 # hash of the brief (AssetRequirement) this answers
    style_profile_ref: Literal["contemporary-typographic-poster"] = PROFILE_ID


class RecipeLineage(Strict):
    requirement_refs: tuple[str, ...] = Field(default=(), max_length=200)
    input_version_refs: tuple[str, ...] = Field(default=(), max_length=50)
    invariant_refs: tuple[str, ...] = ("title", "canvas", "glyph_refs", "protected_regions", "accent")
    parent_recipe_hash: Optional[Hash] = None    # null: a base with no parent
    parent_asset: Optional[str] = Field(default=None, max_length=40)
    source_refs: tuple[str, ...] = Field(default=(), max_length=20)   # evidence only; never read during construction


class RecipeParameters(Strict):
    amplitude: Annotated[float, Field(allow_inf_nan=False, ge=0, le=MAX_AMPLITUDE)] = 48.0
    cycles: Annotated[int, Field(strict=True)] = 6
    phase: Annotated[float, Field(allow_inf_nan=False, ge=-math.pi, le=math.pi)] = 0.0
    repeats: Annotated[int, Field(strict=True, ge=1, le=MAX_REPEATS)] = 24
    intervals: Annotated[int, Field(strict=True, ge=1, le=MAX_INTERVALS)] = 370
    tolerance: Annotated[float, Field(allow_inf_nan=False, gt=0, le=0.25)] = 0.25
    band_ratio: Annotated[float, Field(allow_inf_nan=False, ge=0.5, le=0.9)] = 0.76
    carrier_width: Annotated[float, Field(allow_inf_nan=False, ge=1, le=8)] = 3.0
    margin: Annotated[float, Field(allow_inf_nan=False, ge=96, le=240)] = 168.0
    gutter: Annotated[float, Field(allow_inf_nan=False, ge=24, le=160)] = 72.0
    accent: Literal["#ff4c2f", "#ffaa3d"] = "#ff4c2f"

    @model_validator(mode="after")
    def sampled_finely_enough(self):
        if self.cycles not in CYCLES:
            raise ValueError(f"cycles must be one of {CYCLES}")
        if self.repeats * (self.intervals + 1) > MAX_POINTS:
            raise ValueError(f"more than {MAX_POINTS} carrier points")
        need = minimum_intervals(self.amplitude, self.cycles, self.tolerance)
        if self.intervals < need:
            raise ValueError(f"{self.intervals} intervals cannot hold {self.tolerance}px at {self.cycles} cycles; {need} needed")
        return self


class RecipeConstruction(Strict):
    coordinate_system: Literal["px;origin=top-left;y=down"] = "px;origin=top-left;y=down"
    title: Literal["FREQUENCY"] = TITLE
    width: Literal[2400] = WIDTH
    height: Literal[3600] = HEIGHT
    glyph_refs: tuple[str, ...] = tuple(glyphs.glyph_ref(c) for c in TITLE)
    operator_sequence: tuple[str, ...] = SEQUENCE
    parameters: RecipeParameters = RecipeParameters()
    protected_regions: tuple[Region, ...] = Field(default=(
        Region(region_id="silence", x=0.0, y=0.0, width=float(WIDTH), height=960.0,
               reason="negative space above the word stays empty except the exact copy"),), max_length=8)
    seed: Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)] = 0   # recorded; no operator here draws random numbers

    @model_validator(mode="after")
    def known_versions(self):
        if self.operator_sequence not in (SEQUENCE, HOST_TEXT_SEQUENCE):
            raise ValueError(f"operator sequence must be exactly {list(SEQUENCE)}, or the same without {OUTLINED_TEXT}")
        if self.glyph_refs != tuple(glyphs.glyph_ref(c) for c in self.title):
            raise ValueError("glyph_refs do not match the authored glyph set")
        if len({r.region_id for r in self.protected_regions}) != len(self.protected_regions):
            raise ValueError("protected region ids must be unique")
        return self


Axis = Literal["cycles", "amplitude", "phase", "band_ratio"]
AXES: tuple[str, ...] = ("cycles", "amplitude", "phase", "band_ratio")


class RecipeMutation(Strict):
    mutable_axes: tuple[Axis, ...] = AXES       # type: ignore[assignment]
    locked_axes: tuple[Axis, ...] = ()
    forbidden_changes: tuple[str, ...] = ("title", "canvas", "glyph_refs", "protected_regions", "accent", "operator_sequence")
    max_changed_axes: Literal[1] = 1


class RecipeBehavior(Strict):
    responsive_rules: Literal["NOT_IMPLEMENTED"] = "NOT_IMPLEMENTED"   # ADAPT is a later stage; nothing is stretched
    temporal_states: Literal["STILL"] = "STILL"
    reduced_motion_behavior: Literal["NOT_APPLICABLE: still image"] = "NOT_APPLICABLE: still image"
    fallback_policy: Literal["REFUSE"] = "REFUSE"


class ConstructionRecipe(Strict):
    identity: RecipeIdentity
    lineage: RecipeLineage = RecipeLineage()
    construction: RecipeConstruction = RecipeConstruction()
    mutation: RecipeMutation = RecipeMutation()
    behavior: RecipeBehavior = RecipeBehavior()

    @property
    def recipe_hash(self) -> str:
        return self.digest()

    @property
    def construction_hash(self) -> str:
        """Identity of the geometry alone: two recipes with the same value draw the same picture."""
        return self.construction.digest()

    @property
    def parameters(self) -> RecipeParameters:
        return self.construction.parameters

    @property
    def outlined_text(self) -> bool:
        """Whether the two small lines are shapes. If not, they need a font from the machine that draws them."""
        return OUTLINED_TEXT in self.construction.operator_sequence


# ------------------------------------------------------------------ parameters an operator can see


class ParameterInfo(Strict):
    name: str
    unit: str
    meaning: str
    default: Any
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    step: Optional[float] = None
    choices: Optional[tuple[int, ...]] = None


PARAMETERS: tuple[ParameterInfo, ...] = (
    ParameterInfo(name="cycles", unit="cycles per canvas width", meaning="How many waves cross the poster", default=6, choices=CYCLES),
    ParameterInfo(name="amplitude", unit="px", meaning="How far the wave lifts and drops each line", default=48.0, minimum=0,
                  maximum=MAX_AMPLITUDE, step=1),
    ParameterInfo(name="phase", unit="rad", meaning="Where the wave starts at the left edge", default=0.0,
                  minimum=-3.14, maximum=3.14, step=0.01),
    ParameterInfo(name="band_ratio", unit="share of the line spacing", meaning="How heavy the letter bands are", default=0.76,
                  minimum=0.5, maximum=0.9, step=0.01),
)


# ------------------------------------------------------------------ controlled change


class MutationRejected(Refused):
    """The change is not one permitted, effective, in-domain change of one parameter."""


def base_recipe(*, feature_id: str, brand_hash: str, requirement_hash: str, requirement_refs: tuple[str, ...] = (),
                seed: int = 0) -> ConstructionRecipe:
    return ConstructionRecipe(identity=RecipeIdentity(feature_id=feature_id, brand_version_ref=brand_hash,
                                                      creative_direction_ref=requirement_hash),
                              lineage=RecipeLineage(requirement_refs=requirement_refs), construction=RecipeConstruction(seed=seed))


def _in_domain(axis: str, value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise MutationRejected(f"{axis} must be a finite number")
    if axis == "cycles":
        if value not in CYCLES or int(value) != value:
            raise MutationRejected(f"cycles must be one of {CYCLES}")
        return int(value)
    return float(value)


def _child_intervals(params: dict[str, Any]) -> int:
    """Keep the parent's shared grid when it is fine enough, otherwise the fewest steps that hold the tolerance."""
    return max(params["intervals"], minimum_intervals(params["amplitude"], params["cycles"], params["tolerance"]))


def mutate(parent: ConstructionRecipe, axis: str, value: Any, *, locked_axes: Optional[tuple[str, ...]] = None,
           parent_asset: Optional[str] = None) -> ConstructionRecipe:
    """One new recipe that differs from ``parent`` in exactly one parameter. The parent is never changed.
    Locks are inherited unless the operator states the full set of locked parameters."""
    if axis not in parent.mutation.mutable_axes:
        raise MutationRejected(f"{axis!r} is not a parameter that may change")
    locked = tuple(sorted(set(parent.mutation.locked_axes if locked_axes is None else locked_axes)))
    if not set(locked) <= set(AXES):
        raise MutationRejected("unknown locked parameter")
    if axis in locked:
        raise MutationRejected(f"{axis!r} is locked")
    old = parent.parameters.model_dump()
    new = {**old, axis: _in_domain(axis, value)}
    if new[axis] == old[axis]:
        raise MutationRejected(f"{axis} is already {old[axis]}; nothing would change")
    doc = parent.model_dump()
    try:
        new["intervals"] = _child_intervals(new)
        doc["construction"]["parameters"] = new
        doc["mutation"]["locked_axes"] = locked
        doc["lineage"] |= {"parent_recipe_hash": parent.recipe_hash, "parent_asset": parent_asset}
        return ConstructionRecipe.model_validate(doc)
    except Refused as exc:
        raise MutationRejected(exc.message) from exc
    except ValidationError as exc:
        raise MutationRejected("; ".join(re.sub(r"^Value error, ", "", e["msg"]) for e in exc.errors())) from exc
    except ValueError as exc:
        raise MutationRejected("the change does not give a valid recipe") from exc


def changed_parameters(parent: ConstructionRecipe, child: ConstructionRecipe) -> tuple[str, ...]:
    """Every construction input that differs, parameters by name and anything else as ``construction.<field>``."""
    a, b = parent.construction.model_dump(), child.construction.model_dump()
    pa, pb = a.pop("parameters"), b.pop("parameters")
    return tuple(sorted(k for k in pa if pa[k] != pb[k])) + tuple(f"construction.{k}" for k in sorted(a) if a[k] != b[k])


def preflight(parent: ConstructionRecipe, child: ConstructionRecipe, *, existing: tuple[str, ...] = ()) -> list[str]:
    """Reasons a child may not be built. ``existing`` are construction hashes that are already drawn."""
    problems = []
    changed = [c for c in changed_parameters(parent, child) if c != "intervals"]   # sampling follows from the tolerance
    if len(changed) != 1 or changed[0] not in parent.mutation.mutable_axes:
        problems.append(f"UNEXPECTED_CHANGE: expected one permitted parameter, found {changed}")
    if child.lineage.parent_recipe_hash != parent.recipe_hash:
        problems.append("PARENTAGE: the child does not name this parent")
    if child.construction_hash in existing:
        problems.append("DUPLICATE: the same construction already exists")
    return problems


# ------------------------------------------------------------------ cache identity


def construction_identity(recipe: ConstructionRecipe, *, renderer_version: Optional[str], font_versions: tuple[str, ...],
                          reference_hashes: tuple[str, ...] = ()) -> str:
    """Every input that can change the output, by name. The non-recipe ``cache_identity`` in ``service.py`` is untouched."""
    c, p = recipe.construction, recipe.parameters
    return canonical_hash({
        "normalized_requirement_hash": recipe.identity.creative_direction_ref, "brand_digest": recipe.identity.brand_version_ref,
        "style_profile_version": recipe.identity.style_profile_ref, "recipe_hash": recipe.recipe_hash,
        "operator_versions": sorted(c.operator_sequence), "operation_order": list(c.operator_sequence),
        "parameters": p.model_dump(mode="json"), "reference_evidence_hashes": sorted(reference_hashes), "seed": c.seed,
        "font_versions": sorted(font_versions), "sampling_configuration": {"intervals": p.intervals, "tolerance": p.tolerance},
        "dimensions": [c.width, c.height], "renderer_version": renderer_version, "compiler_version": COMPILER_VERSION,
        "schema_version": [SCHEMA_VERSION, RECIPE_SCHEMA], "policy_version": POLICY_VERSION})


__all__ = ["AXES", "CYCLES", "ConstructionRecipe", "HEIGHT", "HOST_TEXT_SEQUENCE", "MutationRejected", "OPERATORS", "Operator", "PARAMETERS", "PROFILE_ID",
           "RECIPE_SCHEMA", "Region", "RecipeParameters", "SEQUENCE", "TITLE", "WIDTH", "base_recipe", "changed_parameters",
           "construction_identity", "interpolation_bound", "minimum_intervals", "mutate", "preflight"]
