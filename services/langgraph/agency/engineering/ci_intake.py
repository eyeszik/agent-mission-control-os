"""CI failures as Repair Center items: read the newest finished run of a branch and record what it says.

    GitHub API (read only) -> newest finished run -> failing tests, by file -> one durable job each -> BLOCKED
                                                  -> the run passed: that branch's open items are closed

CI already publishes each failing test as an annotation, so nothing is downloaded and CI needs no secret or change.
These items are observations. The checks are pytest and Playwright, which the repair sandbox cannot run, so no repair
is tried and no approval is asked for: ``repair.RepairHandler.precheck`` stops them before anything runs.

The names and messages in a run are untrusted. A test file is named only if it exists in that commit, a run counts only
if its code came from this repository (a fork can use the same branch name), and messages are hidden on screen by
``repair_view`` when they look sensitive.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import quote

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services.langgraph.agency.durable.fsm import RunState
from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.persistence import durable_runs
from services.langgraph.security.auth import Principal

from . import repair
from .repair import KIND, RepairError, cli_principal

WORKFLOW = ".github/workflows/ci.yml"
MAX_FILES = 20  # one broken import can fail every file; the rest are counted, not listed
MAX_PER_STEP = 10  # GitHub keeps no more error annotations than this from one step
MAX_MESSAGE = 20_000
MIN_WAIT_SECONDS = 60
RESULTS = frozenset({"success", "failure", "timed_out", "startup_failure"})
Read = Callable[[str], Any]
# What `gh` needs to sign in and reach GitHub. Its own login is used; no credential is read here.
_GH_ENV = frozenset({"PATH", "HOME", "XDG_CONFIG_HOME", "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR", "HTTPS_PROXY", "https_proxy",
                     "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR"})


class _Run(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    id: int
    run_number: int
    run_attempt: int
    conclusion: str
    head_sha: str = Field(pattern=r"^[0-9a-f]{40}$")

    @property
    def position(self) -> tuple[int, int]:
        return self.run_number, self.run_attempt


class _Found(BaseModel):
    """What one run says about one test file, or about the jobs that named no test."""

    path: str
    check_id: str
    lines: list[str] = []
    jobs: list[str] = []


def github(path: str) -> Any:
    """One GET through the ``gh`` command. ``None`` means GitHub says there is no such thing."""
    try:
        done = subprocess.run(["gh", "api", "--method", "GET", path], capture_output=True, timeout=60,
                              env={name: value for name, value in os.environ.items() if name in _GH_ENV})
    except (OSError, subprocess.SubprocessError) as exc:
        raise RepairError("GITHUB_UNAVAILABLE", type(exc).__name__) from None
    if done.returncode == 0:
        return json.loads(done.stdout)
    status = re.search(rb"HTTP (\d{3})", done.stderr)
    if status and status[1] == b"404":
        return None
    raise RepairError("GITHUB_UNAVAILABLE", f"HTTP {status[1].decode()}" if status else "gh failed")


def _repository(read: Read) -> str:
    """``owner/name`` from the checkout's origin, used only if GitHub says it is the repository being repaired."""
    address = repair.git_output("remote", "get-url", "origin").decode("utf-8", "replace").strip()
    found = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", address)
    if found is None:
        raise RepairError("NO_GITHUB_ORIGIN")
    if str((read(f"repos/{found[1]}") or {}).get("id")) != repair.repository_id():
        raise RepairError("REPOSITORY_MISMATCH")
    return found[1]


def _latest_run(read: Read, repository: str, branch: str) -> Optional[_Run]:
    """The newest run with a result. A cancelled run has none, and a fork's run is not this repository's."""
    name = WORKFLOW.rsplit("/", 1)[-1]
    page = read(f"repos/{repository}/actions/workflows/{name}/runs?branch={quote(branch, safe='')}&status=completed&per_page=30") or {}
    runs = [_Run.model_validate(run) for run in page.get("workflow_runs", [])
            if str((run.get("head_repository") or {}).get("id")) == repair.repository_id()
            and run.get("conclusion") in RESULTS]
    return max(runs, key=lambda run: run.position, default=None)


