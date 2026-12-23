"""Browser verification of a built export, in the sandbox, with real Chromium.

``qa_runner.cjs`` does the browser work (route-fulfilled pages, axe-core, keyboard, reflow,
zoom, reduced motion, screenshots); this module turns its raw observations into typed
``CheckResult``s. Nothing is assumed: a check the runner did not produce is ``NOT_RUN``,
and a runner failure is ``BLOCKED``, never ``PASS``. Automated checks do not certify WCAG
conformance; the verification says so.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Sequence

from services.langgraph.agency.foundry import psem

from .build import output_digest
from .contracts import BrowserVerification, CheckResult
from .palette import Palette, legal
from .sandbox import WEB_NODE_MODULES, Isolation, probe_isolation, wrap

RUNNER = Path(__file__).with_name("qa_runner.cjs")
VIEWPORTS = (320, 768, 1280)
RUNNER_TIMEOUT_S = 300
_HEX = {v.lower(): k for k, v in psem.PALETTE.items()}


def _browser_cache() -> Optional[str]:
    """Where Playwright's Chromium lives. The sandbox scrubs ``HOME``, so the default per-user cache
    that ``playwright install`` writes to must be passed explicitly or the runner cannot find it."""
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured:
        return configured
    if Path("/opt/pw-browsers").is_dir():
        return "/opt/pw-browsers"
    default = os.path.expanduser("~/.cache/ms-playwright")
    return default if os.path.isdir(default) else None


def _playwright_paths() -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return the module root, browser cache and exact package the runner must load."""
    for package in ("@playwright/test", "playwright"):
        for candidate in (Path("/opt/node-tools/node_modules"), WEB_NODE_MODULES):
            module = candidate / package
            if (module / "package.json").is_file():
                return str(candidate), _browser_cache(), str(module)
    return None, None, None


def axe_path() -> Optional[Path]:
    pkg = WEB_NODE_MODULES / "@axe-core" / "playwright"
    if not pkg.exists():
        return None
    candidate = pkg.resolve().parent.parent / "axe-core" / "axe.min.js"
    return candidate if candidate.is_file() else None


def _hex(css: str) -> Optional[str]:
    m = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)", css.strip())
    if not m or (m.group(4) is not None and float(m.group(4)) < 1):
        return None
    return "#" + "".join(f"{int(m.group(i)):02x}" for i in (1, 2, 3))


def _use(kind: str, size: str, weight: str) -> str:
    if kind == "graphic":
        return "graphic"
    return "large_text" if float(size) >= 24 or (float(size) >= 18.66 and int(weight) >= 700) else "text"


def _brand_findings(colours: list[str], palette: Palette) -> list[str]:
    """Rendered colours outside the approved brand palette, or pairings below their WCAG floor."""
    slots = {value: slot for slot, value in palette.colours.items()}
    out = set()
    for row in colours:
        kind, fg_css, bg_css, size, weight = row.split("|")
        fg, bg = slots.get(_hex(fg_css) or ""), slots.get(_hex(bg_css) or "")
        if not fg or not bg:
            out.add(f"non-brand colour {fg_css} on {bg_css}")
        elif not legal(palette, fg, bg, _use(kind, size, weight)):
            out.add(f"{palette.colours[fg]} on {palette.colours[bg]} is too low for {_use(kind, size, weight)}")
    return sorted(out)


def colour_findings(colours: list[str], palette: Optional[Palette] = None) -> list[str]:
    """Rendered colours that are not PSEM colours, or PSEM pairings PSEM forbids for their use. A brand palette is
    judged by its own approved values."""
    if palette is not None and palette.brand:
        return _brand_findings(colours, palette)
    out = []
    for row in colours:
        use, fg_css, bg_css, size, weight = row.split("|")
        fg, bg = _hex(fg_css), _hex(bg_css)
        fg_name, bg_name = _HEX.get(fg or ""), _HEX.get(bg or "")
        if not fg_name or not bg_name:
            out.append(f"non-PSEM colour {fg_css} on {bg_css}")
            continue
        if fg_name == bg_name:
            out.append(f"{fg_name} on itself")
            continue
        try:
            psem.check_usage(fg_name, bg_name, _use(use, size, weight))  # type: ignore[arg-type]
        except psem.PsemUsageError as exc:
            out.append(str(exc))
    return sorted(set(out))


