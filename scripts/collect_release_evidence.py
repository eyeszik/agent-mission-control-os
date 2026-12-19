#!/usr/bin/env python3
"""Collect exact-SHA release evidence from GitHub check runs (ACE v100).

Usage:
    python scripts/collect_release_evidence.py --sha <40-hex> --check-runs runs.json [--merged] [--out evidence.json]
    GITHUB_TOKEN=... python scripts/collect_release_evidence.py --sha <40-hex> --repo owner/name [--merged]

``runs.json`` is the body of ``GET /repos/{owner}/{repo}/commits/{sha}/check-runs`` (or its ``check_runs`` list).
The output is unsigned evidence plus a fail-closed status. It authorizes nothing:
release still needs a signed bundle from an externally held key, operational
evidence from the target environment and an authorized human approval.
Exit code 0 means the evidence was collected, not that a release is permitted.
Exit code 3 means GitHub could not be read completely; the error names the failure
class (AUTH_REQUIRED, ACCESS_DENIED, ACCESS_AMBIGUOUS, RATE_LIMITED, INCOMPLETE_RESPONSE, ...)
and nothing is written, so partial evidence never reaches the release status.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.langgraph.agency.ace_evidence import gate_results_from_check_runs, production_status  # noqa: E402


class CollectionError(Exception):
    """The check runs could not be collected completely. No evidence is written."""

    def __init__(self, category: str, detail: str) -> None:
        super().__init__(f"{category}: {detail}")
        self.category = category


def _classify_http(code: int, headers: object) -> str:
    """Name what an HTTP failure can and cannot prove. A 404 with a token is ambiguous:
    GitHub answers 404 for a private repository the token cannot see, so it proves
    neither that the repository is gone nor that the token expired."""
    get = getattr(headers, "get", lambda _k, _d=None: None)
    if code == 401:
        return "AUTH_REQUIRED"
    if code == 429 or (code == 403 and get("x-ratelimit-remaining") == "0"):
        return "RATE_LIMITED"
    if code == 403 and get("retry-after") is not None:
        return "SECONDARY_RATE_LIMITED"
    return {403: "ACCESS_DENIED", 404: "ACCESS_AMBIGUOUS"}.get(
        code, "PROVIDER_UNAVAILABLE" if 500 <= code < 600 else "UNKNOWN")


def _get_page(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "Accept": "application/vnd.github+json",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed https host
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise CollectionError(_classify_http(exc.code, exc.headers), f"HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise CollectionError("NETWORK_FAILURE", f"{exc.reason} for {url}") from exc
    except TimeoutError as exc:
        raise CollectionError("NETWORK_TIMEOUT", f"no response within 15s for {url}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise CollectionError("INVALID_RESPONSE", f"{type(exc).__name__} for {url}") from exc


def _fetch(repo: str, sha: str, token: str) -> list[dict]:
    """Every check run GitHub reports for the SHA, or CollectionError. A page that ends
    the listing before ``total_count`` is reached is a truncated response, not a short list."""
    runs: list[dict] = []
    page = 1
    while True:
        url = f"https://api.github.com/repos/{repo}/commits/{sha}/check-runs?per_page=100&page={page}"
        body = _get_page(url, token)
        total, batch = int(body.get("total_count", 0)), body.get("check_runs") or []
        runs += batch
        if len(runs) >= total:
            return runs
        if not batch:
            raise CollectionError("INCOMPLETE_RESPONSE", f"got {len(runs)} of {total} check runs for {sha}")
        page += 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sha", required=True)
    ap.add_argument("--check-runs", type=Path, help="check-runs JSON; omit to fetch with GITHUB_TOKEN")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or "eyeszik/agent-mission-control-os")
    ap.add_argument("--merged", action="store_true", help="the SHA is reachable from the default branch")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)

    if args.check_runs:
        data = json.loads(args.check_runs.read_text(encoding="utf-8"))
        runs = data["check_runs"] if isinstance(data, dict) else data
    else:
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            print("error: pass --check-runs or set GITHUB_TOKEN", file=sys.stderr)
            return 2
        try:
            runs = _fetch(args.repo, args.sha, token)
        except CollectionError as exc:
            print(f"error: {exc}; no evidence written", file=sys.stderr)
            return 3

    collected = gate_results_from_check_runs(runs, sha=args.sha)
    now = datetime.now(timezone.utc)
    report = {
        "schema_version": "ace.release-evidence-draft.v1",
        "signed": False,
        "note": "Unsigned draft. Not a release authorization.",
        "commit_sha": args.sha,
        "collected_at": now.isoformat(),
        "gates": [g.model_dump(mode="json") for g in collected.gates],
        "check_run_problems": [p.model_dump(mode="json") for p in collected.problems],
        "status": production_status(collected=collected, merged_into_default=args.merged),
    }
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
