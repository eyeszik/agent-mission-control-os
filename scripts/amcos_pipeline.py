#!/usr/bin/env python3
"""AMCOS refine pipeline: ingest -> graph -> retrieve/reason -> mutate -> validate -> compile.

  amcos_pipeline.py graph [--base origin/master]        # what the change reaches: importers and tests
  amcos_pipeline.py plan [--base origin/master]         # what would run, and why
  amcos_pipeline.py plan --contract refine.json         # the same for a contract, with its scope and controls
  amcos_pipeline.py run --contract refine.json          # run it and write a receipt
  amcos_pipeline.py run --contract refine.json --only web-build
  amcos_pipeline.py run --contract refine.json --wide   # also the slow tests a change reaches indirectly
  amcos_pipeline.py ablate --contract refine.json       # take out one edit at a time: does any test notice?
  amcos_pipeline.py compile                             # the last receipt as text, if it still fits the content

It proves a change; it never makes one. It does not edit source, commit, push, deploy or call a
model, and a receipt approves nothing. Spec: docs/amcos-refine-pipeline.md.
Exit codes: 0 verified, 1 a check failed, 2 bad contract, 3 evidence missing, 4 round limit reached.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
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
MAX_HUNKS = 40  # edits `ablate` takes out; the rest are named as not tried
MAX_CALLS = 40  # remaining callers `graph` lists; the rest are counted
PART_SECONDS = 100  # recorded test time per backend part, so one stop or timeout loses little
INDIRECT_SECONDS = 900  # most recorded time to add for tests that reach a change only through an importing module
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
# These decide what counts as proof, so a scope pattern never covers them: a contract names each one exactly.
GUARDS = (".claude/amcos/*", ".claude/settings*.json", ".claude/skills/amcos-*", ".github/workflows/*", ".github/scripts/*",
          "scripts/amcos_pipeline.py", "scripts/verify_*.py", "Makefile")
TEST_FILE = re.compile(r"(^|/)test_[^/]+\.py$|\.(test|spec)\.tsx?$")
USES_DATABASE = re.compile(r"\btransaction\(|\.execute\(")
OUTSIDE = ("full backend suite on SQLite", "full backend suite on PostgreSQL", "hosted CI", "deployment")


class ContractError(ValueError):
    """The contract is not usable; nothing was run."""


class SetupError(RuntimeError):
    """The disposable database could not be prepared from this content."""


@dataclass(frozen=True)
class Check:
    id: str
    argv: tuple[str, ...]
    why: str
    phase: int = 1
    timeout: int = 600
    junit: str | None = None  # the runner whose junit report decides the result
    needs_env: str | None = None
    select: str | None = None  # the vitest name filter, which reports every other test as skipped
    postgres: bool = False  # run against a new PostgreSQL server that only this check uses


@dataclass
class Result:
    id: str
    status: str
    detail: str
    seconds: float = 0.0
    carried: bool = False


@dataclass(frozen=True)
class Hunk:
    """One edit of the change, as a patch that can be taken out alone."""
    id: str
    path: str
    patch: str


@dataclass(frozen=True)
class Junit:
    executed: int
    failed: int
    skipped: int
    text: str
    skip_reasons: str = ""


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


def snapshot(root: Path, tree: str) -> str:
    """A commit object for the working content. No branch or file points to it, so nothing visible changes."""
    who = {f"GIT_{role}_{field}": value for role in ("AUTHOR", "COMMITTER")
           for field, value in (("NAME", "amcos-pipeline"), ("EMAIL", "pipeline@example.invalid"))}
    return git(root, "commit-tree", tree, "-p", "HEAD", "-m", "amcos pipeline snapshot", env={**os.environ, **who})


def merge_result(root: Path, tree: str, contract: dict) -> Result:
    """Whether the content merges into its target. Hosted CI does not start on a pull request that conflicts."""
    target = contract.get("target", "origin/master")
    if subprocess.run(["git", "rev-parse", "-q", "--verify", f"{target}^{{commit}}"], cwd=root, capture_output=True).returncode:
        if "target" in contract:  # falling back here would test the base against itself, which always merges
            return Result("merges", BLOCKED, f"target {target!r} does not exist here; fetch it or correct the contract")
        target = contract["base"]
    done = subprocess.run(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", snapshot(root, tree), target],
                          cwd=root, capture_output=True, text=True)
    at = f"{target} as last fetched"
    if done.returncode == 1:
        return Result("merges", BLOCKED, f"conflicts with {at} in {done.stdout.splitlines()[1:]}; hosted CI would not start")
    return Result("merges", PASS, f"merges into {at}") if not done.returncode else Result("merges", BLOCKED, done.stderr.strip()[:200])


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
    if any(str(contract.get(field, "")).startswith("-") for field in ("base", "target")):
        raise ContractError("base and target must be revisions")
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


def import_base(package: list[str], node: ast.ImportFrom) -> str:
    """The dotted package a ``from ... import`` reads from, with a relative one resolved."""
    above = package[:len(package) - node.level + 1] if node.level else []
    return ".".join([*above, *([node.module] if node.module else [])])


def imported_names(path: str, text: str) -> set[str]:
    """Every dotted name a module imports, at any depth in the file, with relative imports resolved."""
    try:
        nodes = list(ast.walk(ast.parse(text)))
    except SyntaxError:  # py-compile reports it
        return set()
    package, names = path.split("/")[:-1], set()
    for node in nodes:
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = import_base(package, node)
            names |= {base, *(f"{base}.{alias.name}" for alias in node.names)}
    return names


def backend_modules(root: Path) -> dict[str, str]:
    files = (root / "services/langgraph").rglob("*.py")
    found = {p.relative_to(root).as_posix(): p for p in files if "tests" not in p.parts[len(root.parts):]}
    return {name: p.read_text() for name, p in found.items()}


def owners_of_files(root: Path, changed: list[str]) -> tuple[list[str], list[str]]:
    """Modules that name a changed file which is not Python, such as a script they run, and the files nobody names."""
    files = [p for p in changed if re.match(r"services/langgraph/(?!tests/)", p) and not p.endswith((".py", ".md"))]
    modules = backend_modules(root) if files else {}
    owned = {p: [m for m, text in modules.items() if re.search(rf"[\"'/]{re.escape(Path(p).name)}[\"']", text)] for p in files}
    return sorted({m for found in owned.values() for m in found}), [p for p, found in owned.items() if not found]


def importers_of(root: Path, changed: list[str]) -> list[str]:
    """Modules that import a changed module directly. One step only: more would reach most of the application."""
    dotted = {p.removesuffix(".py").removesuffix("/__init__").replace("/", ".") for p in changed if p.endswith(".py")}
    return sorted(m for m, text in backend_modules(root).items() if m not in changed and dotted & imported_names(m, text))


def backend_calls(path: str, text: str) -> list[tuple[str, int, str]]:
    """Each call to a function imported from this backend: its full dotted name, line and source, whatever it is called here."""
    try:
        tree = ast.parse(text)
    except SyntaxError:  # py-compile reports it
        return []
    package, local = path.split("/")[:-1], {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = import_base(package, node)
            local |= {alias.asname or alias.name: f"{base}.{alias.name}" for alias in node.names if base.startswith("services.langgraph")}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            head, dot, rest = ast.unparse(node.func).partition(".")
            if head in local:
                found.append((f"{local[head]}{dot}{rest}", node.lineno, ast.unparse(node)))
    return found


def remaining_calls(root: Path, base: str, changed: list[str]) -> list[str]:
    """Places that still make a call this change took out of a file. A fault in how one caller used it may be there too."""
    modules = backend_modules(root)
    now = {path: backend_calls(path, text) for path, text in modules.items()}
    known = set(git(root, "ls-tree", "-r", "--name-only", base, "--", "services/langgraph").splitlines())
    gone: set[str] = set()
    for path in (p for p in changed if p in known and p in modules):
        before = Counter(name for name, _, _ in backend_calls(path, git(root, "show", f"{base}:{path}")))
        gone |= set(before - Counter(name for name, _, _ in now[path]))
    return [f"{path}:{line}  still calls {' '.join(source.split())[:160]}"
            for path, calls in sorted(now.items()) for name, line, source in sorted(calls, key=lambda c: c[1]) if name in gone]


def related_tests(root: Path, changed: list[str]) -> tuple[list[str], list[str]]:
    """Backend test files that name a changed module, and the changed modules no test names.

    This is a text match, so it is a lower bound: hosted CI still runs the whole suite.
    """
    tests = {p.relative_to(root).as_posix(): p.read_text() for p in (root / "services/langgraph/tests").rglob("test_*.py")}
    picked, unnamed = {t for t in (*changed, *REPOSITORY_WIDE) if t in tests}, []
    for path in changed:
        if path.startswith("supabase/") and path.endswith(".sql"):
            hits = {name for name, text in tests.items() if Path(path).stem in text}
            picked |= hits
            unnamed += [] if hits else [path]
            continue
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


def stores_work(root: Path, path: str) -> bool:
    """Whether a changed file talks to the database, where SQLite and PostgreSQL behave differently."""
    if path.startswith("supabase/") and path.endswith(".sql"):
        return True
    return bool(re.match(r"services/langgraph/(?!tests/).*\.py$", path)) and (root / path).is_file() \
        and bool(USES_DATABASE.search((root / path).read_text()))


def recorded_cost(root: Path, tests: list[str]) -> dict[str, float]:
    """Recorded seconds per test file. A file nobody has timed may be slow."""
    try:
        recorded = json.loads((root / ".github/test-timings.json").read_text())["files"]
    except OSError:
        recorded = {}
    return {name: recorded.get(name, PART_SECONDS) for name in tests}


def balance(root: Path, tests: list[str]) -> list[list[str]]:
    """Split by recorded duration, slowest first, into parts of about PART_SECONDS each."""
    cost = recorded_cost(root, tests)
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


def indirect_checks(root: Path, changed: list[str], direct: list[str], gaps: list[Result], wide: bool) -> list[Check]:
    """Tests that reach the change through a module importing it. Too slow to add unasked, they are a named gap."""
    reached, _ = related_tests(root, importers_of(root, changed))
    extra = [t for t in reached if t not in direct]
    seconds = sum(recorded_cost(root, extra).values())
    if seconds > INDIRECT_SECONDS and not wide:
        gaps.append(Result("indirect-tests", NOT_RUN, f"{len(extra)} more test files ({seconds:.0f}s) reach this change; add them with --wide"))
        return []
    return backend_checks(root, "indirect", extra, "name a module that imports a changed one")


def build_plan(root: Path, base: str, tree: str, wide: bool = False) -> tuple[list[Check], list[Result]]:
    """The checks to run, and the gaps already known not to be covered by them."""
    changed = changed_paths(root, base, tree)
    plan = [c for pattern, c in fixed_checks(root, base, tree) if any(re.search(pattern, p) for p in changed)]
    owners, unowned = owners_of_files(root, changed)
    source = sorted({*changed, *owners})
    tests, unnamed = related_tests(root, source)
    plan += backend_checks(root, "backend", tests, "name a changed module or scan the repository")
    stored, _ = related_tests(root, [p for p in changed if stores_work(root, p)])
    plan += backend_checks(root, "postgres", [t for t in stored if t not in REPOSITORY_WIDE], "name a changed module that uses the database")
    gaps = [Result(f"untested:{p}", NOT_RUN, "no backend test names this module") for p in unnamed]
    gaps += [Result(f"untested:{p}", NOT_RUN, "no backend module names this file") for p in unowned]
    plan += indirect_checks(root, source, tests, gaps, wide)
    return plan + browser_checks(root, changed, gaps), gaps


def backend_checks(root: Path, name: str, tests: list[str], why: str) -> list[Check]:
    checks = []
    for part, files in enumerate(balance(root, tests), start=1):
        if files:
            check_id = f"{name}-{part}"
            argv = test_argv(root, "pytest", " ".join(files), None, junit_path(root, check_id))
            checks.append(Check(check_id, argv, f"{len(files)} test files {why}", timeout=1200, junit="pytest", postgres=name == "postgres"))
    return checks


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


def postgres_tools() -> Path | None:
    """The folder with the newest installed PostgreSQL server programs."""
    found = sorted(Path("/usr/lib/postgresql").glob("*/bin/initdb"), key=lambda p: int(p.parts[-3]) if p.parts[-3].isdigit() else 0)
    if found:
        return found[-1].parent
    return Path(on_path).parent if (on_path := shutil.which("initdb")) else None


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _database_step(root: Path, home: Path, *argv: str) -> None:
    """Run one server program. PostgreSQL refuses to run as root, so root hands over to the `postgres` account."""
    account = {"user": "postgres", "group": "postgres", "extra_groups": []} if os.geteuid() == 0 else {}
    log = home / "step.log"
    with log.open("wb") as out:  # a file, because the server would hold a pipe open for ever
        done = subprocess.run(argv, cwd=home, env=safe_env(root), stdout=out, stderr=subprocess.STDOUT, timeout=120, **account)
    if done.returncode:
        raise SetupError(f"{Path(argv[0]).name} {Path(argv[-1]).name}: {log.read_text(errors='replace').strip()[-300:]}")


@contextmanager
def throwaway_postgres(root: Path, tools: Path) -> Iterator[dict[str, str]]:
    """A new server on this machine only, with every migration applied, removed afterwards."""
    home, port = Path(tempfile.mkdtemp(prefix="amcos-postgres-")), _free_port()
    data, url = home / "data", f"postgresql://amc@127.0.0.1:{port}"
    if os.geteuid() == 0:
        shutil.chown(home, "postgres", "postgres")
    try:
        _database_step(root, home, f"{tools}/initdb", "-U", "amc", "-A", "trust", "-E", "UTF8", "--locale=C.UTF-8", "-D", str(data))
        options = f"-p {port} -c listen_addresses=127.0.0.1 -c fsync=off -k {home}"
        _database_step(root, home, f"{tools}/pg_ctl", "-w", "-l", str(home / "server.log"), "-o", options, "-D", str(data), "start")
        _database_step(root, home, f"{tools}/createdb", "-h", "127.0.0.1", "-p", str(port), "-U", "amc", "amc_test")
        for script in (*(root / "supabase/ci").glob("supabase_shim.sql"), *sorted((root / "supabase/migrations").glob("*.sql"))):
            copy = shutil.copyfile(script, home / script.name)  # the postgres account may not read the checkout
            copy.chmod(0o644)
            _database_step(root, home, f"{tools}/psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", f"{url}/amc_test", "-f", str(copy))
        yield {"AMC_DATABASE_BACKEND": "postgres", "DATABASE_URL": f"{url}/amc_test", "AMC_EPHEMERAL_POSTGRES_DSN": f"{url}/postgres",
               "AMC_EXPORT_ROOT": str(root / OUT / "exports"), "PYTHONUTF8": "1"}
    finally:
        if (data / "postmaster.pid").exists():
            _database_step(root, home, f"{tools}/pg_ctl", "-m", "immediate", "-D", str(data), "stop")
        shutil.rmtree(home, ignore_errors=True)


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


def selected(cases: list[ET.Element], select: str | None) -> list[ET.Element]:
    """The cases a vitest name filter picked. If that cannot be told, all of them, which never makes a pass easier."""
    try:
        picked = [c for c in cases if select and re.search(select, c.get("name", "").replace(" > ", " "))]
    except re.error:
        return cases
    failed = [c for c in cases if c not in picked and (c.find("failure") is not None or c.find("error") is not None)]
    return picked + failed if picked else cases


def read_junit(path: Path, select: str | None = None) -> Junit | None:
    try:
        cases = selected(list(ET.parse(path).getroot().iter("testcase")), select)
    except (OSError, ET.ParseError):
        return None
    bad = [n for c in cases for n in c if n.tag in ("failure", "error")]
    skipped = sum(c.find("skipped") is not None for c in cases)
    failed = sum(any(n.tag in ("failure", "error") for n in c) for c in cases)
    text = "\n".join(f"{n.get('message', '')}\n{n.text or ''}" for n in bad)
    reasons = sorted({n.get("message", "") for c in cases for n in c.iter("skipped")} - {""})
    return Junit(len(cases) - skipped, failed, skipped, ANSI.sub("", text), "; ".join(reasons)[:200])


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
    start = time.monotonic()
    status, detail = _run_on_postgres(root, check) if check.postgres else _run(root, check, {})
    return Result(check.id, status, detail, round(time.monotonic() - start, 1))


def _run(root: Path, check: Check, extra: dict[str, str]) -> tuple[str, str]:
    code = execute(check.argv, root, check_env(root, check.id, **extra), root / OUT / f"{check.id}.log", check.timeout)
    return judge(code, check, read_junit(junit_path(root, check.id), check.select) if check.junit else None)


def _run_on_postgres(root: Path, check: Check) -> tuple[str, str]:
    if (tools := postgres_tools()) is None:
        return NOT_RUN, "PostgreSQL server programs are not installed"
    try:
        with throwaway_postgres(root, tools) as extra:
            return _run(root, check, extra)
    except SetupError as exc:
        return FAIL if "psql " in str(exc) else BLOCKED, str(exc)
    except (OSError, LookupError, subprocess.SubprocessError) as exc:
        return BLOCKED, f"no disposable PostgreSQL server: {exc}"


def run_phases(root: Path, plan: list[Check], record: Callable[[Result], None]) -> None:
    for phase in sorted({c.phase for c in plan}):
        workers = 1 if phase == 3 else CONCURRENCY  # browser specs share one database
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(lambda c: record(run_check(root, c)), [c for c in plan if c.phase == phase]))


# ---- negative control: the regression test must fail without the change, for the stated reason

@contextmanager
def checkout(root: Path, revision: str) -> Iterator[Path]:
    """A disposable checkout of one revision."""
    parent = Path(tempfile.mkdtemp(prefix="amcos-baseline-"))
    tree = parent / "repo"
    try:
        git(root, "worktree", "add", "-q", "--detach", str(tree), revision)
        yield tree
    finally:
        if tree.exists():
            git(root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(parent, ignore_errors=True)


@contextmanager
def baseline(root: Path, base: str, test_file: str) -> Iterator[Path]:
    """A disposable checkout of the base revision holding only the new test."""
    with checkout(root, base) as tree:
        (tree / test_file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / test_file, tree / test_file)
        yield tree


def judge_baseline(junit: Junit | None, expected: str) -> tuple[str, str]:
    if junit is None:
        return BLOCKED, "the baseline run produced no readable test report"
    if not junit.executed:
        return BLOCKED, "nothing ran on the baseline" + (f": {junit.skip_reasons}" if junit.skip_reasons else "")
    if junit.failed < junit.executed:
        return FAIL, f"{junit.executed - junit.failed} of {junit.executed} selected tests pass without the change, so they do not detect the defect"
    if expected not in junit.text:
        return BLOCKED, f"failed on the baseline, but not with {expected!r}"
    return PASS, f"{junit.failed} failed on the baseline with {expected!r}"


def link_tools(root: Path, tree: Path) -> None:
    """Let the baseline use the installed Node tools, such as the browser driver; without them its tests only skip.

    Only `node_modules` is linked. Removing the checkout removes the links, never what they point to.
    """
    for tools in (root / "node_modules", *root.glob("apps/*/node_modules"), *root.glob("packages/*/node_modules")):
        link = tree / tools.relative_to(root)
        if tools.is_dir() and link.parent.is_dir() and not link.exists():
            link.symlink_to(tools, target_is_directory=True)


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
        else:
            link_tools(root, tree)
        execute(argv, tree, {**env, "PYTHONPATH": str(tree)}, log, 600)
    return judge_baseline(read_junit(report), item["failure_contains"])


def run_control(root: Path, base: str, item: dict) -> Result:
    """PASS only when the test fails without the change and passes, unskipped, with it."""
    start, name = time.monotonic(), f"control-{item['id']}"
    status, before = run_baseline(root, base, item)
    if status == PASS:
        argv = test_argv(root, item["runner"], item["target"], item.get("select"), junit_path(root, name))
        needs = "E2E_BASE_URL" if item["runner"] == "playwright" else None
        select = item.get("select") if item["runner"] == "vitest" else None
        after = run_check(root, Check(name, argv, "regression", junit=item["runner"], timeout=900, needs_env=needs, select=select))
        skipped = after.status == PASS and not after.detail.endswith(" 0 skipped")
        status, before = (NOT_RUN if skipped else after.status), f"{before}; with the change: {after.detail}"
    return Result(name, status, before, round(time.monotonic() - start, 1))


# ---- ablation: an edit no test notices is either unnecessary or unproven

def hunks_of(root: Path, base: str, tree: str) -> tuple[list[Hunk], list[Result]]:
    """Every edit to existing backend Python, and the changed code this cannot take apart."""
    hunks, gaps = [], []
    for path in changed_paths(root, base, tree):
        if not re.match(r"(services/langgraph/(?!tests/)|scripts/).*\.py$", path):
            if re.search(r"\.(tsx?|sql)$", path) and not TEST_FILE.search(path):
                gaps.append(Result(f"ablate:{path}", NOT_RUN, "only backend Python is taken apart"))
            continue
        diff = subprocess.run(["git", "diff", "--no-renames", "--no-color", "--no-ext-diff", "-U1", base, tree, "--", path],
                              cwd=root, capture_output=True, text=True, check=True).stdout
        head, *parts = re.split(r"(?m)^(?=@@ )", diff)
        if "\nnew file mode" in head or "\ndeleted file mode" in head:
            gaps.append(Result(f"ablate:{path}", NOT_RUN, "a whole new or removed file is one edit, so its parts are not told apart"))
            continue
        hunks += [Hunk(f"{path}:{part.split('+', 1)[1].split()[0].split(',')[0]}", path, head + part) for part in parts]
    gaps += [Result(f"ablate:{h.id}", NOT_RUN, f"not tried: more than {MAX_HUNKS} edits") for h in hunks[MAX_HUNKS:]]
    return hunks[:MAX_HUNKS], gaps


def behaviour(source: str) -> str:
    """The code without comments, layout and docstrings, to tell whether an edit changes what runs."""
    parsed = ast.parse(source)
    for node in ast.walk(parsed):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node, clean=False) is not None:
            node.body = node.body[1:]
    return ast.dump(parsed)


def take_out(tree: Path, hunk: Hunk) -> Result | None:
    """Reverse one edit in a disposable checkout. A result means there is nothing to run."""
    before = behaviour((tree / hunk.path).read_text())
    done = subprocess.run(["git", "apply", "-R", "--unidiff-zero", "-"], cwd=tree, input=hunk.patch, capture_output=True, text=True)
    if done.returncode:
        return Result(f"ablate:{hunk.id}", BLOCKED, "cannot be taken out alone")
    try:
        after = behaviour((tree / hunk.path).read_text())
    except SyntaxError:
        return Result(f"ablate:{hunk.id}", BLOCKED, "cannot be taken out alone: the file no longer parses")
    return Result(f"ablate:{hunk.id}", PASS, "documentation or layout only") if before == after else None


def judge_ablation(junit: Junit | None) -> tuple[str, str]:
    if junit is None or not junit.executed:
        return BLOCKED, "the tests did not run without this edit"
    if not junit.failed:
        return NOT_RUN, "no test notices its removal: it is unnecessary or unproven"
    reason = next((line for line in junit.text.splitlines() if line.strip()), "a test failed")
    return PASS, f"noticed: {reason.strip()[:120]}"


def targets_for(root: Path, targets: list[str], hunk: Hunk) -> list[str]:
    """The contract's test files that name the edited module, or all of them. Fewer files can only miss a PASS, never invent one."""
    named = set(related_tests(root, [hunk.path])[0])
    return [t for t in targets if t in named] or targets


