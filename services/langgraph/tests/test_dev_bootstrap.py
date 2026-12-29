"""scripts/dev_bootstrap.py: identity, failure semantics, bounded processes, secret-safe evidence.

Installs are faked with a scripted runner, so these tests never touch the network, the real
.venv or node_modules. One test runs a real process tree to prove a timeout stops grandchildren.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import dev_bootstrap as boot

ROOT = Path(__file__).resolve().parents[3]

PNPM_SPEC = "pnpm@10.29.3+sha512.abc"
FAKE_TOOLS = ("node", "corepack", "pnpm", "uv", "python3.11", "git")


def make_repo(tmp: Path, name: str = "agent-mission-control-os", tools: tuple = FAKE_TOOLS) -> dict:
    (tmp / "services/langgraph").mkdir(parents=True)
    (tmp / "services/langgraph/pyproject.toml").write_text("[project]\nname='amc-langgraph'\n")
    (tmp / "package.json").write_text(json.dumps({"name": name, "packageManager": PNPM_SPEC}))
    (tmp / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    bindir = tmp / "fakebin"
    bindir.mkdir()
    for tool in tools:
        (bindir / tool).write_text("#!/bin/sh\nexit 0\n")
        (bindir / tool).chmod(0o755)
    return {"PATH": str(bindir)}


class FakeRunner:
    """Answers by argv prefix; records every call. Unlisted commands succeed silently."""

    def __init__(self, answers: dict | None = None):
        self.calls: list[list[str]] = []
        self.answers = {"node --version": boot.Outcome(0, "v22.23.5\n"),
                        "pnpm --version": boot.Outcome(0, "10.29.3\n"),
                        "git rev-parse --show-toplevel": boot.Outcome(1, ""),
                        **(answers or {})}

    def __call__(self, argv, cwd, timeout, env):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        for prefix, outcome in self.answers.items():
            if joined.startswith(prefix) or (prefix.startswith("*") and prefix[1:] in joined):
                return outcome
        return boot.Outcome(0, "ok")


def run(tmp: Path, env: dict, runner: FakeRunner, *flags: str) -> dict:
    args = boot.parse_args(list(flags))
    ctx = boot.make_context(args, root=tmp, runner=runner, env=env)
    return boot.execute(ctx, args)


def phase(report: dict, name: str) -> dict:
    return next(p for p in report["phases"] if p["name"] == name)


def test_unrelated_repository_is_blocked_before_anything_runs(tmp_path):
    env = make_repo(tmp_path, name="trader-workspace")
    runner = FakeRunner()
    report = run(tmp_path, env, runner, "--with-browser")
    assert report["bootstrap_status"] == "BLOCKED"
    assert phase(report, "locate")["status"] == "BLOCKED"
    assert runner.calls == []
    assert boot.exit_code(report, cloud=False) == 2
    assert boot.exit_code(report, cloud=True) == 0  # the session may start; status says BLOCKED


def test_incomplete_checkout_is_blocked(tmp_path):
    env = make_repo(tmp_path)
    (tmp_path / "services/langgraph/pyproject.toml").unlink()
    report = run(tmp_path, env, FakeRunner())
    assert report["bootstrap_status"] == "BLOCKED"
    assert "pyproject" in phase(report, "locate")["detail"]


def test_all_phases_succeed_with_only_frozen_pinned_installs(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner({"uv venv": boot.Outcome(0, "created")})
    report = run(tmp_path, env, runner, "--with-browser")
    assert report["bootstrap_status"] == "READY"
    assert report["environment_status"] == "UNVERIFIED"  # an install is not readiness
    joined = [" ".join(c) for c in runner.calls]
    assert "pnpm install --frozen-lockfile" in joined
    assert any(c.startswith("uv pip install") and "[dev,rendering]" in c for c in joined)
    forbidden = ("pnpm add", "pnpm up", "--no-frozen-lockfile", "--fix-lockfile", "lock --upgrade")
    assert not [c for c in joined for bad in forbidden if bad in c]
    assert not [c for c in runner.calls if c[0] in ("npm", "rm", "pip")]


def test_pnpm_is_pinned_through_corepack_only_when_the_version_differs(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner({"pnpm --version": boot.Outcome(0, "9.0.0\n")})
    run(tmp_path, env, runner)
    assert ["corepack", "prepare", PNPM_SPEC, "--activate"] in runner.calls
    exact = FakeRunner()
    run(tmp_path, env, exact)
    assert not [c for c in exact.calls if c[0] == "corepack"]


def test_backend_failure_is_partial_and_cloud_mode_still_reports_it(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner({"uv pip install": boot.Outcome(1, "No solution found when resolving")})
    report = run(tmp_path, env, runner)
    assert report["bootstrap_status"] == "PARTIAL"
    assert phase(report, "backend")["status"] == "FAIL"
    assert phase(report, "frontend")["status"] == "PASS"
    assert boot.exit_code(report, cloud=False) == 1
    assert boot.exit_code(report, cloud=True) == 0
    text = boot.render(report)
    assert "PARTIAL" in text and "Setup is incomplete" in text


def test_every_install_failing_is_failed_not_partial(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner({"pnpm install": boot.Outcome(1, "ERR_PNPM_FETCH_403"),
                         "uv pip install": boot.Outcome(2, "connection refused")})
    report = run(tmp_path, env, runner, "--with-browser")
    assert report["bootstrap_status"] == "FAILED"
    assert phase(report, "packages")["status"] == "BLOCKED"
    assert phase(report, "browser")["status"] == "BLOCKED"


def test_timeout_says_stopped_and_how_to_recover(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner({"pnpm install": boot.Outcome(124, "partial output", timed_out=True)})
    report = run(tmp_path, env, runner)
    detail = phase(report, "frontend")["detail"]
    assert "timed out" in detail and "no installer is still running" in detail
    assert report["bootstrap_status"] == "PARTIAL"


def test_old_node_blocks_frontend_and_dependents_only(tmp_path):
    env = make_repo(tmp_path)
    report = run(tmp_path, env, FakeRunner({"node --version": boot.Outcome(0, "v20.11.0\n")}), "--with-browser")
    assert [phase(report, n)["status"] for n in ("frontend", "packages", "browser")] == ["BLOCKED"] * 3
    assert phase(report, "backend")["status"] == "PASS"
    assert phase(report, "preflight")["status"] == "FAIL"


def test_missing_python_tooling_blocks_backend(tmp_path):
    env = make_repo(tmp_path, tools=("node", "corepack", "pnpm", "git"))
    report = run(tmp_path, env, FakeRunner())
    assert phase(report, "backend")["status"] == "BLOCKED"
    assert "uv" in phase(report, "backend")["detail"]


def test_wrong_python_venv_is_reported_and_never_deleted(tmp_path):
    env = make_repo(tmp_path)
    venv_py = tmp_path / ".venv/bin/python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("")
    runner = FakeRunner({"*import sys": boot.Outcome(0, "3.12\n")})
    report = run(tmp_path, env, runner)
    assert phase(report, "backend")["status"] == "FAIL"
    assert "mv .venv .venv.old" in phase(report, "backend")["detail"]
    assert venv_py.exists()
    assert not [c for c in runner.calls if "uv" in c[0] or c[:2] == ["rm", "-rf"]]


def test_venv_with_a_dangling_interpreter_is_reported_and_never_recreated(tmp_path):
    env = make_repo(tmp_path)
    venv = tmp_path / ".venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin/python").symlink_to(tmp_path / "removed-base-interpreter")
    (venv / "keep.txt").write_text("user data")
    runner = FakeRunner()
    report = run(tmp_path, env, runner)
    assert phase(report, "backend")["status"] == "FAIL"
    assert "mv .venv .venv.old" in phase(report, "backend")["detail"]
    assert (venv / "keep.txt").read_text() == "user data"
    assert not [c for c in runner.calls if c[:2] in (["uv", "venv"], ["python3.11", "-m"])]


def test_plan_mode_does_not_probe_pnpm_and_shows_the_conditional_pin(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner()
    report = run(tmp_path, env, runner, "--plan")
    assert not [c for c in runner.calls if c[0] in ("pnpm", "corepack")]
    assert ["corepack", "prepare", PNPM_SPEC, "--activate"] in phase(report, "frontend")["commands"]


def test_doctor_verdict_is_separate_from_bootstrap_status(tmp_path):
    env = make_repo(tmp_path)
    for code, verdict in ((0, "READY"), (1, "DEGRADED"), (2, "BLOCKED"), (3, "UNVERIFIED")):
        runner = FakeRunner({"*amc_doctor.py": boot.Outcome(code, "")})
        report = run(tmp_path, env, runner, "--doctor")
        assert report["bootstrap_status"] == "READY"
        assert report["environment_status"] == verdict


def test_secrets_never_reach_logs_or_status(tmp_path):
    secret = "real-provider-key-value-123456"
    env = {**make_repo(tmp_path), "GEMINI_API_KEY": secret}
    leaked = f"auth {secret} AIza{'x' * 30} https://user:pw@example.com/x"
    runner = FakeRunner({"pnpm install": boot.Outcome(1, leaked)})
    report = run(tmp_path, env, runner)
    evidence = (tmp_path / ".amc-bootstrap/frontend.log").read_text() + json.dumps(report)
    for needle in (secret, "AIza" + "x" * 30, "user:pw"):
        assert needle not in evidence


def test_plan_mode_executes_nothing_and_writes_nothing(tmp_path):
    env = make_repo(tmp_path)
    runner = FakeRunner()
    report = run(tmp_path, env, runner, "--plan", "--with-browser", "--doctor")
    read_only = {("git",), ("node", "--version")}
    assert all(tuple(c[:1]) in read_only or tuple(c[:2]) in read_only for c in runner.calls)
    assert report["bootstrap_status"] == "NOT_RUN"
    assert not [p for p in report["phases"][2:] if p["status"] == "PASS"]
    assert not (tmp_path / ".amc-bootstrap").exists()


def test_missing_executable_is_an_outcome_not_a_crash(tmp_path):
    outcome = boot.run_bounded(["definitely-not-a-real-binary-amc"], tmp_path, 5, dict(os.environ))
    assert outcome.returncode == 127


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_timeout_stops_the_whole_process_group(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    script = f"sleep 60 & echo $! > {pidfile}; wait"
    start = time.monotonic()
    outcome = boot.run_bounded(["bash", "-c", script], tmp_path, 1, dict(os.environ))
    assert outcome.timed_out and outcome.returncode == 124
    assert time.monotonic() - start < boot.GRACE_SECONDS
    grandchild = int(pidfile.read_text())
    time.sleep(0.2)
    assert not _running(grandchild)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_timeout_still_stops_a_child_that_ignores_sigterm_after_the_leader_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(boot, "GRACE_SECONDS", 1)
    pidfile = tmp_path / "stubborn.pid"
    child = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    leader = (f"import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
              f"open({str(pidfile)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    start = time.monotonic()
    outcome = boot.run_bounded([sys.executable, "-c", leader], tmp_path, 1, dict(os.environ))
    assert outcome.timed_out and outcome.returncode == 124
    assert time.monotonic() - start < 15
    time.sleep(0.2)
    assert not _running(int(pidfile.read_text()))


def _running(pid: int) -> bool:
    """Dead or a zombie counts as stopped: container init processes do not always reap orphans."""
    stat = Path(f"/proc/{pid}/stat")
    if stat.parent.parent.is_dir() and Path("/proc/self").exists():
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_summary_detail_is_the_error_line_not_a_banner(tmp_path):
    noisy = "Progress: resolved 170\n++++++++++\n ERR_PNPM_FETCH_403  GET https://r.invalid/x.tgz: Forbidden\n\nhint"
    detail = boot._tail(noisy)
    assert detail.startswith("ERR_PNPM_FETCH_403") and "\n" not in detail and "+++" not in detail


def test_cloud_mode_exits_zero_even_when_stdout_closes(tmp_path):
    """The real script, in a throwaway non-AMCOS checkout, so it stops at locate and installs nothing."""
    (tmp_path / "scripts/doctor").mkdir(parents=True)
    for rel in ("scripts/dev_bootstrap.py", "scripts/doctor/__init__.py", "scripts/doctor/redact.py"):
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "scripts/__init__.py").write_text("")
    (tmp_path / "package.json").write_text('{"name": "something-else"}')
    script = f"'{sys.executable}' scripts/dev_bootstrap.py --cloud | true; echo \"rc=${{PIPESTATUS[0]}}\""
    proc = subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert "rc=0" in proc.stdout, proc.stderr
    assert "Traceback" not in proc.stderr
    status = json.loads((tmp_path / ".amc-bootstrap/status.json").read_text())
    assert status["bootstrap_status"] == "BLOCKED"


GSTACK_HEADING = "### Optional: gstack skills"


def _documented_cloud_script() -> str:
    """The guide's Setup script with its optional gstack block pasted where the guide says to."""
    guide = (ROOT / "docs/dev-environment.md").read_text()
    assert GSTACK_HEADING in guide, "the setup guide does not say how to keep gstack"
    setup = re.search(r"\*\*Setup script\.\*\*.*?```bash\n(.*?)```", guide, re.S).group(1)
    block = re.search(re.escape(GSTACK_HEADING) + r".*?```bash\n(.*?)```", guide, re.S).group(1)
    anchor = "set -uo pipefail\n"
    assert setup.count(anchor) == 1
    return setup.replace(anchor, anchor + block)


