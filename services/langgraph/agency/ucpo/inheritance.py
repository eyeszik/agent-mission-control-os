"""Do the stored website, its application and the brand's media still follow the approved genome? Read-only (A08).

The expected look and words are derived again from the approved brand; nothing the site says about itself is trusted.
Media is measured by the existing brand drift scan (``vnexus.intelligence_service.scan``), not by a second checker.
This is evidence for a person. It approves nothing, repairs nothing and does not replace the release proof.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from services.langgraph.agency.execution_fabric.verifiers import colors_in
from services.langgraph.agency.project_os.storage import StorageAdapter
from services.langgraph.security.auth import Principal

from . import brand_web, service
from .brand_web_contracts import BrandWebsiteMapping
from .palette import Palette
from .requirements import compile_requirements
from .semantic import evaluate
from .source import MARK_PATH, BrandMark

CSS_PATH = "app/globals.css"
_NOT_WORDS = {"IMAGE_RIGHTS", "PSEM_COLOUR", "BRAND_MARK"}
_CODE = re.compile(r"[A-Z][A-Z0-9_]{3,63}(?=:|$)")
_COLOUR_FUNCTION = re.compile(r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix)\(", re.IGNORECASE)


@dataclass(frozen=True)
class Approved:
    brief: Any
    palette: Palette
    typefaces: dict[str, str]
    mark: Optional[BrandMark]


def approved(principal: Principal, project_id: str, brand_id: str, mapping: dict[str, Any]) -> Approved:
    resolution, layers = brand_web.current_brand(principal, project_id, brand_id)
    brief, _, _ = brand_web.map_brief(resolution.values, BrandWebsiteMapping.model_validate(mapping))
    look = brand_web.brand_look(principal, project_id, resolution, brief, layers, set())
    faces = {css: resolution.values.get(f"visual.typography.{role}") for css, role in (("display", "display"), ("text", "body"))}
    return Approved(brief, look["palette"], {k: v for k, v in faces.items() if isinstance(v, str)}, look["mark"])


def _check(surface: str, check: str, passed: Optional[bool], detail: str) -> dict[str, str]:
    return {"surface": surface, "check": check, "detail": detail,
            "result": "NOT_RUN" if passed is None else ("PASS" if passed else "FAIL")}


def _words(stages: dict[str, Any], expected: Approved) -> list[dict[str, str]]:
    """Every sentence the approved brand maps to this site, looked up in the stored source."""
    package = compile_requirements(expected.brief, project_ref=stages["requirements"].project_ref, palette=expected.palette,
                                   mark_sha256=expected.mark.sha256 if expected.mark else None)
    _, verdicts = evaluate(package, arch=stages["architecture"], ir=stages["ir"], files=stages["files"], manifest=stages["manifest"])
    app = expected.brief.application
    lost: dict[str, list[str]] = {"website": [], "application": []} if app else {"website": []}
    for r in package.requirements:
        if "source" in r.stages and r.kind not in _NOT_WORDS and verdicts["source"][r.req_id][0] != "PASS":
            lost["application" if app and r.subject.get("page") == app.slug else "website"].append(r.req_id)
    return [_check(surface, "words", not ids, f"differs from the approved copy: {', '.join(ids[:5])}" if ids else "every approved text is there")
            for surface, ids in lost.items()]


def _colours(surface: str, texts: list[str], palette: Palette) -> dict[str, str]:
    allowed = {c.lower() for c in palette.colours.values()}
    stray = sorted({c for t in texts for c in colors_in(t)} - allowed)
    functions = any(_COLOUR_FUNCTION.search(t) for t in texts)
    return _check(surface, "colours", not stray and not functions,
                  f"not in the approved palette: {', '.join(stray) or 'a colour function'}" if stray or functions else "only approved colours")


def _typefaces(css: str, expected: Approved) -> dict[str, str]:
    used = dict(re.findall(r'--amc-font-(display|text):\s*"?([^",;]+)', css))
    wrong = [f"{k}: {used.get(k)}" for k, v in expected.typefaces.items() if used.get(k) != v]
    return _check("website", "typefaces", not wrong if expected.typefaces else None,
                  "; ".join(wrong) or ("approved typefaces" if expected.typefaces else "the brand names no typefaces"))


def _reason(exc: ValueError) -> str:
    """The refusal's own code. The message can quote input or paths, so it never reaches the response."""
    code = _CODE.match(str(exc))
    return code.group(0) if code else "BRAND_NOT_USABLE"


def site_checks(stages: dict[str, Any], expected: Approved) -> list[dict[str, str]]:
    files = {k: v.decode("utf-8", errors="replace") for k, v in stages["files"].items()}
    app_files = [v for k, v in files.items() if k.startswith(("components/App", "content/app-", "lib/app-", "lib/repository"))]
    svgs = [v for k, v in files.items() if k.endswith(".svg") and k != MARK_PATH]
    out = _words(stages, expected) + [_colours("website", [files[CSS_PATH], *svgs], expected.palette), _typefaces(files[CSS_PATH], expected)]
    if expected.mark or MARK_PATH in files:
        same = bool(expected.mark) and files.get(MARK_PATH) == expected.mark.svg
        out.append(_check("website", "mark", same, "the approved mark" if same else "the stored mark is not the approved one"))
    if expected.brief.application:
        out.append(_colours("application", app_files, expected.palette) if app_files
                   else _check("application", "colours", False, "the application is not in the stored source"))
    return out


def _media(principal: Principal, project_id: str, brand_id: str) -> dict[str, str]:
    from services.langgraph.agency.vnexus.genome import Scope
    from services.langgraph.agency.vnexus.intelligence_service import scan

    try:
        result = scan(principal, brand_id, scope=Scope.PROJECT, scope_ref=project_id)
    except PermissionError:
        return _check("media", "drift_scan", None, "not checked: reading all of a brand's media needs tenant-wide project access")
    if not result["outputs_scanned"]:
        return _check("media", "drift_scan", None, "no media has been produced for this brand")
    problems = [f for f in result["findings"] if f["severity"] != "INFO"]
    codes = sorted({f["code"] for f in problems})
    return _check("media", "drift_scan", not problems, f"{result['outputs_scanned']} outputs scanned; {', '.join(codes) or 'no drift'}")


def inheritance_report(principal: Principal, project_id: str, site_id: str, adapter: StorageAdapter) -> dict[str, Any]:
    stages = service.load_stages(project_id, site_id, adapter)
    handoff = brand_web.handoff_head(project_id, site_id, adapter)
    base = {"site_id": site_id, "project_id": project_id, "external_effects": "none"}
    if handoff is None:
        return {**base, "brand_id": None, "status": "NOT_BRAND_BOUND", "checks": []}
    body = handoff[0]
    stale = brand_web.freshness(principal, project_id, site_id, adapter)
    checks = [_check("website", "current_brand", not stale, "; ".join(stale) or "made from the brand version that is approved now")]
    try:
        checks += site_checks(stages, approved(principal, project_id, body["brand_id"], body["mapping"]))
    except ValueError as exc:                       # the current brand no longer supports this site; say why, claim nothing
        checks.append(_check("website", "words", None, f"not checked: {_reason(exc)}"))
    checks.append(_media(principal, project_id, body["brand_id"]))
    results = {c["result"] for c in checks}
    status = "DRIFTED" if "FAIL" in results else ("INCOMPLETE" if "NOT_RUN" in results else "CONSISTENT")
    return {**base, "brand_id": body["brand_id"], "status": status, "checks": checks}


__all__ = ["Approved", "approved", "inheritance_report", "site_checks"]
