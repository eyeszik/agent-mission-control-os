"""CI time budget: is a step's ``timeout-minutes`` still a bound on hangs, or
has ordinary runtime grown into it?

A step whose slowest passing run sits within 25% of its cap is AT_RISK: a slow
runner turns it red with no test failing, as the PostgreSQL step did (59.4 of
60 minutes). The recommendation is 1.5x the slowest passing run, rounded up to
5 minutes, which is how the cap was sized from 20 to 45 to 60 to 90.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from scripts.doctor.schema import BudgetFinding

AT_RISK_HEADROOM = 1.25
SAFETY_FACTOR = 1.5
ROUND_TO = 5


@dataclass(frozen=True)
class Sample:
    run: str
    conclusion: str
    minutes: float


def read_cap(workflow_text: str, step_name: str) -> Optional[int]:
    """The step's timeout-minutes, read from the step block (no YAML dependency)."""
    lines = workflow_text.splitlines()
    marker = re.compile(r"^\s*-\s+name:\s*" + re.escape(step_name) + r"\s*$")
    start = next((i for i, line in enumerate(lines) if marker.match(line)), None)
    if start is None:
        return None
    dash = len(lines[start]) - len(lines[start].lstrip())
    for line in lines[start + 1:]:
        # The step block is every line indented deeper than its "- name:" dash; the next step or
        # job starts at the dash's indentation or less, so a later job's cap is never read.
        if line.strip() and len(line) - len(line.lstrip()) <= dash:
            return None
        found = re.match(r"^\s*timeout-minutes:\s*(\d+)", line)
        if found:
            return int(found.group(1))
    return None


def recommended_cap(max_success: float) -> int:
    return int(math.ceil(max_success * SAFETY_FACTOR / ROUND_TO) * ROUND_TO)


def analyze(job: str, step: str, cap: Optional[int], samples: list[Sample]) -> BudgetFinding:
    passing = sorted(s.minutes for s in samples if s.conclusion == "success")
    timed_out = tuple(s.run for s in samples if s.conclusion != "success" and cap and s.minutes >= cap)
    if not passing:
        return BudgetFinding(job=job, step=step, cap_minutes=cap, samples=len(samples), max_success_minutes=None,
                             p50_success_minutes=None, timed_out_runs=timed_out, headroom_ratio=None,
                             verdict="EXCEEDED" if timed_out else "NO_DATA", recommended_cap_minutes=None)
    slowest = passing[-1]
    # A step can finish within the timestamp resolution: zero minutes has no meaningful ratio.
    headroom = round(cap / slowest, 3) if cap and slowest > 0 else None
    verdict = _verdict(cap, slowest, headroom, timed_out)
    return BudgetFinding(
        job=job, step=step, cap_minutes=cap, samples=len(samples), max_success_minutes=round(slowest, 1),
        p50_success_minutes=round(statistics.median(passing), 1), timed_out_runs=timed_out,
        headroom_ratio=headroom, verdict=verdict,
        recommended_cap_minutes=cap if verdict == "OK" else recommended_cap(slowest))


def _verdict(cap: Optional[int], slowest: float, headroom: Optional[float], timed_out: tuple[str, ...]) -> str:
    if timed_out or (cap is not None and slowest > cap):
        return "EXCEEDED"
    # No timeout-minutes means GitHub's 360-minute default: a hang burns six hours, so that is a risk too.
    if cap is None or (headroom is not None and headroom < AT_RISK_HEADROOM):
        return "AT_RISK"
    return "OK"


def _minutes(step: dict) -> Optional[float]:
    if not step.get("started_at") or not step.get("completed_at"):
        return None
    start, end = (datetime.fromisoformat(step[k].replace("Z", "+00:00")) for k in ("started_at", "completed_at"))
    return (end - start).total_seconds() / 60


def samples_from_jobs(jobs_payloads: list[dict], job_prefix: str, step_name: str) -> list[Sample]:
    """Extract one sample per attempt from GitHub `actions/runs/{id}/attempts/{n}/jobs` payloads."""
    found: list[Sample] = []
    for payload in jobs_payloads:
        for job in payload.get("jobs", []):
            if not job.get("name", "").startswith(job_prefix):
                continue
            for step in job.get("steps", []):
                minutes = _minutes(step)
                if step.get("name") == step_name and step.get("conclusion") != "skipped" and minutes is not None:
                    found.append(Sample(f"{job.get('run_id')}#{job.get('run_attempt', 1)}",
                                        step.get("conclusion") or "unknown", minutes))
    return found


def fetch_jobs(gh: Callable[[str], str], repo: str, workflow: str, runs: int) -> list[dict]:
    """Every attempt's jobs payload for the last ``runs`` runs, via `gh api` (read-only)."""
    listing = json.loads(gh(f"repos/{repo}/actions/workflows/{workflow}/runs?per_page={runs}"))
    payloads = []
    for run in listing.get("workflow_runs", []):
        for attempt in range(1, int(run.get("run_attempt", 1)) + 1):
            payloads.append(json.loads(gh(f"repos/{repo}/actions/runs/{run['id']}/attempts/{attempt}/jobs"
                                          "?per_page=100")))
    return payloads
