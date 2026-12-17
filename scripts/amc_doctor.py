#!/usr/bin/env python3
"""AMC doctor: diagnose this checkout's environment, explain CI failures, size CI budgets.

    python scripts/amc_doctor.py run                     # probe, reason, plan; change nothing
    python scripts/amc_doctor.py run --apply             # also run LOCAL_SAFE fixes, then re-probe
    python scripts/amc_doctor.py run --backend http://127.0.0.1:8000 --frontend http://127.0.0.1:3000/mission-control
    python scripts/amc_doctor.py run --json --out reports/   # amc-doctor/v1 JSON (+ Markdown) to a directory
    python scripts/amc_doctor.py run --baseline reports/amc-doctor.json   # report drift since a previous run
    python scripts/amc_doctor.py explain ci.log          # map a failing log to root causes and fixes
    python scripts/amc_doctor.py budget --job "Backend on PostgreSQL" \
        --step "Run backend tests against PostgreSQL" --from-gh 30

Exit codes. run: 0 READY, 1 DEGRADED, 2 BLOCKED, 3 the report failed validation.
explain: 0 a root cause matched, 1 none matched. budget: 0 OK, 1 AT_RISK or NO_DATA, 2 EXCEEDED.
Read-only unless --apply; --apply runs only the fixed LOCAL_SAFE commands in scripts/doctor/knowledge.py.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import pydantic  # noqa: F401 - the report schema needs it; say how to fix a bare checkout, not a traceback
except ImportError:
    print("amc_doctor needs the backend's Python dependencies: "
          "python -m pip install -e './services/langgraph[dev]'", file=sys.stderr)
    raise SystemExit(3) from None

from scripts.doctor.budget import Sample, analyze, fetch_jobs, read_cap, samples_from_jobs  # noqa: E402
from scripts.doctor.graph import CheckSpec  # noqa: E402
from scripts.doctor.knowledge import REMEDIATIONS, classify  # noqa: E402
from scripts.doctor.pipeline import ReportInvalid, diagnose, render_markdown  # noqa: E402
from scripts.doctor.probes import Context, default_checks  # noqa: E402
from scripts.doctor.redact import redact  # noqa: E402

RUN_EXIT = {"READY": 0, "DEGRADED": 1, "BLOCKED": 2}
BUDGET_EXIT = {"OK": 0, "AT_RISK": 1, "NO_DATA": 1, "EXCEEDED": 2}


def select(specs: list[CheckSpec], only: str) -> list[CheckSpec]:
    """The named checks plus everything they depend on, in declaration order."""
    by_id = {s.id: s for s in specs}
    unknown = [i for i in only.split(",") if i and i not in by_id]
    if unknown:
        raise SystemExit(f"unknown check id(s): {', '.join(unknown)}; known: {', '.join(by_id)}")
    wanted: set[str] = set()
    stack = [i for i in only.split(",") if i]
    while stack:
        current = stack.pop()
        if current not in wanted:
            wanted.add(current)
            stack.extend(by_id[current].depends_on)
    return [s for s in specs if s.id in wanted]


def cmd_run(args: argparse.Namespace) -> int:
    specs = select(default_checks(), args.only) if args.only else default_checks()
    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8")) if args.baseline else None
    ctx = Context(root=ROOT, backend_url=args.backend, frontend_url=args.frontend)
    try:
        report = diagnose(ctx, specs, apply_fixes=args.apply, baseline=baseline)
    except ReportInvalid as exc:
        print("report failed validation:\n- " + "\n- ".join(exc.violations), file=sys.stderr)
        return 3
    payload = json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    markdown = render_markdown(report)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "amc-doctor.json").write_text(payload, encoding="utf-8")
        (out / "amc-doctor.md").write_text(markdown, encoding="utf-8")
    print(payload if args.json else markdown, end="")
    return RUN_EXIT[report.verdict]


def cmd_explain(args: argparse.Namespace) -> int:
    text = "".join(sys.stdin.read() if p == "-" else Path(p).read_text(encoding="utf-8", errors="replace")
                   for p in args.logs)
    causes = classify(text)
    if not causes:
        print("No known root cause matched. Classification: UNKNOWN.")
        return 1
    for cause in causes:
        fix = REMEDIATIONS.get(cause.remediation_id or "")
        print(f"{cause.id} [{cause.classification}]: {cause.summary}")
        if fix:
            cmd = " && ".join(" ".join(c) for c in fix.commands)
            print(f"  fix ({fix.kind}): {fix.description}" + (f"\n  run: {cmd}" if cmd else ""))
    return 0


def _gh(path: str) -> str:
    done = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=120)
    if done.returncode != 0:
        raise SystemExit(f"gh api {path} failed: {redact(done.stderr.strip())}")
    return done.stdout


def cmd_budget(args: argparse.Namespace) -> int:
    workflow = ROOT / args.workflow
    cap = read_cap(workflow.read_text(encoding="utf-8"), args.step)
    if args.samples:
        samples = [Sample(**s) for s in json.loads(Path(args.samples).read_text(encoding="utf-8"))]
    else:
        payloads = fetch_jobs(_gh, args.repo, workflow.name, args.from_gh)
        samples = samples_from_jobs(payloads, args.job, args.step)
        if not samples:
            names = sorted({j.get("name", "") for p in payloads for j in p.get("jobs", [])})
            print(f"no samples for job prefix {args.job!r}; jobs seen: {names}", file=sys.stderr)
    finding = analyze(args.job, args.step, cap, samples)
    print(json.dumps(finding.model_dump(mode="json"), indent=2, sort_keys=True))
    return BUDGET_EXIT[finding.verdict]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="probe, reason, plan (and with --apply, fix) the environment")
    run.add_argument("--apply", action="store_true", help="run LOCAL_SAFE remediations, then re-probe")
    run.add_argument("--json", action="store_true", help="print amc-doctor/v1 JSON instead of Markdown")
    run.add_argument("--out", help="also write amc-doctor.json and amc-doctor.md to this directory")
    run.add_argument("--only", default="", help="comma-separated check ids (dependencies are added)")
    run.add_argument("--baseline", help="a previous amc-doctor.json to report drift against")
    run.add_argument("--backend", help="running backend base URL, e.g. http://127.0.0.1:8000")
    run.add_argument("--frontend", help="running frontend URL, e.g. http://127.0.0.1:3000/mission-control")
    run.set_defaults(func=cmd_run)
    explain = sub.add_parser("explain", help="map log text to known root causes ('-' reads stdin)")
    explain.add_argument("logs", nargs="+")
    explain.set_defaults(func=cmd_explain)
    budget = sub.add_parser("budget", help="check a CI step's timeout-minutes against measured runtimes")
    budget.add_argument("--job", required=True, help="job name prefix")
    budget.add_argument("--step", required=True, help="exact step name")
    budget.add_argument("--workflow", default=".github/workflows/ci.yml")
    source = budget.add_mutually_exclusive_group(required=True)
    source.add_argument("--samples", help="JSON list of {run, conclusion, minutes}")
    source.add_argument("--from-gh", type=int, metavar="RUNS", help="read the last RUNS runs via `gh api`")
    budget.add_argument("--repo", default="eyeszik/agent-mission-control-os")
    budget.set_defaults(func=cmd_budget)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
