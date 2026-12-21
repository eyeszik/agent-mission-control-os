"""ACE v100 exact-SHA evidence collection and the fail-closed release status."""

from __future__ import annotations

import json

import pytest

from services.langgraph.agency.ace_evidence import (
    CHECK_GATES,
    NOT_PROVEN_BY_CI,
    CollectedGates,
    OperationalEvidence,
    gate_results_from_check_runs,
    production_status,
)
from services.langgraph.agency.ace_release import REQUIRED_GATES, GateResult, PromotionDecision, ReleaseStage

SHA = "a" * 40
OTHER = "b" * 40


def _runs(sha=SHA, conclusion="success", **override):
    return [{"id": i, "name": name, "head_sha": sha, "status": "completed", "conclusion": override.get(name, conclusion),
             "completed_at": "2026-10-15T00:00:00Z", "html_url": f"https://ci.example/{i}"}
            for i, name in enumerate(CHECK_GATES)]


def _gates(collected):
    return {g.gate: g.status for g in collected.gates}


def test_green_exact_sha_ci_is_merged_but_never_production_verified():
    collected = gate_results_from_check_runs(_runs(), sha=SHA)
    gates = _gates(collected)
    assert all(gates[g] == "UNVERIFIED" for g in NOT_PROVEN_BY_CI)
    assert all(gates[g] == "PASS" for g in REQUIRED_GATES - NOT_PROVEN_BY_CI)
    status = production_status(collected=collected, merged_into_default=True)
    assert {k: status[k] for k in ("production_integration", "live_effects", "release_authorization", "overall_status",
                                   "release_permitted")} == {
        "production_integration": "UNVERIFIED", "live_effects": "NOT_VERIFIED", "release_authorization": "NOT_VERIFIED",
        "overall_status": "MERGED_NOT_PRODUCTION_VERIFIED", "release_permitted": False}
    assert any("telemetry" in g for g in status["unresolved_gaps"])
    assert production_status(collected=collected, merged_into_default=False)["overall_status"] == "CI_GREEN_NOT_MERGED"


def test_ci_evidence_from_another_sha_is_rejected_not_counted():
    runs = _runs()
    runs[0]["head_sha"] = OTHER  # the backend job ran on a different commit
    collected = gate_results_from_check_runs(runs, sha=SHA)
    assert [p.problem for p in collected.problems] == ["SHA_MISMATCH"]
    assert _gates(collected)["backend_sqlite"] == "UNVERIFIED"
    status = production_status(collected=collected, merged_into_default=True)
    assert status["overall_status"] == "CI_UNVERIFIED" and status["release_permitted"] is False


def test_failed_job_fails_every_gate_it_proves():
    collected = gate_results_from_check_runs(_runs(**{"Frontend (contracts + typecheck + test + build)": "failure"}), sha=SHA)
    gates = _gates(collected)
    assert gates["frontend_build"] == gates["schema_parity"] == gates["dependency_consistency"] == "FAIL"
    assert production_status(collected=collected, merged_into_default=True)["overall_status"] == "CI_FAILING"


def test_the_latest_attempt_of_a_rerun_decides():
    runs = _runs()
    retry = dict(runs[0], id=99, conclusion="failure", completed_at="2026-10-15T01:00:00Z")
    assert _gates(gate_results_from_check_runs(runs + [retry], sha=SHA))["backend_sqlite"] == "FAIL"
    first_failed = dict(runs[0], id=98, conclusion="failure", completed_at="2026-10-14T23:00:00Z")
    green_retry = dict(runs[0], id=99, completed_at="2026-10-15T01:00:00Z")
    assert _gates(gate_results_from_check_runs(runs[1:] + [first_failed, green_retry], sha=SHA))["backend_sqlite"] == "PASS"


@pytest.mark.parametrize("newer, expected", [("failure", "FAIL"), ("success", "PASS")])
def test_an_older_attempt_still_running_does_not_hide_a_newer_result(newer, expected):
    # Overlapping runs (push and pull_request on the same head) can leave an older attempt
    # running after a newer one finished. Recency is creation order (check-run id), not state.
    runs = _runs()
    older_running = dict(runs[0], id=98, status="in_progress", conclusion=None, completed_at=None,
                         started_at="2026-10-15T00:30:00Z")
    newer_done = dict(runs[0], id=99, conclusion=newer, started_at="2026-10-15T00:40:00Z",
                      completed_at="2026-10-15T01:00:00Z")
    collected = gate_results_from_check_runs(runs[1:] + [older_running, newer_done], sha=SHA)
    assert _gates(collected)["backend_sqlite"] == expected
    assert "NOT_COMPLETED" not in [p.problem for p in collected.problems]


