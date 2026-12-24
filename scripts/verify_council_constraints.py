#!/usr/bin/env python3
"""Offline coherence gate for services/langgraph/constraints-council.txt.

Every exact pin in the constraints file must satisfy every requirement that the
other pinned packages (and amc-langgraph's own dev+council extras) place on it.
Requirements come from a committed snapshot of each pinned package's
Requires-Dist (constraints-council.requires.json), so the check needs no
network and no council install: it runs in seconds, where a pip resolve of the
council extra needs the network and only reports the first conflict it meets.

Pipeline: ingest -> graph -> reason -> mutate (opt-in) -> validate -> compile.

  python scripts/verify_council_constraints.py            # check (exit 0/1/2)
  python scripts/verify_council_constraints.py --json     # machine-readable report
  python scripts/verify_council_constraints.py --apply    # restore known-good pins
  python scripts/verify_council_constraints.py --regenerate  # rewrite the snapshot
                                                         # from the active venv

Exit codes: 0 coherent, 1 conflicts found (under --strict also stale entries or
unresolved pins), 2 inputs unusable (missing or malformed file, or an
incomplete install under --regenerate). Fail closed: an unreadable
input is never a pass.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import Marker, default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
CONSTRAINTS = ROOT / "services/langgraph/constraints-council.txt"
SNAPSHOT = ROOT / "services/langgraph/constraints-council.requires.json"
PYPROJECT = ROOT / "services/langgraph/pyproject.toml"
ROOT_EXTRAS = ("dev", "council")
SCHEMA = "amc-council-requires/v1"
ROOT_NAME = "amc-langgraph"


class InputError(Exception):
    """An input file is missing or malformed; the gate cannot decide."""


@dataclass(frozen=True)
class Conflict:
    source: str
    source_version: str
    target: str
    pinned: str
    specifier: str
    known_good: str | None
    introduced_by: str | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class Report:
    conflicts: list[Conflict] = field(default_factory=list)
    stale: dict[str, tuple[str, str]] = field(default_factory=dict)
    unpinned: set[tuple[str, str]] = field(default_factory=set)
    edges_checked: int = 0
    applied: dict[str, tuple[str, str]] = field(default_factory=dict)
    unresolved: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------- ingest ---

def read_pins(path: Path) -> dict[str, str]:
    """Parse `name==version` lines; anything else (ranges, URLs) is refused."""
    if not path.is_file():
        raise InputError(f"constraints file not found: {path}")
    pins: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, sep, version = line.partition("==")
        if not sep or not name.strip() or not _is_version(version.strip()):
            raise InputError(f"{path.name}:{lineno}: not an exact pin: {raw!r}")
        key = canonicalize_name(name.strip())
        if key in pins:
            raise InputError(f"{path.name}:{lineno}: duplicate pin for {key}")
        pins[key] = version.strip()
    return pins


def _is_version(text: str) -> bool:
    try:
        Version(text)
    except InvalidVersion:
        return False
    return True


def read_snapshot(path: Path) -> dict:
    if not path.is_file():
        raise InputError(f"requires snapshot not found: {path} (run --regenerate)")
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise InputError(f"{path.name}: invalid JSON: {exc}") from exc
    if data.get("schema") != SCHEMA or not isinstance(data.get("packages"), dict):
        raise InputError(f"{path.name}: expected schema {SCHEMA!r} with a packages map")
    if not isinstance(data.get("environment"), dict):
        raise InputError(f"{path.name}: missing marker environment")
    return data


def read_root_requirements(path: Path, extras: tuple[str, ...]) -> list[str]:
    """amc-langgraph's base dependencies plus the requested extras."""
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ModuleNotFoundError as exc:
            raise InputError("reading pyproject.toml needs Python 3.11+ or tomli") from exc
    project = tomllib.loads(path.read_text()).get("project", {})
    optional = project.get("optional-dependencies", {})
    missing = [e for e in extras if e not in optional]
    if missing:
        raise InputError(f"pyproject.toml has no extra(s): {', '.join(missing)}")
    return list(project.get("dependencies", [])) + [r for e in extras for r in optional[e]]


# ----------------------------------------------------------------- graph ---

def parse_requirements(lines: list[str], owner: str) -> list[Requirement]:
    out = []
    for text in lines:
        try:
            out.append(Requirement(text))
        except InvalidRequirement as exc:
            raise InputError(f"unparsable requirement of {owner}: {text!r} ({exc})") from exc
    return out


def marker_active(marker: Marker | None, env: dict, extras: set[str]) -> bool:
    """A requirement applies when its marker holds for the base install or any active extra."""
    if marker is None:
        return True
    return any(marker.evaluate({**env, "extra": extra}) for extra in ({""} | extras))


def build_graph(snapshot: dict, roots: list[str]) -> dict[str, tuple[str, list[Requirement]]]:
    """Map package -> (recorded version, requirements). The root is amc-langgraph."""
    graph = {ROOT_NAME: ("local", parse_requirements(roots, ROOT_NAME))}
    for name, entry in snapshot["packages"].items():
        graph[canonicalize_name(name)] = (entry["version"], parse_requirements(entry["requires"], name))
    return graph


