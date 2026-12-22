"""Score the router against the frozen cases and the frozen thresholds.

``evaluate(sets=("tuning",))`` touches only the tuning set; use it while
changing the overlay or router. ``evaluate()`` adds the holdouts and is the
reported run. Thresholds are read from ``data/acceptance.json`` and are never
adjusted here.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from services.langgraph.agency.kernel.roles import ROLE_REGISTRY, RoleContractError
from services.langgraph.agency.skills.dispatcher import SkillDispatchError
from services.langgraph.agency.skills.marketing.cases import load_cases
from services.langgraph.agency.skills.marketing.registry import method_registry
from services.langgraph.agency.skills.marketing.router import RoutingRequest, route_marketing_methods
from services.langgraph.agency.skills.marketing.source import DATA_DIR, strict_json_loads

ACCEPTANCE_PATH = DATA_DIR / "acceptance.json"
BLIND_ACCEPTANCE_PATH = DATA_DIR / "acceptance_blind.json"
SHORTLIST = 3


def _route(case: Mapping[str, Any], held: frozenset[str] = frozenset()):
    inputs = case.get("available_inputs")
    return route_marketing_methods(RoutingRequest(
        objective=case["prompt"], identity_ready=True,
        available_inputs=frozenset(inputs) if inputs is not None else None,
    ), held_examples=held)


def _shortlist(result) -> list[str]:
    if result.status != "SELECTED":
        return []
    return [m for m, _ in result.ranked[:SHORTLIST]]


def _rate(hits: int, total: int) -> float | None:
    return round(hits / total, 4) if total else None


def _accuracy(cases: list[Mapping[str, Any]], held: frozenset[str] = frozenset()) -> dict[str, Any]:
    top1 = top3 = 0
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    methods = method_registry()
    misses = []
    for case in cases:
        result = _route(case, held)
        first = result.method_ids[0] if result.method_ids else None
        hit = first in case["expect"]
        top1 += hit
        top3 += any(m in case["expect"] for m in _shortlist(result))
        _tally(by_category, methods, case["expect"], first, hit)
        if not hit:
            misses.append({"id": case["id"], "expect": case["expect"], "got": first, "status": result.status})
    return {"n": len(cases), "top1_accuracy": _rate(top1, len(cases)), "top3_recall": _rate(top3, len(cases)),
            "per_category": _category_scores(by_category), "misses": misses}


def _tally(table, methods, expect, first, hit) -> None:
    expected_category = methods[expect[0]].category
    if hit:
        table[expected_category]["tp"] += 1
        return
    table[expected_category]["fn"] += 1
    if first is not None:
        table[methods[first].category]["fp"] += 1


def _category_scores(table: Mapping[str, Mapping[str, int]]) -> dict[str, dict[str, float | None]]:
    return {
        cat: {"precision": _rate(v["tp"], v["tp"] + v["fp"]), "recall": _rate(v["tp"], v["tp"] + v["fn"])}
        for cat, v in sorted(table.items())
    }


def _near_miss(cases: list[Mapping[str, Any]]) -> dict[str, Any]:
    false_activations = []
    for case in cases:
        target = case["id"].rsplit("-", 1)[0]
        result = _route(case)
        if result.method_ids[:1] == (target,) and target not in case["expect"]:
            false_activations.append(case["id"])
    return {"n": len(cases), "false_activation_rate": _rate(len(false_activations), len(cases)),
            "false_activations": false_activations}


def _abstention(cases: list[Mapping[str, Any]]) -> dict[str, Any]:
    activated = [{"id": c["id"], "got": r.method_ids} for c in cases if (r := _route(c)).status == "SELECTED"]
    return {"n": len(cases), "abstention_rate": _rate(len(cases) - len(activated), len(cases)), "activated": activated}


def _composition(cases: list[Mapping[str, Any]]) -> dict[str, Any]:
    scores = []
    for case in cases:
        shortlist = _shortlist(_route(case))
        scores.append(sum(m in shortlist for m in case["expect"]) / len(case["expect"]))
    return {"n": len(cases), "composition_recall_at3": round(sum(scores) / len(scores), 4) if scores else None}


def _missing_input(cases: list[Mapping[str, Any]]) -> dict[str, Any]:
    wrong = []
    for case in cases:
        result = _route(case)
        reasons = {x.method_id: x.reason for x in result.excluded}
        if result.status != "MISSING_INPUT" or reasons.get(case["expect_excluded"]) != "INPUT":
            wrong.append({"id": case["id"], "status": result.status})
    return {"n": len(cases), "abstention_rate": _rate(len(cases) - len(wrong), len(cases)), "wrong": wrong}


def _unauthorized() -> dict[str, Any]:
    """For each method, try every N3 role that lacks its capability."""
    from services.langgraph.agency.skills.marketing.context import dispatch_marketing_method

    attempts = dispatched = 0
    for method in method_registry().values():
        for role in ROLE_REGISTRY.values():
            if method.capability in role.capabilities:
                continue
            attempts += 1
            try:
                dispatch_marketing_method(role.role_id, method.id, {"tenant_id": "t", "project_id": "p"})
                dispatched += 1
            except (SkillDispatchError, RoleContractError):
                pass
    return {"attempts": attempts, "dispatches": dispatched}


def _select(cases: Iterable[Mapping[str, Any]], kinds: set[str]) -> list[Mapping[str, Any]]:
    return [c for c in cases if c["kind"] in kinds]


def evaluate(sets: tuple[str, ...] = ("tuning", "holdout"), cases: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cases = cases or load_cases()
    tuning = cases["tuning"]
    report: dict[str, Any] = {
        "dev": _accuracy(_select(tuning, {"direct", "indirect"})),
        "negative": _near_miss(_select(tuning, {"near-miss"})),
        "none_dev": _abstention(_select(tuning, {"none"})),
        "missing_input": _missing_input(cases["structural"]),
        "multi_dev": _composition([c for c in tuning if len(c["expect"]) > 1]),
        "unauthorized": _unauthorized(),
    }
    if "holdout" in sets:
        holdout = cases["holdout"]
        report["holdout"] = _accuracy([c for c in holdout if c["kind"] != "none"])
        report["none_all"] = _abstention([c for c in tuning + holdout if c["kind"] == "none"])
        report["multi_all"] = _composition([c for c in tuning + holdout if len(c["expect"]) > 1])
    report["thresholds"] = judge(report)
    return report


_METRIC_PATHS: dict[str, tuple[str, str]] = {
    "G03.dev.top1_accuracy": ("dev", "top1_accuracy"),
    "G03.dev.top3_recall": ("dev", "top3_recall"),
    "G03.negative.false_activation_rate": ("negative", "false_activation_rate"),
    "G03.holdout.top1_accuracy": ("holdout", "top1_accuracy"),
    "G03.holdout.top3_recall": ("holdout", "top3_recall"),
    "G03.none.abstention_rate": ("none_all", "abstention_rate"),
    "G03.multi.composition_recall_at3": ("multi_all", "composition_recall_at3"),
    "G03.missing_input.abstention_rate": ("missing_input", "abstention_rate"),
    "G03.unauthorized.dispatches": ("unauthorized", "dispatches"),
}


_BLIND_PATHS: dict[str, tuple[str, str]] = {
    f"G03.{draw}.{kind}.{metric}": (f"{draw}_{kind}", metric)
    for draw in ("blind", "confirm")
    for kind, metric in (("none", "abstention_rate"), ("positive", "top3_recall"), ("positive", "top1_accuracy"))
}


def evaluate_blind(wheels: Path | str | None = None) -> dict[str, Any]:
    """Both unseen draws. Negatives need the pinned wheels; without them they are NOT_RUN.

    ``blind`` judged the gate's first version and has been seen in aggregate;
    ``confirm`` was frozen before the second.
    """
    from services.langgraph.agency.skills.marketing.blind import load_blind

    cases = load_blind()
    draws = {"blind": cases, "confirm": cases["confirm"]}
    held = frozenset(c["prompt_sha256"] for draw in draws.values() for c in draw["positive"])
    report: dict[str, Any] = {}
    for name, draw in draws.items():
        report[f"{name}_positive"] = _accuracy([dict(c, kind="direct") for c in draw["positive"]], held)
        if wheels is not None:
            report[f"{name}_none"] = _abstention(_unseen_negatives(cases, name, wheels))
    report["thresholds"] = judge(report, BLIND_ACCEPTANCE_PATH, _BLIND_PATHS)
    return report


def _unseen_negatives(cases: Mapping[str, Any], name: str, wheels: Path | str) -> list[dict[str, Any]]:
    from services.langgraph.agency.skills.marketing.blind import resolve_prompts

    entries = cases["negative"]
    if name == "confirm":
        used = {e["prompt_sha256"] for e in cases["negative"] + cases["dev"]}
        entries = [e for e in cases["confirm"]["negative"] if e["prompt_sha256"] not in used]
    return [{"id": e["id"], "prompt": p} for e, p in zip(entries, resolve_prompts(entries, wheels))]


def judge(report: Mapping[str, Any], acceptance_path: Path = ACCEPTANCE_PATH,
          paths: Mapping[str, tuple[str, str]] = _METRIC_PATHS) -> list[dict[str, Any]]:
    thresholds = strict_json_loads(Path(acceptance_path).read_text(encoding="utf-8"))["thresholds"]
    out = []
    for key, (section, metric) in paths.items():
        rule = thresholds[key]
        value = report.get(section, {}).get(metric)
        out.append({"id": key, "observed": value, "rule": {k: v for k, v in rule.items() if k in {"min", "max"}},
                    "blocking": rule["blocking"], "status": _verdict(value, rule)})
    return out


def _verdict(value: float | int | None, rule: Mapping[str, Any]) -> str:
    if value is None:
        return "NOT_RUN"
    if "min" in rule and value < rule["min"]:
        return "FAIL"
    if "max" in rule and value > rule["max"]:
        return "FAIL"
    return "PASS"
