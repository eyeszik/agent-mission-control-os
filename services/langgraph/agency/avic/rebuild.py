"""RECONSTRUCT, in a separate process: capsule JSON -> SVG. Needs no database, scene, preview or reference.

A capsule holds the brief, the brand projection and the recipe, plus the hashes a correct rebuild must reach. It is
refused if it carries anything else, so a rebuild cannot lean on the result it is meant to reproduce.

    python -m services.langgraph.agency.avic.rebuild capsule.json --svg rebuilt.svg [--png rebuilt.png]

Exit codes: 0 the SVG matches the recorded hash, 1 it does not, 2 the capsule is refused, 3 the PNG could not be rendered.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from services.langgraph.agency.prompt_compiler import AssetRequirement

from . import svg
from .compare import exact_copy
from .construct import construct_scene, measure
from .contracts import COMPILER_VERSION, BrandIR, Refused, Result
from .intent import compile_intent
from .recipe import PROFILE_ID, ConstructionRecipe

CAPSULE_FORMAT = "amc-avic-capsule/1"
CAPSULE_KEYS = frozenset({"format", "compiler_version", "brief", "brand", "recipe", "expected", "environment", "instructions"})


class CapsuleRefused(Refused):
    pass


def make_capsule(req: AssetRequirement, brand: BrandIR, recipe: ConstructionRecipe, *, svg_sha256: str, png_sha256: str | None,
                 renderer_version: str | None) -> dict[str, Any]:
    c = recipe.construction
    return {"format": CAPSULE_FORMAT, "compiler_version": COMPILER_VERSION, "brief": req.model_dump(mode="json"),
            "brand": brand.model_dump(mode="json"), "recipe": recipe.model_dump(mode="json"),
            "expected": {"svg_sha256": svg_sha256, "png_sha256": png_sha256, "recipe_hash": recipe.recipe_hash,
                         "dimensions": [c.width, c.height]},
            "environment": {"renderer_version": renderer_version, "letterforms": "authored paths; no font needed",
                            "text_font": "none; the two small text lines are shapes" if recipe.outlined_text else
                            "Helvetica Neue, Arial, sans-serif; not embedded, so the two small text lines use what the host has"},
            "instructions": "python -m services.langgraph.agency.avic.rebuild capsule.json --svg rebuilt.svg --png rebuilt.png"}


def rebuild(capsule: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The SVG and a report. Every value is recomputed; ``expected`` is only compared with at the end."""
    extra = set(capsule) - CAPSULE_KEYS
    if capsule.get("format") != CAPSULE_FORMAT or extra:
        raise CapsuleRefused(f"not a {CAPSULE_FORMAT} capsule" + (f"; unexpected {sorted(extra)}" if extra else ""))
    if capsule["compiler_version"] != COMPILER_VERSION:
        raise CapsuleRefused(f"made by {capsule['compiler_version']}, this is {COMPILER_VERSION}")
    req, brand = AssetRequirement.model_validate(capsule["brief"]), BrandIR.model_validate(capsule["brand"])
    recipe = ConstructionRecipe.model_validate(capsule["recipe"])
    text = svg.emit(construct_scene(recipe, compile_intent(req, style_profile=PROFILE_ID), brand))
    sha = hashlib.sha256(text.encode()).hexdigest()
    checks = measure(recipe, text)
    return text, {"svg_sha256": sha, "svg_matches": sha == capsule["expected"]["svg_sha256"], "recipe_hash": recipe.recipe_hash,
                  "exact_text": exact_copy(text), "dimensions": [recipe.construction.width, recipe.construction.height],
                  "operator_sequence": list(recipe.construction.operator_sequence),
                  "checks": {c.check: c.result.value for c in checks},
                  "geometry_passed": all(c.result == Result.PASS for c in checks)}


def _png(text: str, report: dict[str, Any], out: Path) -> bool:
    from . import render

    with tempfile.TemporaryDirectory(prefix="avic-rebuild-") as work:
        r = render.render(text, width=report["dimensions"][0], height=report["dimensions"][1], work_dir=Path(work))
    if r["png"] is None:
        report["png"] = {"status": r["status"], "findings": r["findings"]}
        return False
    out.write_bytes(r["png"])
    report["png"] = {"status": r["status"], "sha256": hashlib.sha256(r["png"]).hexdigest(), "renderer_version": r["renderer_version"]}
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rebuild a construction from its capsule.")
    ap.add_argument("capsule", type=Path)
    ap.add_argument("--svg", type=Path, required=True)
    ap.add_argument("--png", type=Path)
    args = ap.parse_args(argv)
    try:
        text, report = rebuild(json.loads(args.capsule.read_text(encoding="utf-8")))
    except Refused as exc:
        print(json.dumps({"refused": exc.message[:600]}))
        return 2
    except (ValidationError, KeyError, TypeError, ValueError):
        print(json.dumps({"refused": "the capsule does not describe a valid construction"}))
        return 2
    args.svg.write_bytes(text.encode())
    rendered = _png(text, report, args.png) if args.png else True
    print(json.dumps(report, sort_keys=True))
    return 1 if not report["svg_matches"] else 0 if rendered else 3


if __name__ == "__main__":
    sys.exit(main())
