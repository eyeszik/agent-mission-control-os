"""The AMC doctor: graph order, root-cause knowledge, MUTATE safety, VALIDATE invariants, CI budgets.

Every evidence string below is one this repository's environment actually produced
(see docs/amc-doctor.md), so the knowledge base is tested against reality, not a paraphrase.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import amc_doctor
from scripts.doctor.budget import Sample, analyze, read_cap, recommended_cap, samples_from_jobs
from scripts.doctor.graph import CheckSpec, GraphError, ProbeOutcome, execute, topological_order
from scripts.doctor.knowledge import REMEDIATIONS, SIGNATURES, classify
from scripts.doctor.pipeline import (ReportInvalid, apply, compile_report, derive_verdict, diagnose, digest,
                                     drift_from, plan, reason, render_markdown, validate)
from scripts.doctor.probes import (Context, Proc, default_checks, probe_database, probe_git_history,
                                   probe_provider)
from scripts.doctor.redact import MASK, find_secrets, redact
from scripts.doctor.schema import SCHEMA_ID, CheckResult, Remediation

ROOT = Path(__file__).resolve().parents[3]

REAL_EVIDENCE = {
    "SANDBOX_ALTERNATIVES_MOUNT": "/usr/bin/ffmpeg: error while loading shared libraries: libblas.so.3: "
                                  "cannot open shared object file: No such file or directory",
    "PLAYWRIGHT_REVISION_MISSING": "browserType.launch: Executable doesn't exist at "
                                   "/root/.cache/ms-playwright/chromium_headless_shell-1255/chrome-linux/headless_shell",
    "SHALLOW_CLONE": "is-shallow-repository: true",
    "MIGRATIONS_NOT_APPLIED": 'psycopg.errors.UndefinedTable: relation "amc.project_workspaces" does not exist',
    "POSTGRES_UNREACHABLE": 'connection to server at "127.0.0.1", port 5432 failed: Connection refused',
    "LIVE_SERVER_DOWN": "/health 0, /ready 0: unreachable: <urlopen error [Errno 111] Connection refused>",
    "CI_STEP_TIMEOUT": "##[error]The action 'Run backend tests against PostgreSQL' has timed out after 60 minutes.",
    "COUNCIL_EXTRA_UNRESOLVABLE": "  x No solution found when resolving dependencies:\n  Because crewai depends on "
                                  "openai<3 and you require openai==3.68.0, we can conclude that "
                                  "amc-langgraph[council] cannot be used.",
    "SANDBOX_MOUNT_MISSING": "UcpoSandboxError: sandbox mount path is missing or not absolute",
    "MANIFEST_DRIFT": "manifest drift for services/langgraph/agency/ucpo/sandbox.py: expected=ab actual=cd",
    "PROVIDER_CREDENTIAL_ABSENT": "FALLBACK_DEGRADED: no credential for gemini",
}


def outcome(status, evidence="", classification=None):
    return lambda ctx: ProbeOutcome(status, evidence, classification=classification)


def spec(id_, status="PASS", deps=(), required=True, evidence="", probe=None):
    return CheckSpec(id_, id_, probe or outcome(status, evidence), tuple(deps), required)


def check(id_, status="PASS", required=True, deps=(), classification="NONE"):
    return CheckResult(id=id_, title=id_, required=required, depends_on=tuple(deps), status=status,
                       classification=classification)


class FakeRunner:
    """Records argv; answers from a table keyed by the argv prefix."""

    def __init__(self, table=None):
        self.calls: list[list[str]] = []
        self.table = table or {}

    def __call__(self, argv, cwd=None, timeout=120, env=None):
        self.calls.append(list(argv))
        for prefix, proc in self.table.items():
            if tuple(argv[:len(prefix)]) == prefix:
                return proc(argv) if callable(proc) else proc
        return Proc(0, "", "")


# --- GRAPH ------------------------------------------------------------------------------------------------

def test_topological_order_is_stable_and_respects_dependencies():
    # Among checks that are ready, the one declared first runs first: c (declared 1st) beats b.
    specs = [spec("c", deps=["a"]), spec("a"), spec("b"), spec("d", deps=["c", "b"])]
    assert topological_order(specs) == ["a", "c", "b", "d"]
    assert topological_order(list(reversed(specs))) == ["b", "a", "c", "d"]


@pytest.mark.parametrize("specs, message", [
    ([spec("a"), spec("a")], "duplicate check id: a"),
    ([spec("a", deps=["ghost"])], "unknown check(s): ghost"),
    ([spec("a", deps=["b"]), spec("b", deps=["a"]), spec("c")], "cycle among: a, b"),
])
def test_graph_rejects_malformed_specs(specs, message):
    with pytest.raises(GraphError, match=message.replace("(", r"\(").replace(")", r"\)")):
        topological_order(specs)


def test_unmet_dependency_blocks_without_running_the_probe():
    ran = []
    specs = [spec("base", "FAIL", evidence="boom"),
             spec("child", deps=["base"], probe=lambda ctx: ran.append(1) or ProbeOutcome("PASS")),
             spec("grandchild", deps=["child"])]
    _, results = execute(specs, ctx=None)
    by_id = {r.id: r for r in results}
    assert ran == []
    assert by_id["child"].status == "BLOCKED" and by_id["child"].evidence == "waiting on: base"
    assert by_id["grandchild"].status == "BLOCKED"


def test_not_run_dependency_also_blocks():
    _, results = execute([spec("opt", "NOT_RUN"), spec("needs", deps=["opt"])], ctx=None)
    assert results[1].status == "BLOCKED"


def test_a_probe_that_raises_is_recorded_as_fail_not_hidden():
    def broken(ctx):
        raise KeyError(0)

    _, results = execute([spec("x", probe=broken)], ctx=None)
    assert results[0].status == "FAIL" and results[0].classification == "UNKNOWN"
    assert "probe raised KeyError" in results[0].evidence


def test_default_check_graph_is_well_formed():
    specs = default_checks()
    order = topological_order(specs)
    assert len(order) == len(set(order)) == len(specs)
    required = {s.id for s in specs if s.required}
    assert {"toolchain.node", "deps.node_modules", "integrity.manifest", "db.ping"} <= required
    by_id = {s.id: s for s in specs}
    assert set(by_id["sandbox.ffmpeg"].depends_on) == {"media.ffmpeg_host", "sandbox.isolation"}


# --- RETRIEVE / REASON ------------------------------------------------------------------------------------

@pytest.mark.parametrize("cause_id", sorted(REAL_EVIDENCE))
def test_every_real_failure_maps_to_its_root_cause(cause_id):
    assert classify(REAL_EVIDENCE[cause_id])[0].id == cause_id


def test_knowledge_base_is_closed():
    assert {s.id for s in SIGNATURES} >= set(REAL_EVIDENCE)
    assert all(s.remediation_id in REMEDIATIONS for s in SIGNATURES)
    for template in REMEDIATIONS.values():
        assert template.kind != "LOCAL_SAFE" or template.commands, template.id
        assert all(isinstance(arg, str) for cmd in template.commands for arg in cmd)


def test_specific_signature_shadows_the_generic_fallback():
    assert [c.id for c in classify(REAL_EVIDENCE["SANDBOX_ALTERNATIVES_MOUNT"])] == ["SANDBOX_ALTERNATIVES_MOUNT"]
    generic = classify("/usr/bin/foo: error while loading shared libraries: libzz.so.9: cannot open")
    assert [c.id for c in generic] == ["HOST_SHARED_LIBRARY_MISSING"]


def test_a_stopped_app_server_is_not_blamed_on_postgres():
    # Regression: a live run with the servers stopped once planned START_POSTGRES on a SQLite setup.
    for evidence in (REAL_EVIDENCE["LIVE_SERVER_DOWN"],
                     "HTTP 0: unreachable: <urlopen error [Errno 111] Connection refused>"):
        assert [c.id for c in classify(evidence)] == ["LIVE_SERVER_DOWN"]


def test_unknown_failure_is_classified_unknown_never_none():
    reasoned = reason(check("x", "FAIL").model_copy(update={"evidence": "something novel broke"}))
    assert reasoned.classification == "UNKNOWN" and reasoned.root_causes == ()


def test_probe_classification_wins_over_knowledge():
    result = check("p", "NOT_RUN", classification="EXPECTED_DEGRADED").model_copy(
        update={"evidence": REAL_EVIDENCE["PROVIDER_CREDENTIAL_ABSENT"]})
    reasoned = reason(result)
    assert reasoned.classification == "EXPECTED_DEGRADED"
    assert reasoned.root_causes[0].remediation_id == "PROVIDER_SECRET"


# --- MUTATE -----------------------------------------------------------------------------------------------

def test_plan_dedupes_and_respects_skip():
    a = reason(check("a", "FAIL").model_copy(update={"evidence": "Cannot find module 'next'"}))
    b = reason(check("b", "FAIL").model_copy(update={"evidence": "ERR_MODULE_NOT_FOUND"}))
    assert [r.id for r in plan([a, b])] == ["PNPM_INSTALL"]
    assert plan([a, b], skip=frozenset({"PNPM_INSTALL"})) == []


def test_apply_runs_only_local_safe_argv_and_stops_at_first_failure():
    runner = FakeRunner({("pnpm", "install"): Proc(1, "", "network down")})
    ctx = Context(root=ROOT, env={}, run=runner)
    remediations = [Remediation(id="X", check_id="c", kind="REPOSITORY_CHANGE", description="d",
                                commands=(("rm", "-rf", "/"),)),
                    Remediation(id="Y", check_id="c", kind="NEEDS_APPROVAL", description="d",
                                commands=(("sudo", "reboot"),)),
                    Remediation(id="Z", check_id="c", kind="LOCAL_SAFE", description="d",
                                commands=(("pnpm", "install"), ("never", "reached")))]
    applied = apply(ctx, remediations)
    assert runner.calls == [["pnpm", "install"]]
    assert [(r.id, r.applied, r.exit_codes) for r in applied] == [("Z", True, (1,))]


def test_diagnose_applies_a_fix_then_re_ingests_and_reports_the_new_state():
    state = {"chromium": False}

    def install(argv):
        state["chromium"] = True
        return Proc(0, "", "")

    def browser(ctx):
        if state["chromium"]:
            return ProbeOutcome("PASS")
        return ProbeOutcome("FAIL", REAL_EVIDENCE["PLAYWRIGHT_REVISION_MISSING"])

    runner = FakeRunner({("pnpm", "--filter", "@amc/web", "exec", "playwright"): install,
                         ("git",): Proc(0, "main\n", "")})
    ctx = Context(root=ROOT, env={}, run=runner)
    specs = [spec("toolchain"), spec("browser", deps=["toolchain"], required=False, probe=browser)]

    dry = diagnose(ctx, specs)
    assert dry.verdict == "DEGRADED" and not state["chromium"]
    assert [(r.id, r.applied) for r in dry.remediations] == [("PLAYWRIGHT_INSTALL", False)]

    fixed = diagnose(ctx, specs, apply_fixes=True, baseline=json.loads(dry.model_dump_json()))
    assert fixed.verdict == "READY"
    assert [(r.id, r.applied, r.exit_codes) for r in fixed.remediations] == [("PLAYWRIGHT_INSTALL", True, (0,))]
    assert [(d.check_id, d.before, d.after) for d in fixed.drift] == [("browser", "FAIL", "PASS")]


def test_diagnose_never_runs_a_repository_change():
    runner = FakeRunner({("git",): Proc(0, "x\n", "")})
    specs = [spec("sandbox", "FAIL", evidence=REAL_EVIDENCE["SANDBOX_ALTERNATIVES_MOUNT"])]
    report = diagnose(Context(root=ROOT, env={}, run=runner), specs, apply_fixes=True)
    assert all(call[0] == "git" for call in runner.calls)
    assert report.verdict == "BLOCKED"
    assert report.checks[0].classification == "REPOSITORY_DEFECT"
    assert [(r.id, r.kind, r.applied) for r in report.remediations] == [
        ("SANDBOX_ALTERNATIVES_FIX", "REPOSITORY_CHANGE", False)]


# --- VALIDATE ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("statuses, verdict", [
    ({"a": ("PASS", True), "b": ("NOT_RUN", False)}, "READY"),
    ({"a": ("PASS", True), "b": ("FAIL", False)}, "DEGRADED"),
    ({"a": ("NOT_RUN", True)}, "DEGRADED"),
    ({"a": ("FAIL", True), "b": ("FAIL", False)}, "BLOCKED"),
])
def test_verdict_is_fail_closed(statuses, verdict):
    checks = tuple(check(i, s, r, classification="UNKNOWN" if s == "FAIL" else "NONE")
                   for i, (s, r) in statuses.items())
    assert derive_verdict(checks) == verdict


def good_report():
    checks = [check("a"), check("b", "BLOCKED", deps=["c"]), check("c", "FAIL", required=False,
                                                                     classification="ENVIRONMENTAL")]
    return compile_report({"head": "abc", "branch": "main", "shallow": "false"}, ["a", "c", "b"], checks, [])


def test_a_valid_report_compiles_and_carries_the_schema_id():
    report = good_report()
    assert report.schema_id == SCHEMA_ID and report.verdict == "DEGRADED" and validate(report) == []


@pytest.mark.parametrize("tamper, violation", [
    (lambda r: r.model_copy(update={"verdict": "READY"}), "does not follow"),
    (lambda r: r.model_copy(update={"digest": "0" * 64}), "digest does not match"),
    (lambda r: r.model_copy(update={"checks": (check("a"), check("b", "PASS", deps=["c"]),
                                               check("c", "FAIL", False, classification="UNKNOWN"))}),
     "PASS with an unmet dependency"),
    (lambda r: r.model_copy(update={"checks": (check("a"), check("b", "BLOCKED", deps=["a"]),
                                               check("c", "FAIL", False, classification="UNKNOWN"))}),
     "BLOCKED although every dependency passed"),
    (lambda r: r.model_copy(update={"checks": (check("a"), check("b", "BLOCKED", deps=["c"]),
                                               check("c", "FAIL", False))}), "FAIL without a classification"),
    (lambda r: r.model_copy(update={"remediations": (Remediation(id="R", check_id="c", kind="NEEDS_APPROVAL",
                                                                 description="d", applied=True),)}),
     "applied but kind is NEEDS_APPROVAL"),
    (lambda r: r.model_copy(update={"repository": {**r.repository, "note": "key AIzaSyA1234567890abcdefghijkl"}}),
     "secret material"),
])
def test_validator_rejects_every_tampering(tamper, violation):
    violations = validate(tamper(good_report()))
    assert any(violation in v for v in violations), violations


def test_compile_refuses_to_emit_an_invalid_report():
    with pytest.raises(ReportInvalid, match="FAIL without a classification"):
        compile_report({}, ["a"], [check("a", "FAIL")], [])


def test_schema_is_locked():
    with pytest.raises(Exception):
        CheckResult(id="a", title="a", required=True, status="PASS", surprise=1)
    with pytest.raises(Exception):
        check("a", "MAYBE")
    with pytest.raises(Exception):
        good_report().verdict = "READY"


def test_digest_ignores_time_but_not_content():
    first, second = good_report(), good_report()
    assert first.digest == second.digest == digest(first)
    changed = first.model_copy(update={"repository": {**first.repository, "head": "def"}})
    assert digest(changed) != first.digest


def test_drift_lists_only_changed_checks():
    baseline = {"checks": [{"id": "a", "status": "FAIL"}, {"id": "b", "status": "PASS"}]}
    drift = drift_from(baseline, [check("a"), check("b"), check("new")])
    assert [(d.check_id, d.before, d.after) for d in drift] == [("a", "FAIL", "PASS")]


# --- redaction --------------------------------------------------------------------------------------------

def test_redaction_masks_env_values_patterns_and_url_credentials():
    env = {"GEMINI_API_KEY": "plain-secret-value-123", "GIT_CONFIG_KEY_0": "http.proxy",
           "SESSION_TOKEN_FILE": "/run/token/path"}
    text = ("key=plain-secret-value-123 url=postgresql://amc:hunter2@127.0.0.1/amc_test "
            "tok=ghp_abcdefghijklmnopqrstuvwxyz0123 Bearer abcdefghijklmnop http.proxy /run/token/path")
    masked = redact(text, env)
    for secret in ("plain-secret-value-123", "hunter2", "ghp_abcdefghijklmnopqrstuvwxyz0123", "abcdefghijklmnop"):
        assert secret not in masked
    assert "http.proxy" in masked and "/run/token/path" in masked
    assert masked.count(MASK) == 4 and find_secrets(masked, env) == []


def test_probe_evidence_is_redacted_before_it_reaches_the_report(monkeypatch):
    monkeypatch.setenv("AMC_TEST_DOCTOR_SECRET", "doctor-secret-value-xyz")
    _, results = execute([spec("x", "FAIL", evidence="saw doctor-secret-value-xyz in output")], ctx=None)
    assert "doctor-secret-value-xyz" not in results[0].evidence and MASK in results[0].evidence


# --- probes (presence only, fake runner) ------------------------------------------------------------------

def test_provider_probe_reports_presence_never_the_value():
    secret = "AIzaFakeButLongEnoughValue0000000000"
    absent = probe_provider(Context(root=ROOT, env={"AMC_LLM_PROVIDER": "gemini"}))
    present = probe_provider(Context(root=ROOT, env={"AMC_LLM_PROVIDER": "gemini", "GEMINI_API_KEY": secret}))
    assert (absent.status, absent.classification) == ("NOT_RUN", "EXPECTED_DEGRADED")
    assert present.status == "PASS" and present.facts["credential"] == "present"
    assert secret not in json.dumps([absent.facts, present.facts, absent.evidence, present.evidence])


def test_shallow_clone_probe_feeds_the_unshallow_fix():
    ctx = Context(root=ROOT, env={}, run=FakeRunner({("git",): Proc(0, "true\n", "")}))
    outcome_ = probe_git_history(ctx)
    assert outcome_.status == "FAIL" and classify(outcome_.evidence)[0].remediation_id == "GIT_UNSHALLOW"


# --- CI budget --------------------------------------------------------------------------------------------

def test_recommended_cap_rounds_up_with_margin():
    assert recommended_cap(59.4) == 90
    assert recommended_cap(37.0) == 60
    assert recommended_cap(10.0) == 15


def test_budget_on_the_measured_postgres_runs_says_exceeded_and_recommends_90():
    samples = [Sample("49978830678", "success", 59.4), Sample("49978710424", "success", 58.8),
               Sample("49978976018", "success", 58.5), Sample("50073408304#1", "cancelled", 60.2),
               Sample("50073408304#2", "success", 37.0)]
    finding = analyze("Backend on PostgreSQL", "Run backend tests against PostgreSQL", 60, samples)
    assert finding.verdict == "EXCEEDED" and finding.timed_out_runs == ("50073408304#1",)
    assert finding.recommended_cap_minutes == 90 and finding.max_success_minutes == 59.4


@pytest.mark.parametrize("cap, verdict", [(90, "OK"), (70, "AT_RISK"), (None, "AT_RISK")])
def test_budget_headroom_verdicts(cap, verdict):
    finding = analyze("j", "s", cap, [Sample("1", "success", 59.4), Sample("2", "success", 30.0)])
    assert finding.verdict == verdict
    assert finding.recommended_cap_minutes == (cap if verdict == "OK" else 90)


def test_budget_without_passing_runs_has_no_data():
    assert analyze("j", "s", 60, []).verdict == "NO_DATA"


def test_read_cap_reads_the_real_workflow_step():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    cap = read_cap(workflow, "Run backend tests against PostgreSQL")
    assert isinstance(cap, int) and cap >= 60
    assert read_cap(workflow, "No such step") is None


def test_read_cap_does_not_leak_into_the_next_step():
    workflow = "steps:\n  - name: A\n    run: x\n  - name: B\n    timeout-minutes: 5\n"
    assert read_cap(workflow, "A") is None and read_cap(workflow, "B") == 5


def test_samples_from_jobs_reads_step_durations_and_skips_skipped_steps():
    job = {"name": "Backend on PostgreSQL (migrations + pytest)", "run_id": 7, "run_attempt": 2, "steps": [
        {"name": "S", "conclusion": "success", "started_at": "2026-01-01T00:00:00Z",
         "completed_at": "2026-01-01T00:30:00Z"},
        {"name": "Other", "conclusion": "success", "started_at": "2026-01-01T00:00:00Z",
         "completed_at": "2026-01-01T00:01:00Z"}]}
    skipped = {**job, "run_id": 8, "steps": [{**job["steps"][0], "conclusion": "skipped"}]}
    other_job = {**job, "name": "Frontend"}
    samples = samples_from_jobs([{"jobs": [job, skipped, other_job]}], "Backend on PostgreSQL", "S")
    assert samples == [Sample("7#2", "success", 30.0)]


# --- CLI and rendering ------------------------------------------------------------------------------------

def test_explain_cli_maps_a_log_and_returns_nonzero_when_nothing_matches(tmp_path, capsys):
    log = tmp_path / "ci.log"
    log.write_text(REAL_EVIDENCE["CI_STEP_TIMEOUT"] + "\n" + REAL_EVIDENCE["MIGRATIONS_NOT_APPLIED"], encoding="utf-8")
    assert amc_doctor.main(["explain", str(log)]) == 0
    out = capsys.readouterr().out
    assert "CI_STEP_TIMEOUT" in out and "MIGRATIONS_NOT_APPLIED" in out
    log.write_text("all green", encoding="utf-8")
    assert amc_doctor.main(["explain", str(log)]) == 1


def test_budget_cli_exit_code_follows_the_verdict(tmp_path, capsys):
    samples = tmp_path / "s.json"
    samples.write_text(json.dumps([{"run": "1", "conclusion": "success", "minutes": 59.4}]), encoding="utf-8")
    code = amc_doctor.main(["budget", "--job", "Backend on PostgreSQL", "--step",
                            "Run backend tests against PostgreSQL", "--samples", str(samples)])
    finding = json.loads(capsys.readouterr().out)
    assert code == amc_doctor.BUDGET_EXIT[finding["verdict"]]


def test_select_adds_dependencies_and_rejects_unknown_ids():
    chosen = [s.id for s in amc_doctor.select(default_checks(), "sandbox.ffmpeg")]
    assert chosen == ["toolchain.node", "toolchain.pnpm", "deps.node_modules", "media.ffmpeg_host",
                      "sandbox.isolation", "sandbox.ffmpeg"]
    with pytest.raises(SystemExit, match="unknown check"):
        amc_doctor.select(default_checks(), "nope")


def test_markdown_names_the_verdict_and_every_check():
    markdown = render_markdown(good_report())
    assert markdown.startswith("# AMC doctor: **DEGRADED**")
    assert all(f"`{c}`" in markdown for c in ("a", "b", "c"))


# --- review regressions -----------------------------------------------------------------------------------

def test_read_cap_stops_at_the_end_of_the_last_step_of_a_job():
    workflow = ("jobs:\n  a:\n    steps:\n      - name: Last\n        run: x\n"
                "  b:\n    timeout-minutes: 15\n    steps:\n      - name: Other\n        run: y\n")
    assert read_cap(workflow, "Last") is None
    real = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert read_cap(real, "Publish failing council tests as annotations") is None


def test_budget_survives_zero_minute_samples():
    finding = analyze("j", "s", 10, [Sample("1", "success", 0.0)])
    assert finding.verdict == "OK" and finding.headroom_ratio is None


def test_unknown_provider_is_a_failure_not_a_pass():
    result = probe_provider(Context(root=ROOT, env={"AMC_LLM_PROVIDER": "openaai"}))
    assert (result.status, result.classification) == ("FAIL", "ENVIRONMENTAL")
    assert "INVALID_PROVIDER_SELECTION" in result.evidence
    assert probe_provider(Context(root=ROOT, env={"AMC_LLM_PROVIDER": "ollama"})).status == "PASS"


def test_a_corrupt_sqlite_file_fails_the_database_probe(tmp_path):
    corrupt = tmp_path / "amc.db"
    corrupt.write_text("this is not a database", encoding="utf-8")
    env = {"AMC_DATABASE_BACKEND": "sqlite", "AMC_DB_PATH": str(corrupt)}
    result = probe_database(Context(root=ROOT, env=env))
    assert result.status == "FAIL" and "not a database" in result.evidence
    healthy = tmp_path / "ok.db"
    __import__("sqlite3").connect(healthy).close()
    assert probe_database(Context(root=ROOT, env={**env, "AMC_DB_PATH": str(healthy)})).status == "PASS"
