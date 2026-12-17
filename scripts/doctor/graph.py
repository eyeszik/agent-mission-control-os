"""GRAPH stage: a dependency graph of checks, run in a deterministic order.

A check runs only when every dependency PASSed; otherwise it is BLOCKED and its
probe is never called (fail closed). A probe that raises is contained and
recorded as FAIL/UNKNOWN with the exception type, never swallowed.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from scripts.doctor.redact import redact
from scripts.doctor.schema import CheckResult, Classification, Status


class GraphError(ValueError):
    """The check graph has an unknown dependency, a duplicate id or a cycle."""


@dataclass(frozen=True)
class ProbeOutcome:
    status: Status
    evidence: str = ""
    facts: dict[str, str] = field(default_factory=dict)
    classification: Optional[Classification] = None


@dataclass(frozen=True)
class CheckSpec:
    id: str
    title: str
    probe: Callable[[Any], ProbeOutcome]
    depends_on: tuple[str, ...] = ()
    required: bool = True


def topological_order(specs: list[CheckSpec]) -> list[str]:
    """Kahn's algorithm; ties break by declaration order so output is stable."""
    index = _index(specs)
    indegree = {s.id: len(s.depends_on) for s in specs}
    children: dict[str, list[str]] = {s.id: [] for s in specs}
    for spec in specs:
        for dep in spec.depends_on:
            children[dep].append(spec.id)
    ready = [(index[i], i) for i, n in indegree.items() if n == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _, node = heapq.heappop(ready)
        order.append(node)
        for child in children[node]:
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(ready, (index[child], child))
    if len(order) != len(specs):
        raise GraphError("cycle among: " + ", ".join(sorted(set(index) - set(order))))
    return order


def _index(specs: list[CheckSpec]) -> dict[str, int]:
    index: dict[str, int] = {}
    for position, spec in enumerate(specs):
        if spec.id in index:
            raise GraphError(f"duplicate check id: {spec.id}")
        index[spec.id] = position
    for spec in specs:
        missing = [d for d in spec.depends_on if d not in index]
        if missing:
            raise GraphError(f"{spec.id} depends on unknown check(s): {', '.join(missing)}")
    return index


def execute(specs: list[CheckSpec], ctx: Any) -> tuple[list[str], list[CheckResult]]:
    by_id = {s.id: s for s in specs}
    order = topological_order(specs)
    results: dict[str, CheckResult] = {}
    for check_id in order:
        spec = by_id[check_id]
        unmet = [d for d in spec.depends_on if results[d].status != "PASS"]
        outcome = (ProbeOutcome("BLOCKED", "waiting on: " + ", ".join(unmet)) if unmet
                   else _run_probe(spec, ctx))
        results[check_id] = _result(spec, outcome)
    return order, [results[i] for i in order]


def _run_probe(spec: CheckSpec, ctx: Any) -> ProbeOutcome:
    try:
        return spec.probe(ctx)
    except Exception as exc:  # noqa: BLE001 - a faulty probe is recorded as a FAIL, never hidden
        return ProbeOutcome("FAIL", f"probe raised {type(exc).__name__}: {exc}", classification="UNKNOWN")


def _result(spec: CheckSpec, outcome: ProbeOutcome) -> CheckResult:
    return CheckResult(
        id=spec.id, title=spec.title, required=spec.required, depends_on=spec.depends_on,
        status=outcome.status, classification=outcome.classification or "NONE",
        evidence=redact(outcome.evidence)[-1200:],
        facts={k: redact(v) for k, v in outcome.facts.items()})
