#!/usr/bin/env python3
"""Provision this checkout's development dependencies, then hand readiness to the doctor.

    python3 scripts/dev_bootstrap.py                  # frontend + backend + workspace packages
    python3 scripts/dev_bootstrap.py --with-browser   # also the Chromium pinned by apps/web's Playwright
    python3 scripts/dev_bootstrap.py --doctor         # then run scripts/amc_doctor.py for readiness
    python3 scripts/dev_bootstrap.py --cloud --with-browser --doctor   # Claude Code cloud setup script
    python3 scripts/dev_bootstrap.py --plan           # print what would run; change nothing

The bootstrap installs only what the repository declares: the pnpm version (and SHA-512) in
package.json's packageManager, pnpm-lock.yaml with --frozen-lockfile, and the backend's own
pyproject extras in a Python 3.11 .venv (CI's version). It never upgrades a pin, regenerates a
lockfile, deletes a virtualenv, starts a server, reads a secret or calls a model provider.

A finished install is BOOTSTRAP status only. Whether the environment can run the system is the
doctor's verdict (READY | DEGRADED | BLOCKED); without --doctor it is reported as UNVERIFIED.

Exit codes: 0 READY, 1 PARTIAL or FAILED, 2 BLOCKED (wrong checkout or unusable toolchain).
--cloud always exits 0 so the session can start and finish setup, and prints the real status.
Evidence (status JSON + one redacted log per phase) goes to .amc-bootstrap/ (gitignored).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.doctor.redact import redact  # noqa: E402  - stdlib only, shared with the doctor

SCHEMA_ID = "amc-bootstrap/v1"
REPO_NAME = "agent-mission-control-os"
UPSTREAM_SLUG = "eyeszik/agent-mission-control-os"
BACKEND_PYTHON = (3, 11)
BACKEND_EXTRAS = "dev,rendering"
MIN_NODE = (22, 12)
EVIDENCE_DIR = ".amc-bootstrap"
GRACE_SECONDS = 20
DOCTOR_EXIT = {0: "READY", 1: "DEGRADED", 2: "BLOCKED"}
OK_STATES = frozenset({"PASS", "SKIPPED"})


@dataclass
class Phase:
    """One provisioning step. status: PASS | FAIL | BLOCKED | SKIPPED | NOT_RUN."""

    name: str
    status: str = "NOT_RUN"
    detail: str = ""
    duration_s: float = 0.0
    commands: list = field(default_factory=list)
    exit_codes: list = field(default_factory=list)


@dataclass
class Outcome:
    returncode: int
    output: str
    timed_out: bool = False


Runner = Callable[[Sequence[str], Path, int, Mapping[str, str]], Outcome]


# ---------------------------------------------------------------- process control

def _group_alive(proc: subprocess.Popen) -> bool:
    """True while any member of the process group exists; reaps the leader so a zombie does not count."""
    proc.poll()
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # a member exists but changed credentials: still alive
        return True
    return True


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def _stop_group(proc: subprocess.Popen) -> None:
    """SIGTERM the whole group, wait for every member (not only the leader), then SIGKILL what remains."""
    _signal_group(proc, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_SECONDS
    while _group_alive(proc) and time.monotonic() < deadline:
        time.sleep(0.1)
    if _group_alive(proc):
        _signal_group(proc, signal.SIGKILL)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _drain(proc: subprocess.Popen) -> str:
    """Collect what is left on the pipe, bounded: a process that escaped the group may still hold it."""
    try:
        out, _ = proc.communicate(timeout=5)
        return out or ""
    except subprocess.TimeoutExpired as exc:
        partial = exc.output or ""
        partial = partial.decode(errors="replace") if isinstance(partial, bytes) else partial
        return f"{partial}\n[output pipe still held by a process outside the group; stopped reading]"


def run_bounded(argv: Sequence[str], cwd: Path, timeout: int, env: Mapping[str, str]) -> Outcome:
    """Run argv (no shell) in its own process group, so a timeout stops descendants too."""
    try:
        proc = subprocess.Popen(list(argv), cwd=cwd, env=dict(env), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)
    except OSError as exc:  # executable missing or not runnable: report it, never raise
        return Outcome(127, f"{argv[0]}: {exc}")
    try:
        out, _ = proc.communicate(timeout=timeout)
        return Outcome(proc.returncode, out or "")
    except subprocess.TimeoutExpired:
        _stop_group(proc)
        out = _drain(proc)
        return Outcome(124, f"{out}\n[timeout after {timeout}s; process group stopped]", timed_out=True)


# ---------------------------------------------------------------- context

@dataclass
class Context:
    root: Path
    env: dict
    runner: Runner
    timeouts: dict
    evidence: Path
    plan_only: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, phase: Phase, argv: Sequence[str], timeout_key: str) -> Outcome:
        """Run one command for a phase, recording argv, exit code and a redacted log."""
        phase.commands.append(list(argv))
        if self.plan_only:
            phase.exit_codes.append(None)
            return Outcome(0, "[plan] not executed")
        outcome = self.runner(argv, self.root, self.timeouts[timeout_key], self.env)
        phase.exit_codes.append(outcome.returncode)
        self._log(phase.name, argv, outcome)
        return outcome

    def _log(self, name: str, argv: Sequence[str], outcome: Outcome) -> None:
        text = redact(f"$ {' '.join(argv)}\n{outcome.output}\n[exit {outcome.returncode}]\n", self.env)
        with self.lock:
            self.evidence.mkdir(parents=True, exist_ok=True)
            with (self.evidence / f"{name}.log").open("a", encoding="utf-8") as handle:
                handle.write(text)


def _tail(text: str, limit: int = 300) -> str:
    """One line for the summary: the last error-looking lines, else the last lines (full text is in the log)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not set(ln.strip()) <= set("+-=|─│╭╮╰╯ ")]
    errors = [ln for ln in lines if "ERR" in ln or "rror" in ln or "denied" in ln.lower()]
    return redact(" | ".join((errors or lines)[-2:])[-limit:])


