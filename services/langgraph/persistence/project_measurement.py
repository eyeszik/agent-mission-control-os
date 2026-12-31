"""Measurements → improvement candidates → a reviewed next step (A12).

Nothing new is stored in a new place. A measurement is N4 evidence of type
``measurement``, the same record the KPI view reads; operational numbers are
counted from the scheduler, publication and activity rows; a candidate and its
review are quarantined M6 learning memory, which can never be promoted to a
decision. Accepting a candidate records a review and names the separate step
that would act on it.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Mapping, Optional
from uuid import uuid4

from services.langgraph.agency.operating_framework.metrics import (
    DEFINITIONS,
    UNCONFIRMED,
    best_by_input,
    evaluate,
    measurement_observations,
)
from services.langgraph.agency.project_os.improvement import (
    CANDIDATE_SUBJECT_PREFIX,
    EXPERIMENT_METRIC,
    NEXT_STEP,
    OWN_WORK,
    REVIEW_SUBJECT_PREFIX,
    Draft,
    experiment_results,
    failing_work,
    lapsed_research,
    worsened,
)
from services.langgraph.agency.project_os.models import ImprovementCandidate, MemoryRecord, MetricReading
from services.langgraph.agency.project_os.workspace import canonical_json, sha256_bytes
from services.langgraph.persistence.agency_kernel import create_evidence
from services.langgraph.persistence.database import normalize_record, table, transaction
from services.langgraph.persistence.learning_evidence import EVIDENCE_PREFIX, holding_evidence
from services.langgraph.persistence.project_knowledge import (
    append_learning_signal,
    invalidate_memory,
    list_experiments,
    list_memory,
    write_memory,
)
from services.langgraph.persistence.project_research import research_status
from services.langgraph.persistence.projects import (
    ProjectConflictError,
    ProjectNotFoundError,
    project_engagement_id,
    require_project_workspace,
)

_KPIS = {d.metric_id: d for d in DEFINITIONS if d.category != "delivery"}
METRIC_INPUTS = frozenset(name for d in _KPIS.values() for name in d.inputs) | {EXPERIMENT_METRIC}
_CONFIRMED_STATES = ("VERIFIED", "WITHDRAWING", "WITHDRAWAL_UNCERTAIN", "WITHDRAWN")
_NOT_CONFIRMED_STATES = ("FAILED", "UNCERTAIN")


# ------------------------------------------------------------- recording


def _window(start: date, end: date) -> str:
    if end < start:
        raise ValueError("the measurement window ends before it starts")
    if end > datetime.now(timezone.utc).date():
        raise ValueError("the measurement window has not finished yet")
    return f"{start.isoformat()}/{end.isoformat()}"


def record_measurement(*, tenant_id: str, project_id: str, actor: str, attested: bool, spec: Mapping[str, Any]) -> dict[str, Any]:
    """Store a number somebody read from a real source. Only an approver's entry counts as confirmed."""
    require_project_workspace(project_id)
    name = spec["metric_input"]
    if name not in METRIC_INPUTS:
        raise ValueError(f"{name} is not a known measurement; use one of {', '.join(sorted(METRIC_INPUTS))}")
    if name == EXPERIMENT_METRIC and not (spec.get("experiment_id") and spec.get("sample_size")):
        raise ValueError("an experiment result names its experiment_id and sample_size")
    window = _window(spec["window_start"], spec["window_end"])
    payload = {key: spec.get(key) for key in ("metric_input", "value", "unit", "scope", "attribution_limits", "experiment_id", "sample_size")}
    evidence_id = f"msr-{uuid4().hex[:20]}"
    create_evidence(
        evidence_id, project_engagement_id(project_id), tenant_id, project_id, "measurement",
        f"{name} = {spec['value']:g} {spec['unit']} ({window})", "verified" if attested else "unverified", 1.0 if attested else 0.0,
        source_ref=spec["source_ref"], payload={**payload, "window": window}, metadata={"recorded_by": actor})
    return {"evidence_ref": f"{EVIDENCE_PREFIX}{evidence_id}", "attested": attested, "window": window}


