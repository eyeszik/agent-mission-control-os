"""Rules that turn measurements into improvement candidates (A12). Pure.

A rule only compares what was measured with an earlier measurement of the same
thing: no benchmark or target is assumed, no cause is claimed, and a synthetic
or missing reading proposes nothing. A candidate is a proposal. Nothing here, or
downstream of it, edits an approved decision, a campaign, a policy or a default.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping, Optional

from .models import GrowthExperiment, MetricReading
from .workspace import canonical_json, sha256_bytes

CANDIDATE_SUBJECT_PREFIX = "improvement.candidate:"
REVIEW_SUBJECT_PREFIX = "improvement.review:"
EXPERIMENT_METRIC = "experiment_lift"

LOWER_IS_BETTER = frozenset({
    "acquisition.cost_per_lead", "sales.cac", "sales.payback_months", "retention.churn_rate_monthly",
})
KIND_BY_CATEGORY = {
    "awareness": "CAMPAIGN_REVISION", "acquisition": "CAMPAIGN_REVISION", "engagement": "CAMPAIGN_REVISION",
    "search": "OPTIMIZATION", "sales": "STRATEGY_REVISION", "brand": "STRATEGY_REVISION",
    "retention": "STRATEGY_REVISION", "profitability": "STRATEGY_REVISION",
}
NEXT_STEP = {
    "OPTIMIZATION": "Revise the content item; the new version needs its own separate approval.",
    "RESEARCH_REFRESH": "Acquire or import current sources for the question; each one needs its own separate review.",
    "CAMPAIGN_REVISION": "Draft a campaign revision; it needs its own separate approval.",
    "STRATEGY_REVISION": "Propose a strategy decision; approving it is a separate step and needs verified evidence.",
    "DESIGN_SYSTEM_REVISION": "Draft a new brand or design-system version; it needs its own separate approval.",
    "CAPABILITY_IMPROVEMENT": "A learning signal is quarantined; promoting it is a separate, tested and approved process.",
}
NO_CAUSE = "This shows a change, not its cause: season, budget, tracking and other changes are not ruled out."
OWN_WORK = "This is the system's own work in one project; it says nothing about marketing results or other projects."
# Calendar months differ by up to three days; anything further apart is not like for like.
_SIMILAR_LENGTH = 0.9


@dataclass(frozen=True)
class Draft:
    rule: str
    subject: str
    kind: str
    statement: str
    limits: str
    basis: tuple[MetricReading, ...] = ()
    evidence_refs: tuple[str, ...] = ()

    @property
    def candidate_id(self) -> str:
        return f"{self.rule}-{sha256_bytes(canonical_json([self.rule, self.subject]))[:16]}"

    def body(self) -> dict[str, Any]:
        refs = {ref for reading in self.basis for ref in reading.evidence_refs} | set(self.evidence_refs)
        return {"kind": self.kind, "proposed_by": f"rule:{self.rule}", "statement": self.statement, "limits": self.limits,
                "evidence_refs": sorted(refs), "basis": [reading.model_dump(mode="json") for reading in self.basis]}


def _days(window: Optional[str]) -> Optional[tuple[date, date]]:
    try:
        start, end = (date.fromisoformat(part) for part in (window or "").split("/"))
    except ValueError:
        return None
    return start, end


def comparable(earlier: Optional[str], later: Optional[str]) -> bool:
    """Both windows are dated, do not overlap and cover a similar number of days."""
    a, b = _days(earlier), _days(later)
    if a is None or b is None or a[1] >= b[0]:
        return False
    lengths = sorted(((a[1] - a[0]).days + 1, (b[1] - b[0]).days + 1))
    return lengths[0] / lengths[1] >= _SIMILAR_LENGTH


def _latest_pairs(readings: Iterable[MetricReading]) -> list[tuple[MetricReading, MetricReading]]:
    series: dict[tuple[str, Optional[str]], list[MetricReading]] = {}
    for reading in readings:
        if reading.kind == "MARKETING" and reading.status == "MEASURED" and _days(reading.window):
            series.setdefault((reading.metric_id, reading.scope), []).append(reading)
    pairs = []
    for rows in series.values():
        rows.sort(key=lambda r: _days(r.window))
        if len(rows) > 1 and comparable(rows[-2].window, rows[-1].window):
            pairs.append((rows[-2], rows[-1]))
    return pairs


def worsened(readings: Iterable[MetricReading]) -> list[Draft]:
    drafts = []
    for before, after in _latest_pairs(readings):
        change = after.value - before.value
        if change == 0 or (change > 0) != (after.metric_id in LOWER_IS_BETTER):
            continue
        drafts.append(Draft(
            rule="worsened", subject=f"{after.metric_id}|{after.scope}", kind=KIND_BY_CATEGORY[after.metric_id.split(".")[0]],
            statement=f"{after.label} went from {before.value:g} ({before.window}) to {after.value:g} ({after.window}) for {after.scope}.",
            limits=f"{NO_CAUSE} {after.attribution_limits}", basis=(before, after)))
    return drafts


def experiment_results(experiments: Iterable[GrowthExperiment]) -> list[Draft]:
    drafts = []
    for item in experiments:
        if item.decision not in {"ADOPT", "REJECT"}:
            continue
        adopt = item.decision == "ADOPT"
        action = "Use" if adopt else "Do not use"
        drafts.append(Draft(
            rule="experiment", subject=item.experiment_id, kind="CAMPAIGN_REVISION" if adopt else "OPTIMIZATION",
            statement=f"{action} “{item.intervention}”: the test on {item.target_metric} ({item.segment}) concluded {item.decision}.",
            limits="One test in one segment. No statistical significance is calculated here.",
            evidence_refs=(f"experiment:{item.experiment_id}", str((item.observed_result or {}).get("evidence_ref")))))
    return drafts


def failing_work(readings: Iterable[MetricReading]) -> list[Draft]:
    """Any failed delivery is worth a look; a review step is, once most work is sent back."""
    drafts = []
    for reading in readings:
        if reading.kind != "OPERATIONAL" or reading.status != "MEASURED":
            continue
        if reading.metric_id == "scheduler.failure_rate" and reading.value > 0:
            drafts.append(Draft("scheduler", reading.metric_id, "CAPABILITY_IMPROVEMENT",
                                f"{reading.value:.0%} of finished scheduled jobs failed.", OWN_WORK, (reading,)))
        if reading.metric_id == "review.rejection_rate" and reading.value > 0.5:
            drafts.append(Draft("review", reading.metric_id, "OPTIMIZATION",
                                f"{reading.value:.0%} of review decisions sent the work back.", OWN_WORK, (reading,)))
    return drafts


def lapsed_research(questions: Iterable[Mapping[str, Any]]) -> list[Draft]:
    """A consequential question that has evidence, but none of it holds any more."""
    drafts = []
    for question in questions:
        evidence = question.get("evidence") or {}
        if not question.get("consequential") or not evidence or question.get("status") != "UNRESOLVED":
            continue
        drafts.append(Draft("research", question["question_id"], "RESEARCH_REFRESH",
                            f"The evidence for research question “{question['question_id']}” does not support it now.",
                            "Whether the answer changed is unknown until current sources are reviewed.",
                            evidence_refs=tuple(evidence)))
    return drafts


__all__ = ["CANDIDATE_SUBJECT_PREFIX", "EXPERIMENT_METRIC", "KIND_BY_CATEGORY", "NEXT_STEP", "OWN_WORK", "REVIEW_SUBJECT_PREFIX", "Draft",
           "comparable", "experiment_results", "failing_work", "lapsed_research", "worsened"]