def _version(text: str) -> tuple[int, ...]:
    digits = text.strip().lstrip("v").split("-")[0].split(".")
    return tuple(int(d) for d in digits if d.isdigit())


def _sha256(path: Path) -> Optional[str]:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


# ---------------------------------------------------------------- B01 LOCATE

def _package_json(root: Path) -> dict:
    try:
        return json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _git(ctx: Context, *args: str) -> str:
    proc = ctx.runner(["git", *args], ctx.root, 20, ctx.env)
    return proc.output.strip() if proc.returncode == 0 else ""


def locate(ctx: Context, phase: Phase) -> dict:
    """Refuse anything that is not an AMCOS checkout at its git top level."""
    facts: dict = {}
    if _package_json(ctx.root).get("name") != REPO_NAME:
        return _block(phase, f"package.json name is not {REPO_NAME!r}: not an AMCOS checkout", facts)
    if not (ctx.root / "services/langgraph/pyproject.toml").is_file():
        return _block(phase, "services/langgraph/pyproject.toml missing: incomplete checkout", facts)
    top = _git(ctx, "rev-parse", "--show-toplevel")
    if top and Path(top).resolve() != ctx.root.resolve():
        return _block(phase, f"repository root is {top}, not {ctx.root}", facts)
    origin = redact(_git(ctx, "remote", "get-url", "origin"))
    facts.update(head=_git(ctx, "rev-parse", "HEAD") or "unknown",
                 branch=_git(ctx, "branch", "--show-current") or "detached",
                 origin_matches_upstream=str(UPSTREAM_SLUG in origin).lower(),
                 dirty_paths=str(len([ln for ln in _git(ctx, "status", "--porcelain").splitlines() if ln])))
    phase.status, phase.detail = "PASS", f"{facts['branch']} @ {facts['head'][:12]}"
    return facts


def _block(phase: Phase, why: str, facts: dict) -> dict:
    phase.status, phase.detail = "BLOCKED", why
    return facts


# ---------------------------------------------------------------- B02 PREFLIGHT

