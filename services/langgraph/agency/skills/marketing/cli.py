"""``orchestrate_brand_pipeline.py marketing-skills <command>``.

Exit codes: 0 = pass / selected; 1 = check failed, blocked or no match;
2 = input could not be read. Nothing here calls a model, a provider or the
network, and nothing executes upstream files.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from services.langgraph.agency.kernel.roles import RoleContractError
from services.langgraph.agency.skills.dispatcher import SkillDispatchError


def _write_or_check(rendered: str, path: Path, check: bool) -> int:
    if check:
        same = path.is_file() and path.read_text(encoding="utf-8") == rendered
        print(json.dumps({"path": str(path), "status": "PASS" if same else "FAIL"}))
        return 0 if same else 1
    path.write_text(rendered, encoding="utf-8")
    print(json.dumps({"path": str(path), "status": "WRITTEN"}))
    return 0


def _verify(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing.source import verify_source

    report = verify_source(args.source)
    print(json.dumps(report, indent=1))
    return 0 if report["status"] == "PASS" else 1


def _ledger(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing import source

    return _write_or_check(source.render_ledger(source.build_ledger(args.source)), source.LEDGER_PATH, args.check)


def _cases(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing import cases

    return _write_or_check(cases.render_cases(cases.build_cases(args.source)), cases.CASES_PATH, args.check)


def _registry(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing import cases, registry

    built = registry.build_registry(args.source, cases_by_skill=cases.cases_by_method(cases.load_cases()))
    return _write_or_check(registry.render_registry(built), registry.REGISTRY_PATH, args.check)


def _route(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing.router import RoutingRequest, route_marketing_methods

    inputs = None if args.inputs is None else frozenset(i for i in args.inputs.split(",") if i)
    result = route_marketing_methods(RoutingRequest(
        objective=args.objective, role_id=args.role, phase=args.phase,
        identity_ready=True if args.identity_ready else None, available_inputs=inputs,
    ))
    print(json.dumps(result.to_dict(), indent=1))
    return 0 if result.status == "SELECTED" else 1


def _context(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing.context import dispatch_marketing_method
    from services.langgraph.agency.skills.marketing.identity import operator_principal, server_grant

    grant = server_grant(operator_principal(), args.project, args.brand)
    payload: dict[str, Any] = {"grant": grant, "references": args.reference or []}
    if args.source:
        payload["source"] = args.source
    outcome = dispatch_marketing_method(args.role, args.method, payload)
    body = outcome.result or {"status": outcome.status, "error": outcome.error_message}
    if not args.full and isinstance(body.get("context"), dict):
        for item in body["context"]["procedures"] + body["context"]["references"]:
            item["content"] = f"<{len(item['content'] or '')} chars>"
    print(json.dumps(body, indent=1))
    return 0 if outcome.succeeded and body.get("status") == "CONTEXT_READY" else 1


def _blind_set(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing import blind, domain

    cases, background = blind.build_blind(args.source, args.wheels)
    built = [(blind.render(cases), blind.BLIND_PATH), (blind.render(background), domain.BACKGROUND_PATH)]
    return max(_write_or_check(text, path, args.check) for text, path in built)


def _eval(args: argparse.Namespace) -> int:
    from services.langgraph.agency.skills.marketing.evaluation import evaluate, evaluate_blind

    if args.blind or args.blind_wheels:
        report = evaluate_blind(args.blind_wheels)
    else:
        report = evaluate(sets=("tuning",) if args.tuning_only else ("tuning", "holdout"))
    print(json.dumps(report if args.json else report["thresholds"], indent=1))
    blocking = [t for t in report["thresholds"] if t["blocking"] and t["status"] != "PASS"]
    return 1 if blocking else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="marketing-skills", description="Pinned marketing methods: import, routing, context.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, handler, help_text in (
        ("verify", _verify, "Verify a source against the committed ledger (G01)."),
        ("ledger", _ledger, "Rebuild (or --check) the 957-record disposition ledger."),
        ("cases", _cases, "Rebuild (or --check) the frozen routing cases."),
        ("registry", _registry, "Rebuild (or --check) the method registry."),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--source", required=True, help="Pinned PACI ZIP or an extracted upstream tree.")
        if name != "verify":
            cmd.add_argument("--check", action="store_true", help="Exit 1 if the committed file differs.")
        cmd.set_defaults(handler=handler)
    blind = sub.add_parser("blind-set", help="Rebuild (or --check) the unseen set and background table.")
    blind.add_argument("--source", required=True, help="Pinned PACI ZIP or an extracted upstream tree.")
    blind.add_argument("--wheels", required=True, help="Directory holding the pinned wheels.")
    blind.add_argument("--check", action="store_true", help="Exit 1 if the committed files differ.")
    blind.set_defaults(handler=_blind_set)
    _add_route(sub)
    _add_context(sub)
    evaluation = sub.add_parser("eval", help="Score routing against the frozen cases and thresholds (G03).")
    evaluation.add_argument("--tuning-only", action="store_true", help="Never read the holdouts.")
    evaluation.add_argument("--json", action="store_true", help="Print the full report.")
    evaluation.add_argument("--blind", action="store_true", help="Score the unseen set (negatives need --blind-wheels).")
    evaluation.add_argument("--blind-wheels", help="Directory holding the pinned wheels of the unseen negatives.")
    evaluation.set_defaults(handler=_eval)
    return parser


def _add_route(sub: Any) -> None:
    route = sub.add_parser("route", help="Route an objective to methods (hard filters, then ranking).")
    route.add_argument("--objective", required=True)
    route.add_argument("--role", help="N3 role id; applies the AUTHORITY filter.")
    route.add_argument("--phase", help="DISCOVERY, STRATEGY, PRODUCTION, DISTRIBUTION, MEASUREMENT or OPTIMIZATION.")
    route.add_argument("--identity-ready", action="store_true", help="An approved identity was resolved.")
    route.add_argument("--inputs", help="Comma-separated available inputs; omit when not stated.")
    route.set_defaults(handler=_route)


def _add_context(sub: Any) -> None:
    context = sub.add_parser("context", help="Dispatch one method through the N3 capability gate.")
    context.add_argument("--role", required=True)
    context.add_argument("--method", required=True)
    context.add_argument("--project", required=True, help="Checked against the local operator's projects.")
    context.add_argument("--brand", help="Brand whose approved genome is the identity; resolved on the server.")
    context.add_argument("--reference", action="append", help="Upstream reference path to load on request.")
    context.add_argument("--source", help="Overrides AMC_MARKETING_SKILLS_SOURCE.")
    context.add_argument("--full", action="store_true", help="Print loaded text instead of its length.")
    context.set_defaults(handler=_context)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], int] = args.handler
    try:
        return handler(args)
    except (RoleContractError, SkillDispatchError, PermissionError) as exc:
        print(json.dumps({"status": "REFUSED", "error": str(exc)}), file=sys.stderr)
        return 1
    except (OSError, ValueError, LookupError) as exc:
        print(json.dumps({"status": "INPUT_ERROR", "error": str(exc)}), file=sys.stderr)
        return 2