def test_a_newer_rerun_still_running_outranks_an_older_completed_attempt():
    # attempt 1 completed green; attempt 2 was started and has not finished. The older
    # success must not decide: the authoritative attempt is still pending.
    runs = _runs()
    pending = dict(runs[0], id=99, status="in_progress", conclusion=None, completed_at=None,
                   started_at="2026-10-15T02:00:00Z")
    collected = gate_results_from_check_runs(runs + [pending], sha=SHA)
    assert _gates(collected)["backend_sqlite"] == "UNVERIFIED"
    assert "NOT_COMPLETED" in [p.problem for p in collected.problems]
    queued = dict(pending, status="queued", started_at=None)
    assert _gates(gate_results_from_check_runs(runs + [queued], sha=SHA))["backend_sqlite"] == "UNVERIFIED"
    # and an older failure is not resurrected by a pending rerun either
    failed = _runs(**{"Backend (compile + invariants + pytest)": "failure"})
    assert _gates(gate_results_from_check_runs(failed + [pending], sha=SHA))["backend_sqlite"] == "UNVERIFIED"


@pytest.mark.parametrize("conclusion", ["cancelled", "skipped", "neutral", "stale", "action_required", None, "novel"])
def test_inconclusive_conclusions_are_unverified_not_failures(conclusion):
    # A superseded or cancelled run proves nothing either way: never PASS, and not a verified FAIL.
    name = "Backend on PostgreSQL (migrations + pytest)"
    collected = gate_results_from_check_runs(_runs(**{name: conclusion}), sha=SHA)
    assert _gates(collected)["backend_postgresql"] == "UNVERIFIED"
    assert [(p.check, p.problem) for p in collected.problems] == [(name, "INCONCLUSIVE")]
    status = production_status(collected=collected, merged_into_default=True)
    assert status["overall_status"] == "CI_UNVERIFIED" and status["release_permitted"] is False


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "startup_failure"])
def test_failure_conclusions_are_verified_failures(conclusion):
    collected = gate_results_from_check_runs(_runs(**{"Dependency audit": conclusion}), sha=SHA)
    assert _gates(collected)["dependency_audit"] == "FAIL"
    assert production_status(collected=collected, merged_into_default=True)["overall_status"] == "CI_FAILING"


def test_a_verified_failure_outranks_inconclusive_evidence_elsewhere():
    runs = _runs(**{"Dependency audit": "failure", "Browser E2E (local degraded HITL)": "cancelled"})
    status = production_status(collected=gate_results_from_check_runs(runs, sha=SHA), merged_into_default=True)
    assert status["overall_status"] == "CI_FAILING"
    assert any("INCONCLUSIVE" in g for g in status["unresolved_gaps"])  # incomplete coverage stays visible


def test_unfinished_or_missing_runs_are_unverified():
    runs = _runs()
    runs[1]["status"], runs[1]["conclusion"] = "in_progress", None
    collected = gate_results_from_check_runs(runs[:-1], sha=SHA)  # dependency audit missing entirely
    gates = _gates(collected)
    assert gates["backend_postgresql"] == "UNVERIFIED" and gates["dependency_audit"] == "UNVERIFIED"
    assert "NOT_COMPLETED" in [p.problem for p in collected.problems]


@pytest.mark.parametrize("bad", ["", "abc", "A" * 40, "g" * 40])
def test_a_full_lowercase_sha_is_required(bad):
    with pytest.raises(ValueError):
        gate_results_from_check_runs(_runs(), sha=bad)


def _all_pass(sha=SHA):
    return CollectedGates(commit_sha=sha, problems=(), gates=tuple(
        GateResult(gate=g, status="PASS", source_commit=sha, evidence_ref="test") for g in sorted(REQUIRED_GATES)))


def _decision(sha=SHA, authorized=True):
    return PromotionDecision(authorized=authorized, stage=ReleaseStage.CANARY, commit_sha=sha, reasons=(),
                             evidence_sha256="0" * 64)


FULL = OperationalEvidence(telemetry_ingestion_verified=True, provider_effects_reconciled=True, rollback_drill_verified=True,
                           canary_verified_action_classes=("R3",), approved_action_classes=("R3",), audit_chain_intact=True)


def test_only_complete_evidence_and_matching_approval_permit_release():
    ok = production_status(collected=_all_pass(), merged_into_default=True, operational=FULL, promotion=_decision())
    assert ok["release_permitted"] is True and ok["overall_status"] == "PRODUCTION_VERIFIED" and ok["unresolved_gaps"] == []

    def permitted(**kw):
        args = {"collected": _all_pass(), "merged_into_default": True, "operational": FULL, "promotion": _decision()}
        args.update(kw)
        return production_status(**args)["release_permitted"]

    assert not permitted(promotion=_decision(sha=OTHER))  # approval for another artifact
    assert not permitted(promotion=_decision(authorized=False))
    assert not permitted(promotion=None)
    assert not permitted(live_effects_enabled=True)  # live switched on before approval
    for missing in ("telemetry_ingestion_verified", "provider_effects_reconciled", "rollback_drill_verified"):
        assert not permitted(operational=FULL.model_copy(update={missing: False}))
    assert not permitted(operational=FULL.model_copy(update={"audit_chain_intact": None}))
    assert not permitted(operational=FULL.model_copy(update={"approved_action_classes": ("R3", "R4")}))  # R4 never canaried