# --------------------------------------------------------------- reading


def _definition(kpi: Any) -> str:
    return f"{kpi.numerator} / {kpi.denominator}" if kpi.denominator else kpi.numerator


def _missing(kpi: Any, **extra: Any) -> MetricReading:
    return MetricReading(metric_id=kpi.metric_id, kind="MARKETING", label=kpi.label, unit=kpi.unit, definition=_definition(kpi),
                         status="NOT_MEASURED", attribution_limits=kpi.caveat, **extra)


def _reading(kpi: Any, result: Mapping[str, Any], group: tuple, inputs: Mapping[str, dict], waiting: set[str]) -> Optional[MetricReading]:
    used = [inputs[name] for name in kpi.inputs if name in inputs]
    unconfirmed = sorted(waiting & set(kpi.inputs))
    if not used and not unconfirmed:
        return None
    window, scope = group
    if result["reason"]:
        reason = f"an approver must confirm {', '.join(unconfirmed)}" if unconfirmed else result["reason"]
        return _missing(kpi, reason=reason, window=window, scope=scope)
    limits = [kpi.caveat, *dict.fromkeys(item["attribution_limits"] for item in used if item.get("attribution_limits"))]
    return MetricReading(
        metric_id=kpi.metric_id, kind="MARKETING", label=kpi.label, unit=kpi.unit, definition=_definition(kpi),
        status=result["origin"], value=result["value"], window=window, scope=scope, measured_at=max(item["measured_at"] for item in used),
        sources=tuple(sorted({item["source_ref"] for item in used})), evidence_refs=tuple(sorted(item["ref"] for item in used)),
        attribution_limits=" ".join(limits))


def marketing_readings(tenant_id: str, project_id: str) -> list[MetricReading]:
    """Every KPI per window and scope. Inputs from different windows or scopes are never combined."""
    groups: dict[tuple, list[dict]] = {}
    for item in measurement_observations(tenant_id, project_id):
        groups.setdefault((item.get("window"), item.get("scope")), []).append(item)
    readings: list[MetricReading] = []
    for group in sorted(groups, key=lambda key: tuple(str(part) for part in key)):
        best = best_by_input(groups[group])
        inputs = {name: item for name, item in best.items() if item["rank"] > UNCONFIRMED}
        for result in evaluate(inputs):
            kpi = _KPIS.get(result["metric_id"])
            if kpi and (reading := _reading(kpi, result, group, inputs, set(best) - set(inputs))):
                readings.append(reading)
    seen = {reading.metric_id for reading in readings}
    return readings + [_missing(kpi, reason="nothing has been recorded") for key, kpi in _KPIS.items() if key not in seen]


def _counts(project_id: str) -> dict[str, Any]:
    with transaction() as db:
        jobs = db.execute(f"SELECT status, COUNT(*) AS n FROM {table('scheduled_jobs')} WHERE project_id = ? GROUP BY status", (project_id,)).fetchall()
        sent = db.execute(f"SELECT mode, state, COUNT(*) AS n FROM {table('publication_attempts')} WHERE project_id = ? GROUP BY mode, state", (project_id,)).fetchall()
        revisions = db.execute(
            f"SELECT artifact_id, COUNT(*) AS n FROM {table('artifact_versions')} WHERE project_id = ? AND change_kind <> 'create' GROUP BY artifact_id",
            (project_id,)).fetchall()
        reviews = db.execute(
            f"SELECT event_type, subject_ref, created_at FROM {table('project_events')} WHERE project_id = ? AND event_type IN ('APPROVAL_REQUIRED', 'APPROVED', 'REJECTED') ORDER BY sequence",
            (project_id,)).fetchall()
    return {"jobs": {r["status"]: int(r["n"]) for r in jobs}, "sent": {(r["mode"], r["state"]): int(r["n"]) for r in sent},
            "revisions": [int(r["n"]) for r in revisions], "reviews": [normalize_record(r) for r in reviews]}


