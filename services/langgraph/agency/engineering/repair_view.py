"""What a person needs to read before deciding a repair: a project's queue, and one repair in full.

Read only. Every field is taken from a stored record (the durable job, its intents and transitions, the evidence
file, the approval) or is the absence of one, which is said as absence. It decides nothing: decisions are made at
``/approvals/{id}/decide``. Text from a failure report, a patch or a check is untrusted, so it is length-bounded and
anything that looks like a secret or personal data is hidden and marked as hidden.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict

from services.langgraph.agency.durable.fsm import BLOCKED, CLAIMABLE, IN_FLIGHT, RunState
from services.langgraph.persistence import durable_runs
from services.langgraph.persistence.approvals import get_approval, get_approvals
from services.langgraph.persistence.runs import get_run_record
from services.langgraph.security.approval_authority import assert_may_decide_approval
from services.langgraph.security.auth import Principal, authorize_resource
from services.langgraph.security.pii import detect_pii, redact_value

from .repair import ATTEMPT_OPERATION, KIND, MAX_ATTEMPTS, latest, read_evidence, repair_mode

QUEUE_LIMIT = 100
HISTORY_LIMIT = 100
_TEXT_LIMIT = 4000

Stage = Literal["DECISION_NEEDED", "WORKING", "APPROVED", "REJECTED", "SUPERSEDED", "BLOCKED", "NO_REPAIR", "STOPPED", "UNCONFIRMED",
                "FAILING_IN_CI", "PASSING_AGAIN"]
EvidenceState = Literal["NOT_PRODUCED", "VERIFIED", "UNAVAILABLE", "MISMATCH"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ShownText(_View):
    """Untrusted text as it may be shown. ``hidden`` and ``cut`` say when it is not the whole original."""

    text: str
    hidden: bool
    cut: bool


class RepairApproval(_View):
    approval_id: str
    status: Literal["pending", "resolved", "stale"]
    decision: Optional[Literal["approve", "reject"]]
    reviewer: Optional[str]
    created_at: str
    decided_at: Optional[str]
    stale_reason: Optional[str]
    artifact_version: str
    content_hash: str


class RepairSummary(_View):
    job_id: str
    check_id: str
    source: Literal["IDE", "CI", "OPERATOR"]
    message: ShownText
    stage: Stage
    state: str
    files: list[str]
    branch: Optional[str]
    artifact_id: Optional[str]
    created_at: str
    updated_at: str


class RepairQueue(_View):
    project_id: str
    observed_at: str
    mode: Literal["local", "disabled"]
    total: int
    items: list[RepairSummary]


class RepairAttempt(_View):
    number: int
    intent: str
    status: Optional[str]
    code: Optional[str]
    hypothesis: Optional[ShownText]
    checks: dict[str, str]
    output: Optional[ShownText]
    started_at: str
    finished_at: Optional[str]


class RepairProposal(_View):
    attempt: int
    patch: ShownText
    patch_digest: str


class RepairValidation(_View):
    verifier: str
    verdict: str
    before: dict[str, str]
    after: dict[str, str]


class RepairEvidence(_View):
    """The evidence file the approval is bound to. ``VERIFIED`` means its bytes were read back and match that approval."""

    state: EvidenceState
    artifact_id: Optional[str]
    version: Optional[int]
    content_hash: Optional[str]
    proposal: Optional[RepairProposal]
    validation: Optional[RepairValidation]
    limits: list[str]


class RepairReport(_View):
    event_id: str
    baseline_sha: str
    message: ShownText
    regression_checks: list[str]
    context_paths: list[str]
    submitted_by: str


class RepairCi(_View):
    """The newest CI run that reported this failure. ``command`` runs the same test file by hand."""

    run_number: int
    run_url: str
    first_run_number: int
    jobs: list[str]
    command: Optional[str]
    passed_in_run: Optional[int]


class RepairStep(_View):
    at: str
    from_state: str
    to_state: str
    reason: ShownText


class MayDecide(_View):
    """Informational. The server checks again when a decision is sent."""

    approve: bool
    reject: bool
    reason: Optional[str]


class RepairDetail(RepairSummary):
    project_id: str
    observed_at: str
    reasons: list[str]
    report: RepairReport
    ci: Optional[RepairCi]
    attempts: list[RepairAttempt]
    attempts_allowed: int
    evidence: RepairEvidence
    approval: Optional[RepairApproval]
    may_decide: MayDecide
    acknowledged: bool
    delivered: Literal[False]
    history: list[RepairStep]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def shown(value: Any, limit: int = _TEXT_LIMIT) -> ShownText:
    """Unchanged unless it holds something sensitive: the redactor also rewrites escapes, which would alter a patch."""
    text = str(value or "")
    hidden = detect_pii(text)
    safe = redact_value(text) if hidden else text
    return ShownText(text=safe[:limit], hidden=hidden, cut=len(safe) > limit)


def _line(value: Any) -> str:
    """Short stored text that is normally a code or an id, but can quote a report or an answer."""
    return shown(value, 500).text


_DECIDED: dict[tuple[str, Optional[str]], Stage] = {
    ("pending", None): "DECISION_NEEDED", ("resolved", "approve"): "APPROVED", ("resolved", "reject"): "REJECTED",
    ("stale", None): "SUPERSEDED",
}
_STOPPED = frozenset({RunState.PAUSED, RunState.STOPPED, RunState.DEGRADED})
_NO_REPAIR = frozenset({RunState.DEAD_LETTER, RunState.INCONCLUSIVE})


def stage_of(job: dict, approval: Optional[dict]) -> Stage:
    """One reading of the stored state. A combination the records do not explain is ``UNCONFIRMED``, never a guess."""
    state, from_ci = RunState(job["state"]), (job.get("spec") or {}).get("ci")
    if from_ci and state in BLOCKED:
        return "FAILING_IN_CI"
    if from_ci and state is RunState.STOPPED and _passed_in(job):
        return "PASSING_AGAIN"
    if state in BLOCKED:
        return "BLOCKED"
    if state in _NO_REPAIR:
        return "NO_REPAIR"
    if state in _STOPPED:
        return "STOPPED"
    if state in IN_FLIGHT | CLAIMABLE:
        return "WORKING"
    found = _DECIDED.get((approval["status"], approval.get("decision"))) if approval else None
    if found is None or (found == "DECISION_NEEDED" and state is not RunState.WAITING_APPROVAL):
        return "UNCONFIRMED"
    return found


def _passed_in(job: dict) -> Optional[int]:
    return ((job["result"] or {}).get("passed_in") or {}).get("run_number")


def _approval_id(job: dict) -> str:
    return (job["result"] or {}).get("approval_id") or ""


def _summary(job: dict, approval: Optional[dict]) -> dict:
    report = latest(job)["report"]
    branch = (job["spec"].get("ci") or {}).get("branch")  # as the operator typed it: a number in it is not a phone number
    return {"job_id": job["job_id"], "branch": branch, "check_id": report["check_id"], "source": report["source"],
            "message": shown(report["message"], 200), "stage": stage_of(job, approval), "state": job["state"],
            "files": list(report["writable_paths"]), "artifact_id": (job["result"] or {}).get("artifact_id"),
            "created_at": job["created_at"], "updated_at": job["updated_at"]}


_ORDER: dict[Stage, int] = {"DECISION_NEEDED": 0, "UNCONFIRMED": 1, "FAILING_IN_CI": 2, "BLOCKED": 2, "NO_REPAIR": 2, "STOPPED": 2,
                            "WORKING": 3}


def repair_queue(principal: Principal, project_id: str) -> RepairQueue:
    """A project's repairs: those waiting for a decision first, then the newest. The caller authorizes the project."""
    jobs, total = durable_runs.recent_jobs(principal.tenant_id, project_id, KIND, limit=QUEUE_LIMIT)
    approvals = get_approvals([_approval_id(job) for job in jobs])
    items = [RepairSummary(**_summary(job, approvals.get(_approval_id(job)))) for job in jobs]
    items.sort(key=lambda item: _ORDER.get(item.stage, 4))  # stable: newest first inside each group
    return RepairQueue(project_id=project_id, observed_at=_now(), mode=repair_mode(), total=total, items=items)