def pinned_pnpm(root: Path) -> str:
    """packageManager verbatim (pnpm@X.Y.Z+sha512.…), or '' when it does not pin pnpm."""
    spec = str(_package_json(root).get("packageManager", ""))
    return spec if spec.startswith("pnpm@") else ""


def preflight(ctx: Context, phase: Phase) -> dict:
    """Facts the install phases need; a missing Node blocks the frontend, nothing else."""
    tools = {name: shutil.which(name, path=ctx.env.get("PATH")) for name in
             ("node", "corepack", "pnpm", "uv", "python3.11", "git")}
    node = ctx.runner(["node", "--version"], ctx.root, 20, ctx.env) if tools["node"] else Outcome(127, "")
    facts = {k: ("present" if v else "absent") for k, v in tools.items()}
    facts["node_version"] = node.output.strip() or "absent"
    facts["node_ok"] = str(bool(node.output) and _version(node.output)[:2] >= MIN_NODE).lower()
    facts["pnpm_spec"] = pinned_pnpm(ctx.root) or "unpinned"
    free = shutil.disk_usage(ctx.root).free
    facts["disk_free_gib"] = f"{free / 2**30:.1f}"
    problems = [p for p, bad in (("Node >=22.12 missing", facts["node_ok"] != "true"),
                                 ("no uv and no python3.11", not (tools["uv"] or tools["python3.11"])),
                                 ("under 3 GiB disk free", free < 3 * 2**30)) if bad]
    phase.status = "PASS" if not problems else "FAIL"
    phase.detail = "; ".join(problems) or f"node {facts['node_version']}, pnpm pin {facts['pnpm_spec'][:18]}"
    return facts


# ---------------------------------------------------------------- B04 FRONTEND

def _pnpm_matches(ctx: Context, spec: str) -> bool:
    want = spec.split("+")[0].split("@")[-1]
    have = ctx.runner(["pnpm", "--version"], ctx.root, 30, ctx.env)
    return have.returncode == 0 and have.output.strip() == want


def frontend(ctx: Context, phase: Phase, facts: dict) -> None:
    """Pinned pnpm (reused if already exact, else via corepack), then a frozen-lockfile install."""
    if facts.get("node_ok") != "true":
        return _set(phase, "BLOCKED", f"Node {facts.get('node_version')} does not satisfy >=22.12.0")
    spec = pinned_pnpm(ctx.root)
    if not spec:
        return _set(phase, "BLOCKED", "package.json packageManager does not pin pnpm")
    if ctx.plan_only or not _pnpm_matches(ctx, spec):  # a corepack shim downloads pnpm when probed
        for argv in (["corepack", "enable"], ["corepack", "prepare", spec, "--activate"]):
            step = ctx.run(phase, argv, "frontend")
            if step.returncode != 0:
                return _set(phase, "FAIL", f"{' '.join(argv[:2])}: {_tail(step.output)}")
    install = ctx.run(phase, ["pnpm", "install", "--frozen-lockfile"], "frontend")
    if install.returncode != 0:
        return _set(phase, "FAIL", _install_hint(install, "pnpm install --frozen-lockfile"))
    _set(phase, "PASS", f"lockfile sha256 {(_sha256(ctx.root / 'pnpm-lock.yaml') or '')[:12]}")


def _install_hint(outcome: Outcome, what: str) -> str:
    if outcome.timed_out:
        return (f"{what} timed out and was stopped; rerun the bootstrap (installs are idempotent) "
                f"after checking no installer is still running")
    return f"{what} failed: {_tail(outcome.output)}"


def _set(phase: Phase, status: str, detail: str) -> None:
    phase.status, phase.detail = status, detail


# ---------------------------------------------------------------- B05 BACKEND

def venv_python(root: Path) -> Path:
    return root / ".venv" / "bin" / "python"


def _venv_version(ctx: Context) -> Optional[tuple[int, ...]]:
    """None only when .venv is absent; () when it exists but its interpreter is missing or broken."""
    if not os.path.lexists(ctx.root / ".venv"):
        return None
    py = venv_python(ctx.root)
    if not py.exists():  # e.g. a dangling symlink after the base interpreter was removed
        return ()
    out = ctx.runner([str(py), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], ctx.root, 30, ctx.env)
    return _version(out.output) if out.returncode == 0 else ()