def _share(part: int, rest: int) -> Optional[float]:
    return round(part / (part + rest), 6) if part + rest else None


def _confirmed(sent: Mapping[tuple, int], mode: str) -> Optional[float]:
    return _share(sum(sent.get((mode, s), 0) for s in _CONFIRMED_STATES), sum(sent.get((mode, s), 0) for s in _NOT_CONFIRMED_STATES))


def _review_hours(reviews: list[dict]) -> Optional[float]:
    asked: dict[str, datetime] = {}
    hours = []
    for event in reviews:
        subject, at = str(event["subject_ref"]), datetime.fromisoformat(str(event["created_at"]).replace("Z", "+00:00"))
        if event["event_type"] == "APPROVAL_REQUIRED":
            asked[subject] = at
        elif subject in asked:
            hours.append((at - asked.pop(subject)).total_seconds() / 3600)
    return round(sum(hours) / len(hours), 3) if hours else None


def _operational_values(project_id: str) -> list[tuple[str, str, str, str, str, Optional[float]]]:
    rows = _counts(project_id)
    decided = Counter(event["event_type"] for event in rows["reviews"])
    revisions = rows["revisions"]
    return [
        ("scheduler.failure_rate", "Scheduled jobs that failed", "ratio", "failed jobs / finished jobs", "scheduled_jobs",
         _share(rows["jobs"].get("FAILED", 0), rows["jobs"].get("DELIVERED", 0))),
        ("publication.dry_run_confirmed_rate", "Dry-run posts read back", "ratio", "dry-run posts read back / dry-run posts sent",
         "publication_attempts", _confirmed(rows["sent"], "DRY_RUN")),
        ("publication.live_confirmed_rate", "Public posts read back", "ratio", "live posts read back / live posts sent",
         "publication_attempts", _confirmed(rows["sent"], "LIVE")),
        ("review.rejection_rate", "Reviews that sent work back", "ratio", "rejections / decisions", "project_events",
         _share(decided["REJECTED"], decided["APPROVED"])),
        ("review.turnaround_hours", "Average time to a review decision", "hours", "mean of decision time minus request time",
         "project_events", _review_hours(rows["reviews"])),
        ("creative.mean_revisions", "Average revisions per revised artifact", "revisions", "revisions / artifacts revised at least once",
         "artifact_versions", round(sum(revisions) / len(revisions), 3) if revisions else None),
        ("production.cost", "Production cost", "currency", "recorded provider cost for this project", "none", None),
    ]


def operational_readings(project_id: str) -> list[MetricReading]:
    now = datetime.now(timezone.utc).isoformat()
    readings = []
    for metric_id, label, unit, definition, source, value in _operational_values(project_id):
        reason = None if value is not None else "no cost record is connected to a project" if source == "none" else "nothing has finished yet"
        readings.append(MetricReading(
            metric_id=metric_id, kind="OPERATIONAL", label=label, unit=unit, definition=definition, value=value, reason=reason,
            status="NOT_MEASURED" if value is None else "MEASURED", window="project lifetime", scope="this project",
            measured_at=None if value is None else now, sources=() if value is None else (f"telemetry:{source}",),
            attribution_limits="Counts the system's own work; it is not a marketing result."))
    return readings


def measurement_report(tenant_id: str, project_id: str) -> dict[str, Any]:
    return {"project_id": project_id, "metric_inputs": sorted(METRIC_INPUTS - {EXPERIMENT_METRIC}), "readings": [
        *marketing_readings(tenant_id, project_id), *operational_readings(project_id)]}


def has_marketing_results(tenant_id: str, project_id: str) -> bool:
    return any(reading.status == "MEASURED" for reading in marketing_readings(tenant_id, project_id))


# ------------------------------------------------------------ candidates


