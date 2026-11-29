"""F-004: job cancellation is reachable from the worker's own entry point and says what actually happened.

``request_job_cancellation`` existed but nothing could call it. These tests drive ``python -m
services.langgraph.runtime.worker --cancel`` (a real process on the same database) and the persisted job row.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from services.langgraph.persistence.jobs import claim_job, complete_job, enqueue_job, get_job
from services.langgraph.runtime.worker import _main, cancel_job_report

ROOT = Path(__file__).resolve().parents[3]


def _queued() -> dict:
    tenant, project = "tenant-cancel-" + uuid4().hex[:8], "prj-cancel-" + uuid4().hex[:8]
    return enqueue_job("agency.create", tenant, project, {"note": "cancellation test"})


def _cli(job_id: str) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, "-m", "services.langgraph.runtime.worker", "--cancel", job_id],
                          cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, timeout=120)
    return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_cli_cancels_a_queued_job_and_the_row_stays_cancelled():
    job = _queued()
    code, report = _cli(job["job_id"])
    assert (code, report["outcome"], report["status_before"], report["status_after"]) == (0, "CANCELLED", "queued", "cancelled")
    assert get_job(job["job_id"])["status"] == "cancelled", "persisted, not just printed"


def test_a_cancelled_queued_job_is_never_claimed():
    job = _queued()
    assert cancel_job_report(job["job_id"])["outcome"] == "CANCELLED"
    while (claimed := claim_job("agency.create")) is not None:
        assert claimed["job_id"] != job["job_id"], "a cancelled job was handed to a worker"
        complete_job(claimed["job_id"], claimed["claim_token"], {"drained_by": "test"})


def test_cancelling_a_running_job_fences_out_the_lease_holder_result():
    job = _queued()
    claimed = None
    while (candidate := claim_job("agency.create")) is not None:
        if candidate["job_id"] == job["job_id"]:
            claimed = candidate
            break
        complete_job(candidate["job_id"], candidate["claim_token"], {"drained_by": "test"})
    assert claimed is not None
    report = cancel_job_report(job["job_id"])
    assert (report["outcome"], report["status_before"], report["completed_effects_rolled_back"]) == ("CANCELLED", "running", False)
    assert complete_job(job["job_id"], claimed["claim_token"], {"late": True}) is False, "the worker's late result is refused"
    assert get_job(job["job_id"])["status"] == "cancelled"


def test_a_terminal_job_is_not_changed_and_an_unknown_job_is_reported():
    job = _queued()
    assert cancel_job_report(job["job_id"])["outcome"] == "CANCELLED"
    again = cancel_job_report(job["job_id"])
    assert (again["outcome"], again["status_before"], again["status_after"]) == ("NOT_CANCELLABLE", "cancelled", "cancelled")
    missing = "job_" + uuid4().hex
    assert cancel_job_report(missing) == {"job_id": missing, "outcome": "NOT_FOUND"}
    assert _main(["--cancel", missing]) == 1
