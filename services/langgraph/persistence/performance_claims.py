"""What verified performance memory (M5) may say: the numbers its cited measurements show, and nothing else.

Each figure is named after a recorded input (``conversions``) or a KPI worked out from recorded inputs
(``acquisition.conversion_rate``), the names ``GET /projects/{id}/measurements`` uses. Every figure must come from one
window and scope, as in that report. Anything else belongs in a working note.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from services.langgraph.agency.operating_framework.metrics import best_by_input, evaluate, measurement_observations
from services.langgraph.agency.project_os.improvement import EXPERIMENT_METRIC
from services.langgraph.agency.project_os.memory import MemoryPolicyError

_CONTEXT = ("window", "scope", "experiment_id")
_PROMOTION = ("promoted_from", "promoted_by")
_CONFIRMED = 2


def _group(item: Mapping[str, Any]) -> tuple:
    """Results are compared inside one window and scope; an experiment's lift is only ever its own."""
    return item.get("window"), item.get("scope"), item.get("experiment_id") if item["metric_input"] == EXPERIMENT_METRIC else None


def _shown(tenant_id: str, project_id: str, refs: set[str]) -> list[tuple[dict[str, Any], dict[str, float]]]:
    """The figures the cited, confirmed measurements show, per group. A corrected number no longer counts."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for item in measurement_observations(tenant_id, project_id):
        groups.setdefault(_group(item), []).append(item)
    shown = []
    for key, items in groups.items():
        cited = {name: item for name, item in best_by_input(items).items() if item["rank"] == _CONFIRMED and item["ref"] in refs}
        if cited:
            worked_out = {result["metric_id"]: result["value"] for result in evaluate(cited) if result["reason"] is None}
            shown.append((dict(zip(_CONTEXT, key)), {**worked_out, **{name: item["value"] for name, item in cited.items()}}))
    return shown


def _matches(claim: Any, value: Optional[float]) -> bool:
    return isinstance(claim, (int, float)) and not isinstance(claim, bool) and claim == value


def assert_measured(tenant_id: str, project_id: Optional[str], body: Mapping[str, Any], refs: Iterable[str]) -> None:
    shown = _shown(tenant_id, project_id, set(refs)) if project_id else []
    if not shown:
        raise MemoryPolicyError("verified performance memory must cite a current, confirmed measurement from this project (evidence:<id>)")
    said = {key: value for key, value in body.items() if not (key in _PROMOTION and isinstance(value, str))}
    context = {key: said.pop(key) for key in _CONTEXT if key in said}
    for where, figures in shown:
        if said and all(where[key] == value for key, value in context.items()) and all(_matches(v, figures.get(k)) for k, v in said.items()):
            return
    raise MemoryPolicyError(
        "verified performance memory holds only figures its cited measurements show, for one window and scope: "
        + "; ".join(", ".join(f"{name} = {value}" for name, value in sorted(figures.items())) for _, figures in shown[:3]))


__all__ = ["assert_measured"]
