"""INGEST -> GRAPH -> RETRIEVE/REASON -> MUTATE -> VALIDATE -> COMPILE.

INGEST     probes collect facts where the code runs (probes.py).
GRAPH      checks run in dependency order; unmet prerequisites BLOCK (graph.py).
REASON     failing evidence is matched to known root causes (knowledge.py).
MUTATE     a remediation plan; only LOCAL_SAFE fixed argv run, only with --apply,
           and the environment is then re-ingested so the report shows the result.
VALIDATE   invariants over the report; an invalid report is never emitted.
COMPILE    verdict, a content digest, JSON and Markdown.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

from scripts.doctor.graph import CheckSpec, execute
from scripts.doctor.knowledge import REMEDIATIONS, classify
from scripts.doctor.probes import Context
from scripts.doctor.redact import find_secrets
from scripts.doctor.schema import CheckResult, DriftEntry, Remediation, Report, Verdict


class ReportInvalid(RuntimeError):
    def __init__(self, violations: list[str]):
        super().__init__("; ".join(violations))
        self.violations = violations


# --- INGEST -----------------------------------------------------------------------------------------------

def ingest_repository(ctx: Context) -> dict[str, str]:
    def git(*args: str) -> str:
        proc = ctx.run(["git", "-C", str(ctx.root), *args])
        return proc.stdout.strip() if proc.returncode == 0 else "unknown"

    return {"head": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "shallow": git("rev-parse", "--is-shallow-repository")}


# --- REASON -----------------------------------------------------------------------------------------------

def reason(result: CheckResult) -> CheckResult:
    if result.status in ("PASS", "BLOCKED") or not result.evidence:
        return result
    causes = classify(result.evidence)
    classification = result.classification
    if classification == "NONE":
        classification = causes[0].classification if causes else ("UNKNOWN" if result.status == "FAIL" else "NONE")
    return result.model_copy(update={"root_causes": causes, "classification": classification})


# --- MUTATE -----------------------------------------------------------------------------------------------

def plan(checks: list[CheckResult], skip: frozenset[str] = frozenset()) -> list[Remediation]:
    planned: dict[str, Remediation] = {}
    for check in checks:
        for cause in check.root_causes:
            rid = cause.remediation_id
            if rid and rid not in planned and rid not in skip and rid in REMEDIATIONS:
                template = REMEDIATIONS[rid]
                planned[rid] = Remediation(id=rid, check_id=check.id, kind=template.kind,
                                           description=template.description, commands=template.commands)
    return list(planned.values())


def apply(ctx: Context, remediations: list[Remediation]) -> list[Remediation]:
    applied = []
    for remediation in remediations:
        if remediation.kind != "LOCAL_SAFE":
            continue
        codes: list[int] = []
        for command in remediation.commands:
            codes.append(ctx.run(list(command), cwd=ctx.root, timeout=900).returncode)
            if codes[-1] != 0:
                break
        applied.append(remediation.model_copy(update={"applied": True, "exit_codes": tuple(codes)}))
    return applied


# --- VALIDATE ---------------------------------------------------------------------------------------------

def derive_verdict(checks: tuple[CheckResult, ...]) -> Verdict:
    """BLOCKED on a required FAIL; DEGRADED on any FAIL or an unproven required check; else READY."""
    if any(c.required and c.status == "FAIL" for c in checks):
        return "BLOCKED"
    if any(c.status == "FAIL" or (c.required and c.status != "PASS") for c in checks):
        return "DEGRADED"
    return "READY"


def validate(report: Report) -> list[str]:
    by_id = {c.id: c for c in report.checks}
    violations = []
    for check in report.checks:
        deps_pass = all(by_id[d].status == "PASS" for d in check.depends_on)
        if check.status == "PASS" and not deps_pass:
            violations.append(f"{check.id}: PASS with an unmet dependency")
        if check.status == "BLOCKED" and deps_pass:
            violations.append(f"{check.id}: BLOCKED although every dependency passed")
        if check.status == "FAIL" and check.classification == "NONE":
            violations.append(f"{check.id}: FAIL without a classification")
    violations += [f"{r.id}: applied but kind is {r.kind}" for r in report.remediations
                   if r.applied and r.kind != "LOCAL_SAFE"]
    if report.verdict != derive_verdict(report.checks):
        violations.append(f"verdict {report.verdict} does not follow from the checks")
    if report.digest != digest(report):
        violations.append("digest does not match the report content")
    leaks = find_secrets(json.dumps(report.model_dump(mode="json")))
    return violations + ([f"secret material in report: {', '.join(leaks)}"] if leaks else [])


# --- COMPILE ----------------------------------------------------------------------------------------------

def digest(report: Report) -> str:
    """sha256 of the canonical content, excluding the timestamp: equal states give equal digests."""
    body = report.model_dump(mode="json", exclude={"digest", "generated_at"})
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def compile_report(repository: dict[str, str], order: list[str], checks: list[CheckResult],
                   remediations: list[Remediation], drift: tuple[DriftEntry, ...] = ()) -> Report:
    draft = Report(generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), repository=repository,
                   order=tuple(order), checks=tuple(checks), remediations=tuple(remediations), drift=drift,
                   verdict=derive_verdict(tuple(checks)))
    report = draft.model_copy(update={"digest": digest(draft)})
    violations = validate(report)
    if violations:
        raise ReportInvalid(violations)
    return report


def drift_from(baseline: Optional[dict], checks: list[CheckResult]) -> tuple[DriftEntry, ...]:
    if not baseline:
        return ()
    before = {c["id"]: c["status"] for c in baseline.get("checks", [])}
    return tuple(DriftEntry(check_id=c.id, before=before[c.id], after=c.status)
                 for c in checks if c.id in before and before[c.id] != c.status)


# --- the pipeline -----------------------------------------------------------------------------------------

def diagnose(ctx: Context, specs: list[CheckSpec], *, apply_fixes: bool = False,
             baseline: Optional[dict] = None) -> Report:
    order, checks = _ingest_and_reason(ctx, specs)
    applied: list[Remediation] = []
    if apply_fixes:
        applied = apply(ctx, plan(checks))
        if applied:
            order, checks = _ingest_and_reason(ctx, specs)
    remaining = plan(checks, skip=frozenset(r.id for r in applied))
    return compile_report(ingest_repository(ctx), order, checks, applied + remaining, drift_from(baseline, checks))


def _ingest_and_reason(ctx: Context, specs: list[CheckSpec]) -> tuple[list[str], list[CheckResult]]:
    order, results = execute(specs, ctx)
    return order, [reason(r) for r in results]


def render_markdown(report: Report) -> str:
    lines = [f"# AMC doctor: **{report.verdict}**", "",
             f"`{report.repository.get('branch')}` @ `{report.repository.get('head', '')[:12]}` · "
             f"digest `{report.digest[:16]}`", "", "| Status | Check | Class | Root cause / evidence |",
             "|---|---|---|---|"]
    for c in report.checks:
        cause = c.root_causes[0].id if c.root_causes else c.evidence.splitlines()[0][:90] if c.evidence else ""
        lines.append(f"| {c.status} | `{c.id}`{'' if c.required else ' (optional)'} | "
                     f"{c.classification if c.classification != 'NONE' else ''} | {cause} |")
    if report.remediations:
        lines += ["", "## Remediations", ""]
        for r in report.remediations:
            state = f"applied, exit {list(r.exit_codes)}" if r.applied else r.kind
            cmd = " && ".join(" ".join(c) for c in r.commands)
            lines.append(f"- **{r.id}** ({state}) for `{r.check_id}`: {r.description}"
                         + (f" `{cmd}`" if cmd else ""))
    if report.drift:
        lines += ["", "## Drift from baseline", ""]
        lines += [f"- `{d.check_id}`: {d.before} -> {d.after}" for d in report.drift]
    return "\n".join(lines) + "\n"