def _test_in(annotation: dict) -> Optional[tuple[str, str, str]]:
    """``(check id, file, line to show)`` for an annotation that names a failing test."""
    title, message = str(annotation.get("title") or ""), str(annotation.get("message") or "")
    if re.fullmatch(r"test_\w+", title):  # GitHub splits "file::test" itself: the file is the title, the rest the message
        path, (name, _, why) = f"services/langgraph/tests/{title}.py", message.partition("::")
        return f"pytest:{path}", path, f"{name}: {why}"
    browser = re.search(r"› ([\w-]+\.spec\.ts):\d+:\d+ › (.+?) ── (.*)", message, re.S)
    if title.startswith("playwright |") and browser:
        path = f"apps/web/e2e/{browser[1]}"
        return f"playwright:{path}", path, f"{browser[2]}: {browser[3]}"
    return None


def _failed_step(job: dict) -> str:
    step = next((s["name"] for s in job.get("steps") or [] if s.get("conclusion") not in {"success", "skipped", None}), None)
    return f"{job['name']}: failed at “{step}”" if step else f"{job['name']}: no failed step is recorded"


def _failures(read: Read, repository: str, run: _Run) -> list[_Found]:
    """Failing test files, then everything the run does not explain. Nothing that failed is left unsaid."""
    jobs = (read(f"repos/{repository}/actions/runs/{run.id}/attempts/{run.run_attempt}/jobs?per_page=100") or {}).get("jobs", [])
    files: dict[str, _Found] = {}
    unnamed = _Found(path=WORKFLOW, check_id=f"workflow:{WORKFLOW}")
    for job in (job for job in jobs if job.get("conclusion") in {"failure", "timed_out"}):
        named = _read_job(read, repository, run, job, files)
        if not named:
            unnamed.lines.append(_failed_step(job))
        if named >= MAX_PER_STEP:
            unnamed.lines.append(f"{job['name']}: GitHub keeps at most {MAX_PER_STEP} failures per step, so more may be failing")
        if not named or named >= MAX_PER_STEP:
            unnamed.jobs.append(job["name"])
    if len(files) > MAX_FILES:
        unnamed.lines.append(f"{len(files) - MAX_FILES} more test files failed and are not listed")
    if not files and not unnamed.lines:
        unnamed.lines.append("The run failed before any job reported a result")
    return [files[path] for path in sorted(files)[:MAX_FILES]] + ([unnamed] if unnamed.lines else [])


def _read_job(read: Read, repository: str, run: _Run, job: dict, files: dict[str, _Found]) -> int:
    """Add the tests one failed job names to ``files``, and return how many it named."""
    named = 0
    for annotation in read(f"repos/{repository}/check-runs/{job['id']}/annotations?per_page=100") or []:
        test = _test_in(annotation) if annotation.get("annotation_level") == "failure" else None
        if test is None or not (test[1] in files or read(f"repos/{repository}/contents/{test[1]}?ref={run.head_sha}")):
            continue
        check_id, path, line = test
        found = files.setdefault(path, _Found(path=path, check_id=check_id))
        found.lines += [line] if line not in found.lines else []
        found.jobs += [job["name"]] if job["name"] not in found.jobs else []
        named += 1
    return named


def _position_of(job: dict) -> tuple[int, int]:
    """The newest run this item already reflects: the last one that failed, or the one that closed it."""
    run = (job["result"] or {}).get("passed_in") or repair.latest(job)["ci"]
    return run["run_number"], run["run_attempt"]


def _seen(repository: str, branch: str, run: _Run, found: _Found) -> dict:
    report = {"event_id": f"ci:{run.run_number}:{run.run_attempt}", "source": "CI", "baseline_sha": run.head_sha, "check_id": found.check_id,
              "regression_checks": [], "message": "\n".join(found.lines)[:MAX_MESSAGE], "context_paths": [found.path], "writable_paths": []}
    return {"report": report, "ci": {"run_id": run.id, "run_number": run.run_number, "run_attempt": run.run_attempt,
                                     "repository": repository, "branch": branch, "jobs": found.jobs}}