def _check(check: str, ok: Optional[bool], detail: str, refs: tuple[str, ...], route: Optional[str] = None,
           viewport: Optional[str] = None, evidence: Optional[str] = None) -> CheckResult:
    result = "NOT_RUN" if ok is None else ("PASS" if ok else "FAIL")
    return CheckResult(check=check, route=route, viewport=viewport, result=result, detail=detail[:600], req_refs=refs,
                       evidence_ref=evidence)


def _interaction_observation(value: object) -> tuple[Optional[bool], tuple[str, ...]]:
    """Interpret only complete runner records; missing/malformed observations are not passes."""
    if not isinstance(value, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("href"), str) or not item["href"]
        or not isinstance(item.get("ok"), bool) or not isinstance(item.get("req"), (str, type(None)))
        for item in value
    ):
        return None, ()
    return all(item["ok"] for item in value), tuple(item["req"] for item in value if item.get("req"))


def _image_checks(images: object, route: str, mark_sha256: Optional[str]) -> list[CheckResult]:
    """Every <img> decoded in the browser, and the approved master among them byte for byte."""
    observed = isinstance(images, list) and all(isinstance(i, dict) and isinstance(i.get("ok"), bool) for i in images)
    rows = images if observed else []
    broken = [i.get("src") for i in rows if not i["ok"]]
    out = [_check("images_loaded", not broken if observed else None, f"{len(rows)} images; not loaded: {broken}", (), route)]
    if mark_sha256:
        shown = any(i.get("req") == "req.brand.mark" and i["ok"] and i.get("sha256") == mark_sha256 for i in rows)
        out.append(_check("brand_mark", shown if observed else None, f"approved master sha256 {mark_sha256[:16]}",
                          ("req.brand.mark",), route))
    return out


def _journey_checks(journey: dict, observed: object, palette: Optional[Palette]) -> tuple[list[CheckResult], list[str]]:
    """One application journey the browser executed. A journey with no observation is NOT_RUN, never assumed."""
    route, req = journey["route"], journey["req"]
    row = next((r for r in observed if isinstance(r, dict) and r.get("id") == journey["id"]), None) if isinstance(observed, list) else None
    if row is None or not isinstance(row.get("ok"), bool):
        return [_check("app_journey", None, f"{journey['id']}: the runner produced no observation", (req,), route)], []
    out = [_check("app_journey", row["ok"], f"{journey['id']}: {row.get('detail') or str(row.get('steps')) + ' steps'}", (req,), route)]
    console, aborted = row.get("console"), row.get("aborted")
    out.append(_check("console_clean", None if console is None else not console, f"{journey['id']}: {json.dumps(console)[:500]}",
                      ("req.console.clean",), route))
    out.append(_check("no_external_requests", None if aborted is None else not aborted, f"{journey['id']}: {json.dumps(aborted)[:500]}",
                      ("req.network.none",), route))
    for audit in row.get("audits") or []:
        state = f"{journey['id']}/{audit.get('state')}"
        bad = colour_findings(audit["colours"], palette)
        out += [_check("app_state_axe", not audit["violations"], f"{state}: {json.dumps(audit['violations'])[:500]}", ("req.a11y.automated",), route),
                _check("app_state_reflow", not audit["overflow"]["overflow"], f"{state}: {json.dumps(audit['overflow'])}",
                       ("req.responsive.reflow",), route, "320x900"),
                _check("app_state_colours", not bad, f"{state}: {'; '.join(bad) or 'all legal'}", ("req.psem.colour",), route)]
    return out, list(aborted or [])