def test_collector_script_writes_unsigned_fail_closed_evidence(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "collect_release_evidence", Path(__file__).resolve().parents[3] / "scripts" / "collect_release_evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    runs = tmp_path / "runs.json"
    runs.write_text(json.dumps({"total_count": 5, "check_runs": _runs()}))
    out = tmp_path / "evidence.json"
    assert module.main(["--sha", SHA, "--check-runs", str(runs), "--merged", "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert report["signed"] is False and report["commit_sha"] == SHA
    assert report["status"]["release_permitted"] is False
    assert report["status"]["overall_status"] == "MERGED_NOT_PRODUCTION_VERIFIED"
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert module.main(["--sha", SHA]) == 2  # no input and no token: refuse rather than guess


def _collector():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "collect_release_evidence", Path(__file__).resolve().parents[3] / "scripts" / "collect_release_evidence.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Resp:
    def __init__(self, body):
        self._body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def test_collector_refuses_a_truncated_check_run_listing(monkeypatch, tmp_path, capsys):
    module = _collector()
    pages = iter([{"total_count": 7, "check_runs": _runs()}, {"total_count": 7, "check_runs": []}])
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda req, timeout: _Resp(next(pages)))
    monkeypatch.setenv("GITHUB_TOKEN", "dummy-not-a-real-token")
    out = tmp_path / "evidence.json"
    assert module.main(["--sha", SHA, "--repo", "o/r", "--out", str(out)]) == 3
    assert not out.exists()  # no partial evidence is ever written
    assert "INCOMPLETE_RESPONSE" in capsys.readouterr().err


@pytest.mark.parametrize(("code", "headers", "category"), [
    (401, {}, "AUTH_REQUIRED"),
    (403, {"x-ratelimit-remaining": "0"}, "RATE_LIMITED"),
    (403, {"retry-after": "60"}, "SECONDARY_RATE_LIMITED"),
    (403, {}, "ACCESS_DENIED"),
    (404, {}, "ACCESS_AMBIGUOUS"),
    (429, {}, "RATE_LIMITED"),
    (502, {}, "PROVIDER_UNAVAILABLE"),
    (418, {}, "UNKNOWN"),
])
def test_collector_classifies_http_failures_without_writing_evidence(monkeypatch, tmp_path, capsys, code, headers,
                                                                      category):
    import email.message
    import urllib.error

    module = _collector()
    msg = email.message.Message()
    for k, v in headers.items():
        msg[k] = v

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, code, "x", msg, None)

    monkeypatch.setattr(module.urllib.request, "urlopen", boom)
    monkeypatch.setenv("GITHUB_TOKEN", "dummy-not-a-real-token")
    out = tmp_path / "evidence.json"
    assert module.main(["--sha", SHA, "--repo", "o/r", "--out", str(out)]) == 3
    assert not out.exists()
    err = capsys.readouterr().err
    assert f"error: {category}:" in err and "dummy-not-a-real-token" not in err


def test_collector_classifies_network_failures(monkeypatch, capsys):
    import urllib.error

    module = _collector()

    def boom(req, timeout):
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(module.urllib.request, "urlopen", boom)
    monkeypatch.setenv("GITHUB_TOKEN", "dummy-not-a-real-token")
    assert module.main(["--sha", SHA, "--repo", "o/r"]) == 3
    assert "error: NETWORK_FAILURE:" in capsys.readouterr().err


@pytest.mark.parametrize(("exc", "category"), [(TimeoutError("read"), "NETWORK_TIMEOUT"),
                                               (ValueError("not json"), None)])
def test_collector_classifies_read_failures(monkeypatch, capsys, exc, category):
    module = _collector()

    class _Bad(_Resp):
        def read(self):
            if isinstance(exc, TimeoutError):
                raise exc
            return b"{not json"

    monkeypatch.setattr(module.urllib.request, "urlopen", lambda req, timeout: _Bad({}))
    monkeypatch.setenv("GITHUB_TOKEN", "dummy-not-a-real-token")
    assert module.main(["--sha", SHA, "--repo", "o/r"]) == 3
    assert f"error: {category or 'INVALID_RESPONSE'}:" in capsys.readouterr().err
