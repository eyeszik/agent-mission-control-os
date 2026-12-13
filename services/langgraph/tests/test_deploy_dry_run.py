"""The deploy dry-run readiness harness (scripts/deploy_dry_run.py).

Asserts the harness verifies the local legs and honestly reports the
production-Postgres leg as NOT_RUN when no disposable URL is supplied.
"""

from __future__ import annotations

from scripts.deploy_dry_run import overall_verdict, render, run_dry_run


def _by_name(results):
    return {r.name: r for r in results}


def test_local_legs_pass_and_no_failures():
    results = run_dry_run(postgres_url=None)
    assert not [r for r in results if r.status == "FAIL"], [r for r in results if r.status == "FAIL"]


def test_config_fail_closed_legs_pass():
    results = _by_name(run_dry_run(postgres_url=None))
    assert results["config: production fully-configured is ready"].status == "PASS"
    assert results["config: publication live blocked"].status == "PASS"
    assert results["config: paid-media live blocked"].status == "PASS"
    assert results["config: wrong auth mode blocked"].status == "PASS"


def test_endpoint_legs_pass():
    results = _by_name(run_dry_run(postgres_url=None))
    assert results["endpoint: /health pure liveness 200"].status == "PASS"
    assert results["endpoint: /ready 503 + secret-free when DB unreachable"].status == "PASS"
    assert results["endpoint: /ready 200 against local backend"].status == "PASS"


def test_production_postgres_leg_is_not_run_without_url():
    results = _by_name(run_dry_run(postgres_url=None))
    leg = results["endpoint: /ready 200 against production Postgres"]
    assert leg.status == "NOT_RUN"  # a skip is never a pass


def test_verdict_and_render_reflect_not_run_leg():
    results = run_dry_run(postgres_url=None)
    verdict, code = overall_verdict(results)
    assert code == 0
    assert "NOT_RUN" in verdict
    text = render(results)
    assert "Deploy dry-run readiness matrix" in text
    assert "VERDICT:" in text