def _create_venv(ctx: Context, phase: Phase, facts: dict) -> Optional[Outcome]:
    if facts.get("uv") == "present":
        return ctx.run(phase, ["uv", "venv", "--python", "3.11", ".venv"], "backend")
    if facts.get("python3.11") == "present":
        return ctx.run(phase, ["python3.11", "-m", "venv", ".venv"], "backend")
    return None


def _install_argv(facts: dict, root: Path) -> list[str]:
    target = f"./services/langgraph[{BACKEND_EXTRAS}]"
    if facts.get("uv") == "present":
        return ["uv", "pip", "install", "--python", str(venv_python(root)), "-e", target]
    return [str(venv_python(root)), "-m", "pip", "install", "-e", target]


def backend(ctx: Context, phase: Phase, facts: dict) -> None:
    """A Python 3.11 .venv (created if absent, never deleted) with the backend's declared extras."""
    have = _venv_version(ctx)
    if have is None:
        made = _create_venv(ctx, phase, facts)
        if made is None:
            return _set(phase, "BLOCKED", "neither uv nor python3.11 is available to create .venv")
        if made.returncode != 0:
            return _set(phase, "FAIL", f"creating .venv failed: {_tail(made.output)}")
    elif not ctx.plan_only and have[:2] != BACKEND_PYTHON:
        return _set(phase, "FAIL", f".venv is Python {'.'.join(map(str, have)) or 'unusable'}, CI uses 3.11; "
                                   f"move it aside (mv .venv .venv.old) and rerun. Nothing was deleted.")
    install = ctx.run(phase, _install_argv(facts, ctx.root), "backend")
    if install.returncode != 0:
        return _set(phase, "FAIL", _install_hint(install, "backend install"))
    _set(phase, "PASS", f"extras [{BACKEND_EXTRAS}], pyproject sha256 "
                        f"{(_sha256(ctx.root / 'services/langgraph/pyproject.toml') or '')[:12]}")


# ---------------------------------------------------------------- package builds, browser, doctor

PACKAGE_BUILDS = (
    ["pnpm", "--filter", "@amc/shared", "build"],               # apps/web imports its dist
    ["pnpm", "--filter", "./packages/*", "--filter", "!@amc/shared", "build"],
)


def build_packages(ctx: Context, phase: Phase, frontend_phase: Phase) -> None:
    """Build workspace packages in CI's order; needs the frontend install."""
    if frontend_phase.status != "PASS":
        return _set(phase, "BLOCKED", f"waiting on frontend ({frontend_phase.status})")
    for argv in PACKAGE_BUILDS:
        step = ctx.run(phase, argv, "build")
        if step.returncode != 0:
            return _set(phase, "FAIL", _install_hint(step, " ".join(argv)))
    _set(phase, "PASS", "@amc/shared, then every other ./packages/* workspace")


def browser(ctx: Context, phase: Phase, frontend_phase: Phase) -> None:
    """The Chromium revision apps/web's pinned @playwright/test expects (no system packages)."""
    if frontend_phase.status != "PASS":
        return _set(phase, "BLOCKED", f"waiting on frontend ({frontend_phase.status})")
    step = ctx.run(phase, ["pnpm", "--filter", "@amc/web", "exec", "playwright", "install", "chromium"],
                   "browser")
    if step.returncode != 0:
        return _set(phase, "FAIL", _install_hint(step, "playwright install chromium"))
    _set(phase, "PASS", "installed or already present; the doctor proves it launches")