@pytest.mark.parametrize("clone_exit", [0, 1], ids=["gstack-installs", "gstack-unreachable"])
def test_documented_cloud_script_installs_gstack_and_still_bootstraps(tmp_path, clone_exit):
    """Runs the documented text with stand-ins for git, gstack and the bootstrap: no network, no installs."""
    script = _documented_cloud_script()
    env = {**make_repo(tmp_path), "HOME": str(tmp_path / "home")}
    env["PATH"] += os.pathsep + os.environ["PATH"]
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/dev_bootstrap.py").write_text("import sys\nprint('BOOTSTRAP', *sys.argv[1:])\n")
    # `git clone … <dir>`: the last argument is the target; the stand-in setup echoes its arguments.
    (tmp_path / "fakebin/git").write_text(
        f"#!/bin/bash\n[ {clone_exit} = 0 ] || exit 1\nmkdir -p \"${{@: -1}}\"\n"
        "printf '#!/bin/bash\\necho GSTACK \"$@\"\\n' > \"${@: -1}/setup\"\nchmod +x \"${@: -1}/setup\"\n")
    proc = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    first, last = proc.stdout.splitlines()[0], proc.stdout.splitlines()[-1]
    assert first == ("GSTACK --yes --pack design,browser" if clone_exit == 0 else "[PARTIAL] gstack install failed.")
    assert last == "BOOTSTRAP --cloud --with-browser --doctor"
