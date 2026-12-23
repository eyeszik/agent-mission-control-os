#!/usr/bin/env python3
"""AMCOS refine pipeline: freeze -> scope -> negative control -> validate -> hand off.

  amcos_pipeline.py plan [--base origin/master]         # what would run, and why
  amcos_pipeline.py run --contract refine.json          # run it and write a receipt
  amcos_pipeline.py run --contract refine.json --only web-build

It proves a change; it never makes one. It does not edit source, commit, push, deploy or call a
model, and a receipt approves nothing. Spec: docs/amcos-refine-pipeline.md.
Exit codes: 0 verified, 1 a check failed, 2 bad contract, 3 evidence missing, 4 round limit reached.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterator

SCHEMA = "amcos-pipeline/v1"
OUT = ".amc-pipeline"  # gitignored: receipt.json, logs and junit files
CONCURRENCY = 2
MAX_ROUNDS = 3
# Reads the whole repository, so no search for a module name finds it. Runs for every change.
REPOSITORY_WIDE = ("services/langgraph/tests/test_m0_truthful_records.py",)
PART_SECONDS = 100  # recorded test time per backend part, so one stop or timeout loses little
PASS, FAIL, BLOCKED, NOT_RUN = "PASS", "FAIL", "BLOCKED", "NOT_RUN"
# Written by `next build`, so they are left out of the content hash and reported for cleanup.
BYPRODUCTS = ("apps/web/next-env.d.ts", "apps/web/AGENTS.md")
SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)|^DATABASE_URL$|^AMC_|^GIT_CONFIG_")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
TARGETS = {
    "pytest": re.compile(r"services/langgraph/tests/[\w/]+\.py(::[\w\[\]\-.]+)*"),
    "vitest": re.compile(r"apps/web/tests/[\w\-/]+\.test\.tsx?"),
    "playwright": re.compile(r"apps/web/e2e/[\w\-/]+\.spec\.ts"),
}
SELECT_FLAG = {"pytest": "-k", "vitest": "-t", "playwright": "-g"}
OUTSIDE = ("full backend suite on SQLite", "full backend suite on PostgreSQL", "hosted CI", "deployment")


class ContractError(ValueError):
    """The contract is not usable; nothing was run."""


@dataclass(frozen=True)
class Check:
    id: str
    argv: tuple[str, ...]
    why: str
    phase: int = 1
    timeout: int = 600
    junit: str | None = None  # the runner whose junit report decides the result
    needs_env: str | None = None


@dataclass
class Result:
    id: str
    status: str
    detail: str
    seconds: float = 0.0
    carried: bool = False


@dataclass(frozen=True)
class Junit:
    executed: int
    failed: int
    skipped: int
    text: str


# ---- repository state

def git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True)
    if done.returncode:
        raise ContractError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def content_tree(root: Path) -> str:
    """Git tree id of the working content: committed, staged, unstaged and untracked.

    It changes with any edit and survives committing the same content, so evidence stays
    valid across the commit but never across an edit.
    """
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        shutil.copyfile(git(root, "rev-parse", "--path-format=absolute", "--git-path", "index"), index)
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        # Reading the index back as a tree forgets file timestamps, so `add` hashes every file. Git may
        # compare timestamps by the second only, and then misses a same-size edit right after a commit.
        git(root, "read-tree", git(root, "write-tree", env=env), env=env)
        git(root, "add", "-A", env=env)
        git(root, "rm", "-q", "--cached", "--ignore-unmatch", "--", *BYPRODUCTS, env=env)
        return git(root, "write-tree", env=env)


def changed_paths(root: Path, base: str, tree: str) -> list[str]:
    names = git(root, "diff", "--name-only", "--no-renames", base, tree).splitlines()
    return [n for n in names if n not in BYPRODUCTS]


# ---- freeze: the contract is written before the edit and hashed into the receipt

def load_contract(root: Path, path: Path) -> dict:
    try:
        contract = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot read contract {path}: {exc}") from exc
    if not isinstance(contract, dict) or contract.get("schema") != SCHEMA:
        raise ContractError(f"schema must be {SCHEMA}")
    for field in ("objective", "base", "scope", "regressions"):
        if not contract.get(field):
            raise ContractError(f"{field} is required")
    if contract["base"].startswith("-"):
        raise ContractError("base must be a revision")
    ids = [_check_regression(root, r) for r in contract["regressions"]]
    if len(ids) != len(set(ids)):
        raise ContractError("regression ids must be unique")
    return contract


def _check_regression(root: Path, item: dict) -> str:
    runner, target = item.get("runner"), str(item.get("target", ""))
    if not re.fullmatch(r"[a-z0-9-]{1,40}", str(item.get("id", ""))):
        raise ContractError("a regression id is 1-40 of a-z, 0-9 and -")
    if runner not in TARGETS or not TARGETS[runner].fullmatch(target):
        raise ContractError(f"{item['id']}: {target!r} is not a {runner} test in this repository")
    if not (root / target.split("::")[0]).is_file():
        raise ContractError(f"{item['id']}: {target} does not exist")
    if not item.get("failure_contains"):
        raise ContractError(f"{item['id']}: say what the failure must contain, or any red result would count")
    if str(item.get("select", "")).startswith("-"):
        raise ContractError(f"{item['id']}: select must not start with -")
    return item["id"]


# ---- validation plan: changed paths -> checks

def python_of(root: Path) -> str:
    venv = root / ".venv/bin/python"
    return str(venv) if venv.is_file() else sys.executable


def fixed_checks(root: Path, base: str, tree: str) -> list[tuple[str, Check]]:
    web, shared = r"^(packages|apps/web)/", r"^packages/"
    return [
        (r"", Check("whitespace", ("git", "diff", "--check", base, tree), "every change")),
        (r"", Check("gates", ("make", "gates"), "every change")),
        (r"\.py$", Check("py-compile", (python_of(root), "-m", "compileall", "-q", "services/langgraph", "scripts"), "Python changed")),
        (web, Check("packages-build", ("pnpm", "--filter", "./packages/*", "build"), "the web app imports built packages", phase=0)),
        (shared, Check("packages-test", ("pnpm", "--filter", "@amc/shared", "test"), "shared packages changed")),
        (shared, Check("packages-typecheck", ("pnpm", "--filter", "@amc/shared", "typecheck"), "shared packages changed")),
        (web, Check("web-typecheck", ("pnpm", "--filter", "@amc/web", "typecheck"), "web or packages changed")),
        (web, Check("web-test", ("pnpm", "--filter", "@amc/web", "test"), "web or packages changed")),
        (web, Check("web-build", ("pnpm", "--filter", "@amc/web", "build"), "web or packages changed", phase=2)),
    ]


def related_tests(root: Path, changed: list[str]) -> tuple[list[str], list[str]]:
    """Backend test files that name a changed module, and the changed modules no test names.

    This is a text match, so it is a lower bound: hosted CI still runs the whole suite.
    """
    tests = {p.relative_to(root).as_posix(): p.read_text() for p in (root / "services/langgraph/tests").rglob("test_*.py")}
    picked, unnamed = {t for t in (*changed, *REPOSITORY_WIDE) if t in tests}, []
    for path in changed:
        if not re.match(r"(services/langgraph/(?!tests/)|scripts/).*\.py$", path):
            continue
        *package, module = path.removeprefix("services/langgraph/").removeprefix("scripts/").removesuffix("/__init__.py").removesuffix(".py").split("/")
        dotted = r"\.".join(map(re.escape, [*package, module]))
        parent = r"\.".join(map(re.escape, package))
        named = re.compile(rf"\b{dotted}\b" + (rf"|\b{parent} import [^\n]*\b{re.escape(module)}\b" if package else ""))
        hits = {name for name, text in tests.items() if named.search(text)}
        picked |= hits
        if not hits:
            unnamed.append(path)
    return sorted(picked), unnamed


def balance(root: Path, tests: list[str]) -> list[list[str]]:
    """Split by recorded duration, slowest first, into parts of about PART_SECONDS each."""
    try:
        recorded = json.loads((root / ".github/test-timings.json").read_text())["files"]
    except OSError:
        recorded = {}
    cost = {name: recorded.get(name, 1.0) for name in tests}
    count = max(CONCURRENCY, math.ceil(sum(cost.values()) / PART_SECONDS))
    parts: list[list[str]] = [[] for _ in range(count)]
    for name in sorted(tests, key=lambda n: (-cost[n], n)):
        min(parts, key=lambda part: sum(cost[n] for n in part)).append(name)
    return parts


def test_argv(root: Path, runner: str, target: str, select: str | None, junit: Path) -> tuple[str, ...]:
    pick = (SELECT_FLAG[runner], select) if select else ()
    if runner == "pytest":
        return (python_of(root), "-m", "pytest", *target.split(), "-q", "-p", "no:cacheprovider", f"--junitxml={junit}", *pick)
    local = target.removeprefix("apps/web/")
    if runner == "vitest":
        return ("pnpm", "--filter", "@amc/web", "exec", "vitest", "run", local, "--reporter=junit", f"--outputFile={junit}", *pick)
    return ("pnpm", "--filter", "@amc/web", "exec", "playwright", "test", local, "--trace", "off", "--reporter=junit", *pick)


def build_plan(root: Path, base: str, tree: str) -> tuple[list[Check], list[Result]]:
    """The checks to run, and the gaps already known not to be covered by them."""
    changed = changed_paths(root, base, tree)
    plan = [c for pattern, c in fixed_checks(root, base, tree) if any(re.search(pattern, p) for p in changed)]
    tests, unnamed = related_tests(root, changed)
    for part, files in enumerate(balance(root, tests), start=1):
        if files:
            argv = test_argv(root, "pytest", " ".join(files), None, junit_path(root, f"backend-{part}"))
            plan.append(Check(f"backend-{part}", argv, f"{len(files)} test files name a changed module or scan the repository", timeout=1200, junit="pytest"))
    gaps = [Result(f"untested:{p}", NOT_RUN, "no backend test names this module") for p in unnamed]
    return plan + browser_checks(root, changed, gaps), gaps


def browser_checks(root: Path, changed: list[str], gaps: list[Result]) -> list[Check]:
    specs = [p for p in changed if TARGETS["playwright"].fullmatch(p) and (root / p).is_file()]
    if not specs and any(re.match(r"apps/web/(app|components)/", p) for p in changed):
        gaps.append(Result("browser-journey", NOT_RUN, "the interface changed but no browser spec did"))
    return [_browser_check(root, spec) for spec in specs]


def _browser_check(root: Path, spec: str) -> Check:
    name = f"e2e-{Path(spec).name.removesuffix('.spec.ts')}"
    argv = test_argv(root, "playwright", spec, None, junit_path(root, name))
    return Check(name, argv, "browser spec changed", phase=3, timeout=900, junit="playwright", needs_env="E2E_BASE_URL")


# ---- running checks

def junit_path(root: Path, name: str) -> Path:
    return root / OUT / f"{name}.xml"


def safe_env(root: Path, **extra: str) -> dict[str, str]:
    """No credentials, database URL or AMC_* setting reach a check, so none can touch a live service."""
    env = {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}
    path = f"{Path(python_of(root)).parent}{os.pathsep}{env.get('PATH', '')}"
    return {**env, "PATH": path, "AMC_ENV": "local", **extra}


def check_env(root: Path, name: str, **extra: str) -> dict[str, str]:
    """`safe_env` plus this check's own report file and a new, empty local database.

    Sharing the default database lets parallel checks collide, and its leftovers slow every later run.
    """
    database = root / OUT / f"{name}.db"
    for stale in (root / OUT).glob(f"{name}.db*"):
        stale.unlink()
    junit_path(root, name).unlink(missing_ok=True)
    return safe_env(root, AMC_DB_PATH=str(database), PLAYWRIGHT_JUNIT_OUTPUT_FILE=str(junit_path(root, name)), **extra)


def execute(argv: tuple[str, ...], cwd: Path, env: dict[str, str], log: Path, timeout: int) -> int | None:
    """Exit code, or None when the time limit stopped it. The whole process group is stopped."""
    with log.open("wb") as out:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return None


def read_junit(path: Path) -> Junit | None:
    try:
        cases = list(ET.parse(path).getroot().iter("testcase"))
    except (OSError, ET.ParseError):
        return None
    bad = [n for c in cases for n in c if n.tag in ("failure", "error")]
    skipped = sum(c.find("skipped") is not None for c in cases)
    failed = sum(any(n.tag in ("failure", "error") for n in c) for c in cases)
    text = "\n".join(f"{n.get('message', '')}\n{n.text or ''}" for n in bad)
    return Junit(len(cases) - skipped, failed, skipped, ANSI.sub("", text))


def judge(code: int | None, check: Check, junit: Junit | None) -> tuple[str, str]:
    if code is None:
        return BLOCKED, f"stopped after {check.timeout}s"
    if check.junit is None:
        return (PASS, "exit 0") if code == 0 else (FAIL, f"exit {code}")
    if junit is None:
        return BLOCKED, f"exit {code} without a readable test report"
    detail = f"{junit.executed - junit.failed} passed, {junit.failed} failed, {junit.skipped} skipped"
    if code or junit.failed:
        return FAIL, f"exit {code}: {detail}"
    return (PASS, detail) if junit.executed else (NOT_RUN, detail)


def run_check(root: Path, check: Check) -> Result:
    if check.needs_env and not os.environ.get(check.needs_env):
        return Result(check.id, NOT_RUN, f"{check.needs_env} is not set")
    if not shutil.which(check.argv[0], path=safe_env(root)["PATH"]):
        return Result(check.id, BLOCKED, f"{check.argv[0]} is not installed")
    report, start = junit_path(root, check.id), time.monotonic()
    code = execute(check.argv, root, check_env(root, check.id), root / OUT / f"{check.id}.log", check.timeout)
    status, detail = judge(code, check, read_junit(report) if check.junit else None)
    return Result(check.id, status, detail, round(time.monotonic() - start, 1))


def run_phases(root: Path, plan: list[Check], record: Callable[[Result], None]) -> None:
    for phase in sorted({c.phase for c in plan}):
        workers = 1 if phase == 3 else CONCURRENCY  # browser specs share one database
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(lambda c: record(run_check(root, c)), [c for c in plan if c.phase == phase]))


# ---- negative control: the regression test must fail without the change, for the stated reason

@contextmanager
def baseline(root: Path, base: str, test_file: str) -> Iterator[Path]:
    """A disposable checkout of the base revision holding only the new test."""
    parent = Path(tempfile.mkdtemp(prefix="amcos-baseline-"))
    tree = parent / "repo"
    try:
        git(root, "worktree", "add", "-q", "--detach", str(tree), base)
        (tree / test_file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / test_file, tree / test_file)
        yield tree
    finally:
        if tree.exists():
            git(root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(parent, ignore_errors=True)


def judge_baseline(junit: Junit | None, expected: str) -> tuple[str, str]:
    if junit is None:
        return BLOCKED, "the baseline run produced no readable test report"
    if not junit.executed:
        return BLOCKED, "nothing ran on the baseline"
    if junit.failed < junit.executed:
        return FAIL, f"{junit.executed - junit.failed} of {junit.executed} selected tests pass without the change, so they do not detect the defect"
    if expected not in junit.text:
        return BLOCKED, f"failed on the baseline, but not with {expected!r}"
    return PASS, f"{junit.failed} failed on the baseline with {expected!r}"


def prepare_web(root: Path, tree: Path, log: Path) -> None:
    for argv in (("pnpm", "install", "--frozen-lockfile", "--prefer-offline"), ("pnpm", "--filter", "./packages/*", "build")):
        if execute(argv, tree, safe_env(root), log, 600) != 0:
            raise ContractError(f"cannot prepare the baseline web workspace; see {log}")


def run_baseline(root: Path, base: str, item: dict) -> tuple[str, str]:
    name, runner = f"baseline-{item['id']}", item["runner"]
    report, log = junit_path(root, name), root / OUT / f"{name}.log"
    argv = test_argv(root, runner, item["target"], item.get("select"), report)
    env = check_env(root, name)
    if runner == "playwright":  # the baseline is a second server built from the base revision
        if not (url := os.environ.get("E2E_BASELINE_URL")):
            return NOT_RUN, "E2E_BASELINE_URL is not set"
        execute(argv, root, {**env, "E2E_BASE_URL": url}, log, 900)
        return judge_baseline(read_junit(report), item["failure_contains"])
    with baseline(root, base, item["target"].split("::")[0]) as tree:
        if runner == "vitest":
            prepare_web(root, tree, log)
        execute(argv, tree, {**env, "PYTHONPATH": str(tree)}, log, 600)
    return judge_baseline(read_junit(report), item["failure_contains"])


def run_control(root: Path, base: str, item: dict) -> Result:
    """PASS only when the test fails without the change and passes, unskipped, with it."""
    start, name = time.monotonic(), f"control-{item['id']}"
    status, before = run_baseline(root, base, item)
    if status == PASS:
        argv = test_argv(root, item["runner"], item["target"], item.get("select"), junit_path(root, name))
        needs = "E2E_BASE_URL" if item["runner"] == "playwright" else None
        after = run_check(root, Check(name, argv, "regression", junit=item["runner"], timeout=900, needs_env=needs))
        skipped = after.status == PASS and not after.detail.endswith(" 0 skipped")
        status, before = (NOT_RUN if skipped else after.status), f"{before}; with the change: {after.detail}"
    return Result(name, status, before, round(time.monotonic() - start, 1))


# ---- receipt and verdict

class Receipt:
    """Results, saved and printed as each one arrives, so an interrupted run keeps its evidence."""

    def __init__(self, root: Path, head: dict) -> None:
        self.root, self.head, self.results = root, head, []
        self._lock = threading.Lock()

    def record(self, result: Result) -> None:
        with self._lock:
            if not result.carried and content_tree(self.root) != self.head["tree"]:
                result = Result(result.id, BLOCKED, "files changed while this ran, so its evidence is stale", result.seconds)
            self.results.append(result)
            took = " (carried: same content)" if result.carried else f" [{result.seconds:.0f}s]"
            print(f"{result.status:8} {result.id:24} {result.detail}{took}", flush=True)
            self.save("IN_PROGRESS")

    def save(self, status: str) -> None:
        body = {**self.head, "status": status, "results": [asdict(r) for r in self.results], "outside_this_run": OUTSIDE}
        path = self.root / OUT / "receipt.json"
        path.with_suffix(".tmp").write_text(json.dumps(body, indent=2) + "\n")
        path.with_suffix(".tmp").replace(path)


def scope_result(changed: list[str], scope: list[str]) -> Result:
    outside = [p for p in changed if not any(fnmatch.fnmatchcase(p, s) for s in scope)]
    if not changed:
        return Result("scope", FAIL, "nothing changed")
    return Result("scope", FAIL if outside else PASS, f"outside the frozen scope: {outside}" if outside else f"{len(changed)} files in scope")


def verdict(results: list[Result]) -> tuple[str, int]:
    statuses = {r.status for r in results}
    if FAIL in statuses:
        return "PARTIAL", 1
    if statuses != {PASS}:
        return "IMPLEMENTED_PARTIALLY_VERIFIED", 3
    return "VERIFIED_COMPLETE", 0


def load_receipt(root: Path, contract_sha: str) -> dict:
    """The last receipt for this contract, or an empty one."""
    try:
        old = json.loads((root / OUT / "receipt.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return old if old.get("contract_sha256") == contract_sha else {}


def carried(old: dict, base: str, tree: str) -> dict[str, Result]:
    """Passing evidence for exactly this content and base. Anything else has to run again."""
    if (old.get("tree"), old.get("base")) != (tree, base):
        return {}
    return {r["id"]: Result(**{**r, "carried": True}) for r in old["results"] if r["status"] == PASS}


def collect(receipt: Receipt, contract: dict, keep: dict[str, Result], only: list[str]) -> None:
    root, base, tree = receipt.root, receipt.head["base"], receipt.head["tree"]
    plan, gaps = build_plan(root, base, tree)
    known = {c.id for c in plan} | {f"control-{r['id']}" for r in contract["regressions"]}
    if unknown := set(only) - known:
        raise ContractError(f"unknown check {sorted(unknown)}; this change has {sorted(known)}")

    def wanted(check_id: str) -> bool:
        return check_id not in keep and (not only or check_id in only)

    for known_already in [scope_result(changed_paths(root, base, tree), contract["scope"]), *gaps, *(keep[i] for i in sorted(known & keep.keys()))]:
        receipt.record(known_already)
    for item in contract["regressions"]:
        if wanted(f"control-{item['id']}"):
            receipt.record(run_control(root, base, item))
    run_phases(root, [c for c in plan if wanted(c.id)], receipt.record)
    for missing in sorted(known - {r.id for r in receipt.results}):
        receipt.record(Result(missing, NOT_RUN, "not selected"))


def finish(receipt: Receipt) -> int:
    status, code = verdict(receipt.results)
    if code == 1:
        receipt.head["failed_trees"] = sorted({*receipt.head["failed_trees"], receipt.head["tree"]})
    receipt.save(status)
    print(f"\n{status}  tree {receipt.head['tree'][:12]}  base {receipt.head['base'][:12]}")
    print(f"Not covered here: {', '.join(OUTSIDE)}. This receipt approves nothing.")
    if dirty := git(receipt.root, "status", "--porcelain", "--", *BYPRODUCTS).splitlines():
        print(f"Restore before committing: {dirty}")
    return code


def cmd_run(root: Path, args: argparse.Namespace) -> int:
    contract = load_contract(root, args.contract)
    sha = hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()
    base, tree = git(root, "merge-base", contract["base"], "HEAD"), content_tree(root)
    old = load_receipt(root, sha)
    failed = old.get("failed_trees", [])
    if len(failed) >= MAX_ROUNDS and tree not in failed:
        print(f"{MAX_ROUNDS} different versions have already failed this contract. Stop and report the cause.")
        return 4
    (root / OUT).mkdir(exist_ok=True)
    head = {"schema": SCHEMA, "objective": contract["objective"], "contract_sha256": sha,
            "head": git(root, "rev-parse", "HEAD"), "base": base, "tree": tree, "failed_trees": failed}
    keep = {} if args.fresh else carried(old, base, tree)
    receipt = Receipt(root, head)
    collect(receipt, contract, keep, args.only)
    return finish(receipt)


def cmd_plan(root: Path, args: argparse.Namespace) -> int:
    base = git(root, "merge-base", args.base, "HEAD")
    plan, gaps = build_plan(root, base, content_tree(root))
    for c in sorted(plan, key=lambda c: c.phase):
        print(f"phase {c.phase}  {c.id:20} {c.why}\n         {' '.join(c.argv)}")
    for g in gaps:
        print(f"gap      {g.id}: {g.detail}")
    return 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="show the checks this change needs")
    plan.add_argument("--base", default="origin/master")
    run = sub.add_parser("run", help="run the checks and write a receipt")
    run.add_argument("--contract", type=Path, required=True)
    run.add_argument("--only", nargs="+", default=[], metavar="CHECK", help="run these; the rest stay NOT_RUN or carried")
    run.add_argument("--fresh", action="store_true", help="ignore earlier evidence")
    args = parser.parse_args(argv)
    try:
        return (cmd_plan if args.command == "plan" else cmd_run)(root or Path(__file__).resolve().parents[1], args)
    except ContractError as exc:
        print(f"amcos_pipeline: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
