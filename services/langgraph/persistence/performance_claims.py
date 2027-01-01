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
from services.langgraph.agency.project_os.models import MemoryRecord

_CONTEXT = ("window", "scope", "experiment_id")
PROMOTION_FIELDS = ("promoted_from", "promoted_by")
_CONFIRMED = 2
_Shown = tuple[dict[str, Any], dict[str, float]]


def _group(item: Mapping[str, Any]) -> tuple:
    """Results are compared inside one window and scope; an experiment's lift is only ever its own."""
    return item.get("window"), item.get("scope"), item.get("experiment_id") if item["metric_input"] == EXPERIMENT_METRIC else None


def _groups(observations: Iterable[Mapping[str, Any]]) -> dict[tuple, list[dict[str, Any]]]:
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for item in observations:
        groups.setdefault(_group(item), []).append(dict(item))
    return groups


def _current(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The newest confirmed number per input. A corrected number no longer counts."""
    return {name: item for name, item in best_by_input(items).items() if item["rank"] == _CONFIRMED}


def _shown(key: tuple, inputs: dict[str, dict[str, Any]]) -> _Shown:
    worked_out = {result["metric_id"]: result["value"] for result in evaluate(inputs) if result["reason"] is None}
    return dict(zip(_CONTEXT, key)), {**worked_out, **{name: item["value"] for name, item in inputs.items()}}


def _matches(claim: Any, value: Optional[float]) -> bool:
    return isinstance(claim, (int, float)) and not isinstance(claim, bool) and claim == value


def _says_only(body: Mapping[str, Any], shown: Iterable[_Shown]) -> bool:
    said = dict(body)
    context = {key: said.pop(key) for key in _CONTEXT if key in said}
    return bool(said) and any(
        all(where[key] == value for key, value in context.items()) and all(_matches(value, figures.get(name)) for name, value in said.items())
        for where, figures in shown)


def assert_measured(tenant_id: str, project_id: Optional[str], body: Mapping[str, Any], refs: Iterable[str]) -> None:
    """A new figure cites the current measurements it is read from."""
    held, shown = set(refs), []
    for key, items in _groups(measurement_observations(tenant_id, project_id) if project_id else ()).items():
        if cited := {name: item for name, item in _current(items).items() if item["ref"] in held}:
            shown.append(_shown(key, cited))
    if not shown:
        raise MemoryPolicyError("verified performance memory must cite a current, confirmed measurement from this project (evidence:<id>)")
    if _says_only(body, shown):
        return
    raise MemoryPolicyError(
        "verified performance memory holds only figures its cited measurements show, for one window and scope: "
        + "; ".join(", ".join(f"{name} = {value}" for name, value in sorted(figures.items())) for _, figures in shown[:3]))


def _own_words(record: MemoryRecord) -> dict[str, Any]:
    """The body without the promotion record, which counts only when the record really came from that note."""
    promoted = f"memory:{record.body.get('promoted_from')}" in record.source_refs
    return {key: value for key, value in record.body.items() if not (promoted and key in PROMOTION_FIELDS)}


def _still_shown(record: MemoryRecord, groups: Mapping[tuple, list[dict[str, Any]]]) -> bool:
    """The period and scope its own evidence supports must still show it, so recording the same number again changes nothing."""
    words = _own_words(record)

    def supported(key: tuple, items: list[dict[str, Any]]) -> bool:
        cited = [item for item in items if item["ref"] in record.source_refs]
        return _says_only(words, [_shown(key, _current(cited))]) and _says_only(words, [_shown(key, _current(items))])

    return any(supported(key, items) for key, items in groups.items())


def _is_claim(record: MemoryRecord) -> bool:
    return (record.scope.value, record.authority.value, record.status.value) == ("M5_PERFORMANCE", "VERIFIED_EVIDENCE", "ACTIVE")


def mark_outdated(tenant_id: str, project_id: Optional[str], records: list[MemoryRecord]) -> list[MemoryRecord]:
    """Flag verified figures the project's measurements no longer show. Decided on reading, so no correction is missed."""
    if project_id is None or not any(_is_claim(record) for record in records):
        return records
    groups = _groups(measurement_observations(tenant_id, project_id))
    return [record.model_copy(update={"outdated": True}) if _is_claim(record) and not _still_shown(record, groups) else record
            for record in records]


__all__ = ["PROMOTION_FIELDS", "assert_measured", "mark_outdated"]