def ablate_one(root: Path, commit: str, targets: list[str], number: int, hunk: Hunk | None) -> Result:
    """Run the regression files without one edit, or with every edit when there is none to take out."""
    start, name = time.monotonic(), f"ablate-{number}"
    with checkout(root, commit) as tree:
        if hunk and (settled := take_out(tree, hunk)):
            return settled
        link_tools(root, tree)
        argv = (*test_argv(root, "pytest", " ".join(targets), None, junit_path(root, name)), "-x")
        code = execute(argv, tree, {**check_env(root, name), "PYTHONPATH": str(tree)}, root / OUT / f"{name}.log", 600)
    junit = read_junit(junit_path(root, name)) if code is not None else None
    status, detail = judge_ablation(junit) if hunk else ((PASS, "every edit in place") if code == 0 else (FAIL, "the tests fail with every edit in place"))
    return Result(f"ablate:{hunk.id}" if hunk else "ablate:none", status, detail, round(time.monotonic() - start, 1))


def cmd_ablate(root: Path, args: argparse.Namespace) -> int:
    contract = load_contract(root, args.contract)
    targets = sorted({r["target"].split("::")[0] for r in contract["regressions"] if r["runner"] == "pytest"})
    if not targets:
        raise ContractError("ablate needs a pytest regression")
    (root / OUT).mkdir(exist_ok=True)
    base, tree = git(root, "merge-base", contract["base"], "HEAD"), content_tree(root)
    commit, (hunks, results) = snapshot(root, tree), hunks_of(root, base, tree)
    results.insert(0, ablate_one(root, commit, targets, 0, None))
    if results[0].status == PASS:
        with ThreadPoolExecutor(CONCURRENCY) as pool:
            results += pool.map(lambda pair: ablate_one(root, commit, targets_for(root, targets, pair[1]), *pair), enumerate(hunks, start=1))
    for r in results:
        print(f"{r.status:8} {r.id:60} {r.detail} [{r.seconds:.0f}s]")
    (root / OUT / "ablation.json").write_text(json.dumps({"base": base, "tree": tree, "results": [asdict(r) for r in results]}, indent=2) + "\n")
    return verdict(results)[1]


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


