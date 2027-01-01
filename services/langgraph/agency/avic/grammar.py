"""The transferable part of a construction: relationships as ratios, without its word, artwork or any reference.

A grammar describes how a composition is organised so another piece can use the same relationships with its own
content. It is computed from the recipe. No reference image is read, so nothing here is an observation of one.
"""

from __future__ import annotations

from typing import Any

from .construct import ACCENT_WIDTH_FACTOR, COLUMNS, ROWS
from .recipe import FIELD_BOTTOM, FIELD_TOP, ConstructionRecipe

# Named directions the specification lists as proposed. Only their names were supplied, so none is implemented here.
PROPOSED_DIRECTIONS = {
    "SG01": "Tectonic Optical Modernism", "SG02": "High-Visibility Graphic Identity", "SG03": "Technical Editorial Neo-Brutalism",
    "SG04": "Experimental Cultural Editorial", "SG05": "Chromatic Portfolio Modernism", "SG06": "Refined Editorial Modernism",
    "SG07": "Independent Publication Experimentalism", "SG08": "Architectural Graphic Brutalism", "SG09": "Modular Display Poster Systems",
    "SG10": "Geometric Digital Editorial"}


def style_grammar(recipe: ConstructionRecipe) -> dict[str, Any]:
    """Scale-free relationships of a recipe. ``basis`` says whether a value is computed or an author's choice."""
    c, p = recipe.construction, recipe.construction.parameters
    spacing = (FIELD_BOTTOM - FIELD_TOP) * c.height / (p.repeats - 1)
    rows = [
        ("grid", "letters stand in equal cells", {"columns": COLUMNS, "rows": ROWS, "gutter_to_width": p.gutter / c.width}),
        ("anchoring", "text and artwork share one margin", {"margin_to_width": p.margin / c.width}),
        ("negative_space", "the field leaves the top and bottom empty except for small copy", {"empty_top_to_height": FIELD_TOP,
                                                                           "empty_bottom_to_height": 1 - FIELD_BOTTOM}),
        ("repetition", "evenly spaced lines cross the whole field", {"lines": p.repeats, "spacing_to_height": spacing / c.height}),
        ("figure_ground", "a line is heavy inside a letter and thin outside it", {"heavy_to_spacing": p.band_ratio,
                                                                               "thin_to_spacing": p.carrier_width / spacing}),
        ("rhythm", "one wave displaces every line equally", {"cycles_across": p.cycles, "amplitude_to_spacing": p.amplitude / spacing}),
        ("color", "one accent, on one line only", {"accents": 1, "accent_to_thin_line": ACCENT_WIDTH_FACTOR}),
    ]
    return {"format": "amc-avic-grammar/1", "reference_mode": "STYLE_ONLY", "observed_references": 0,
            "relationships": [{"name": n, "statement": text, "ratios": {k: round(v, 6) for k, v in r.items()}, "basis": "DERIVED"}
                              for n, text, r in rows],
            "not_established": [{"name": n, "basis": "UNKNOWN"} for n in ("responsive_potential", "material_characteristics")],
            "operators": list(c.operator_sequence),
            "not_transferable": ["the word and other copy", "authored letterforms", "exact coordinates", "brand colours"],
            "proposed_directions": {"status": "NAMES_ONLY", "names": PROPOSED_DIRECTIONS}}
