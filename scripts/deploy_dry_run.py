#!/usr/bin/env python3
"""Deploy dry-run readiness harness (local, no external effect).

Exercises the production configuration gates and the ``/health``, ``/ready`` and
``/version`` endpoints against the in-process FastAPI app, printing a
PASS / FAIL / NOT_RUN matrix. It deploys nothing and makes no external call.

The production-Postgres ``/ready == 200`` leg runs only when a disposable
Postgres URL is supplied (``--database-url`` or ``AMC_DRYRUN_POSTGRES_URL``).
It must already hold every migration in ``supabase/migrations``: ``/ready`` refuses a
database whose schema is behind the release. Without a URL the leg is reported
``NOT_RUN`` — never PASS — honoring "a skip is not a pass". Point it only at a
disposable local database, never a real project.
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # runnable without PYTHONPATH

Status = Literal["PASS", "FAIL", "NOT_RUN"]

_SECRET_TOKEN = "dryrun-secret-xyz"
_PROD_ENV: dict[str, str | None] = {
    "AMC_ENV": "production",
    "AMC_AUTH_MODE": "supabase",
    "AMC_DATABASE_BACKEND": "postgres",
    "DATABASE_URL": f"postgresql://amc:{_SECRET_TOKEN}@127.0.0.1:1/amc",
    "SUPABASE_URL": "https://project.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "pk_dryrun",
    "AMC_CORS_ALLOWED_ORIGINS": "https://app.example.com",
    "AMC_PUBLICATION_MODE": "disabled",
    "AMC_PAID_MEDIA_MODE": "disabled",
    "AMC_OBJECT_STORAGE_BACKEND": "local",
    "AMC_ALLOW_SELF_APPROVAL": None,
}
_LOCAL_ENV: dict[str, str | None] = {
    "AMC_ENV": "local",
    "AMC_AUTH_MODE": "local",
    "AMC_DATABASE_BACKEND": "sqlite",
    "DATABASE_URL": None,
}


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    status: Status
    detail: str


@contextmanager
def _env(overrides: dict[str, str | None]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _passfail(ok: bool, detail: str) -> Status:
    return "PASS" if ok else "FAIL"


def _check_config_ready() -> CheckResult:
    from services.langgraph.app.config import production_config_errors

    with _env(_PROD_ENV):
        errors = production_config_errors()
    return CheckResult("config: production fully-configured is ready", _passfail(not errors, ""), str(errors))


def _check_config_blocks(name: str, override: dict[str, str | None], needle: str) -> CheckResult:
    from services.langgraph.app.config import production_config_errors

    with _env({**_PROD_ENV, **override}):
        errors = production_config_errors()
    hit = any(needle in error for error in errors)
    return CheckResult(name, _passfail(hit, needle), "; ".join(errors) or "(no errors)")


def _check_health(client) -> CheckResult:
    response = client.get("/health")
    ok = response.status_code == 200 and response.json().get("status") == "ok"
    return CheckResult("endpoint: /health pure liveness 200", _passfail(ok, ""), f"status={response.status_code}")


def _check_version(client) -> CheckResult:
    with _env({"AMC_BUILD_COMMIT_SHA": None, "VERCEL_GIT_COMMIT_SHA": None, "AMC_BUILD_TIMESTAMP": None}):
        response = client.get("/version")
    body = response.json()
    ok = response.status_code == 200 and body.get("version") and body.get("commit_sha") is None
    return CheckResult("endpoint: /version 200, build metadata null", _passfail(bool(ok), ""), str(body.get("version")))


def _check_ready_db_down(client) -> CheckResult:
    with _env(_PROD_ENV):
        response = client.get("/ready")
    secret_free = _SECRET_TOKEN not in response.text
    ok = response.status_code == 503 and response.json().get("ready") is False and secret_free
    detail = f"status={response.status_code} secret_free={secret_free}"
    return CheckResult("endpoint: /ready 503 + secret-free when DB unreachable", _passfail(ok, ""), detail)


def _check_ready_db_up_local(client) -> CheckResult:
    with _env(_LOCAL_ENV):
        response = client.get("/ready")
    ok = response.status_code == 200 and response.json().get("ready") is True
    return CheckResult("endpoint: /ready 200 against local backend", _passfail(ok, ""), f"status={response.status_code}")


def _check_ready_db_up_postgres(client, postgres_url: str | None) -> CheckResult:
    name = "endpoint: /ready 200 against production Postgres"
    if not postgres_url:
        return CheckResult(name, "NOT_RUN", "no disposable Postgres URL supplied (--database-url)")
    with _env({**_PROD_ENV, "DATABASE_URL": postgres_url}):
        response = client.get("/ready")
    ok = response.status_code == 200 and response.json().get("ready") is True
    return CheckResult(name, _passfail(ok, ""), f"status={response.status_code} errors={response.json().get('errors')}")


def run_dry_run(postgres_url: str | None = None) -> list[CheckResult]:
    from fastapi.testclient import TestClient

    from services.langgraph.app.main import app

    client = TestClient(app)
    return [
        _check_config_ready(),
        _check_config_blocks(
            "config: publication live blocked", {"AMC_PUBLICATION_MODE": "live"},
            "AMC_PUBLICATION_MODE cannot be live",
        ),
        _check_config_blocks(
            "config: paid-media live blocked", {"AMC_PAID_MEDIA_MODE": "live"},
            "AMC_PAID_MEDIA_MODE must remain disabled",
        ),
        _check_config_blocks(
            "config: wrong auth mode blocked", {"AMC_AUTH_MODE": "local"},
            "AMC_AUTH_MODE must be supabase",
        ),
        _check_health(client),
        _check_version(client),
        _check_ready_db_down(client),
        _check_ready_db_up_local(client),
        _check_ready_db_up_postgres(client, postgres_url),
    ]


def overall_verdict(results: list[CheckResult]) -> tuple[str, int]:
    if any(r.status == "FAIL" for r in results):
        return ("FAIL", 1)
    if any(r.status == "NOT_RUN" for r in results):
        return ("READY (local legs verified; production-Postgres leg NOT_RUN)", 0)
    return ("READY (all legs verified)", 0)


def render(results: list[CheckResult]) -> str:
    width = max(len(r.name) for r in results)
    lines = [f"{r.status:<8} {r.name:<{width}}  {r.detail}" for r in results]
    verdict, _ = overall_verdict(results)
    return "\n".join(["Deploy dry-run readiness matrix (no external effect):", "", *lines, "", f"VERDICT: {verdict}"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Local deploy dry-run readiness harness (no external effect).")
    parser.add_argument("--database-url", default=os.environ.get("AMC_DRYRUN_POSTGRES_URL"),
                        help="Disposable Postgres URL for the production /ready leg. Never a real project.")
    args = parser.parse_args()
    results = run_dry_run(args.database_url)
    print(render(results))
    return overall_verdict(results)[1]


if __name__ == "__main__":
    sys.exit(main())