def _snapshot(tenant_id: str, project_id: str, reading: MetricReading) -> MetricReading:
    """Keep the operational number a candidate rests on as evidence; the same number is kept once."""
    digest = sha256_bytes(canonical_json([project_id, reading.metric_id, reading.value]))[:16]
    source = f"{reading.sources[0]}#{digest}"
    with transaction() as db:
        row = db.execute(
            f"SELECT evidence_id, collected_at FROM {table('agency_evidence')} WHERE tenant_id = ? AND project_id = ? AND source_ref = ? ORDER BY collected_at, evidence_id",
            (tenant_id, project_id, source)).fetchone()
    if row is None:
        row = create_evidence(
            f"tel-{uuid4().hex[:20]}", project_engagement_id(project_id), tenant_id, project_id, "telemetry",
            f"{reading.label}: {reading.value:g} {reading.unit}", "verified", 1.0, source_ref=source,
            payload={"metric_id": reading.metric_id, "value": reading.value, "definition": reading.definition})
    kept = normalize_record(row)
    return reading.model_copy(update={"evidence_refs": (f"{EVIDENCE_PREFIX}{kept['evidence_id']}",), "measured_at": str(kept["collected_at"])})


def _drafts(tenant_id: str, project_id: str) -> list[Draft]:
    failing = failing_work(operational_readings(project_id))
    kept = [Draft(d.rule, d.subject, d.kind, d.statement, d.limits, tuple(_snapshot(tenant_id, project_id, r) for r in d.basis)) for d in failing]
    return [*worsened(marketing_readings(tenant_id, project_id)), *experiment_results(list_experiments(project_id)), *kept,
            *lapsed_research(research_status(tenant_id=tenant_id, project_id=project_id)["questions"])]


def _records(tenant_id: str, project_id: str, prefix: str) -> dict[str, MemoryRecord]:
    rows = list_memory(tenant_id=tenant_id, project_id=project_id, scope="M6_LEARNING", status="ACTIVE")
    return {row.subject_key[len(prefix):]: row for row in rows if row.subject_key.startswith(prefix)}


def _candidate(record: MemoryRecord, review: Optional[MemoryRecord]) -> ImprovementCandidate:
    decided = review.body if review and review.body["candidate_hash"] == record.content_hash else {}
    return ImprovementCandidate(
        candidate_id=record.subject_key[len(CANDIDATE_SUBJECT_PREFIX):], project_id=record.project_id, content_hash=record.content_hash,
        status=decided.get("status", "PROPOSED"), next_step=NEXT_STEP[record.body["kind"]], reviewed_by=decided.get("reviewed_by"),
        review_reason=decided.get("reason"), learning_signal_id=decided.get("learning_signal_id"), **record.body)


def list_candidates(tenant_id: str, project_id: str) -> list[ImprovementCandidate]:
    reviews = _records(tenant_id, project_id, REVIEW_SUBJECT_PREFIX)
    return [_candidate(record, reviews.get(key)) for key, record in _records(tenant_id, project_id, CANDIDATE_SUBJECT_PREFIX).items()]


def _save(tenant_id: str, project_id: str, actor: str, prefix: str, key: str, body: Mapping[str, Any], refs: list[str]) -> None:
    write_memory(tenant_id=tenant_id, actor=actor, scope="M6_LEARNING", authority="LEARNING_SIGNAL", subject_key=f"{prefix}{key}",
                 body=body, project_id=project_id, source_refs=refs)


def derive_candidates(*, tenant_id: str, project_id: str, actor: str) -> list[ImprovementCandidate]:
    """Apply the rules to what is measured now. A rule's open proposal goes away once it no longer applies."""
    drafts = {draft.candidate_id: draft.body() for draft in _drafts(tenant_id, project_id)}
    for key, body in drafts.items():
        _save(tenant_id, project_id, actor, CANDIDATE_SUBJECT_PREFIX, key, body, body["evidence_refs"])
    records = _records(tenant_id, project_id, CANDIDATE_SUBJECT_PREFIX)
    candidates = {item.candidate_id: item for item in list_candidates(tenant_id, project_id)}
    for key, item in candidates.items():
        if key not in drafts and item.proposed_by.startswith("rule:") and item.status == "PROPOSED":
            invalidate_memory(memory_id=records[key].memory_id, project_id=project_id)
    return [item for key, item in candidates.items() if key in drafts]