def interpret(raw: dict, routes: list[str], shot_hashes: dict[str, str], *, palette: Optional[Palette] = None,
              mark_sha256: Optional[str] = None, journeys: Sequence[dict] = ()) -> tuple[list[CheckResult], dict, tuple[str, ...]]:
    checks: list[CheckResult] = []
    evidence: dict[str, dict[str, list[str]]] = {}
    aborted: list[str] = []
    for route in routes:
        r = raw.get("routes", {}).get(route)
        if r is None:
            checks.append(_check("route_rendered", None, "runner produced no observation", (), route))
            continue
        dom = r.get("dom") or {}
        evidence[route] = {**dom.get("evidence", {}), "__title__": [dom.get("title", "")], "__lang__": [dom.get("lang", "")],
                           "__text__": [dom.get("text", "")]}
        checks.append(_check("http_status", r.get("status") == 200, f"status {r.get('status')}", (), route))
        violations = (r.get("axe") or {}).get("violations")
        checks.append(_check("axe", None if violations is None else not violations,
                             json.dumps(violations or [])[:600] or "no violations", ("req.a11y.automated",), route,
                             evidence=f"axe-core {(r.get('axe') or {}).get('version', '?')}"))
        heads = dom.get("headings") or []
        skips = [b for a, b in zip(heads, heads[1:]) if b > a + 1]
        checks.append(_check("headings", heads.count(1) == 1 and not skips and bool(heads) and heads[0] == 1,
                             f"levels {heads}", ("req.a11y.automated",), route))
        lm = dom.get("landmarks") or {}
        checks.append(_check("landmarks", all(lm.get(k, 0) >= 1 for k in ("banner", "navigation", "main", "contentinfo"))
                             and dom.get("unnamedNav", 1) == 0, json.dumps(lm), ("req.a11y.automated",), route))
        ctas = r.get("cta_interactions")
        cta_ok, cta_refs = _interaction_observation(ctas)
        if isinstance(ctas, list) and not ctas:
            # A page can legitimately have no CTA. Record discovery, not a
            # fictitious click; semantic coverage still requires click evidence
            # for every CTA that the brief actually declares on this route.
            checks.append(_check("cta_discovery", True, "zero CTA links observed; no clicks performed", (), route))
        else:
            checks.append(_check("cta_navigation", cta_ok, json.dumps(ctas), cta_refs, route))
        if route == "/":
            nav = r.get("nav_interactions")
            nav_ok, nav_refs = _interaction_observation(nav)
            if isinstance(nav, list) and not nav:
                nav_ok = False  # an empty primary navigation is a real failure
            checks.append(_check("nav_navigation", nav_ok, json.dumps(nav), nav_refs, route))
        for vp in VIEWPORTS:
            o = (r.get("viewports") or {}).get(str(vp))
            checks.append(_check("reflow", None if o is None else not o["overflow"], json.dumps(o), ("req.responsive.reflow",),
                                 route, f"{vp}x900", shot_hashes.get(f"{route}@{vp}")))
        for name, key in (("text_zoom_200", "zoom_text_200"), ("page_zoom_200", "zoom_page_200")):
            o = r.get(key)
            checks.append(_check(name, None if o is None else not o["overflow"], json.dumps(o), ("req.text.zoom",), route))
        rm, dm = r.get("reduced_motion"), r.get("default_motion")
        checks.append(_check("reduced_motion", None if rm is None else (rm["animations"] == 0 and rm["slowCount"] == 0
                                                                          and rm["scrollBehavior"] == "auto"),
                             f"reduce={json.dumps(rm)}; default={json.dumps(dm)}", ("req.motion.reduced",), route))
        stops = r.get("keyboard")
        ok = None if stops is None else bool(stops) and "skip" in stops[0]["cls"] and all(s["outline"] or s["shadow"] for s in stops)
        checks.append(_check("keyboard_focus", ok, f"{len(stops or [])} stops; first={stops[0] if stops else None}",
                             ("req.keyboard.focus",), route))
        console = r.get("console")
        requests = r.get("aborted")
        console_observed = isinstance(console, list) and all(isinstance(item, str) for item in console)
        requests_observed = isinstance(requests, list) and all(isinstance(item, str) for item in requests)
        checks.append(_check("console_clean", not console if console_observed else None,
                             json.dumps(console)[:600], ("req.console.clean",), route))
        checks.append(_check("no_external_requests", not requests if requests_observed else None,
                             json.dumps(requests)[:600], ("req.network.none",), route))
        if requests_observed:
            aborted += requests
        checks += _image_checks(r.get("images"), route, mark_sha256)
        found = colour_findings(dom.get("colours") or [], palette)
        checks.append(_check("psem_colours", None if not dom.get("colours") else not found,
                             "; ".join(found) or f"{len(dom.get('colours') or [])} pairings, all legal",
                             ("req.psem.colour",), route))
    for journey in journeys:
        found, blocked = _journey_checks(journey, raw.get("journeys"), palette)
        checks += found
        aborted += blocked
    return checks, evidence, tuple(sorted(set(aborted)))