def _attempts(job_id: str) -> list[RepairAttempt]:
    intents = [i for i in durable_runs.list_intents(job_id) if i["operation"] == ATTEMPT_OPERATION]
    return [_attempt(number, intent) for number, intent in enumerate(intents, start=1)]


def _attempt(number: int, intent: dict) -> RepairAttempt:
    found = (intent["receipt"] or {}).get("attempt") or {}
    guess, output = found.get("causal_hypothesis"), found.get("output")
    return RepairAttempt(
        number=number, intent=intent["status"], status=found.get("status"), code=_line(found["code"]) if found.get("code") else None,
        hypothesis=shown(guess) if guess else None, checks=found.get("checks") or {}, output=shown(output) if output else None,
        started_at=intent["created_at"], finished_at=intent.get("committed_at"))


def _read_capsule(job: dict, approval: Optional[dict]) -> tuple[EvidenceState, Optional[dict]]:
    """The stored evidence, only when its bytes are exactly the ones the approval names."""
    result = job["result"] or {}
    content_hash = result.get("content_hash")
    if not content_hash:
        return "NOT_PRODUCED", None
    bound = approval and (approval.get("subject_ref"), approval.get("subject_version_ref"), approval.get("subject_hash"))
    if bound != (result.get("artifact_id"), str(result.get("version")), content_hash):
        return "MISMATCH", None
    try:
        data = read_evidence(f"local://{job['tenant_id']}/{job['project_id']}/{content_hash}")
        capsule = json.loads(data)
    except Exception:  # noqa: BLE001 - missing, changed or unreadable bytes are one fact to the reader: not available
        return "UNAVAILABLE", None
    return ("VERIFIED", capsule) if capsule.get("incident") == job["job_id"] else ("MISMATCH", None)