def active_extras(graph: dict, env: dict) -> dict[str, set[str]]:
    """Fixpoint: which extras of each package are pulled in, starting from the root."""
    extras: dict[str, set[str]] = {name: set() for name in graph}
    changed = True
    while changed:
        changed = False
        for source, (_, reqs) in graph.items():
            for req in reqs:
                target = canonicalize_name(req.name)
                if not req.extras or target not in extras:
                    continue
                if not marker_active(req.marker, env, extras[source]):
                    continue
                if not req.extras <= extras[target]:
                    extras[target] |= set(req.extras)
                    changed = True
    return extras


# ---------------------------------------------------------------- reason ---

def find_conflicts(graph: dict, pins: dict[str, str], env: dict, report: Report) -> None:
    extras = active_extras(graph, env)
    for source, (version, reqs) in sorted(graph.items()):
        for req in reqs:
            if not marker_active(req.marker, env, extras.get(source, set())):
                continue
            target = canonicalize_name(req.name)
            if target not in pins:
                report.unpinned.add((source, target))
                continue
            report.edges_checked += 1
            if not req.specifier.contains(pins[target], prereleases=True):
                report.conflicts.append(_conflict(source, version, target, req, pins, graph))


def _conflict(source, version, target, req, pins, graph) -> Conflict:
    recorded = graph.get(target, (None,))[0]
    good = recorded if recorded and req.specifier.contains(recorded, prereleases=True) else None
    return Conflict(source, version, target, pins[target], str(req.specifier), good)


def find_stale(snapshot: dict, pins: dict[str, str], report: Report) -> list[str]:
    """Compare snapshot coverage with the pins; returns coverage errors (fail closed)."""
    recorded = {canonicalize_name(k): v["version"] for k, v in snapshot["packages"].items()}
    unresolved = {canonicalize_name(k): v for k, v in snapshot.get("unresolved", {}).items()}
    covered = set(recorded) | set(unresolved)
    errors = [f"pinned but absent from snapshot: {n}" for n in sorted(set(pins) - covered)]
    errors += [f"in snapshot but not pinned: {n}" for n in sorted(covered - set(pins))]
    report.unresolved = {n: pins[n] for n in sorted(set(unresolved) & set(pins))}
    for name in sorted(set(pins) & set(recorded)):
        if recorded[name] != pins[name]:
            report.stale[name] = (recorded[name], pins[name])
    return errors


def blame(conflicts: list[Conflict], path: Path) -> list[Conflict]:
    """Best effort: name the newest commit whose version of the file adds the offending pin.

    `git log -G` also matches the commit that removed a line, so each candidate
    is confirmed by reading the file as that commit left it.
    """
    return [Conflict(**{**c.as_dict(), "introduced_by": _introducing_commit(c, path)})
            for c in conflicts]