def doctor(ctx: Context, phase: Phase, backend_phase: Phase) -> str:
    """Readiness is the doctor's verdict, not ours. Returns READY | DEGRADED | BLOCKED | UNVERIFIED."""
    if backend_phase.status != "PASS":
        _set(phase, "BLOCKED", f"waiting on backend ({backend_phase.status})")
        return "UNVERIFIED"
    argv = [str(venv_python(ctx.root)), "scripts/amc_doctor.py", "run", "--json", "--out", EVIDENCE_DIR]
    step = ctx.run(phase, argv, "doctor")
    verdict = DOCTOR_EXIT.get(step.returncode, "UNVERIFIED") if not ctx.plan_only else "UNVERIFIED"
    status = "PASS" if verdict in ("READY", "DEGRADED") else "FAIL"
    _set(phase, status if not ctx.plan_only else "NOT_RUN", f"doctor verdict {verdict} (see {EVIDENCE_DIR}/)")
    return verdict


# ---------------------------------------------------------------- orchestration and status

def overall(phases: Sequence[Phase]) -> str:
    """READY | PARTIAL | FAILED | BLOCKED, from install phases only (never from the doctor)."""
    by_name = {p.name: p for p in phases}
    if by_name["locate"].status == "BLOCKED":
        return "BLOCKED"
    install = [p for p in phases if p.name not in ("locate", "preflight", "doctor")]
    if all(p.status in OK_STATES for p in install):
        return "READY"
    if any(p.status == "PASS" for p in install):
        return "PARTIAL"
    if all(p.status == "BLOCKED" for p in install):
        return "BLOCKED"
    return "FAILED"


def _timed(phase: Phase, fn: Callable[[], object]) -> object:
    start = time.monotonic()
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - one phase's fault must not hide the others' results
        _set(phase, "FAIL", f"bootstrap error: {type(exc).__name__}: {_tail(str(exc))}")
        return None
    finally:
        phase.duration_s = round(time.monotonic() - start, 1)


def _installs(ctx: Context, args: argparse.Namespace, phases: dict, facts: dict) -> None:
    """Frontend and backend touch disjoint trees, so they run concurrently; results stay separate."""
    jobs = []
    if not args.skip_frontend:
        jobs.append(threading.Thread(target=_timed, args=(phases["frontend"],
                                     lambda: frontend(ctx, phases["frontend"], facts))))
    if not args.skip_backend:
        jobs.append(threading.Thread(target=_timed, args=(phases["backend"],
                                     lambda: backend(ctx, phases["backend"], facts))))
    for job in jobs:
        job.start()
    for job in jobs:
        job.join()
    for name, skipped in (("frontend", args.skip_frontend), ("backend", args.skip_backend)):
        if skipped:
            _set(phases[name], "SKIPPED", f"--skip-{name}")


def execute(ctx: Context, args: argparse.Namespace) -> dict:
    names = ("locate", "preflight", "frontend", "backend", "packages", "browser", "doctor")
    phases = {n: Phase(n) for n in names}
    facts = _timed(phases["locate"], lambda: locate(ctx, phases["locate"])) or {}
    if phases["locate"].status == "PASS":
        facts.update(_timed(phases["preflight"], lambda: preflight(ctx, phases["preflight"])) or {})
        _installs(ctx, args, phases, facts)
        _optional(ctx, args, phases)
    verdict = "UNVERIFIED"
    if args.doctor and phases["locate"].status == "PASS":
        verdict = _timed(phases["doctor"], lambda: doctor(ctx, phases["doctor"], phases["backend"])) or "UNVERIFIED"
    return _report(ctx, list(phases.values()), facts, verdict)


def _optional(ctx: Context, args: argparse.Namespace, phases: dict) -> None:
    if args.skip_frontend or args.skip_build:
        _set(phases["packages"], "SKIPPED", "--skip-build" if args.skip_build else "--skip-frontend")
    else:
        _timed(phases["packages"], lambda: build_packages(ctx, phases["packages"], phases["frontend"]))
    if args.with_browser and not args.skip_frontend:
        _timed(phases["browser"], lambda: browser(ctx, phases["browser"], phases["frontend"]))
    else:
        _set(phases["browser"], "SKIPPED", "pass --with-browser to install the pinned Chromium")


