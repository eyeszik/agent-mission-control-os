"""Constructions on Project OS: adjust one parameter, compare, explain, reconstruct, package.

Everything here goes through ``service``: the same store, evaluation, conflict rule and approval path as any AVIC
asset. A changed recipe is a new version (or a new asset with a recorded parent); it never carries an approval over.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from services.langgraph.agency.foundry.studio import observe
from services.langgraph.agency.project_os.storage import StorageAdapter
from services.langgraph.persistence.agency_kernel import StaleArtifactVersionError, get_artifact
from services.langgraph.persistence.approvals import list_approvals_for_subject_refs
from services.langgraph.security.auth import Principal

from . import compare as comparing
from . import package as packaging
from . import png, preserve, service, svg
from . import render as rendermod
from .construct import ConstructionRefused, construct_scene, measure
from .contracts import BrandIR, IntentIR, SceneIR
from .recipe import AXES, OPERATORS, PARAMETERS, PROFILE_ID, ConstructionRecipe, MutationRejected, mutate, preflight
from .rebuild import make_capsule

ROOT = Path(__file__).resolve().parents[4]
REBUILD_TIMEOUT_S = 60


class NotConstructed(ValueError):
    """The asset exists but was not built from a recipe."""


def _bytes(project_id: str, asset_id: str, stage: str, adapter: StorageAdapter) -> bytes:
    return observe(service._artifact_id(project_id, asset_id, stage), adapter)[0]


def _optional(project_id: str, asset_id: str, stage: str, adapter: StorageAdapter) -> Optional[bytes]:
    try:
        return _bytes(project_id, asset_id, stage, adapter)
    except LookupError:
        return None


def _open(principal: Principal, project_id: str, asset_id: str, adapter: StorageAdapter
          ) -> tuple[ConstructionRecipe, IntentIR, BrandIR, SceneIR, str, dict[str, str]]:
    """Authorize, then read a construction and the head hashes a change must still find."""
    service._authorize(principal, project_id)
    intent, brand, scene, text, heads = service._load(project_id, asset_id, adapter)
    recipe = service.stored_recipe(project_id, asset_id, adapter)
    if recipe is None:
        raise NotConstructed("this asset was not built from a construction recipe")
    heads["recipe"] = hashlib.sha256(_bytes(project_id, asset_id, "recipe", adapter)).hexdigest()
    return recipe, intent, brand, scene, text, heads


# ------------------------------------------------------------------ adjust


def _family(project_id: str, adapter: StorageAdapter, brief: str) -> dict[str, ConstructionRecipe]:
    """Constructions in this project that answer the same version of the same brief."""
    found = {a["asset_id"]: service.stored_recipe(project_id, a["asset_id"], adapter) for a in service.list_assets(project_id)}
    return {k: r for k, r in found.items() if r is not None and r.identity.creative_direction_ref == brief}


def _refusals(project_id: str, asset_id: str, target: str, parent: ConstructionRecipe, child: ConstructionRecipe,
              adapter: StorageAdapter) -> list[str]:
    """Everything that rules a change out before anything is rendered."""
    drawn = tuple(r.construction_hash for r in _family(project_id, adapter, parent.identity.creative_direction_ref).values())
    reasons = preflight(parent, child, existing=drawn)
    reasons += [f"BRIEF: {d}" for d in preserve.departures(service.stored_requirement(project_id, asset_id, adapter), child)]
    if target != asset_id and get_artifact(service._artifact_id(project_id, target, "scene")) is not None:
        reasons.append(f"NAME_TAKEN: {target!r} already exists in this project")
    return reasons


def adjust(principal: Principal, project_id: str, asset_id: str, *, axis: str, value: Any, base_svg_sha256: str,
           adapter: StorageAdapter, work_dir: Path, locked_axes: Optional[tuple[str, ...]] = None, save_as: Optional[str] = None) -> dict:
    """Change one parameter. Stored as a new version of the asset, or as the asset ``save_as`` with this one as its parent.

    A stale base is a ``CONFLICT``. A change that is refused or fails its evaluation stores nothing.
    """
    parent, _intent, brand, _scene, text, heads = _open(principal, project_id, asset_id, adapter)
    if base_svg_sha256 != heads["svg"]:
        return {"status": "CONFLICT", "reasons": ["STALE_BASE: the SVG changed after it was opened; reload and re-apply"]}
    target = save_as or asset_id
    head = {"asset_id": target, "parent_asset_id": asset_id}
    try:
        child = mutate(parent, axis, value, locked_axes=locked_axes, parent_asset=asset_id if save_as else None)
    except MutationRejected as exc:
        return {"status": "REJECTED", **head, "reasons": [exc.message]}
    refused = _refusals(project_id, asset_id, target, parent, child, adapter)
    if refused:
        return {"status": "REJECTED", **head, "reasons": refused}
    try:
        out = service.compile_asset(principal, project_id, service.stored_requirement(project_id, asset_id, adapter), brand=brand,
                                    style_profile=PROFILE_ID, adapter=adapter, work_dir=work_dir, recipe=child, asset_id=target,
                                    expect=None if save_as else heads, parent_svg=text)
    except StaleArtifactVersionError:
        return {"status": "CONFLICT", "reasons": [service.CHANGED_MEANWHILE]}
    return {**head, "status": out["status"], "changed": comparing._declared(parent, child),
            **{k: out[k] for k in ("reasons", "artifacts", "evaluation") if k in out}}


# ------------------------------------------------------------------ compare


def compare_assets(principal: Principal, project_id: str, asset_id: str, other: str, *, adapter: StorageAdapter) -> dict:
    """Two stored constructions, measured on their SVGs and previews. Stores nothing."""
    a, _, _, _, a_svg, _ = _open(principal, project_id, asset_id, adapter)
    b, _, _, _, b_svg, _ = _open(principal, project_id, other, adapter)
    return {"asset_id": asset_id, "candidate": other, "stored": True, "brief_departures": [],
            **comparing.compare(a, a_svg, b, b_svg, parent_png=_optional(project_id, asset_id, "preview", adapter),
                                child_png=_optional(project_id, other, "preview", adapter))}


def preview_change(principal: Principal, project_id: str, asset_id: str, *, axis: str, value: Any, adapter: StorageAdapter,
                   locked_axes: Optional[tuple[str, ...]] = None) -> dict:
    """What changing one parameter would do to the geometry. Nothing is rendered or stored."""
    parent, intent, brand, _, text, _ = _open(principal, project_id, asset_id, adapter)
    child = mutate(parent, axis, value, locked_axes=locked_axes)
    child_svg = svg.emit(construct_scene(child, intent, brand))
    failed = [f"{c.check}: {c.detail}" for c in measure(child, child_svg) if c.result.value != "PASS"]
    return {"asset_id": asset_id, "candidate": None, "stored": False,
            "brief_departures": [*preserve.departures(service.stored_requirement(project_id, asset_id, adapter), child), *failed],
            **comparing.compare(parent, text, child, child_svg)}


# ------------------------------------------------------------------ explain


def _brief_fixes(project_id: str, asset_id: str, adapter: StorageAdapter) -> set[str]:
    """Parameters the brief states a number for."""
    req = service.stored_requirement(project_id, asset_id, adapter)
    text = " ".join(req.content_requirements)
    return {name for name, pattern in preserve._STATED if pattern.search(text)} & set(AXES)


def _parameters(recipe: ConstructionRecipe, fixed: set[str]) -> list[dict]:
    values = recipe.parameters.model_dump()
    return [{**p.model_dump(mode="json"), "value": values[p.name], "locked": p.name in recipe.mutation.locked_axes,
             "fixed_by_brief": p.name in fixed} for p in PARAMETERS]


def _approval_state(project_id: str, asset_id: str, svg_sha256: str) -> str:
    rows = [a for a in list_approvals_for_subject_refs(project_id, [service._artifact_id(project_id, asset_id, "svg")])
            if a.get("subject_hash") == svg_sha256]
    if any(a.get("decision") == "approve" for a in rows):
        return "APPROVED"
    return "REJECTED" if any(a.get("decision") == "reject" for a in rows) else "PENDING" if rows else "NOT_REQUESTED"


def _receipt(project_id: str, asset_id: str, svg_sha256: str, adapter: StorageAdapter) -> Optional[dict]:
    """The stored reconstruction receipt, only if it is about the current SVG."""
    data = _optional(project_id, asset_id, "rebuild", adapter)
    receipt = json.loads(data) if data else None
    return receipt if receipt and receipt["svg_sha256"] == svg_sha256 else None


def describe(principal: Principal, project_id: str, asset_id: str, *, adapter: StorageAdapter) -> dict:
    """The construction behind an asset. ``construction`` is null for an asset that has none."""
    try:
        recipe, _, brand, scene, _, heads = _open(principal, project_id, asset_id, adapter)
    except NotConstructed:
        return {"asset_id": asset_id, "construction": None}
    mapping = json.loads(_bytes(project_id, asset_id, "mapping", adapter))
    checks = json.loads(_bytes(project_id, asset_id, "evaluation", adapter))["report"]["checks"]
    family = _family(project_id, adapter, recipe.identity.creative_direction_ref)
    return {"asset_id": asset_id, "construction": {
        "recipe_hash": recipe.recipe_hash, "svg_sha256": heads["svg"], "brief_version": mapping["brief_version"],
        "parent": {"asset_id": recipe.lineage.parent_asset, "recipe_hash": recipe.lineage.parent_recipe_hash},
        "parameters": _parameters(recipe, _brief_fixes(project_id, asset_id, adapter)),
        "operators": [{"operator_id": o.operator_id, "version": o.version, "gives": o.gives, "limit": o.limit} for o in OPERATORS
                      if f"{o.operator_id}@{o.version}" in recipe.construction.operator_sequence],
        "regions": comparing.explain_regions(scene, recipe, brand, mapping, checks),
        "requirements": [{k: r[k] for k in ("requirement_id", "normalized_requirement", "priority", "finding", "level", "acceptance_method",
                                            "source_span", "compact_line", "expanded_line")} for r in mapping["requirements"]],
        "mapping": mapping["summary"], "compact_prompt": mapping["compact_prompt"],
        "comparable": sorted(k for k in family if k != asset_id), "approval_state": _approval_state(project_id, asset_id, heads["svg"]),
        "affected_by_change": ["scene", "svg", "preview", "evaluation", "provenance", "rebuild"],
        "reconstruction": _receipt(project_id, asset_id, heads["svg"], adapter)}}


# ------------------------------------------------------------------ reconstruct


def _stored_bytes_ok(project_id: str, asset_id: str, adapter: StorageAdapter) -> bool:
    """R1: every stored stage still has the bytes its record names, and the evaluation is about this SVG and preview."""
    from services.langgraph.agency.project_os.storage import StorageIntegrityError

    try:
        for stage in packaging.MANDATORY_STAGES:
            data, head = observe(service._artifact_id(project_id, asset_id, stage), adapter)
            if hashlib.sha256(data).hexdigest() != head.get("content_hash"):
                return False
    except (LookupError, StorageIntegrityError):
        return False
    return service.consistency(project_id, asset_id, adapter=adapter)["consistent"]


def _in_another_process(capsule: dict, work: Path) -> tuple[Optional[str], Optional[dict], str]:
    """R3: run ``rebuild`` with only the capsule. The child gets no credentials, database settings or other environment.

    Gives the rebuilt SVG, the child's report and why there is none. A child that timed out, was killed or never
    started has not answered, which is not the same as answering that the recipe does not rebuild."""
    (work / "capsule.json").write_text(json.dumps(capsule), encoding="utf-8")
    env = {"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "services.langgraph.agency.avic.rebuild", str(work / "capsule.json"), "--svg", str(work / "rebuilt.svg")]
    try:
        done = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=REBUILD_TIMEOUT_S, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return None, None, "the rebuild process did not finish"
    lines = done.stdout.strip().splitlines()
    if not lines or done.returncode not in (0, 1, 2):
        return None, None, f"the rebuild process exited with {done.returncode}"
    text = None if done.returncode == 2 else (work / "rebuilt.svg").read_text(encoding="utf-8")
    return text, json.loads(lines[-1]), ""


def _rebuild_level(rebuilt: Optional[str], stored: str, child: Optional[dict]) -> str:
    if child is None:
        return "NOT_RUN"
    return "PASS" if rebuilt == stored and child.get("svg_matches") and child.get("geometry_passed") else "FAIL"


def _verdict(levels: dict[str, str], rendered: str) -> str:
    """``FAILED`` needs a difference that was seen. Anything that could not be checked is ``BLOCKED``, never a pass."""
    if "FAIL" in levels.values() or rendered in {"FAIL", "FAILED"}:
        return "FAILED"
    return "VERIFIED" if rendered == "PASS" and set(levels.values()) == {"PASS"} else "BLOCKED"


def _render_rebuilt(text: Optional[str], recipe: ConstructionRecipe, stored: Optional[bytes], work: Path) -> dict:
    if text is None or stored is None:
        return {"status": "NOT_RUN", "difference": None, "png_identical": False}
    c = recipe.construction
    r = rendermod.render(text, width=c.width, height=c.height, work_dir=work / "render")
    if r["png"] is None:
        return {"status": r["status"], "difference": None, "png_identical": False}
    difference = png.max_channel_difference(r["png"], stored)
    ok = difference is not None and difference <= service.RENDER_TOLERANCE
    return {"status": "PASS" if ok else "FAIL", "difference": difference, "png_identical": r["png"] == stored}


def reconstruct(principal: Principal, project_id: str, asset_id: str, *, adapter: StorageAdapter, work_dir: Path) -> dict:
    """Prove the asset can be made again: stored bytes (R1), stored scene (R2), recipe alone in another process (R3).

    A ``BLOCKED`` result proves nothing either way, so it is returned but not stored over what is already known."""
    recipe, _, brand, _, text, heads = _open(principal, project_id, asset_id, adapter)
    report = json.loads(_bytes(project_id, asset_id, "evaluation", adapter))["report"]
    capsule = make_capsule(service.stored_requirement(project_id, asset_id, adapter), brand, recipe, svg_sha256=heads["svg"],
                           png_sha256=report.get("png_sha256"), renderer_version=report.get("renderer_version"))
    scene = SceneIR.model_validate(json.loads(_bytes(project_id, asset_id, "scene", adapter)))
    with tempfile.TemporaryDirectory(prefix="avic-rebuild-", dir=work_dir) as tmp:
        rebuilt, child, unanswered = _in_another_process(capsule, Path(tmp))
        rendered = _render_rebuilt(rebuilt, recipe, _optional(project_id, asset_id, "preview", adapter), Path(tmp))
    levels = {"R1_stored_bytes": "PASS" if _stored_bytes_ok(project_id, asset_id, adapter) else "FAIL",
              "R2_stored_scene": "PASS" if svg.emit(scene) == text else "FAIL", "R3_recipe_only": _rebuild_level(rebuilt, text, child)}
    status = _verdict(levels, rendered["status"])
    receipt = {"status": status, "svg_sha256": heads["svg"], "recipe_hash": recipe.recipe_hash,
               "levels": levels, "rendered": rendered,
               "svg_class": "BYTE_IDENTICAL" if levels["R3_recipe_only"] == "PASS" else "UNVERIFIED",
               "preview_class": "UNVERIFIED" if rendered["status"] != "PASS" else
               "BYTE_IDENTICAL" if rendered["png_identical"] else "DETERMINISTIC_PIPELINE",
               "process": child if child is not None else {"unanswered": unanswered}, "capsule": capsule}
    if status != "BLOCKED":
        service._put(principal, project_id, asset_id, "rebuild", service._json(receipt), adapter=adapter,
                     depends_on=(service._artifact_id(project_id, asset_id, "svg"),))
    return receipt


# ------------------------------------------------------------------ package


def _export(project_id: str, asset_id: str, svg_sha256: str, adapter: StorageAdapter) -> packaging.Export:
    files, artifacts = {}, {}
    for stage in packaging.EXPORT_FILES:
        head = get_artifact(service._artifact_id(project_id, asset_id, stage))
        data = _optional(project_id, asset_id, stage, adapter)
        if head is None or data is None:
            continue
        files[stage] = data
        artifacts[stage] = {"artifact_id": head["artifact_id"], "version": int(head["version"]), "content_hash": head.get("content_hash"),
                            "status": str(head.get("status") or "")}
    return packaging.Export(asset_id=asset_id, files=files, artifacts=artifacts,
                            approval_state=_approval_state(project_id, asset_id, svg_sha256),
                            consistent=service.consistency(project_id, asset_id, adapter=adapter)["consistent"])


def export_archive(principal: Principal, project_id: str, asset_id: str, *, adapter: StorageAdapter, include: tuple[str, ...] = ()
                   ) -> tuple[bytes, dict]:
    """A verified ZIP of one construction and any alternatives. Raises ``PackageRefused`` with every reason it is incomplete."""
    exports, comparisons = [], {}
    for name in dict.fromkeys((asset_id, *include)):
        heads = _open(principal, project_id, name, adapter)[5]
        exports.append(_export(project_id, name, heads["svg"], adapter))
        if name != asset_id:
            comparisons[f"{asset_id}__{name}"] = compare_assets(principal, project_id, asset_id, name, adapter=adapter)
    return packaging.build(project_id, exports, comparisons)


__all__ = ["ConstructionRefused", "NotConstructed", "adjust", "compare_assets", "describe", "export_archive", "preview_change", "reconstruct"]