def _git(*args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def _introducing_commit(c: Conflict, path: Path) -> str | None:
    try:
        rel = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:  # a file outside the repository has no history
        return None
    pin = re.compile(rf"^{re.escape(c.target)}=={re.escape(c.pinned)}\s*$", re.I | re.M)
    for line in _git("log", "-20", "--format=%h %s", "-G", pin.pattern, "--", rel).splitlines():
        sha = line.split(" ", 1)[0]
        if pin.search(_git("show", f"{sha}:{rel}")):
            return line
    return None


# ---------------------------------------------------------------- mutate ---

def apply_known_good(conflicts: list[Conflict], path: Path, report: Report) -> None:
    """Rewrite each conflicting pin to the snapshot's known-good version when one exists."""
    fixes = {c.target: c for c in conflicts if c.known_good}
    lines = path.read_text().splitlines(keepends=True)
    for i, raw in enumerate(lines):
        name, sep, _ = raw.split("#", 1)[0].strip().partition("==")
        fix = fixes.get(canonicalize_name(name)) if sep else None
        if fix:
            lines[i] = f"{name.strip()}=={fix.known_good}\n"
            report.applied[fix.target] = (fix.pinned, fix.known_good)
    path.write_text("".join(lines))


def required_but_missing(packages: dict, unresolved: dict[str, str], roots: list[str]) -> list[str]:
    """Pins absent from this environment although the root or an installed package requires them."""
    graph, env = build_graph({"packages": packages}, roots), default_environment()
    extras = active_extras(graph, env)
    missing = {canonicalize_name(name) for name in unresolved}
    found = {}
    for source, (_, reqs) in sorted(graph.items()):
        for req in reqs:
            target = canonicalize_name(req.name)
            if target in missing and marker_active(req.marker, env, extras[source]):
                found.setdefault(target, f"{target}: not installed, required by {source}")
    return [found[name] for name in sorted(found)]


def regenerate(pins: dict[str, str], path: Path, roots: list[str]) -> int:
    """Record Requires-Dist of every pinned package installed in the active environment.

    A pin that the council install does not resolve (nothing requires it) is kept
    under `unresolved`: it constrains nothing today, but it is still a pin.
    """
    from importlib import metadata

    packages, unresolved, errors = {}, {}, []
    for name, version in sorted(pins.items()):
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            unresolved[name] = version
            continue
        if dist.version != version:
            errors.append(f"{name}: installed {dist.version}, pinned {version}")
            continue
        packages[name] = {"version": version, "requires": sorted(dist.requires or [])}
    errors += required_but_missing(packages, unresolved, roots)
    if errors:
        print("cannot regenerate; reinstall the council extra with the constraints:", *errors, sep="\n  ")
        return 2
    _write_snapshot(packages, unresolved, path)
    print(f"wrote {path} ({len(packages)} resolved, {len(unresolved)} unresolved pins)")
    return 0


def _write_snapshot(packages: dict, unresolved: dict, path: Path) -> None:
    env = default_environment()
    data = {
        "schema": SCHEMA,
        "generated_by": "scripts/verify_council_constraints.py --regenerate",
        "environment": {k: env[k] for k in sorted(env)},
        "packages": packages,
        "unresolved": unresolved,
    }
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


# --------------------------------------------------------------- compile ---

def failed(report: Report, strict: bool) -> bool:
    return bool(report.conflicts or (strict and (report.stale or report.unresolved)))


def render_text(report: Report, strict: bool) -> str:
    out = [f"council constraints: {report.edges_checked} pinned edges checked"]
    for c in report.conflicts:
        fix = f"; known-good {c.target}=={c.known_good}" if c.known_good else ""
        who = f"; pin introduced by {c.introduced_by}" if c.introduced_by else ""
        out.append(f"CONFLICT {c.source} {c.source_version} requires {c.target}{c.specifier}, "
                   f"pinned {c.target}=={c.pinned}{fix}{who}")
    for name, (was, now) in sorted(report.applied.items()):
        out.append(f"APPLIED {name}: {was} -> {now}")
    label = "STALE" if strict else "note"
    for name, (rec, pin) in sorted(report.stale.items()):
        out.append(f"{label} {name}: requires recorded at {rec}, pinned {pin}; its own "
                   "requirements are not verified until --regenerate")
    if report.unresolved:
        out.append(f"note {len(report.unresolved)} pins are not resolved by the council install "
                   f"(nothing requires them): {', '.join(sorted(report.unresolved))}")
    out.append("result: " + ("FAIL" if failed(report, strict) else "PASS"))
    return "\n".join(out)


def render_json(report: Report, strict: bool) -> str:
    return json.dumps({
        "result": "FAIL" if failed(report, strict) else "PASS",
        "edges_checked": report.edges_checked,
        "conflicts": [c.as_dict() for c in report.conflicts],
        "stale": {k: {"recorded": a, "pinned": b} for k, (a, b) in sorted(report.stale.items())},
        "applied": {k: {"from": a, "to": b} for k, (a, b) in sorted(report.applied.items())},
        "unpinned_edges": len(report.unpinned),
        "unresolved_pins": report.unresolved,
    }, indent=2)


# ------------------------------------------------------------------ main ---

def run_check(args: argparse.Namespace) -> int:
    pins = read_pins(args.constraints)
    snapshot = read_snapshot(args.snapshot)
    report = Report()
    schema_errors = find_stale(snapshot, pins, report)
    if schema_errors:
        print("snapshot does not cover the pins (run --regenerate):", *schema_errors, sep="\n  ")
        return 2
    graph = build_graph(snapshot, read_root_requirements(args.pyproject, ROOT_EXTRAS))
    find_conflicts(graph, pins, snapshot["environment"], report)
    report.conflicts = blame(report.conflicts, args.constraints) if args.blame else report.conflicts
    if args.apply and report.conflicts:
        apply_known_good(report.conflicts, args.constraints, report)
    print(render_json(report, args.strict) if args.json else render_text(report, args.strict))
    return 1 if failed(report, args.strict) else 0


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--constraints", type=Path, default=CONSTRAINTS)
    p.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    p.add_argument("--pyproject", type=Path, default=PYPROJECT)
    p.add_argument("--json", action="store_true", help="print a JSON report")
    p.add_argument("--strict", action="store_true", help="a stale entry or unresolved pin fails the gate")
    p.add_argument("--no-blame", dest="blame", action="store_false", help="skip git attribution")
    p.add_argument("--apply", action="store_true", help="restore known-good pins in place")
    p.add_argument("--regenerate", action="store_true", help="rewrite the snapshot from this venv")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.regenerate:
            roots = read_root_requirements(args.pyproject, ROOT_EXTRAS)
            return regenerate(read_pins(args.constraints), args.snapshot, roots)
        return run_check(args)
    except InputError as exc:
        print(f"council constraints: cannot decide: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