def _record(principal: Principal, project_id: str, repository: str, branch: str, run: _Run, found: _Found) -> Optional[str]:
    """One open item per failing file and branch. A failure after CI passed is a new item, and old news is none."""
    lineage = {"kind": KIND, "tenant_id": principal.tenant_id, "project_id": project_id, "repository_id": repair.repository_id(),
               "check_id": found.check_id, "branch": branch}
    prefix = f"rep-{canonical_hash(lineage)[:40]}"
    known = durable_runs.jobs_with_prefix(principal.tenant_id, project_id, KIND, prefix)
    job, seen = next((job for job in known if job["state"] != RunState.STOPPED.value), None), _seen(repository, branch, run, found)
    if job is None:
        if any(run.position <= _position_of(past) for past in known):
            return None
        mission_id = f"{prefix}{len(known):08x}"
        job = durable_runs.create_job(
            tenant_id=principal.tenant_id, project_id=project_id, kind=KIND, job_id=mission_id, max_attempts=1,
            spec={"mission_id": mission_id, "repository_id": repair.repository_id(), **seen,
                  "submitted_by": {"user_id": principal.user_id, "role": principal.role}},
            spec_hash=canonical_hash({**lineage, "episode": len(known)}), requested_by=principal.user_id, due_at=datetime.now(timezone.utc))
    elif job["state"] == RunState.BLOCKED_ENVIRONMENT.value and run.position > _position_of(job):
        job = _move(job, RunState.SCHEDULED, f"CI run {run.run_number} failed too", result={"seen": seen},
                    next_due_at=durable_runs.iso(datetime.now(timezone.utc)))
    if job["state"] == RunState.SCHEDULED.value:
        repair.run_job("ci-intake", job["job_id"])
    return job["job_id"]


def _move(job: dict, to: RunState, reason: str, **fields: Any) -> dict:
    return durable_runs.transition(job, to, fencing_token=int(job["lease_token"]), now=datetime.now(timezone.utc), reason=reason, **fields)


def _close(principal: Principal, project_id: str, branch: str, run: _Run) -> list[str]:
    """Close what was failing before this pass. Only a whole run that passed is proof, so a partly red one closes nothing."""
    closed = []
    for job in durable_runs.jobs_with_prefix(principal.tenant_id, project_id, KIND, "rep-"):
        ci = job["spec"].get("ci") if job["state"] in (RunState.BLOCKED_ENVIRONMENT.value, RunState.SCHEDULED.value) else None
        if ci is None or ci["branch"] != branch or _position_of(job) >= run.position:
            continue
        passed = {"run_number": run.run_number, "run_attempt": run.run_attempt}
        _move(job, RunState.STOPPED, f"CI run {run.run_number} passed", last_reasons=["PASSED_IN_CI"],
              result={**(job["result"] or {}), "passed_in": passed})
        closed.append(job["job_id"])
    return closed


def sync(principal: Principal, project_id: str, *, branch: str = "master", read: Optional[Read] = None) -> dict:
    """Bring one project's list in line with a branch's newest finished CI run. Safe to repeat."""
    repair.admit(principal, project_id)
    read = read or github
    repository = _repository(read)
    run = _latest_run(read, repository, branch)
    outcome = {"branch": branch, "run": run and run.run_number, "conclusion": run and run.conclusion, "failing": [], "passing_again": []}
    if run is None:
        return outcome
    if run.conclusion == "success":
        return {**outcome, "passing_again": _close(principal, project_id, branch, run)}
    recorded = [_record(principal, project_id, repository, branch, run, found) for found in _failures(read, repository, run)]
    return {**outcome, "failing": [job_id for job_id in recorded if job_id]}


def _pass(project_id: str, branch: str) -> bool:
    """One pass, printed as one line. A refusal is printed too, never raised, so watching can go on."""
    try:
        print(json.dumps(sync(cli_principal(), project_id, branch=branch), sort_keys=True), flush=True)
        return True
    except (RepairError, HTTPException, ValidationError, ValueError, OSError) as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__)}), flush=True)
        return False


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Show CI failures in the Repair Center (local only, reads GitHub through gh)")
    parser.add_argument("--project", required=True)
    parser.add_argument("--branch", default="master")
    parser.add_argument("--every", type=int, metavar="SECONDS", help=f"keep watching, at least {MIN_WAIT_SECONDS} seconds apart")
    args = parser.parse_args(argv)
    ok = _pass(args.project, args.branch)
    try:
        while args.every is not None:
            time.sleep(max(args.every, MIN_WAIT_SECONDS))
            _pass(args.project, args.branch)
    except KeyboardInterrupt:
        return 0
    return 0 if ok else 1


__all__ = ["MAX_FILES", "WORKFLOW", "github", "main", "sync"]


if __name__ == "__main__":
    raise SystemExit(main())
