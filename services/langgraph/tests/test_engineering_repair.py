"""The self-healing repair path over a real Git commit and the real durable store.

Where the host has no isolated namespaces, ``unisolated_stand_in`` runs this file's own fixed fixture code in a plain
temporary directory. That proves the controller, not the isolation: ``test_the_real_sandbox_...`` is the isolation
proof, and it skips on such a host.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from services.langgraph.agency.engineering import repair, sandbox
from services.langgraph.agency.engineering.contracts import CheckStatus, ReviewStatus
from services.langgraph.agency.engineering.repair_contract import ContractViolation, TaskEnvelope, validate_result
from services.langgraph.agency.engineering.repair_patch import PatchRejected, apply_patch
from services.langgraph.agency.engineering.sandbox import _tree_hash, probe_isolation
from services.langgraph.persistence import durable_runs
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.projects import create_project_workspace
from services.langgraph.security.auth import Principal

ISOLATED = probe_isolation().available
REAL_SANDBOX = repair.execute_synthetic_fixture_patch
CALC = "def add(a, b):\n    return a - b\n\n\ndef double(a):\n    return a * 2\n"
TEST_ADD = ("import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n")
TEST_DOUBLE = ("import unittest\nfrom calc import double\n\n\nclass T(unittest.TestCase):\n"
               "    def test_double(self):\n        self.assertEqual(double(4), 8)\n")


def diff(new: str, old: str = "    return a - b", path: str = "calc.py") -> str:
    # Trailing context matters: without it `git apply` only accepts the hunk at the end of the file.
    return f"--- a/{path}\n+++ b/{path}\n@@ -1,5 +1,5 @@\n def add(a, b):\n-{old}\n+{new}\n \n \n def double(a):\n"


GOOD, WRONG = diff("    return a + b"), diff("    return a * b")
BREAKS_DOUBLE = ("--- a/calc.py\n+++ b/calc.py\n@@ -1,6 +1,6 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
                 " \n \n def double(a):\n-    return a * 2\n+    return a\n")


def answer(envelope: TaskEnvelope, diff_text: str | None, **changes) -> str:
    body = {"schema_version": "amc-repair-result/v1", "mission_id": envelope.mission_id, "task_id": envelope.task_id,
            "attempt_id": envelope.attempt_id, "base_revision": envelope.base_revision,
            "candidate_revision": envelope.candidate_revision, "policy_revision": envelope.policy_revision,
            "mode": "PROPOSE_PATCH", "decision": "PATCH_PROPOSED", "summary": "wrong operator",
            "causal_hypothesis": "add subtracts", "patch": diff_text, "required_tests": ["unittest:test_add"],
            "evidence": [{"reference": "baseline-check", "claim": "add(2, 3) is not 5", "limitation": ""}],
            "findings": [], "blockers": []}
    return json.dumps({**body, **changes})


class Fixture:
    name, origin = "fixture", "FIXTURE"

    def __init__(self, *replies) -> None:
        self.replies, self.seen = list(replies), []

    def propose(self, system: str, envelope: TaskEnvelope) -> str:
        self.seen.append(envelope)
        reply = self.replies.pop(0)
        return reply(envelope) if callable(reply) else answer(envelope, reply)


def git(root, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-c", "commit.gpgsign=false",
                           "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()


def unisolated_stand_in(base, patch, plan, *, context):
    import tempfile
    from pathlib import Path

    files, checks = {**base, **patch}, []
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in files.items():
            (Path(tmp) / name).write_text(text)
        for check in plan.checks:
            done = subprocess.run([sys.executable, *check.argv[1:]], cwd=tmp, capture_output=True, text=True, timeout=30)
            checks.append(SimpleNamespace(status=CheckStatus.FAIL if done.returncode else CheckStatus.PASS,
                                          summary=done.stderr[-500:]))
    passed = all(c.status is CheckStatus.PASS for c in checks)
    return SimpleNamespace(status=ReviewStatus.PASSED if passed else ReviewStatus.FAILED, checks=checks,
                           result_tree_hash=_tree_hash({p: t.encode() for p, t in files.items()}))


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    for name, text in {"calc.py": CALC, "test_add.py": TEST_ADD, "test_double.py": TEST_DOUBLE}.items():
        (root / name).write_text(text)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    for name, value in {"AMC_REPAIR_MODE": "local", "AMC_ENV": "local", "AMC_REPAIR_REPOSITORY_ROOT": str(root),
                        "AMC_EXPORT_ROOT": str(tmp_path / "files")}.items():
        monkeypatch.setenv(name, value)
    with transaction() as db:  # the suite shares one database: take earlier tests' repairs out of the queue
        db.execute(f"UPDATE {table('durable_jobs')} SET kind = ? WHERE kind = ?", ("engineering_repair_retired", repair.KIND))
    if not ISOLATED:
        monkeypatch.setattr(repair, "execute_synthetic_fixture_patch", unisolated_stand_in)
    return root


def member() -> Principal:
    tag = uuid4().hex[:12]
    return Principal(f"user-{tag}", f"tenant-{tag}", "operator", frozenset({f"project-{tag}"}))


@pytest.fixture
def who(tmp_path):
    someone = member()
    create_project_workspace(tenant_id=someone.tenant_id, project_id=project(someone), actor=someone.user_id,
                             display_name=project(someone), export_root=tmp_path / "files")
    return someone


def project(who: Principal) -> str:
    return next(iter(who.allowed_project_ids))


def report(root, **changes) -> repair.FailureReport:
    return repair.FailureReport(**{
        "event_id": "ci-1", "source": "CI", "baseline_sha": git(root, "rev-parse", "HEAD"), "check_id": "unittest:test_add",
        "regression_checks": ("unittest:test_double",), "message": "AssertionError: -1 != 5",
        "context_paths": ("calc.py", "test_add.py", "test_double.py"), "writable_paths": ("calc.py",), **changes})


def later() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=2)


def test_a_failure_is_reproduced_repaired_verified_and_left_for_a_human(world, who):
    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    (outcome,) = repair.run_once("w1", proposer=Fixture(GOOD))
    assert outcome["outcome"] == "COMMITTED", outcome
    status = repair.incident_status(who, job_id)
    assert status["state"] == "WAITING_APPROVAL" and status["result"]["incident_state"] == "REVIEW_READY"
    assert status["result"]["delivered"] is False and status["result"]["approval_id"]
    assert status["attempts"][0]["checks"] == {"unittest:test_add": "PASS", "unittest:test_double": "PASS"}
    assert (world / "calc.py").read_text() == CALC and git(world, "status", "--porcelain") == ""
    assert repair.run_once("w1", proposer=Fixture()) == []  # still waiting: nothing is redone


def test_the_second_attempt_sees_why_the_first_failed(world, who):
    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(WRONG, GOOD)
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome["outcome"] == "COMMITTED", outcome
    assert "CHECKS_FAILED" in worker.seen[1].evidence["attempt-1"] and worker.seen[1].remaining_attempts == 0


def test_exhausted_attempts_stop_and_new_events_or_revisions_do_not_refill_them(world, who):
    first = repair.submit_failure(who, project(who), report(world))
    worker = Fixture(WRONG, WRONG, GOOD)
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome["outcome"] == "DEAD_LETTER" and "UNCHANGED_CORRECTION" in outcome["reasons"][0]
    (world / "calc.py").write_text(CALC + "\n# new revision\n")
    git(world, "commit", "-qam", "next")
    again = repair.submit_failure(who, project(who), report(world, event_id="ci-2", message="a different message"))
    assert again["job_id"] == first["job_id"] and again["duplicate"] and again["state"] == "DEAD_LETTER"
    assert repair.run_once("w1", proposer=worker, now=later()) == [] and len(worker.seen) == 2


def test_a_regression_elsewhere_is_not_a_repair(world, who):
    repair.submit_failure(who, project(who), report(world))
    (outcome,) = repair.run_once("w1", proposer=Fixture(BREAKS_DOUBLE, BREAKS_DOUBLE))
    assert outcome["outcome"] == "DEAD_LETTER" and "CHECKS_FAILED" in outcome["reasons"][0]


def test_an_interrupted_attempt_stays_spent_and_the_job_recovers(world, who):
    class Killed(BaseException):
        pass

    def die(_envelope):
        raise Killed

    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    worker = Fixture(die, GOOD, GOOD)
    with pytest.raises(Killed):
        repair.run_once("w1", proposer=worker)
    assert repair.run_once("w2", proposer=worker) == []  # the lease is still live
    (outcome,) = repair.run_once("w2", proposer=worker, now=later())
    assert outcome["outcome"] == "COMMITTED", outcome
    attempts = repair.incident_status(who, job_id)["attempts"]
    assert [a["intent"] for a in attempts] == ["UNCONFIRMED", "COMMITTED"] and len(worker.seen) == 2


def test_a_finished_attempt_is_reused_after_a_crash_not_repeated(world, who, monkeypatch):
    class Killed(BaseException):
        pass

    def die(*_args):
        raise Killed

    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(GOOD)
    with monkeypatch.context() as patch:
        patch.setattr(repair.RepairHandler, "verify", die)
        with pytest.raises(Killed):
            repair.run_once("w1", proposer=worker)
    (outcome,) = repair.run_once("w2", proposer=worker, now=later())
    assert outcome["outcome"] == "COMMITTED" and len(worker.seen) == 1


def test_a_superseded_worker_cannot_record_its_result(world, who):
    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]

    def lose_lease(envelope):
        assert durable_runs.claim_due_job(worker_id="w2", now=later(), lease_seconds=900, job_id=job_id)
        return answer(envelope, GOOD)

    (outcome,) = repair.run_once("w1", proposer=Fixture(lose_lease))
    assert outcome["outcome"] == "SUPERSEDED"
    status = repair.incident_status(who, job_id)
    assert status["state"] == "RECONCILING" and status["attempts"][0]["intent"] == "INTENT"


def test_the_verifier_does_not_trust_the_attempt(world, who):
    repair.submit_failure(who, project(who), report(world))
    handler = repair.RepairHandler(Fixture(GOOD))
    job, _ = durable_runs.claim_due_job(worker_id="w", now=datetime.now(timezone.utc), lease_seconds=900,
                                        project_id=project(who))
    observation = handler.observe(job, handler.dispatch(job))
    assert handler.verify(job, observation)["status"] == "PASSED"
    forged = json.loads(json.dumps(observation))
    forged["history"][-1]["patch"] = WRONG  # still claims PASSED
    assert handler.verify(job, forged)["status"] == "FAILED"


def test_a_failure_that_does_not_reproduce_is_not_repaired(world, who):
    (world / "calc.py").write_text(CALC.replace("a - b", "a + b"))
    git(world, "commit", "-qam", "fixed")
    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(GOOD)
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome == {**outcome, "outcome": "BLOCKED_ENVIRONMENT", "reasons": ["FAILURE_NOT_REPRODUCED"]} and not worker.seen


def test_without_a_proposer_the_failure_is_reproduced_and_reported(world, who):
    repair.submit_failure(who, project(who), report(world))
    (outcome,) = repair.run_once("w1")
    assert outcome["outcome"] == "BLOCKED_PROVIDER" and "NO_AUTHORIZED_PROPOSER" in outcome["reasons"]


@pytest.mark.skipif(not ISOLATED, reason="no isolated namespaces on this host: the real sandbox is not proven here")
def test_the_real_sandbox_separates_the_failing_base_from_the_fixed_candidate(world):
    sha = git(world, "rev-parse", "HEAD")
    base = repair.load_snapshot(sha, ("calc.py", "test_add.py", "test_double.py"))
    checks = ("unittest:test_add", "unittest:test_double")
    assert repair.run_checks(sha, base, base, checks[:1])["checks"] == {checks[0]: "FAIL"}
    fixed = repair.run_checks(sha, base, apply_patch(base, GOOD, ("calc.py",)), checks)
    assert fixed["status"] == "PASSED" and set(fixed["checks"].values()) == {"PASS"}


def test_without_isolation_nothing_is_executed_or_proposed(world, who, monkeypatch):
    monkeypatch.setattr(repair, "execute_synthetic_fixture_patch", REAL_SANDBOX)
    monkeypatch.setattr(sandbox.shutil, "which", lambda _name: None)  # a host without the namespace tools
    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(GOOD)
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome["outcome"] == "BLOCKED_ENVIRONMENT" and outcome["reasons"] == ["SANDBOX_UNAVAILABLE"] and not worker.seen


def test_model_written_code_is_refused_before_the_model_is_called(world, who):
    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(GOOD)
    worker.origin = "MODEL"
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome["outcome"] == "BLOCKED_AUTHORITY" and not worker.seen


@pytest.mark.parametrize("halt", [lambda **_: {"scope": "global"}, lambda **_: 1 / 0])
def test_a_halt_or_an_unreadable_halt_switch_stops_repairs(world, who, monkeypatch, halt):
    monkeypatch.setattr("services.langgraph.security.distributed.check_any_halt", halt)
    repair.submit_failure(who, project(who), report(world))
    worker = Fixture(GOOD)
    (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome["outcome"] == "BLOCKED_AUTHORITY" and not worker.seen


@pytest.mark.parametrize("mode,env", [(None, "local"), ("", "local"), ("live", "local"), ("local", "production")])
def test_repairs_are_off_unless_switched_on_outside_production(world, who, monkeypatch, mode, env):
    monkeypatch.setenv("AMC_ENV", env)
    monkeypatch.delenv("AMC_REPAIR_MODE") if mode is None else monkeypatch.setenv("AMC_REPAIR_MODE", mode)
    with pytest.raises(repair.RepairError, match="REPAIR_DISABLED"):
        repair.submit_failure(who, project(who), report(world))
    assert repair.run_once("w1", proposer=Fixture()) == []


def test_submission_needs_an_operator_of_the_project(world, who):
    viewer = Principal(who.user_id, who.tenant_id, "viewer", who.allowed_project_ids)
    with pytest.raises(repair.RepairRefused):
        repair.submit_failure(viewer, project(who), report(world))
    with pytest.raises(HTTPException):
        repair.submit_failure(who, "someone-elses-project", report(world))
    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    with pytest.raises(LookupError):
        repair.incident_status(Principal("x", "other-tenant", "owner", frozenset({"*"})), job_id)


def test_a_project_that_does_not_exist_is_refused_at_submission(world, who):
    stranger = member()
    with pytest.raises(repair.RepairError, match="PROJECT_NOT_FOUND"):
        repair.submit_failure(stranger, project(stranger), report(world))
    outsider = Principal("x", "other-tenant", "operator", who.allowed_project_ids)
    with pytest.raises(repair.RepairError, match="PROJECT_NOT_FOUND"):
        repair.submit_failure(outsider, project(who), report(world))


def test_one_broken_repair_does_not_stop_the_worker_or_lose_its_result(world, who, monkeypatch):
    def unavailable(*_args):
        raise RuntimeError("storage is down")

    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    worker = Fixture(GOOD)
    with monkeypatch.context() as patch:
        patch.setattr(repair, "_store_capsule", unavailable)
        (outcome,) = repair.run_once("w1", proposer=worker)
    assert outcome == {"job_id": job_id, "outcome": "ERROR", "reasons": ["RuntimeError"]}
    (outcome,) = repair.run_once("w2", proposer=worker, now=later())
    assert outcome["outcome"] == "COMMITTED" and len(worker.seen) == 1


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_the_human_decision_can_be_read_back_and_delivers_nothing(world, who, monkeypatch, decision):
    from fastapi.testclient import TestClient

    from services.langgraph.app.main import app

    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    repair.run_once("w1", proposer=Fixture(GOOD))
    waiting = repair.incident_status(who, job_id)
    assert waiting["approval"] == {"approval_id": waiting["result"]["approval_id"], "status": "pending", "decision": None}
    for name, value in {"AMC_LOCAL_USER_ID": "a-reviewer", "AMC_LOCAL_TENANT_ID": who.tenant_id,
                        "AMC_LOCAL_PROJECT_IDS": project(who), "AMC_LOCAL_ROLE": "approver"}.items():
        monkeypatch.setenv(name, value)
    answered = TestClient(app).post(f"/approvals/{waiting['approval']['approval_id']}/decide", json={"decision": decision},
                                    headers={"Idempotency-Key": uuid4().hex})
    assert answered.status_code == 200, answered.text
    (settled,) = repair.run_once("w1", proposer=Fixture())
    assert settled["outcome"] == "APPROVAL_" + decision.upper()
    after = repair.incident_status(who, job_id)
    assert after["state"] == "DORMANT" and after["approval"]["decision"] == decision
    assert after["result"]["delivered"] is False and git(world, "status", "--porcelain") == ""


def test_a_blank_repository_id_means_the_default(monkeypatch):
    monkeypatch.delenv("AMC_REPAIR_REPOSITORY_ID", raising=False)
    default = repair._repository_id()
    monkeypatch.setenv("AMC_REPAIR_REPOSITORY_ID", "")
    assert repair._repository_id() == default != ""


@pytest.mark.parametrize("changes,code", [
    ({"writable_paths": ("test_add.py",)}, "PROTECTED_PATH"),
    ({"writable_paths": ("manifest.json",), "context_paths": ("manifest.json", "test_add.py", "test_double.py")}, "PROTECTED_PATH"),
    ({"writable_paths": ("../calc.py",)}, "PROTECTED_PATH"),
    ({"context_paths": ("calc.py",)}, "CHECK_NOT_IN_CONTEXT"),
    ({"baseline_sha": "0" * 40}, "REVISION_OR_PATH_UNAVAILABLE"),
    ({"context_paths": ("calc.py", "test_add.py", "test_double.py", "absent.py")}, "PATH_NOT_AT_REVISION"),
])
def test_out_of_scope_reports_are_refused_at_submission(world, who, changes, code):
    with pytest.raises(repair.RepairError) as caught:
        repair.submit_failure(who, project(who), report(world, **changes))
    assert caught.value.code == code


def test_a_symlink_at_the_revision_is_refused(world, who):
    (world / "link.py").symlink_to("/etc/passwd")
    git(world, "add", "link.py")
    git(world, "commit", "-qm", "link")
    with pytest.raises(repair.RepairError, match="NOT_A_REGULAR_FILE"):
        repair.load_snapshot(git(world, "rev-parse", "HEAD"), ("link.py",))


@pytest.mark.parametrize("patch,code", [
    (diff("x", path="test_add.py"), "PATH_OUT_OF_SCOPE"),
    (diff("x", path="../calc.py"), "PATH_REJECTED"),
    (diff("x", path="/etc/passwd"), "PATH_REJECTED"),
    ("--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+x\n", "UNSUPPORTED_PATCH_OPERATION"),
    ("--- a/calc.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n", "UNSUPPORTED_PATCH_OPERATION"),
    ("diff --git a/calc.py b/calc.py\nold mode 100644\nnew mode 100755\n" + GOOD, "UNSUPPORTED_PATCH_OPERATION"),
    ("diff --git a/l b/l\nnew file mode 120000\n" + GOOD, "UNSUPPORTED_PATCH_OPERATION"),
    ("diff --git a/calc.py b/calc.py\nrename from calc.py\nrename to b.py\n", "UNSUPPORTED_PATCH_OPERATION"),
    ("diff --git a/calc.py b/calc.py\nGIT binary patch\nliteral 1\n", "UNSUPPORTED_PATCH_OPERATION"),
    (GOOD + "\x00", "BINARY_OR_CONTROL_CONTENT"),
    (diff("x", old="    not there"), "DOES_NOT_APPLY"),
    (GOOD + GOOD, "EMPTY_OR_DUPLICATE_PATCH"),
    ("", "EMPTY_OR_DUPLICATE_PATCH"),
])
def test_unsafe_patches_are_refused(patch, code):
    with pytest.raises(PatchRejected) as caught:
        apply_patch({"calc.py": CALC, "test_add.py": TEST_ADD}, patch, ("calc.py",))
    assert caught.value.code == code


def test_a_hunk_line_that_looks_like_a_header_is_content():
    base = {"q.sql": "-- old\nselect 1;\n"}
    patch = "--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n--- old\n+++ new\n select 1;\n"
    assert apply_patch(base, patch, ("q.sql",)) == {"q.sql": "++ new\nselect 1;\n"}


def envelope() -> TaskEnvelope:
    return TaskEnvelope(mission_id="m", task_id="t", incident_id="i", attempt_id="a", stage="PROPOSE_PATCH", objective="o",
                        project_id="p", repository_id="r", base_revision="b", candidate_revision="c", policy_revision="v",
                        allowed_file_paths=("calc.py",), trusted_checks=("unittest:test_add",),
                        evidence={"baseline-check": "failed"}, acceptance_criteria=(), remaining_attempts=1, stop_conditions=())


@pytest.mark.parametrize("changes,code", [
    ({"mission_id": "x"}, "BINDING_MISMATCH"), ({"task_id": "x"}, "BINDING_MISMATCH"),
    ({"attempt_id": "x"}, "BINDING_MISMATCH"), ({"base_revision": "x"}, "BINDING_MISMATCH"),
    ({"candidate_revision": "x"}, "BINDING_MISMATCH"), ({"policy_revision": "x"}, "BINDING_MISMATCH"),
    ({"mode": "REVIEW"}, "STAGE_MISMATCH"), ({"decision": "NO_FINDINGS", "patch": None}, "DECISION_NOT_ALLOWED_FOR_MODE"),
    ({"decision": "BLOCKED"}, "PATCH_DECISION_MISMATCH"), ({"patch": None}, "PATCH_DECISION_MISMATCH"),
    ({"evidence": [{"reference": "invented", "claim": "c", "limitation": ""}]}, "UNKNOWN_EVIDENCE_REFERENCE"),
    ({"evidence": []}, "PATCH_WITHOUT_EVIDENCE"), ({"required_tests": ["rm -rf /"]}, "UNTRUSTED_CHECK_REQUESTED"),
    ({"approved": True}, "MALFORMED_RESULT"), ({"patch": "x" * 60_001}, "MALFORMED_RESULT"),
    ({"summary": "x" * 200_001}, "RESULT_TOO_LARGE_OR_NOT_TEXT"),
])
def test_results_that_do_not_answer_the_task_are_refused(changes, code):
    assert validate_result(envelope(), answer(envelope(), GOOD)).decision == "PATCH_PROPOSED"
    with pytest.raises(ContractViolation) as caught:
        validate_result(envelope(), answer(envelope(), GOOD, **changes))
    assert caught.value.code == code


def test_the_worker_runs_repairs_only_when_switched_on(world, who, monkeypatch, capsys):
    from services.langgraph.runtime import worker

    repair.submit_failure(who, project(who), report(world, baseline_sha=git(world, "rev-parse", "HEAD")))
    monkeypatch.setenv("AMC_REPAIR_MODE", "disabled")
    assert worker.repair_once() == [] and capsys.readouterr().out == ""
    monkeypatch.setenv("AMC_REPAIR_MODE", "local")
    (outcome,) = worker.repair_once()
    assert outcome["outcome"].startswith("BLOCKED_") and "repairs" in capsys.readouterr().out


def test_the_command_line_submits_and_reports(world, who, monkeypatch, tmp_path, capsys):
    for name, value in {"AMC_AUTH_MODE": "local", "AMC_LOCAL_USER_ID": who.user_id, "AMC_LOCAL_TENANT_ID": who.tenant_id,
                        "AMC_LOCAL_PROJECT_IDS": project(who), "AMC_LOCAL_ROLE": "operator"}.items():
        monkeypatch.setenv(name, value)
    path = tmp_path / "report.json"
    path.write_text(report(world).model_dump_json())
    assert repair.main(["submit", "--project", project(who), "--report", str(path)]) == 0
    job_id = json.loads(capsys.readouterr().out)["job_id"]
    assert repair.main(["status", job_id]) == 0 and json.loads(capsys.readouterr().out)["state"] == "SCHEDULED"
    assert repair.main(["submit", "--project", "someone-elses", "--report", str(path)]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "HTTPException"
    monkeypatch.setenv("AMC_AUTH_MODE", "supabase")
    assert repair.main(["status", job_id]) == 1


def test_one_worker_pass_with_the_scheduler_picks_up_a_repair(world, who, capsys):
    from services.langgraph.runtime import worker

    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    assert worker._main(["--once"]) == 0 and job_id not in capsys.readouterr().out
    assert worker._main(["--once", "--scheduler"]) == 0
    assert job_id in capsys.readouterr().out


def test_the_running_worker_picks_up_a_repair(world, who, monkeypatch, capsys):
    from services.langgraph.runtime import worker

    job_id = repair.submit_failure(who, project(who), report(world))["job_id"]
    stop, run_once = threading.Event(), repair.run_once

    def then_stop(*args):
        stop.set()
        return run_once(*args)

    monkeypatch.setattr(repair, "run_once", then_stop)
    give_up = threading.Timer(20, stop.set)  # a worker that never looks for repairs must fail here, not hang
    give_up.start()
    worker.run_worker_loop(poll_interval=0.01, scheduler_interval=60, stop=stop)
    give_up.cancel()
    assert job_id in capsys.readouterr().out
