"""What learning and verified figures may rest on, and what may leave a project (A12).

Learning signals and agency memory are read by the whole tenant, so neither may
carry one client's private data. Evidence counts only while it is confirmed and
real: a stale, unconfirmed or synthetic record holds nothing up.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Iterator, Mapping

from services.langgraph.agency.operating_framework.metrics import best_by_window, evaluate, measurement_observations
from services.langgraph.agency.operating_framework.refs import SYNTHETIC_PREFIXES
from services.langgraph.agency.project_os.improvement import EXPERIMENT_METRIC
from services.langgraph.persistence.database import table, transaction
from services.langgraph.security.pii import detect_pii

EVIDENCE_PREFIX = "evidence:"
_PRIVATE = "shared learning cannot contain personal data, a credential or the name of a project or brand"


def holding_evidence(tenant_id: str, refs: Iterable[str]) -> dict[str, str]:
    """``evidence:<id>`` refs that are verified and not synthetic, with the project each belongs to."""
    held: dict[str, str] = {}
    with transaction() as db:
        for ref in dict.fromkeys(str(ref) for ref in refs):
            if not ref.startswith(EVIDENCE_PREFIX):
                continue
            row = db.execute(
                f"SELECT project_id, source_ref, epistemic_status FROM {table('agency_evidence')} WHERE evidence_id = ? AND tenant_id = ?",
                (ref[len(EVIDENCE_PREFIX):], tenant_id)).fetchone()
            if row is None or row["epistemic_status"] != "verified":
                continue
            if not str(row["source_ref"] or "").strip().lower().startswith(SYNTHETIC_PREFIXES):
                held[ref] = row["project_id"]
    return held


FIGURE_FIELDS = ("metric", "value", "window", "scope", "unit")
_PROMOTION_FIELDS = ("promoted_from", "promoted_by")


def _recorded_figures(tenant_id: str, project_id: str) -> Iterator[dict[str, Any]]:
    """Each input as it was recorded and each KPI calculated from them: what the measurements page shows."""
    for (window, scope), best in best_by_window(measurement_observations(tenant_id, project_id)).items():
        group = {"window": window, "scope": scope}
        for name, item in best.items():
            if name != EXPERIMENT_METRIC:  # one per experiment, so its own record keeps it
                yield {**group, "metric": name, "value": item["value"], "unit": item.get("unit"), "refs": [item["ref"]]}
        for result in evaluate(best):
            if result["origin"]:
                yield {**group, "metric": result["metric_id"], "value": result["value"], "unit": result["unit"], "refs": result["inputs"]}


def _figure_shape_problem(subject_key: str, body: Mapping[str, Any]) -> str | None:
    if any(body.get(name) in (None, "") for name in FIGURE_FIELDS[:4]) or set(body) - {*FIGURE_FIELDS, *_PROMOTION_FIELDS}:
        return "it holds metric, value, window and scope, optionally unit, and nothing else; keep comments in a separate note"
    if isinstance(body["value"], bool) or not isinstance(body["value"], (int, float)):
        return "its value must be a number"
    if subject_key != body["metric"] and not subject_key.startswith(f"{body['metric']}:"):
        return "its subject must be its metric, or the metric followed by ':' and a label"
    return None


def figure_problem(tenant_id: str, project_id: str, *, subject_key: str, body: Mapping[str, Any], refs: Iterable[str]) -> str | None:
    """Why this is not a confirmed measured figure of the project, or None when it is one."""
    if problem := _figure_shape_problem(subject_key, body):
        return problem
    same = ("metric", "window", "scope")
    measured = next((f for f in _recorded_figures(tenant_id, project_id) if all(f[key] == body[key] for key in same)), None)
    if measured is None:
        return "nothing is recorded for that metric, window and scope"
    if any(holding_evidence(tenant_id, refs).get(ref) != project_id for ref in measured["refs"]):
        return f"it must cite the current confirmed evidence for the figure: {', '.join(measured['refs'])}"
    if body["value"] != measured["value"] or body.get("unit", measured["unit"]) != measured["unit"]:
        return f"the measured figure is {measured['value']} {measured['unit']}"
    return None


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def _private_names(tenant_id: str) -> list[str]:
    with transaction() as db:
        rows = db.execute(f"SELECT display_name, brand_name FROM {table('project_workspaces')} WHERE tenant_id = ?", (tenant_id,)).fetchall()
    names = {" ".join(str(name).split()).casefold() for row in rows for name in (row["display_name"], row["brand_name"]) if name}
    return sorted(name for name in names if len(name) >= 3)


def assert_shareable(tenant_id: str, value: Any) -> None:
    """Refuse text that would carry a client's data out of its project. The message never repeats the text."""
    text = " ".join(" ".join(_strings(value)).split())
    if detect_pii(text):
        raise ValueError(_PRIVATE)
    folded = text.casefold()
    for name in _private_names(tenant_id):
        if name in folded and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded):
            raise ValueError(_PRIVATE)


def assert_plain_refs(refs: Iterable[str]) -> None:
    """A reference is an identifier, not a sentence or an address."""
    if any(len(ref) > 300 or re.search(r"[\s@]", ref) for ref in refs):
        raise ValueError("a reference must be an identifier without spaces")


__all__ = ["EVIDENCE_PREFIX", "assert_plain_refs", "assert_shareable", "figure_problem", "holding_evidence"]
