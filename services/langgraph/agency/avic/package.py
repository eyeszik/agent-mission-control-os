"""PACKAGE: a self-contained ZIP of constructions, refused unless every mandatory file is present, current and safe.

The archive is built by Project OS' deterministic ``build_zip`` and then opened again and checked as a stranger would:
membership, hashes, formats, paths, secrets, active content. Its own manifest (``export-manifest.json``) is unrelated to
the repository's ``manifest.json``. The archive's checksum is returned beside it, never written inside it.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from typing import Any

from services.langgraph.agency.project_os.package_import import _read_members
from services.langgraph.agency.project_os.projection import build_zip, suspected_secret

from . import png, svg
from .contracts import OutputProfile, Result
from .grammar import style_grammar
from .recipe import ConstructionRecipe

PACKAGE_FORMAT = "amc-avic-package/1"
MANIFEST = "export-manifest.json"
FILES = {"intent": "requirements.json", "references": "reference.json", "brand": "brand.json", "recipe": "recipe.json",
         "mapping": "mapping.json", "scene": "scene.json", "svg": "master.svg", "preview": "preview.png",
         "evaluation": "evaluation.json", "provenance": "provenance.json"}
MANDATORY_STAGES = tuple(FILES)
EXPORT_FILES = {**FILES, "rebuild": "reconstruction.json"}
GENERATED = ("expanded-prompt.md", "compact-prompt.txt", "capsule.json", "visual-grammar.json")
MAX_SVG = 3_000_000


class PackageRefused(ValueError):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class Export:
    asset_id: str
    files: dict[str, bytes]
    artifacts: dict[str, dict[str, Any]]
    approval_state: str
    consistent: bool


def _mime(path: str) -> str:
    return {"svg": "image/svg+xml", "png": "image/png", "json": "application/json", "md": "text/markdown"}.get(
        path.rsplit(".", 1)[-1], "text/plain")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _doc(e: Export, stage: str) -> dict[str, Any]:
    return json.loads(e.files[stage])


def refusals(e: Export) -> list[str]:
    """Why this construction may not be exported yet."""
    missing = [EXPORT_FILES[s] for s in EXPORT_FILES if s not in e.files]
    if missing:
        return [f"{e.asset_id}: MISSING {name}" for name in missing]
    found = [f"{e.asset_id}: BYTES_CHANGED {EXPORT_FILES[s]}" for s, a in e.artifacts.items() if a["content_hash"] != _sha(e.files[s])]
    found += [f"{e.asset_id}: {a['status'].upper()} {EXPORT_FILES[s]}" for s, a in e.artifacts.items()
              if a["status"].lower() in {"invalidated", "review_required", "archived", "rejected"}]
    receipt, evaluation = _doc(e, "rebuild"), _doc(e, "evaluation")
    if not e.consistent:
        found.append(f"{e.asset_id}: STALE_STAGES")
    if not evaluation.get("passed"):
        found.append(f"{e.asset_id}: PROVISIONAL the evaluation has not passed")
    if receipt["status"] != "VERIFIED" or receipt["svg_sha256"] != _sha(e.files["svg"]):
        found.append(f"{e.asset_id}: NOT_RECONSTRUCTED the current version has no verified reconstruction")
    return found


def _entry(project_id: str, e: Export, stage: str) -> dict[str, Any]:
    recipe, mapping, provenance = _doc(e, "recipe"), _doc(e, "mapping"), _doc(e, "provenance")
    a, data = e.artifacts[stage], e.files[stage]
    return {"path": f"{e.asset_id}/{EXPORT_FILES[stage]}", "sha256": _sha(data), "bytes": len(data), "mime_type": _mime(EXPORT_FILES[stage]),
            "project_id": project_id, "artifact_id": a["artifact_id"], "version_ref": a["version"], "lifecycle_status": a["status"],
            "approval_state": e.approval_state, "prompt_ref": mapping["expanded"]["prompt_hash"],
            "requirement_refs": [r["requirement_id"] for r in mapping["requirements"]],
            "input_refs": sorted(v["artifact_id"] for k, v in e.artifacts.items() if k in {"intent", "brand", "references"}),
            "operator_versions": recipe["construction"]["operator_sequence"], "parameter_hash": provenance["construction"]["construction_hash"],
            "receipt": f"{e.asset_id}/{EXPORT_FILES['rebuild']}", "validation_refs": [f"{e.asset_id}/{EXPORT_FILES['evaluation']}"],
            "rights_status": "ORIGINAL_NO_REFERENCES" if not provenance["references"] else "ORIGINAL_REFERENCES_NOT_INCLUDED"}


def _generated(e: Export) -> dict[str, bytes]:
    mapping = _doc(e, "mapping")
    grammar = style_grammar(ConstructionRecipe.model_validate(_doc(e, "recipe")))
    capsule, grammar_text = (json.dumps(d, indent=2, sort_keys=True, ensure_ascii=False) + "\n" for d in (_doc(e, "rebuild")["capsule"], grammar))
    texts = (mapping["expanded"]["prompt"], mapping["compact_prompt"], capsule, grammar_text)
    return {f"{e.asset_id}/{name}": text.encode() for name, text in zip(GENERATED, texts)}


def build(project_id: str, exports: list[Export], comparisons: dict[str, dict]) -> tuple[bytes, dict[str, Any]]:
    """The archive and its verification. Nothing is returned unless the finished archive passes ``verify``."""
    reasons = [r for e in exports for r in refusals(e)]
    if reasons:
        raise PackageRefused(reasons)
    files = {f"{e.asset_id}/{EXPORT_FILES[s]}": data for e in exports for s, data in e.files.items()}
    entries = [_entry(project_id, e, s) for e in exports for s in e.files]
    derived = {k: v for e in exports for k, v in _generated(e).items()}
    derived |= {f"comparison/{k}.json": (json.dumps(v, indent=2, sort_keys=True) + "\n").encode() for k, v in comparisons.items()}
    entries += [{"path": p, "sha256": _sha(d), "bytes": len(d), "mime_type": _mime(p), "project_id": project_id,
                 "derived_from": "stored artifacts in this package"} for p, d in derived.items()]
    manifest = {"format": PACKAGE_FORMAT, "project_id": project_id, "assets": [e.asset_id for e in exports],
                "external_effects": "none", "files": sorted(entries, key=lambda x: x["path"])}
    data = build_zip([*files.items(), *derived.items(), (MANIFEST, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())])
    problems = verify(data, project_id=project_id)
    if problems:
        raise PackageRefused(problems)
    return data, {"sha256": _sha(data), "files": len(entries) + 1, "bytes": len(data), "assets": manifest["assets"]}


# ------------------------------------------------------------------ verify a finished archive


def _content_problem(path: str, data: bytes) -> str | None:
    if suspected_secret(data, _mime(path)):
        return "SUSPECTED_SECRET"
    if path.endswith(".svg"):
        checks = svg.validate(data.decode("utf-8", errors="replace"), profile=OutputProfile.NATIVE_EDITABLE_VECTOR, max_bytes=MAX_SVG)
        return None if all(c.result == Result.PASS for c in checks) else "UNSAFE_SVG"
    try:
        if path.endswith(".png"):
            png.decode(data)
        elif path.endswith(".json"):
            json.loads(data)
    except (png.PngError, ValueError):
        return "UNREADABLE"
    return None


def verify(data: bytes, *, project_id: str | None = None) -> list[str]:
    """Problems with a package, read only from its bytes. An empty list means complete, intact and safe to unpack."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            contents, unsafe = _read_members(archive)
        manifest = json.loads(contents.pop(MANIFEST))
        listed = {f["path"]: f for f in manifest["files"]}
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        return [f"UNREADABLE_PACKAGE {type(exc).__name__}"]
    problems = [f"{p.code} {p.path}" for p in unsafe]
    if manifest.get("format") != PACKAGE_FORMAT:
        problems.append("UNKNOWN_FORMAT")
    required = {f"{a}/{n}" for a in manifest["assets"] for n in (*EXPORT_FILES.values(), *GENERATED)}
    problems += [f"MISSING {p}" for p in sorted((required | set(listed)) - set(contents))]
    problems += [f"NOT_LISTED {p}" for p in sorted((set(contents) | required) - set(listed))]
    owner = project_id or manifest["project_id"]
    problems += [f"OTHER_PROJECT {p}" for p, f in listed.items() if f["project_id"] != owner]
    for path in sorted(set(contents) & set(listed)):
        fault = "HASH_MISMATCH" if _sha(contents[path]) != listed[path]["sha256"] else _content_problem(path, contents[path])
        problems += [f"{fault} {path}"] if fault else []
    return problems


__all__ = ["EXPORT_FILES", "Export", "GENERATED", "MANDATORY_STAGES", "MANIFEST", "PackageRefused", "build", "refusals", "verify"]
