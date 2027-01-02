"""Self-healing repair: one controller over the durable tick, the FRRE guards and the engineering sandbox.

    submit_failure -> durable job -> run_tick -> reproduce -> propose -> screen -> apply (scratch) -> retest
                   -> independent verification -> capsule -> human approval

It adds no table, queue, approval store or state machine. The job row holds ownership; each attempt is a
write-ahead intent, so a crash can neither repeat a finished attempt nor refund an interrupted one; FRRE's
``decide`` authorizes every stage. An incident is keyed by tenant, project, repository and check, all derived or
validated on the server, so a new event id, revision or message cannot reset its attempt budget.

Nothing leaves this process: no branch, pull request, merge or deployment. Model-written patches are refused
before the model is called, because the sandbox is reviewed for fixtures only (see ``sandbox.py``).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional, Protocol

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from services.langgraph.agency.durable.fsm import RunState
from services.langgraph.agency.durable.ticks import idempotency_key, run_tick
from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.frre import contracts as frre
from services.langgraph.agency.frre.fsm import PERMIT_STAGE_FOR, IncidentState as S
from services.langgraph.agency.frre.guards import IncidentFacts, PermitContext, decide, permit_refusals
from services.langgraph.agency.frre.policy import FRRE_POLICY_VERSION, is_protected
from services.langgraph.persistence import durable_runs
from services.langgraph.persistence.durable_runs import StaleFence
from services.langgraph.security.auth import Principal, authorize_resource

from .context import ContextIntegrityError, build_context_record
from .contracts import CheckSpec, PlanRecord, PlanStep, ReviewStatus, safe_repo_path
from .repair_contract import (
    WORKER_CONTRACT_VERSION,
    WORKER_SYSTEM_CONTRACT,
    ContractViolation,
    TaskEnvelope,
    validate_result,
)
from .repair_patch import GIT_ENV, PatchRejected, apply_patch
from .sandbox import SandboxViolation, _fixture_limits, _tree_hash, execute_synthetic_fixture_patch

if TYPE_CHECKING:
    from services.langgraph.agency.project_os.storage import LocalStorageAdapter

log = logging.getLogger(__name__)
KIND = "engineering_repair"
EARLIER_EVIDENCE_ROOT = Path("amc_artifacts")  # where evidence went before it shared the export root
ATTEMPT_OPERATION = "engineering.repair.attempt"
REPAIR_POLICY_VERSION = "amc-repair-policy/v1"
MAX_ATTEMPTS = 2
SUBMIT_ROLES = frozenset({"owner", "admin", "operator"})
_ACTOR, _VERIFIER = "amc-repair-controller", "amc-repair-verifier"
_PROBE = "amc_repair_baseline_probe.py"
_CHECK = r"^unittest:[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$"


class RepairError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class RepairRefused(RepairError):
    """A guard, the halt switch or policy refused the next stage."""


class Proposer(Protocol):
    name: str
    origin: Literal["FIXTURE", "MODEL"]

    def propose(self, system: str, envelope: TaskEnvelope) -> str: ...


class FailureReport(BaseModel):
    """One observed failure. Everything in it is untrusted until checked against the repository."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    event_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    source: Literal["IDE", "CI", "OPERATOR"]
    baseline_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    check_id: str = Field(pattern=_CHECK, max_length=200)
    regression_checks: tuple[str, ...] = Field(default=(), max_length=5)
    message: str = Field(min_length=1, max_length=4000)
    context_paths: tuple[str, ...] = Field(min_length=1, max_length=40)
    writable_paths: tuple[str, ...] = Field(min_length=1, max_length=10)


def repair_mode() -> str:
    """``local`` only when set exactly and outside production; anything else is ``disabled``."""
    local = os.environ.get("AMC_REPAIR_MODE", "disabled").strip().lower() == "local"
    return "local" if local and os.environ.get("AMC_ENV", "local").strip().lower() != "production" else "disabled"


def _repository_root() -> Path:
    return Path(os.environ.get("AMC_REPAIR_REPOSITORY_ROOT") or Path(__file__).resolve().parents[4]).resolve()


def repository_id() -> str:
    return os.environ.get("AMC_REPAIR_REPOSITORY_ID", "").strip() or "1247927317"


def _digest(value: Any) -> str:
    return "sha256:" + canonical_hash(value)


def policy_digest() -> str:
    return _digest({"repair": REPAIR_POLICY_VERSION, "frre": FRRE_POLICY_VERSION, "worker": WORKER_CONTRACT_VERSION,
                    "max_attempts": MAX_ATTEMPTS})