def _report(ctx: Context, phases: list, facts: dict, verdict: str) -> dict:
    for p in phases:
        if ctx.plan_only and p.name not in ("locate", "preflight") and p.status == "PASS":
            _set(p, "NOT_RUN", "[plan] " + " && ".join(" ".join(c) for c in p.commands))
        p.detail = redact(p.detail, ctx.env)  # details quote tool output; mask env secret values too
    return {
        "schema_id": SCHEMA_ID,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "plan_only": ctx.plan_only,
        "bootstrap_status": "NOT_RUN" if ctx.plan_only else overall(phases),
        "environment_status": verdict,
        "inputs": {"package_json": _sha256(ctx.root / "package.json"),
                   "pnpm_lock": _sha256(ctx.root / "pnpm-lock.yaml"),
                   "pyproject": _sha256(ctx.root / "services/langgraph/pyproject.toml")},
        "facts": {k: redact(str(v), ctx.env) for k, v in facts.items()},
        "phases": [asdict(p) for p in phases],
    }


def render(report: dict) -> str:
    lines = [f"=== AMCOS BOOTSTRAP: {report['bootstrap_status']} "
             f"(environment: {report['environment_status']}) ==="]
    for p in report["phases"]:
        lines.append(f"  {p['status']:8s} {p['name']:9s} {p['duration_s']:>6.1f}s  {p['detail']}")
    if report["environment_status"] == "UNVERIFIED":
        lines.append("Readiness not established: run `python scripts/amc_doctor.py run` (or rerun with --doctor).")
    if report["bootstrap_status"] not in ("READY", "NOT_RUN"):
        lines.append(f"Setup is incomplete: read {EVIDENCE_DIR}/<phase>.log, fix the cause, rerun this script.")
    lines.append("No servers started, no secrets read, no commits, pushes or deployments.")
    return "\n".join(lines)


def exit_code(report: dict, cloud: bool) -> int:
    if cloud or report["bootstrap_status"] in ("READY", "NOT_RUN"):
        return 0
    return 2 if report["bootstrap_status"] == "BLOCKED" else 1


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cloud", action="store_true", help="always exit 0 (Claude Code setup script)")
    parser.add_argument("--with-browser", action="store_true", help="install the pinned Playwright Chromium")
    parser.add_argument("--doctor", action="store_true", help="run scripts/amc_doctor.py afterwards")
    parser.add_argument("--plan", action="store_true", help="print the commands; execute nothing")
    parser.add_argument("--skip-frontend", action="store_true")
    parser.add_argument("--skip-backend", action="store_true")
    parser.add_argument("--skip-build", action="store_true", help="skip workspace package builds")
    parser.add_argument("--json", action="store_true", help="print the status JSON instead of the table")
    parser.add_argument("--timeout", type=int, default=300, help="seconds per install phase (default 300)")
    return parser.parse_args(argv)


def make_context(args: argparse.Namespace, root: Path = ROOT, runner: Runner = run_bounded,
                 env: Optional[Mapping[str, str]] = None) -> Context:
    environ = dict(os.environ if env is None else env)
    environ.setdefault("COREPACK_ENABLE_DOWNLOAD_PROMPT", "0")
    environ.setdefault("CI", "true")  # non-interactive pnpm; never a TTY prompt during setup
    timeouts = {"frontend": args.timeout, "backend": args.timeout, "build": args.timeout,
                "browser": args.timeout, "doctor": max(args.timeout, 300)}
    return Context(root, environ, runner, timeouts, root / EVIDENCE_DIR, plan_only=args.plan)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    ctx = make_context(args)
    if not args.plan and ctx.evidence.is_dir():
        for old in ctx.evidence.glob("*.log"):
            old.unlink()  # logs describe this run only; the directory is gitignored evidence
    report = execute(ctx, args)
    if not args.plan:
        ctx.evidence.mkdir(parents=True, exist_ok=True)
        (ctx.evidence / "status.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    try:
        print(json.dumps(report, indent=2) if args.json else render(report), flush=True)
    except BrokenPipeError:  # reader went away (e.g. `| head`); status.json already holds the result
        sys.stdout = open(os.devnull, "w")  # noqa: SIM115 - keeps interpreter shutdown from re-raising
    return exit_code(report, args.cloud)


if __name__ == "__main__":
    raise SystemExit(main())