def is_guard(root: Path, path: str) -> bool:
    """A file that decides what counts as proof, or a test that this change removes."""
    removed_test = bool(TEST_FILE.search(path)) and not (root / path).exists()
    return removed_test or any(fnmatch.fnmatchcase(path, g) for g in GUARDS)


def scope_result(root: Path, changed: list[str], scope: list[str]) -> Result:
    outside = [p for p in changed if not any(fnmatch.fnmatchcase(p, s) for s in scope)]
    unnamed = [p for p in changed if p not in outside and p not in scope and is_guard(root, p)]
    if not changed:
        return Result("scope", FAIL, "nothing changed")
    problems = [f"outside the frozen scope: {outside}"] if outside else []
    problems += [f"checks or removed tests that the scope must name exactly: {unnamed}"] if unnamed else []
    return Result("scope", FAIL if problems else PASS, "; ".join(problems) or f"{len(changed)} files in scope")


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


def failed_rounds(root: Path) -> dict[str, list[str]]:
    """Objective -> the versions that failed it. Kept apart from the receipt, so a rewritten contract cannot reset it."""
    try:
        rounds = json.loads((root / OUT / "rounds.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return rounds if isinstance(rounds, dict) else {}


def save_rounds(receipt: Receipt, code: int) -> None:
    rounds, head = failed_rounds(receipt.root), receipt.head
    if code == 1:
        head["failed_trees"] = sorted({*head["failed_trees"], head["tree"]})
    rounds[head["objective"]] = [] if code == 0 else head["failed_trees"]
    (receipt.root / OUT / "rounds.json").write_text(json.dumps(rounds, indent=2) + "\n")


def carried(old: dict, base: str, tree: str) -> dict[str, Result]:
    """Passing evidence for exactly this content and base. Anything else has to run again."""
    if (old.get("tree"), old.get("base")) != (tree, base):
        return {}
    return {r["id"]: Result(**{**r, "carried": True}) for r in old["results"] if r["status"] == PASS}


def blind_spots(root: Path, changed: list[str], check_ids: list[str]) -> list[Result]:
    """Backend tests in files this change edits that every passing check skipped. Its passes do not prove them."""
    edited = {Path(p).stem for p in changed if TARGETS["pytest"].fullmatch(p)}
    ran, skipped, unread = set(), {}, []
    for check_id in check_ids:
        try:
            cases = list(ET.parse(junit_path(root, check_id)).getroot().iter("testcase"))
        except (OSError, ET.ParseError):
            unread.append(Result(f"skips:{check_id}", NOT_RUN, "its test report is gone, so its skipped tests are unknown; use --fresh"))
            continue
        for case in cases:
            if edited & set(case.get("classname", "").split(".")):
                name, reason = (case.get("classname", ""), case.get("name", "")), case.find("skipped")
                if reason is None:
                    ran.add(name)
                else:
                    skipped[name] = reason.get("message", "")
    return unread + [Result(f"skipped:{name}", NOT_RUN, f"this change edits {module.split('.')[-1]}, but it did not run: {why}"[:240])
                     for (module, name), why in sorted(skipped.items()) if (module, name) not in ran]


def collect(receipt: Receipt, contract: dict, keep: dict[str, Result], only: list[str], wide: bool) -> None:
    root, base, tree = receipt.root, receipt.head["base"], receipt.head["tree"]
    plan, gaps = build_plan(root, base, tree, wide)
    known = {c.id for c in plan} | {f"control-{r['id']}" for r in contract["regressions"]}
    if unknown := set(only) - known:
        raise ContractError(f"unknown check {sorted(unknown)}; this change has {sorted(known)}")

    def wanted(check_id: str) -> bool:
        return check_id not in keep and (not only or check_id in only)

    changed = changed_paths(root, base, tree)
    for known_already in [scope_result(root, changed, contract["scope"]), merge_result(root, tree, contract), *gaps, *(keep[i] for i in sorted(known & keep.keys()))]:
        receipt.record(known_already)
    controls = [item for item in contract["regressions"] if wanted(f"control-{item['id']}")]
    first = [c for c in plan if c.phase == 0 and c.id not in keep and any(item["runner"] != "pytest" for item in controls)]
    if first:  # interface tests import the built packages, so a control must not meet an older build
        run_phases(root, first, receipt.record)
    for item in controls:
        receipt.record(run_control(root, base, item))
    run_phases(root, [c for c in plan if c not in first and wanted(c.id)], receipt.record)
    for missing in sorted(known - {r.id for r in receipt.results}):
        receipt.record(Result(missing, NOT_RUN, "not selected"))
    passed = {r.id for r in receipt.results if r.status == PASS}  # a report left by an older run proves nothing
    for hidden in blind_spots(root, changed, [c.id for c in plan if c.junit == "pytest" and c.id in passed]):
        receipt.record(hidden)


def finish(receipt: Receipt) -> int:
    status, code = verdict(receipt.results)
    save_rounds(receipt, code)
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
    failed = failed_rounds(root).get(contract["objective"], [])
    if len(failed) >= MAX_ROUNDS and tree not in failed:
        print(f"{MAX_ROUNDS} different versions have already failed this objective. Stop and report the cause.")
        return 4
    (root / OUT).mkdir(exist_ok=True)
    head = {"schema": SCHEMA, "objective": contract["objective"], "contract_sha256": sha,
            "head": git(root, "rev-parse", "HEAD"), "base": base, "tree": tree, "failed_trees": failed,
            **{field: str(contract[field]) for field in ("cause", "ruled_out") if contract.get(field)}}
    keep = {} if args.fresh else carried(old, base, tree)
    receipt = Receipt(root, head)
    collect(receipt, contract, keep, args.only, args.wide)
    return finish(receipt)


def cmd_graph(root: Path, args: argparse.Namespace) -> int:
    """Changed file -> the modules that import it -> the tests that name either. Then the callers a fix may have missed."""
    base, tree = git(root, "merge-base", args.base, "HEAD"), content_tree(root)
    changed = changed_paths(root, base, tree)
    for path in changed:
        direct, unnamed = related_tests(root, [path])
        users = importers_of(root, [path])
        reached = set(related_tests(root, users)[0]) - set(direct) if users else set()
        print(path + ("  (no backend test names it)" if unnamed else ""))
        for label, names in (("imported by", users), ("tested by", direct), ("reached by", sorted(reached))):
            shown = [n for n in names if n not in REPOSITORY_WIDE and n != path]
            if shown:
                print(f"  {label:12} {', '.join(Path(n).name for n in shown[:8])}{f' and {len(shown) - 8} more' if len(shown) > 8 else ''}")
    missed = remaining_calls(root, base, changed)
    if missed:
        print("\nThis change took out a call that other places still make. Check each for the same fault:")
        print("\n".join(f"  {line}" for line in missed[:MAX_CALLS]))
        if len(missed) > MAX_CALLS:
            print(f"  and {len(missed) - MAX_CALLS} more, not shown")
    return 0


def _rows(results: list[dict]) -> list[str]:
    return [f"| `{r['id']}` | {r['status']} | {r['detail'].replace('|', '/')} |" for r in results]


def cmd_compile(root: Path, _args: argparse.Namespace) -> int:
    """Print the last receipt as Markdown. Refuses when the content has moved on, so a report cannot outlive its proof."""
    try:
        receipt = json.loads((root / OUT / "receipt.json").read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"no readable receipt: {exc}") from exc
    tree = content_tree(root)
    if receipt["tree"] != tree or receipt["status"] == "IN_PROGRESS":
        print("The receipt does not describe this content, or its run was interrupted. Run the contract again.", file=sys.stderr)
        return 3
    lines = [f"**{receipt['status']}**: {receipt['objective']}", ""]
    lines += [f"- {label}: {receipt[field]}" for field, label in (("cause", "Cause"), ("ruled_out", "Ruled out")) if receipt.get(field)]
    lines += [f"- Content `{tree[:12]}`, base `{receipt['base'][:12]}`", "", "| Check | Result | Detail |", "|---|---|---|", *_rows(receipt["results"])]
    try:
        ablation = json.loads((root / OUT / "ablation.json").read_text())
    except (OSError, json.JSONDecodeError):
        ablation = {}
    if (ablation.get("tree"), ablation.get("base")) == (tree, receipt["base"]):
        lines += ["", "Each edit taken out alone:", "", "| Edit | Result | Detail |", "|---|---|---|", *_rows(ablation["results"])]
    print("\n".join([*lines, "", f"Not covered: {', '.join(receipt['outside_this_run'])}. This approves nothing."]))
    return 0


def cmd_plan(root: Path, args: argparse.Namespace) -> int:
    contract = load_contract(root, args.contract) if args.contract else None
    base, tree = git(root, "merge-base", contract["base"] if contract else args.base, "HEAD"), content_tree(root)
    plan, gaps = build_plan(root, base, tree, args.wide)
    scope = scope_result(root, changed_paths(root, base, tree), contract["scope"]) if contract else None
    if contract and scope:
        print(f"{scope.status:8} scope: {scope.detail}")
        merge = merge_result(root, tree, contract)
        print(f"{merge.status:8} merges: {merge.detail}")
        for item in contract["regressions"]:
            print(f"control  control-{item['id']:12} {item['target']} must fail without the change with {item['failure_contains']!r}")
    for c in sorted(plan, key=lambda c: c.phase):
        print(f"phase {c.phase}  {c.id:20} {c.why}\n         {' '.join(c.argv)}")
    for g in gaps:
        print(f"gap      {g.id}: {g.detail}")
    return 1 if scope and scope.status != PASS else 0


COMMANDS = {"graph": cmd_graph, "plan": cmd_plan, "run": cmd_run, "ablate": cmd_ablate, "compile": cmd_compile}


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="show the checks this change needs")
    plan.add_argument("--base", default="origin/master")
    plan.add_argument("--contract", type=Path, help="also check this contract's scope and list its controls")
    run = sub.add_parser("run", help="run the checks and write a receipt")
    run.add_argument("--contract", type=Path, required=True)
    run.add_argument("--only", nargs="+", default=[], metavar="CHECK", help="run these; the rest stay NOT_RUN or carried")
    run.add_argument("--fresh", action="store_true", help="ignore earlier evidence")
    graph = sub.add_parser("graph", help="show what the change reaches")
    graph.add_argument("--base", default="origin/master")
    ablate = sub.add_parser("ablate", help="take out one edit at a time and see whether a test notices")
    ablate.add_argument("--contract", type=Path, required=True)
    sub.add_parser("compile", help="print the last receipt as Markdown, if it still fits the content")
    for command in (plan, run):
        command.add_argument("--wide", action="store_true", help="include slow tests that reach the change only through an importing module")
    args = parser.parse_args(argv)
    try:
        return COMMANDS[args.command](root or Path(__file__).resolve().parents[1], args)
    except ContractError as exc:
        print(f"amcos_pipeline: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