def _evidence(job: dict, approval: Optional[dict]) -> RepairEvidence:
    state, capsule = _read_capsule(job, approval)
    result = job["result"] or {}
    ref = {"state": state, "artifact_id": result.get("artifact_id"), "version": result.get("version"),
           "content_hash": result.get("content_hash")}
    if capsule is None:
        return RepairEvidence(**ref, proposal=None, validation=None, limits=[])
    winner, checked = capsule["attempts"][-1], capsule["validation"]
    return RepairEvidence(
        **ref, limits=list(capsule["limits"]),
        proposal=RepairProposal(attempt=winner["number"], patch=shown(winner["patch"], 60_000), patch_digest=winner["patch_digest"]),
        validation=RepairValidation(verifier=checked["verifier"], verdict=checked["verdict"],
                                    before=checked["baseline_results"], after=checked["target_results"]))


def _may_decide(principal: Principal, approval: Optional[dict]) -> MayDecide:
    """Ask the rule the decision route enforces, so the screen never offers what the server will refuse."""
    if approval is None or approval["status"] != "pending":
        return MayDecide(approve=False, reject=False, reason=None)
    run, allowed, reason = get_run_record(approval["run_id"]) or {}, {}, None
    for decision in ("reject", "approve"):
        try:
            assert_may_decide_approval(principal, run, decision, approval)
            allowed[decision] = True
        except HTTPException as exc:
            allowed[decision], reason = False, str(exc.detail)
    return MayDecide(**allowed, reason=reason)


def _approval(approval: Optional[dict]) -> Optional[RepairApproval]:
    if approval is None:
        return None
    return RepairApproval(
        **{key: approval.get(key) for key in ("approval_id", "status", "decision", "reviewer", "created_at", "decided_at", "stale_reason")},
        artifact_version=str(approval["subject_version_ref"]), content_hash=approval["subject_hash"] or "")


def _report(job: dict) -> RepairReport:
    report = latest(job)["report"]
    return RepairReport(event_id=_line(report["event_id"]), baseline_sha=report["baseline_sha"], message=shown(report["message"]),
                        regression_checks=report["regression_checks"], context_paths=report["context_paths"],
                        submitted_by=job["spec"]["submitted_by"]["user_id"])


_COMMANDS = {"pytest": ("python -m pytest {} -q", ""), "playwright": ("pnpm --filter @amc/web exec playwright test {}", "apps/web/")}


def _ci(job: dict) -> Optional[RepairCi]:
    ci = latest(job).get("ci")
    if ci is None:
        return None
    runner, path = job["spec"]["report"]["check_id"].split(":", 1)
    command, root = _COMMANDS.get(runner, (None, ""))
    return RepairCi(
        run_number=ci["run_number"], run_url=f"https://github.com/{ci['repository']}/actions/runs/{ci['run_id']}",
        first_run_number=job["spec"]["ci"]["run_number"],
        jobs=[_line(name) for name in ci["jobs"]], command=command and command.format(path.removeprefix(root)), passed_in_run=_passed_in(job))


def _history(job_id: str) -> list[RepairStep]:
    steps = durable_runs.list_transitions(job_id)[-HISTORY_LIMIT:]
    return [RepairStep(at=s["observed_at"], from_state=s["from_state"], to_state=s["to_state"], reason=shown(s["reason"], 500))
            for s in steps]


_EVIDENCE_REF = re.compile(r"-foundry-repair-([0-9a-f]{32})\Z")


def _job_of(principal: Principal, project_id: str, ref: str) -> Optional[dict]:
    """The job named by its own id, or by its evidence file's id, which is what an approval names."""
    named = _EVIDENCE_REF.search(ref)
    if named is None:
        return durable_runs.get_job(ref)
    jobs = durable_runs.jobs_with_prefix(principal.tenant_id, project_id, KIND, f"rep-{named[1]}")
    return next((job for job in jobs if (job["result"] or {}).get("artifact_id") == ref), None)


def repair_detail(principal: Principal, project_id: str, ref: str) -> RepairDetail:
    job = _job_of(principal, project_id, ref)
    if job is None or job["kind"] != KIND or job["tenant_id"] != principal.tenant_id or job["project_id"] != project_id:
        raise LookupError("Repair not found")
    authorize_resource(principal, job["tenant_id"], job["project_id"])
    job_id = job["job_id"]
    approval = get_approval(_approval_id(job)) if _approval_id(job) else None
    decided = approval is not None and approval["status"] == "resolved"
    return RepairDetail(
        **_summary(job, approval), project_id=project_id, observed_at=_now(), reasons=[_line(reason) for reason in job["last_reasons"] or []],
        report=_report(job), ci=_ci(job), attempts=_attempts(job_id), attempts_allowed=MAX_ATTEMPTS, evidence=_evidence(job, approval),
        approval=_approval(approval), may_decide=_may_decide(principal, approval),
        acknowledged=decided and job["state"] != RunState.WAITING_APPROVAL.value, delivered=False, history=_history(job_id))


__all__ = ["RepairDetail", "RepairQueue", "repair_detail", "repair_queue", "shown", "stage_of"]