def verify_build(out_dir: Path, *, routes: list[str], expected_output_hash: str,
                 isolation: Optional[Isolation] = None, evidence_dir: Optional[Path] = None,
                 palette: Optional[Palette] = None, mark_sha256: Optional[str] = None,
                 journeys: Sequence[dict] = ()) -> BrowserVerification:
    actual = output_digest(out_dir)[0] if out_dir.is_dir() else None
    base = {"build_output_hash": actual, "browser": {}}
    if actual != expected_output_hash:
        return BrowserVerification(status="BLOCKED", checks=(CheckResult(
            check="build_identity", result="BLOCKED", detail="export bytes differ from the build being verified"),), dom_evidence={},
            **base)
    iso = isolation or probe_isolation()
    node_path, browsers, playwright_module = _playwright_paths()
    axe = axe_path()
    missing = [n for n, v in (("isolation", iso.available), ("playwright", node_path), ("axe-core", axe)) if not v]
    if missing:
        return BrowserVerification(status="BLOCKED", checks=(CheckResult(
            check="qa_prerequisites", result="BLOCKED", detail=f"unavailable: {missing}; {list(iso.reasons)}"),), dom_evidence={},
            **base)
    with tempfile.TemporaryDirectory(prefix="amc-ucpo-qa-") as tmp:
        work = Path(tmp)
        ev = evidence_dir or (work / "evidence")
        ev.mkdir(parents=True, exist_ok=True)
        cfg = {"out_dir": str(out_dir), "routes": routes, "viewports": list(VIEWPORTS), "axe_path": str(axe),
               "playwright_module": playwright_module,
               "evidence_dir": str(ev), "result_path": str(work / "result.json"),
               "journeys": list(journeys)}
        (work / "config.json").write_text(json.dumps(cfg))
        env = {"NODE_PATH": node_path}
        if browsers:
            env["PLAYWRIGHT_BROWSERS_PATH"] = browsers
        # The chroot exposes only these exact read-only inputs and the chosen evidence directory.
        readonly = [RUNNER, out_dir]
        if browsers:
            readonly.append(Path(browsers))
        if node_path and not Path(node_path).is_relative_to(WEB_NODE_MODULES):
            readonly.append(Path(node_path))
        argv = wrap([iso.node or "node", str(RUNNER), str(work / "config.json")], cwd=work, home=work, node=iso.node or "node",
                    timeout_s=RUNNER_TIMEOUT_S, extra_env=env, readonly_paths=tuple(readonly), writable_paths=(ev,))
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=RUNNER_TIMEOUT_S + 30)
            code, log = proc.returncode, proc.stdout + proc.stderr
        except subprocess.TimeoutExpired as exc:
            code, log = 124, str(exc)
        if code != 0 or not (work / "result.json").exists():
            return BrowserVerification(status="BLOCKED", checks=(CheckResult(
                check="qa_runner", result="BLOCKED", detail=f"exit {code}: {log[-500:]}"),), dom_evidence={}, **base)
        raw = json.loads((work / "result.json").read_text())
        shots = {k: hashlib.sha256(Path(v).read_bytes()).hexdigest() for k, v in raw.get("screenshots", {}).items()
                 if Path(v).is_file()}
    checks, evidence, aborted = interpret(raw, routes, shots, palette=palette, mark_sha256=mark_sha256, journeys=journeys)
    results = {c.result for c in checks}
    status = "FAILED" if "FAIL" in results else ("PASSED" if results == {"PASS"} else "BLOCKED")
    return BrowserVerification(status=status, build_output_hash=actual,
                               browser={**raw.get("browser", {}), "isolation": "user, mount, pid and network namespaces; minimal chroot; capabilities dropped; env -i",
                                        "origin": "http://amc-preview.invalid (route-fulfilled from the export)"},
                               checks=tuple(checks), dom_evidence=evidence, screenshots=shots, blocked_requests=aborted)


__all__ = ["RUNNER", "VIEWPORTS", "axe_path", "colour_findings", "interpret", "verify_build"]