def _find(tenant_id: str, project_id: str, candidate_id: str) -> ImprovementCandidate:
    found = next((item for item in list_candidates(tenant_id, project_id) if item.candidate_id == candidate_id), None)
    if found is None:
        raise ProjectNotFoundError("improvement candidate not found in this project")
    return found


def propose_candidate(*, tenant_id: str, project_id: str, actor: str, kind: str, statement: str, evidence_refs: list[str]) -> ImprovementCandidate:
    held = holding_evidence(tenant_id, evidence_refs)
    if not evidence_refs or any(held.get(ref) != project_id for ref in evidence_refs):
        raise ValueError("a proposal cites at least one confirmed, non-synthetic measurement from this project, and nothing else")
    key = f"person-{uuid4().hex[:16]}"
    refs = sorted(set(evidence_refs))
    body = {"kind": kind, "proposed_by": actor, "statement": statement, "evidence_refs": refs, "basis": [],
            "limits": "A person's reading of the evidence; the link between the two is not tested."}
    _save(tenant_id, project_id, actor, CANDIDATE_SUBJECT_PREFIX, key, body, refs)
    return _find(tenant_id, project_id, key)


def _quarantine_signal(tenant_id: str, item: ImprovementCandidate) -> str:
    """Hand a capability improvement to the shared ledger in fixed words: nothing typed in the project is copied."""
    measured = "; ".join(f"{reading.label} was {reading.value:g} {reading.unit}" for reading in item.basis)
    signal = append_learning_signal(
        tenant_id=tenant_id, signal_id=f"sig-{sha256_bytes(canonical_json([item.project_id, item.candidate_id, item.content_hash]))[:20]}",
        observation=f"An approver accepted a capability improvement{': ' + measured if measured else ''}. {OWN_WORK}",
        evidence_refs=item.evidence_refs, fixed_wording=True,
        target_heuristic="tool_reliability_recommendations" if item.proposed_by == "rule:scheduler" else "validated_reusable_templates")
    return signal["signal_id"]


def candidate_for_review(tenant_id: str, project_id: str, candidate_id: str, expected_hash: str) -> ImprovementCandidate:
    item = _find(tenant_id, project_id, candidate_id)
    if item.content_hash != expected_hash:
        raise ProjectConflictError("the evidence for this candidate changed since it was shown")
    if item.status != "PROPOSED":
        raise ProjectConflictError(f"this candidate is already {item.status}")
    cited = [ref for ref in item.evidence_refs if ref.startswith(EVIDENCE_PREFIX)]
    if len(holding_evidence(tenant_id, cited)) != len(cited):
        raise ProjectConflictError("some of the evidence for this candidate no longer holds")
    return item


def review_candidate(*, tenant_id: str, item: ImprovementCandidate, reviewer: str, accept: bool, reason: str) -> ImprovementCandidate:
    """Record the decision. The caller has checked the role and that nobody accepts their own proposal."""
    signal = _quarantine_signal(tenant_id, item) if accept and item.kind == "CAPABILITY_IMPROVEMENT" else None
    body = {"candidate_hash": item.content_hash, "status": "ACCEPTED" if accept else "DISMISSED", "reviewed_by": reviewer,
            "reason": reason, "learning_signal_id": signal}
    _save(tenant_id, item.project_id, reviewer, REVIEW_SUBJECT_PREFIX, item.candidate_id, body, list(item.evidence_refs))
    return _find(tenant_id, item.project_id, item.candidate_id)


__all__ = ["candidate_for_review", "derive_candidates", "has_marketing_results", "list_candidates", "marketing_readings",
           "measurement_report", "operational_readings", "propose_candidate", "record_measurement", "review_candidate"]