def _module(check_id: str) -> str:
    return check_id.removeprefix("unittest:")


def git_output(*args: str) -> bytes:
    root = _repository_root()
    try:
        done = subprocess.run(["git", "-c", f"safe.directory={root}", "-C", str(root), *args], env=GIT_ENV,
                              capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RepairError("REPOSITORY_UNAVAILABLE", type(exc).__name__) from None
    if done.returncode != 0:
        raise RepairError("REVISION_OR_PATH_UNAVAILABLE", args[0])
    return done.stdout


def load_snapshot(sha: str, paths: tuple[str, ...]) -> dict[str, str]:
    """Read regular text files at an exact commit. The working tree, symlinks and submodules are never read."""
    wanted = tuple(sorted({safe_repo_path(p) for p in paths}))
    listing = git_output("--literal-pathspecs", "ls-tree", "-z", "--full-tree", f"{sha}^{{commit}}", "--", *wanted)
    blobs = {}
    for entry in filter(None, listing.decode("utf-8", "replace").split("\0")):
        meta, path = entry.split("\t", 1)
        mode, kind, oid = meta.split(" ")
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise RepairError("NOT_A_REGULAR_FILE", path)
        blobs[path] = oid
    if set(blobs) != set(wanted):
        raise RepairError("PATH_NOT_AT_REVISION", ",".join(sorted(set(wanted) - set(blobs)))[:200])
    try:
        return {path: git_output("cat-file", "blob", oid).decode("utf-8") for path, oid in blobs.items()}
    except UnicodeDecodeError:
        raise RepairError("BINARY_CONTEXT_REJECTED") from None


def _is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "tests" in path.split("/") or name.startswith(("test_", "conftest")) or name.endswith("_test.py")


def _check_scope(report: FailureReport) -> None:
    modules = [_module(c).replace(".", "/") + ".py" for c in (report.check_id, *report.regression_checks)]
    missing = [m for m in modules if m not in report.context_paths]
    if missing:
        raise RepairError("CHECK_NOT_IN_CONTEXT", ",".join(missing)[:200])
    denied = [p for p in report.writable_paths if is_protected(p) or _is_test_path(p) or p in modules]
    if denied:
        raise RepairError("PROTECTED_PATH", ",".join(denied)[:200])
    if not set(report.writable_paths) <= set(report.context_paths):
        raise RepairError("WRITABLE_PATH_NOT_IN_CONTEXT")


def _lineage(principal: Principal, project_id: str, check_id: str) -> dict:
    return {"kind": KIND, "tenant_id": principal.tenant_id, "project_id": project_id,
            "repository_id": repository_id(), "check_id": check_id}


def _require_project(tenant_id: str, project_id: str) -> None:
    """The evidence and the approval are stored in the project, so it must exist before any work is accepted."""
    from services.langgraph.persistence.projects import get_project_workspace

    workspace = get_project_workspace(project_id)
    if workspace is None or workspace.tenant_id != tenant_id:
        raise RepairError("PROJECT_NOT_FOUND")


def admit(principal: Principal, project_id: str) -> None:
    """Who may put a failure into a project's Repair Center, and where."""
    if repair_mode() != "local":
        raise RepairError("REPAIR_DISABLED")
    authorize_resource(principal, principal.tenant_id, project_id)
    if principal.role not in SUBMIT_ROLES:
        raise RepairRefused("ROLE_MAY_NOT_SUBMIT_REPAIRS")
    _require_project(principal.tenant_id, project_id)


def submit_failure(principal: Principal, project_id: str, report: FailureReport) -> dict:
    """Admit one failure durably. A repeat of the same logical incident returns the first job unchanged."""
    admit(principal, project_id)
    report = FailureReport.model_validate(report.model_dump())
    _check_scope(report)
    base = load_snapshot(report.baseline_sha, report.context_paths)
    lineage_hash = canonical_hash(_lineage(principal, project_id, report.check_id))
    spec = {"mission_id": f"rep-{lineage_hash[:48]}", "report": report.model_dump(mode="json"),
            "repository_id": repository_id(), "policy_digest": policy_digest(), "base_tree": _snapshot_hash(base),
            "submitted_by": {"user_id": principal.user_id, "role": principal.role}}
    job = durable_runs.create_job(
        tenant_id=principal.tenant_id, project_id=project_id, kind=KIND, spec=spec, spec_hash=lineage_hash,
        requested_by=principal.user_id, due_at=datetime.now(timezone.utc), max_attempts=1, job_id=spec["mission_id"])
    first = job["spec"]["report"]
    return {"job_id": job["job_id"], "state": job["state"], "first_event_id": first["event_id"],
            "duplicate": first != spec["report"], "baseline_sha": first["baseline_sha"]}


def latest(job: dict) -> dict:
    """The report, and the CI run if it came from one, as last seen. Only a CI failure is ever seen again."""
    return (job["result"] or {}).get("seen") or job["spec"]


def _snapshot_hash(files: dict[str, str]) -> str:
    return _tree_hash({path: text.encode("utf-8") for path, text in files.items()})


def _plan_record(sha: str, base: dict[str, str], changed: tuple[str, ...], modules: tuple[str, ...]) -> tuple[PlanRecord, Any]:
    context = build_context_record(revision=sha, files=base, method="EXPLICIT_FILE")
    checks = tuple(CheckSpec(requirement_id=f"CHECK-{i}", argv=("python", "-S", "-m", "unittest", "-v", module),
                             timeout_seconds=15) for i, module in enumerate(modules))
    plan = PlanRecord(plan_id=f"repair-{sha[:12]}", base_revision=sha, base_tree_hash=_snapshot_hash(base),
                      context_hash=context.context_hash, steps=(PlanStep(step_id="RUN-CHECKS", objective="Run trusted checks"),),
                      allowed_paths=changed, allowed_argv=("PYTHON_UNITTEST",), checks=checks, limits=_fixture_limits(),
                      stop_conditions=("CHECKS_COMPLETE",))
    return plan, context


def run_checks(sha: str, base: dict[str, str], candidate: dict[str, str], check_ids: tuple[str, ...]) -> dict:
    """Run fixed unittest commands on ``candidate`` in the isolated sandbox. Returns observed facts only."""
    files = candidate if candidate != base else {**base, _PROBE: "# unmodified baseline\n"}
    patch = {path: text for path, text in files.items() if base.get(path) != text}
    plan, context = _plan_record(sha, base, tuple(sorted(patch)), tuple(_module(c) for c in check_ids))
    record = execute_synthetic_fixture_patch(base, patch, plan, context=context)
    return {"status": record.status.value, "tree": record.result_tree_hash,
            "blocked": record.status is ReviewStatus.BLOCKED,
            "checks": {cid: check.status.value for cid, check in zip(check_ids, record.checks)},
            "output": "\n".join(check.summary for check in record.checks)[:2000]}


def _halted(job: dict) -> Optional[bool]:
    from services.langgraph.security.distributed import check_any_halt
    try:
        return check_any_halt(tenant_id=job["tenant_id"], job_id=job["job_id"], tool="engineering.repair") is not None
    except Exception:  # noqa: BLE001 - an unreadable halt switch is unknown, and the guard refuses unknown
        return None


class _Ledger:
    """The incident's FRRE position. Every move goes through ``decide``; a refusal stops the repair."""

    def __init__(self, job: dict, position: Optional[dict] = None) -> None:
        self.job = job
        saved = position or {"state": S.OBSERVED.value, "attempts_left": MAX_ATTEMPTS - 1, "trail": [S.OBSERVED.value]}
        self.state, self.attempts_left, self.trail = S(saved["state"]), saved["attempts_left"], list(saved["trail"])

    def position(self) -> dict:
        return {"state": self.state.value, "attempts_left": self.attempts_left, "trail": self.trail}

    def _permit(self, to: S, plan: Optional[str], candidate: Optional[str]) -> tuple[Optional[str], Optional[tuple[str, ...]]]:
        if to not in PERMIT_STAGE_FOR:
            return None, None
        now, job, stage = datetime.now(timezone.utc), self.job, frre.PermitStage(PERMIT_STAGE_FOR[to])
        report = job["spec"]["report"]
        permit = frre.Permit(
            id=f"{job['job_id']}:{len(self.trail)}", stage=stage, actor=_ACTOR, tool="engineering.repair",
            target=report["check_id"], args_digest=_digest(report), tenant_id=job["tenant_id"], project_id=job["project_id"],
            scope=tuple(report["writable_paths"]), baseline_sha=report["baseline_sha"], plan_digest=plan,
            policy_digest=job["spec"]["policy_digest"], candidate_digest=candidate, environment="local-sandbox",
            issued_at=now, expires_at=now + timedelta(minutes=15))
        context = PermitContext(stage=stage, now=now, tenant_id=job["tenant_id"], project_id=job["project_id"],
                                baseline_sha=report["baseline_sha"], policy_digest=policy_digest(), plan_digest=plan,
                                candidate_digest=candidate)
        return permit.id, permit_refusals(permit, context)

    def move(self, *path: S, plan: Optional[str] = None, candidate: Optional[str] = None, verdict: Optional[str] = None) -> None:
        for to in path:
            version, token = len(self.trail) - 1, int(self.job["lease_token"])
            permit_id, refusals = self._permit(to, plan, candidate)
            step = frre.Transition(
                incident_id=self.job["job_id"], tenant_id=self.job["tenant_id"], from_state=self.state, to_state=to,
                actor=_ACTOR, time=datetime.now(timezone.utc), expected_version=version, new_version=version + 1,
                permit_id=permit_id, idempotency_key=f"{self.job['job_id']}:{version}", fencing_token=token, reason="repair")
            decision = decide(step, IncidentFacts(
                tenant_id=self.job["tenant_id"], state=self.state, version=version, last_fencing_token=token,
                attempts_left=self.attempts_left, recoveries_left=0, halted=_halted(self.job), permit_refusals=refusals,
                validation_verdict=verdict))
            if decision.kind != "APPLY":
                raise RepairRefused("GUARD_REFUSED", ",".join(decision.codes))
            self.state, self.attempts_left = to, decision.attempts_left
            self.trail.append(to.value)


def _repair_plan(job: dict) -> str:
    """Build the FRRE plan, which re-checks the protected floor, and return its digest."""
    report = job["spec"]["report"]
    plan = frre.RepairPlan(
        id=f"{job['job_id']}:plan", incident_id=job["job_id"], tenant_id=job["tenant_id"], project_id=job["project_id"],
        baseline_sha=report["baseline_sha"], objective=f"Make {report['check_id']} pass",
        allowed_paths=tuple(report["writable_paths"]), operations=("EDIT_TEXT",), risk=frre.EffectClass.REVERSIBLE,
        acceptance=(_digest(["PASS", report["check_id"], *report["regression_checks"]]),),
        negative_controls=(_digest(["BASELINE_FAIL", report["check_id"]]),), recovery="Discard the scratch copy",
        budget=frre.Budget(attempts=MAX_ATTEMPTS, runtime_s=900, tokens=0, cost_usd_cents=0, files=len(report["writable_paths"])),
        required_authority=frre.PermitStage.MUTATE)
    return _digest(plan.model_dump(mode="json"))


def _candidate_digest(job: dict, tree: str, patch: str) -> str:
    return _digest({"job": job["job_id"], "base": job["spec"]["base_tree"], "tree": tree, "patch": patch})


def _all_checks(report: dict) -> tuple[str, ...]:
    return (report["check_id"], *report["regression_checks"])


def _envelope(job: dict, number: int, base: dict[str, str], baseline: dict, history: list[dict]) -> TaskEnvelope:
    report = job["spec"]["report"]
    evidence = {"failure-report": report["message"], "baseline-check": baseline["output"] or baseline["status"],
                **{f"source:{path}": text for path, text in base.items()},
                **{f"attempt-{h['number']}": json.dumps({k: h.get(k) for k in ("status", "code", "patch", "output")})
                   for h in history}}
    return TaskEnvelope(
        mission_id=job["spec"]["mission_id"], task_id=f"{job['job_id']}:repair", incident_id=job["job_id"],
        attempt_id=f"{job['job_id']}:attempt-{number}", stage="PROPOSE_PATCH", objective=f"Make {report['check_id']} pass",
        project_id=job["project_id"], repository_id=job["spec"]["repository_id"], base_revision=report["baseline_sha"],
        candidate_revision=job["spec"]["base_tree"], policy_revision=job["spec"]["policy_digest"],
        allowed_file_paths=tuple(report["writable_paths"]), trusted_checks=_all_checks(report), evidence=evidence,
        acceptance_criteria=tuple(f"{c} passes" for c in _all_checks(report)), remaining_attempts=MAX_ATTEMPTS - number,
        stop_conditions=("ATTEMPTS_EXHAUSTED", "HALTED", "POLICY_CHANGED"))


class RepairHandler:
    operation = "engineering.repair"
    contract_version = REPAIR_POLICY_VERSION
    retry_class = "RETRY_SAFE"  # redo is safe: attempts are deduplicated by their own intents and nothing leaves the sandbox

    def __init__(self, proposer: Optional[Proposer] = None) -> None:
        self.proposer = proposer

    def target(self, job: dict) -> str:
        return job["job_id"]

    def input_hash(self, job: dict) -> str:
        return canonical_hash(job["spec"])

    def environment_fingerprint(self, job: dict) -> str:
        return policy_digest()

    def pre_image(self, job: dict) -> dict:
        return {"base_tree": job["spec"]["base_tree"]}

    def reconcile(self, job: dict, intent: dict) -> tuple[str, Optional[dict]]:
        return "REDO", None

    def precheck(self, job: dict) -> tuple[Optional[RunState], list[str]]:
        if repair_mode() != "local":
            return RunState.BLOCKED_ENVIRONMENT, ["REPAIR_DISABLED"]
        if job["spec"].get("ci"):  # seen by ``ci_intake``: pytest and Playwright cannot run in this sandbox
            return RunState.BLOCKED_ENVIRONMENT, ["CHECK_NEEDS_A_PERSON"]
        if _halted(job) is not False:
            return RunState.BLOCKED_AUTHORITY, ["HALTED_OR_UNKNOWN"]
        if job["spec"]["policy_digest"] != policy_digest():
            return RunState.BLOCKED_AUTHORITY, ["POLICY_CHANGED_SINCE_SUBMISSION"]
        if self.proposer is not None and self.proposer.origin != "FIXTURE":
            return RunState.BLOCKED_AUTHORITY, ["MODEL_WRITTEN_CODE_NOT_AUTHORIZED_IN_SANDBOX"]
        return None, []

    def dispatch(self, job: dict) -> dict:
        try:
            return self._repair(job)
        except RepairRefused as exc:
            return {"blocked_state": RunState.BLOCKED_AUTHORITY.value, "reasons": [str(exc)]}
        except (RepairError, SandboxViolation, ContextIntegrityError, ValidationError, OSError) as exc:
            code = getattr(exc, "code", type(exc).__name__)
            return {"blocked_state": RunState.BLOCKED_ENVIRONMENT.value, "reasons": [str(code)]}

    def _reproduce(self, job: dict, base: dict[str, str], ledger: _Ledger) -> dict:
        report = job["spec"]["report"]
        ledger.move(S.DEDUPLICATED, S.TRIAGED, S.REPRODUCTION_AUTHORIZED)
        baseline = run_checks(report["baseline_sha"], base, base, (report["check_id"],))
        if baseline["blocked"]:
            raise RepairError("SANDBOX_UNAVAILABLE")
        if baseline["checks"][report["check_id"]] != "FAIL":
            raise RepairError("FAILURE_NOT_REPRODUCED")
        others = tuple(report["regression_checks"])
        if others and run_checks(report["baseline_sha"], base, base, others)["status"] != "PASSED":
            raise RepairError("REGRESSION_CHECK_FAILS_AT_BASELINE")
        ledger.move(S.REPRODUCED, S.DIAGNOSED, S.PLANNED)
        return baseline

    def _repair(self, job: dict) -> dict:
        base = load_snapshot(job["spec"]["report"]["baseline_sha"], tuple(job["spec"]["report"]["context_paths"]))
        if _snapshot_hash(base) != job["spec"]["base_tree"]:
            raise RepairError("BASELINE_DRIFT")
        ledger, plan, history = _Ledger(job), _repair_plan(job), []
        baseline = self._reproduce(job, base, ledger)
        if self.proposer is None:
            return {"blocked_state": RunState.BLOCKED_PROVIDER.value, "reasons": ["REPRODUCED", "NO_AUTHORIZED_PROPOSER"]}
        for number in range(1, MAX_ATTEMPTS + 1):
            ledger.move(S.MUTATION_AUTHORIZED, S.SANDBOXED, plan=plan)
            record = self._spend_attempt(job, number, base, baseline, history)
            history.append(record)
            if record["status"] == "PASSED":
                ledger.move(S.PATCHED, S.CANDIDATE_SEALED)
                return {"history": history, "plan": plan, "ledger": ledger.position()}
            ledger.move(S.QUARANTINED)
            if number < MAX_ATTEMPTS:
                ledger.move(S.PLANNED)
        return {"failed": True, "reasons": ["ATTEMPTS_EXHAUSTED", *(f"{h['status']}/{h['code']}" for h in history)]}

    def _spend_attempt(self, job: dict, number: int, base: dict[str, str], baseline: dict, history: list[dict]) -> dict:
        """Write the attempt down before making it. A finished attempt is reused; an interrupted one stays spent."""
        token, target = int(job["lease_token"]), f"attempt-{number}"
        key = idempotency_key(tenant=job["tenant_id"], project=job["project_id"], job=job["job_id"], logical_tick=0,
                              operation=ATTEMPT_OPERATION, target=target, input_hash=job["spec_hash"],
                              contract_version="lineage/v1")
        intent, created = durable_runs.reserve_intent(
            key=key, job=job, logical_tick=0, operation=ATTEMPT_OPERATION, target=target,
            input_hash=job["spec_hash"], contract_version="lineage/v1", retry_class="NON_RETRYABLE", pre_image={},
            fencing_token=token, now=datetime.now(timezone.utc))
        if not created:
            return self._recall_attempt(job, number, intent, token)
        record = {"number": number, **self._attempt(job, number, base, baseline, history)}
        durable_runs.commit_intent(key=key, receipt={"attempt": record}, fencing_token=token, job_id=job["job_id"],
                                   now=datetime.now(timezone.utc))
        return record

    def _recall_attempt(self, job: dict, number: int, intent: dict, token: int) -> dict:
        record = intent["receipt"].get("attempt") if intent["status"] == "COMMITTED" else None
        if record is None:
            durable_runs.mark_intent_unconfirmed(key=intent["idempotency_key"], job_id=job["job_id"], fencing_token=token,
                                                 now=datetime.now(timezone.utc), error_class="InterruptedAttempt")
            return {"number": number, "status": "UNCERTAIN", "code": "INTERRUPTED_ATTEMPT_STAYS_SPENT"}
        if record.get("patch") is not None and _digest(record["patch"]) != record["patch_digest"]:
            return {"number": number, "status": "UNCERTAIN", "code": "STORED_PATCH_WAS_REDACTED"}
        return record

    def _attempt(self, job: dict, number: int, base: dict[str, str], baseline: dict, history: list[dict]) -> dict:
        envelope = _envelope(job, number, base, baseline, history)
        try:
            raw = self.proposer.propose(WORKER_SYSTEM_CONTRACT, envelope)
        except Exception as exc:  # noqa: BLE001 - a provider fault is recorded as this attempt's outcome
            return {"status": "PROVIDER_FAILED", "code": type(exc).__name__}
        try:
            result = validate_result(envelope, raw)
        except ContractViolation as exc:
            return {"status": "RESULT_REJECTED", "code": str(exc)[:300]}
        if result.patch is None:
            return {"status": "NO_PATCH", "code": result.decision, "summary": result.summary}
        return self._try_patch(job, base, history, result.patch, result.causal_hypothesis)

    def _try_patch(self, job: dict, base: dict[str, str], history: list[dict], patch: str, hypothesis: str) -> dict:
        report, digest = job["spec"]["report"], _digest(patch)
        found = {"patch": patch, "patch_digest": digest, "causal_hypothesis": hypothesis}
        if any(h.get("patch_digest") == digest for h in history):
            return {**found, "status": "PATCH_REJECTED", "code": "UNCHANGED_CORRECTION"}
        try:
            candidate = apply_patch(base, patch, tuple(report["writable_paths"]))
            run = run_checks(report["baseline_sha"], base, candidate, _all_checks(report))
        except (PatchRejected, SandboxViolation) as exc:
            return {**found, "status": "PATCH_REJECTED", "code": str(exc)[:300]}
        code = "CHECKS_PASSED" if run["status"] == "PASSED" else "CHECKS_" + run["status"]
        return {**found, "status": "PASSED" if run["status"] == "PASSED" else "CHECKS_FAILED", "code": code,
                "tree": run["tree"], "checks": run["checks"], "output": run["output"]}

    def observe(self, job: dict, dispatched: dict) -> dict:
        winner = dispatched["history"][-1]
        return {**dispatched, "candidate_digest": _candidate_digest(job, winner["tree"], winner["patch"]),
                "content_hash": winner["patch_digest"], "route": self.proposer.name if self.proposer else None}

    def verify(self, job: dict, observation: dict) -> dict:
        """Re-derive everything from the commit and the patch. The attempt's own claims are not trusted."""
        try:
            validation, position = self._independent_validation(job, observation)
        except (RepairError, PatchRejected, SandboxViolation, ValidationError) as exc:
            return {"status": "FAILED", "findings": [str(getattr(exc, "code", "VALIDATION_NOT_EARNED"))]}
        return {"status": "PASSED", "findings": [], "validation": validation, "ledger": position}

    def _independent_validation(self, job: dict, observation: dict) -> tuple[dict, dict]:
        report, patch = job["spec"]["report"], observation["history"][-1]["patch"]
        sha, checks = report["baseline_sha"], _all_checks(report)
        base = load_snapshot(sha, tuple(report["context_paths"]))
        candidate = apply_patch(base, patch, tuple(report["writable_paths"]))
        before, after = run_checks(sha, base, base, checks[:1]), run_checks(sha, base, candidate, checks)
        digest = _candidate_digest(job, after["tree"], patch)
        if digest != observation["candidate_digest"] or _snapshot_hash(base) != job["spec"]["base_tree"]:
            raise RepairError("CANDIDATE_MISMATCH")
        known = {r.value: r for r in frre.TestResult}
        verdict = frre.Validation(
            candidate_digest=digest, verifier=_VERIFIER, verdict="PASS",
            baseline_results={c: known.get(v, frre.TestResult.UNKNOWN) for c, v in before["checks"].items()},
            target_results={c: known.get(v, frre.TestResult.UNKNOWN) for c, v in after["checks"].items()})
        ledger = _Ledger(job, observation["ledger"])
        ledger.move(S.VALIDATION_AUTHORIZED, S.VALIDATED, S.REVIEW_READY, plan=observation["plan"], candidate=digest,
                    verdict=verdict.verdict)
        return verdict.model_dump(mode="json"), ledger.position()

    def on_commit(self, job: dict, observation: dict, verification: dict) -> tuple[RunState, dict]:
        """Keep the evidence as a project artifact and ask a human. Approval does not deliver anything."""
        from services.langgraph.agency.intake.release import open_artifact_approval

        principal = Principal(job["requested_by"], job["tenant_id"], job["spec"]["submitted_by"]["role"],
                              frozenset({job["project_id"]}))
        stored = _store_capsule(principal, job, observation, verification)
        approval = open_artifact_approval(
            principal, tenant_id=job["tenant_id"], project_id=job["project_id"], mission_id=job["spec"]["mission_id"],
            contract_hash=job["spec_hash"], artifact_id=stored["artifact_id"], version=int(stored["version"]),
            content_hash=stored["content_hash"], run_pipeline=KIND, policy_version=REPAIR_POLICY_VERSION,
            subject_type="REPAIR_CANDIDATE", reason="A tested repair needs human review. Approval does not merge or deploy it.",
            metadata={"durable_job": job["job_id"], "candidate_digest": observation["candidate_digest"]})
        return RunState.WAITING_APPROVAL, {
            "artifact_id": stored["artifact_id"], "version": stored["version"], "content_hash": stored["content_hash"],
            "approval_id": approval["approval_id"], "candidate_digest": observation["candidate_digest"],
            "incident_state": verification["ledger"]["state"], "delivered": False}


def evidence_store() -> LocalStorageAdapter:
    """Where repair evidence is written and read: the same root as every other stored project file."""
    from services.langgraph.agency.exporter import resolve_export_root
    from services.langgraph.agency.project_os.storage import LocalStorageAdapter

    return LocalStorageAdapter(resolve_export_root())


def read_evidence(storage_uri: str) -> bytes:
    """Evidence by content hash. Files the first version wrote with no export root set are still found."""
    from services.langgraph.agency.project_os.storage import LocalStorageAdapter

    try:
        return evidence_store().get_bytes(storage_uri)
    except FileNotFoundError:
        return LocalStorageAdapter(EARLIER_EVIDENCE_ROOT).get_bytes(storage_uri)


def _store_capsule(principal: Principal, job: dict, observation: dict, verification: dict) -> dict:
    from services.langgraph.agency.foundry.studio import store

    capsule = {"schema": "amc-repair-capsule/v1", "incident": job["job_id"], "report": job["spec"]["report"],
               "repository_id": job["spec"]["repository_id"], "policy_digest": job["spec"]["policy_digest"],
               "attempts": observation["history"], "candidate_digest": observation["candidate_digest"],
               "validation": verification["validation"], "trail": verification["ledger"]["trail"],
               "limits": ["stdlib unittest checks only", "not merged, deployed or run in CI"]}
    data = json.dumps(capsule, sort_keys=True, indent=2).encode("utf-8")
    return store(principal, job["project_id"], f"repair-{job['job_id'][4:36]}", data, mime="application/json",
                 artifact_type="qa_report", subtype="repair_capsule", adapter=evidence_store())


def _contained(job_id: str, step: Callable[[], Optional[dict]]) -> Optional[dict]:
    """Run one job's step. Its fault stays its own: the shared worker and the other repairs continue."""
    try:
        return step()
    except StaleFence:
        return {"job_id": job_id, "outcome": "SUPERSEDED", "reasons": ["STALE_FENCE"]}
    except Exception as exc:  # noqa: BLE001 - reported and logged; the job is picked up again when its lease ends
        log.exception("repair %s failed", job_id)
        return {"job_id": job_id, "outcome": "ERROR", "reasons": [type(exc).__name__]}


def _settle(job_id: str) -> Optional[dict]:
    from services.langgraph.agency.durable.visual_job import settle_waiting_approval

    settled = settle_waiting_approval(job_id)
    if not settled["settled"]:
        return None
    return {"job_id": job_id, "outcome": "APPROVAL_" + str(settled["approval_outcome"]).upper(), "reasons": []}


def _tick(worker_id: str, job_id: str, proposer: Optional[Proposer], now: datetime) -> dict:
    report = run_tick(worker_id=worker_id, handlers={KIND: RepairHandler(proposer)}, job_id=job_id, now=now)
    return {"job_id": job_id, "outcome": report.outcome, "reasons": report.reasons}


def run_job(worker_id: str, job_id: str) -> Optional[dict]:
    """Run one due repair now, without a proposer. Its fault stays its own."""
    return _contained(job_id, lambda: _tick(worker_id, job_id, None, datetime.now(timezone.utc)))


def run_once(worker_id: str, *, proposer: Optional[Proposer] = None, now: Optional[datetime] = None) -> list[dict]:
    """One bounded pass: settle decided approvals, then run each due repair once. Does nothing while disabled."""
    if repair_mode() != "local":
        return []
    moment = now or datetime.now(timezone.utc)
    results = [_contained(job_id, lambda job_id=job_id: _settle(job_id))
               for job_id in durable_runs.job_ids_in_states(KIND, (RunState.WAITING_APPROVAL,))]
    results += [_contained(job_id, lambda job_id=job_id: _tick(worker_id, job_id, proposer, moment))
                for job_id in durable_runs.due_job_ids(KIND, now=moment)]
    return [result for result in results if result is not None]


def _approval_status(job: dict) -> Optional[dict]:
    from services.langgraph.persistence.approvals import get_approval

    approval = get_approval((job["result"] or {}).get("approval_id") or "")
    return approval and {key: approval[key] for key in ("approval_id", "status", "decision")}


def incident_status(principal: Principal, job_id: str) -> dict:
    """What is stored about one repair, for someone who may see its project."""
    job = durable_runs.get_job(job_id)
    if job is None or job["kind"] != KIND or job["tenant_id"] != principal.tenant_id:
        raise LookupError("repair not found")
    authorize_resource(principal, job["tenant_id"], job["project_id"])
    intents = [i for i in durable_runs.list_intents(job_id) if i["operation"] == ATTEMPT_OPERATION]
    attempts = [{"target": i["target"], "intent": i["status"], **{k: (i["receipt"].get("attempt") or {}).get(k)
                 for k in ("status", "code", "patch", "causal_hypothesis", "checks")}} for i in intents]
    return {"job_id": job_id, "project_id": job["project_id"], "state": job["state"], "reasons": job["last_reasons"],
            "report": job["spec"]["report"], "attempts": attempts, "attempts_allowed": MAX_ATTEMPTS, "result": job["result"],
            "approval": _approval_status(job)}


def cli_principal() -> Principal:
    names = ("AMC_LOCAL_USER_ID", "AMC_LOCAL_TENANT_ID", "AMC_LOCAL_PROJECT_IDS")
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    if os.environ.get("AMC_AUTH_MODE", "").strip().lower() != "local" or missing:
        raise RepairError("LOCAL_PRINCIPAL_REQUIRED", ",".join(missing))
    user, tenant, projects = (os.environ[n].strip() for n in names)
    return Principal(user, tenant, os.environ.get("AMC_LOCAL_ROLE", "operator").strip() or "operator",
                     frozenset(p.strip() for p in projects.split(",") if p.strip()))


def main(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Submit and inspect self-healing repairs (local only)")
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit", help="admit one failure report")
    submit.add_argument("--project", required=True)
    submit.add_argument("--report", required=True, type=Path, help="JSON file with one FailureReport")
    commands.add_parser("status", help="show one repair").add_argument("job_id")
    args = parser.parse_args(argv)
    try:
        principal = cli_principal()
        if args.command == "submit":
            report = FailureReport.model_validate_json(args.report.read_bytes())
            print(json.dumps(submit_failure(principal, args.project, report), sort_keys=True))
        else:
            print(json.dumps(incident_status(principal, args.job_id), sort_keys=True, indent=2, default=str))
    except (RepairError, LookupError, HTTPException, ValidationError, OSError) as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__), "detail": str(exc)[:500]}))
        return 1
    return 0


__all__ = ["ATTEMPT_OPERATION", "FailureReport", "KIND", "MAX_ATTEMPTS", "Proposer", "RepairError", "RepairHandler", "RepairRefused",
           "admit", "cli_principal", "evidence_store", "git_output", "incident_status", "latest", "load_snapshot", "read_evidence",
           "repair_mode", "repository_id", "run_checks", "run_job", "run_once", "submit_failure"]


if __name__ == "__main__":
    raise SystemExit(main())
