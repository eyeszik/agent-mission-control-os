#!/usr/bin/env python3
"""Deterministic, duration-balanced test sharding for CI, with a completeness proof.

  shard_tests.py --shards 2 --index 1          # print shard 1's test files (1-based)
  shard_tests.py --shards 2 --plan             # show every shard's load and file count
  shard_tests.py --update junit.xml [...]      # refresh .github/test-timings.json

Files are weighted by recorded seconds (.github/test-timings.json). A file with
no recorded timing is estimated from its AST test count times the median
seconds per test, so a new slow file is never treated as free. Assignment is
LPT greedy (heaviest file to the lightest shard), ordered by (-weight, path) so
the same inputs always give the same shards. Before printing anything the
script proves the shards partition the discovered files exactly: every file in
exactly one shard. A failed proof exits 2, so a shard can never silently drop
a test file.
"""
from __future__ import annotations

import argparse
import ast
import json
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = "services/langgraph/tests"
TIMINGS = ROOT / ".github/test-timings.json"
MIN_WEIGHT = 0.05  # seconds; keeps empty or skipped files from weighing nothing


def discover(tests_dir: str) -> list[str]:
    root = ROOT / tests_dir
    if not root.is_dir():
        raise SystemExit(f"shard_tests: no test directory {tests_dir}")
    return sorted(p.relative_to(ROOT).as_posix() for p in root.rglob("test_*.py"))


def count_tests(path: str) -> int:
    """Test functions and methods in a file, by AST (no import, no collection)."""
    tree = ast.parse((ROOT / path).read_text(), filename=path)
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)
    return max(1, sum(isinstance(n, funcs) and n.name.startswith("test") for n in ast.walk(tree)))


def load_timings(path: Path) -> dict[str, float]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text())
    return {k: float(v) for k, v in data.get("files", {}).items()}


def weights(files: list[str], timings: dict[str, float]) -> dict[str, float]:
    counts = {f: count_tests(f) for f in files}
    per_test = [timings[f] / counts[f] for f in files if f in timings]
    rate = statistics.median(per_test) if per_test else 1.0
    return {f: max(MIN_WEIGHT, timings.get(f, counts[f] * rate)) for f in files}


def partition(w: dict[str, float], shards: int) -> list[list[str]]:
    loads = [0.0] * shards
    out: list[list[str]] = [[] for _ in range(shards)]
    for f in sorted(w, key=lambda name: (-w[name], name)):
        i = min(range(shards), key=lambda k: (loads[k], k))
        out[i].append(f)
        loads[i] += w[f]
    return [sorted(s) for s in out]


def prove(files: list[str], shards: list[list[str]]) -> None:
    flat = [f for s in shards for f in s]
    dupes = sorted({f for f in flat if flat.count(f) > 1})
    missing = sorted(set(files) - set(flat))
    extra = sorted(set(flat) - set(files))
    empty = [i + 1 for i, s in enumerate(shards) if not s]
    if dupes or missing or extra or empty:
        print(f"shard_tests: partition proof failed: duplicates={dupes} missing={missing} "
              f"unknown={extra} empty_shards={empty}", file=sys.stderr)
        raise SystemExit(2)


def junit_seconds(paths: list[Path]) -> dict[str, float]:
    """Sum testcase times per file. pytest's junit `file` attribute is optional, so
    the module path is rebuilt from `classname` (dotted module[.Class])."""
    totals: dict[str, float] = {}
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):
            name = _case_file(case.get("file"), case.get("classname", ""))
            if name:
                totals[name] = totals.get(name, 0.0) + float(case.get("time") or 0)
    return totals


def _case_file(file_attr: str | None, classname: str) -> str | None:
    if file_attr:
        return file_attr
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        candidate = "/".join(parts[:end]) + ".py"
        if (ROOT / candidate).is_file():
            return candidate
    return None


def update(paths: list[Path], files: list[str]) -> int:
    fresh = {k: round(v, 2) for k, v in junit_seconds(paths).items() if k in set(files)}
    if not fresh:
        print("shard_tests: no testcase timings matched discovered files", file=sys.stderr)
        return 2
    merged = {**load_timings(TIMINGS), **fresh}
    merged = {k: merged[k] for k in sorted(merged) if k in set(files)}
    TIMINGS.write_text(json.dumps({"source": "junit testcase time, summed per file",
                                   "files": merged}, indent=1) + "\n")
    print(f"timings: {len(fresh)} files refreshed, {len(merged)}/{len(files)} covered")
    return 0


def plan_text(shards: list[list[str]], w: dict[str, float], covered: int, total: int) -> str:
    lines = [f"timings cover {covered}/{total} files; others estimated from test counts"]
    for i, s in enumerate(shards, 1):
        lines.append(f"shard {i}: {len(s)} files, ~{sum(w[f] for f in s) / 60:.1f} min")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tests", default=TESTS)
    p.add_argument("--shards", type=int, default=2)
    p.add_argument("--index", type=int, help="1-based shard to print")
    p.add_argument("--plan", action="store_true")
    p.add_argument("--update", nargs="+", type=Path, metavar="JUNIT")
    a = p.parse_args(argv)
    files = discover(a.tests)
    if a.update:
        return update(a.update, files)
    if a.shards < 1 or (a.index is not None and not 1 <= a.index <= a.shards):
        p.error("need --shards >= 1 and 1 <= --index <= --shards")
    timings = load_timings(TIMINGS)
    w = weights(files, timings)
    shards = partition(w, a.shards)
    prove(files, shards)
    if a.plan or a.index is None:
        print(plan_text(shards, w, sum(f in timings for f in files), len(files)))
    else:
        print("\n".join(shards[a.index - 1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
