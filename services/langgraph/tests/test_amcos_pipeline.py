"""The AMCOS refine pipeline proves changes; these tests prove it cannot be satisfied falsely."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("amcos_pipeline", ROOT / "scripts/amcos_pipeline.py")
ap = importlib.util.module_from_spec(_spec)
sys.modules["amcos_pipeline"] = ap
_spec.loader.exec_module(ap)

SOURCE, TEST = "services/langgraph/calc.py", "services/langgraph/tests/test_calc.py"
LOADER = "import importlib.util, pathlib\nP = pathlib.Path(__file__).parents[1] / 'calc.py'\n" \
         "S = importlib.util.spec_from_file_location('calc', P)\ncalc = importlib.util.module_from_spec(S)\nS.loader.exec_module(calc)\n"


def sh(root: Path, *args: str) -> None:
    subprocess.run(args, cwd=root, check=True, capture_output=True)


def put(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository whose base has a defect, with the fix and its test uncommitted."""
    root = tmp_path / "repo"
    root.mkdir()
    sh(root, "git", "init", "-q", "-b", "master")
    sh(root, "git", "config", "user.email", "t@example.invalid")
    sh(root, "git", "config", "user.name", "t")
    put(root, SOURCE, "def add(a, b):\n    return a - b\n")
    put(root, "scripts/x.py", "")
    put(root, "Makefile", "gates:\n\t@true\n")
    put(root, ".gitignore", ".amc-pipeline/\n__pycache__/\n")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-qm", "base")
    put(root, SOURCE, "def add(a, b):\n    return a + b\n")
    put(root, TEST, LOADER + "\n\ndef test_add():\n    assert calc.add(2, 2) == 4  # calc\n")
    return root


def contract(root: Path, **change: object) -> Path:
    item = {"id": "add", "runner": "pytest", "target": TEST, "failure_contains": "assert 0 == 4"}
    body = {"schema": ap.SCHEMA, "objective": "add adds", "base": "master", "scope": ["services/langgraph/*"],
            "regressions": [{**item, **change.pop("regression", {})}], **change}
    path = root / ap.OUT / "contract.json"
    put(root, f"{ap.OUT}/contract.json", json.dumps(body))
    return path


def run(root: Path, path: Path, *extra: str) -> tuple[int, dict[str, dict], dict]:
    code = ap.main(["run", "--contract", str(path), *extra], root=root)
    receipt = json.loads((root / ap.OUT / "receipt.json").read_text())
    return code, {r["id"]: r for r in receipt["results"]}, receipt


def test_a_proven_fix_is_verified_and_leaves_no_worktree(repo):
    code, results, receipt = run(repo, contract(repo))
    assert (code, receipt["status"]) == (0, "VERIFIED_COMPLETE"), results
    assert "failed on the baseline with 'assert 0 == 4'" in results["control-add"]["detail"]
    listed = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True)
    assert len(listed.stdout.splitlines()) == 1


def test_a_test_that_passes_without_the_change_is_rejected(repo):
    put(repo, TEST, LOADER + "\n\ndef test_add():\n    assert calc.add(2, 0) == 2\n")
    code, results, _ = run(repo, contract(repo), "--only", "control-add")
    assert code == 1
    assert "do not detect the defect" in results["control-add"]["detail"]


def test_one_passing_test_in_the_selection_is_rejected(repo):
    put(repo, TEST, (repo / TEST).read_text() + "\n\ndef test_zero():\n    assert calc.add(0, 0) == 0\n")
    code, results, _ = run(repo, contract(repo), "--only", "control-add")
    assert (code, results["control-add"]["status"]) == (1, "FAIL")
    code, results, _ = run(repo, contract(repo, regression={"select": "test_add"}), "--only", "control-add")
    assert (code, results["control-add"]["status"]) == (3, "PASS")  # 3: the other checks were not selected


def test_a_failure_for_another_reason_is_not_evidence(repo):
    put(repo, TEST, "import missing_module_xyz\n\n\ndef test_add():\n    pass\n")
    code, results, _ = run(repo, contract(repo), "--only", "control-add")
    assert results["control-add"]["status"] == "BLOCKED"
    assert "but not with" in results["control-add"]["detail"]
    assert code != 0


def test_a_regression_skipped_with_the_change_is_not_a_pass(repo):
    put(repo, TEST, LOADER + "import pytest\n\n\ndef test_add():\n    if calc.add(2, 2) == 4:\n        pytest.skip('no')\n    assert 0 == 4, 'assert 0 == 4'\n")
    code, results, receipt = run(repo, contract(repo), "--only", "control-add")
    assert results["control-add"]["status"] == "NOT_RUN"
    assert (code, receipt["status"]) == (3, "IMPLEMENTED_PARTIALLY_VERIFIED")


def test_evidence_survives_a_commit_but_not_an_edit(repo):
    path = contract(repo)
    _, _, first = run(repo, path)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "fix")
    sh(repo, "git", "branch", "-f", "old", "HEAD~1")
    code, results, second = run(repo, path)
    assert second["tree"] == first["tree"]
    # master moved with the commit, so the base differs and nothing may be carried.
    assert not any(r["carried"] for r in results.values())
    path = contract(repo, base="old")
    run(repo, path)
    code, results, _ = run(repo, path)
    assert code == 0 and results["control-add"]["carried"] and results["gates"]["carried"]
    put(repo, SOURCE, "def add(a, b):\n    return b + a\n")
    _, results, _ = run(repo, path)
    assert not any(r["carried"] for r in results.values())


def test_an_edit_git_cannot_see_by_timestamp_still_changes_the_tree(repo):
    sh(repo, "git", "config", "core.trustctime", "false")
    hour_ago = time.time() - 3600
    os.utime(repo / SOURCE, (hour_ago, hour_ago))
    before = ap.content_tree(repo)
    sh(repo, "git", "add", "-A")
    put(repo, SOURCE, "def add(a, b):\n    return a * b\n")
    os.utime(repo / SOURCE, (hour_ago, hour_ago))
    assert ap.content_tree(repo) != before


def test_selected_checks_leave_the_rest_not_run(repo):
    code, results, _ = run(repo, contract(repo), "--only", "gates")
    assert (code, results["gates"]["status"], results["py-compile"]["status"]) == (3, "PASS", "NOT_RUN")
    assert ap.main(["run", "--contract", str(contract(repo)), "--only", "nope"], root=repo) == 2


def test_an_edit_outside_the_frozen_scope_fails(repo):
    put(repo, "README.md", "surprise")
    code, results, _ = run(repo, contract(repo), "--only", "gates")
    assert code == 1 and "README.md" in results["scope"]["detail"]


def test_a_check_that_changes_files_makes_the_evidence_stale(repo):
    put(repo, "Makefile", "gates:\n\t@echo x >> services/langgraph/calc.txt\n")
    code, results, _ = run(repo, contract(repo, scope=["*"]), "--only", "gates")
    assert results["gates"]["status"] == "BLOCKED" and "stale" in results["gates"]["detail"]
    assert code != 0


def test_an_interrupted_run_keeps_the_evidence_it_had(repo, monkeypatch):
    def interrupted(*_args: object) -> None:
        raise KeyboardInterrupt

    path = contract(repo)
    with monkeypatch.context() as patch:
        patch.setattr(ap, "run_phases", interrupted)
        with pytest.raises(KeyboardInterrupt):
            ap.main(["run", "--contract", str(path)], root=repo)
    assert json.loads((repo / ap.OUT / "receipt.json").read_text())["status"] == "IN_PROGRESS"
    _, results, _ = run(repo, path, "--only", "gates")
    assert results["control-add"]["carried"] and results["gates"]["status"] == "PASS"


def test_the_round_limit_stops_a_fourth_failing_version(repo):
    path = contract(repo)
    for n in range(ap.MAX_ROUNDS):
        put(repo, SOURCE, f"def add(a, b):\n    return {n}\n")
        assert run(repo, path, "--only", "control-add")[0] == 1
    put(repo, SOURCE, "def add(a, b):\n    return 9\n")
    assert ap.main(["run", "--contract", str(path)], root=repo) == 4


@pytest.mark.parametrize("change", [
    {"schema": "other"}, {"objective": ""}, {"base": "--upload-pack=x"}, {"scope": []}, {"regressions": []},
    {"regression": {"runner": "bash"}}, {"regression": {"target": "../../etc/passwd"}},
    {"regression": {"target": TEST + " --pdb"}}, {"regression": {"target": "services/langgraph/tests/test_gone.py"}},
    {"regression": {"failure_contains": ""}}, {"regression": {"select": "--pdb"}}, {"regression": {"id": "../x"}},
])
def test_an_unusable_contract_runs_nothing(repo, change):
    assert ap.main(["run", "--contract", str(contract(repo, **change))], root=repo) == 2
    assert not (repo / ap.OUT / "receipt.json").exists()


def test_checks_never_receive_credentials_or_a_database(repo, monkeypatch):
    for name in ("OPENAI_API_KEY", "GH_TOKEN", "DATABASE_URL", "AMC_DATABASE_BACKEND", "AMC_DB_PATH"):
        monkeypatch.setenv(name, "live")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("NEXT_PUBLIC_API_BASE_URL", "http://127.0.0.1:8000")
    env = ap.safe_env(repo)
    assert "live" not in env.values() and "GIT_CONFIG_COUNT" not in env
    assert (env["AMC_ENV"], env["NEXT_PUBLIC_API_BASE_URL"]) == ("local", "http://127.0.0.1:8000")


def test_every_check_gets_its_own_empty_database(repo):
    put(repo, f"{ap.OUT}/one.db", "left over")
    put(repo, f"{ap.OUT}/one.db-wal", "left over")
    first, second = ap.check_env(repo, "one"), ap.check_env(repo, "two")
    assert first["AMC_DB_PATH"] != second["AMC_DB_PATH"]
    assert not list((repo / ap.OUT).glob("*.db*"))


def test_timeouts_missing_tools_and_missing_reports_never_pass(repo, tmp_path):
    (repo / ap.OUT).mkdir(exist_ok=True)
    slow = ap.Check("slow", (sys.executable, "-c", "import time; time.sleep(30)"), "", timeout=1)
    assert ap.run_check(repo, slow).status == "BLOCKED"
    assert ap.run_check(repo, ap.Check("gone", ("no-such-tool-xyz",), "")).status == "BLOCKED"
    assert ap.run_check(repo, ap.Check("quiet", ("true",), "", junit="pytest")).status == "BLOCKED"
    assert ap.judge(0, slow, None)[0] == "PASS"
    junit_check = ap.Check("j", ("true",), "", junit="pytest")
    assert ap.judge(0, junit_check, ap.Junit(0, 0, 4, ""))[0] == "NOT_RUN"


def test_slow_test_files_are_split_by_recorded_time(repo):
    put(repo, ".github/test-timings.json", json.dumps({"files": {"a": 90, "b": 50, "c": 45}}))
    assert ap.balance(repo, ["a", "b", "c"]) == [["a"], ["b", "c"]]
    put(repo, ".github/test-timings.json", json.dumps({"files": {"a": 200, "b": 100, "c": 90}}))
    assert ap.balance(repo, ["a", "b", "c"]) == [["a"], ["b"], ["c"], []]


def test_a_test_file_nobody_has_timed_is_not_assumed_to_be_quick(repo):
    put(repo, ".github/test-timings.json", json.dumps({"files": {"a": 10, "b": 10}}))
    parts = ap.balance(repo, ["a", "b", "new1", "new2", "new3"])
    assert max(sum(name.startswith("new") for name in part) for part in parts) == 1, "files nobody has timed share one part"



def test_scripts_and_repository_wide_tests_are_selected(repo):
    put(repo, ap.REPOSITORY_WIDE[0], "def test_scan():\n    pass\n")
    put(repo, "services/langgraph/tests/test_tool.py", "import tool\n")
    picked, unnamed = ap.related_tests(repo, ["scripts/tool.py", "scripts/lonely.py", "README.md"])
    assert picked == [ap.REPOSITORY_WIDE[0], "services/langgraph/tests/test_tool.py"]
    assert unnamed == ["scripts/lonely.py"]


def test_the_plan_names_its_gaps(repo):
    put(repo, "services/langgraph/agency/orphan.py", "X = 1\n")
    put(repo, "apps/web/components/A.tsx", "export const a = 1;\n")
    plan, gaps = ap.build_plan(repo, ap.git(repo, "rev-parse", "master"), ap.content_tree(repo))
    assert {g.id for g in gaps} == {"untested:services/langgraph/agency/orphan.py", "browser-journey"}
    assert {"web-build", "web-test", "web-typecheck", "packages-build"} <= {c.id for c in plan}


def test_browser_checks_need_a_running_stack(repo, monkeypatch):
    monkeypatch.delenv("E2E_BASE_URL", raising=False)
    monkeypatch.delenv("E2E_BASELINE_URL", raising=False)
    put(repo, "apps/web/e2e/a.spec.ts", "")
    check = ap.browser_checks(repo, ["apps/web/e2e/a.spec.ts"], [])[0]
    assert ap.run_check(repo, check).status == "NOT_RUN"
    item = {"id": "a", "runner": "playwright", "target": "apps/web/e2e/a.spec.ts", "failure_contains": "x"}
    assert ap.run_control(repo, "master", item).status == "NOT_RUN"


# ---- a rewritten contract, a wide scope or an old build must not make a change look proven

UI_TEST = "apps/web/tests/a.test.tsx"
UI = {"runner": "vitest", "target": UI_TEST, "select": "says so", "failure_contains": "x"}


def ui_contract(root: Path) -> Path:
    put(root, UI_TEST, "")
    return contract(root, scope=["services/langgraph/*", "apps/web/*"], regression=UI)


@pytest.mark.parametrize("extra", [(), ("--only", "control-add")])
def test_packages_are_built_before_an_interface_control(repo, monkeypatch, extra):
    order: list[str] = []

    def done(check_id: str) -> "ap.Result":
        order.append(check_id)
        return ap.Result(check_id, "PASS", "")

    monkeypatch.setattr(ap, "run_check", lambda _root, check: done(check.id))
    monkeypatch.setattr(ap, "run_control", lambda _root, _base, item: done(f"control-{item['id']}"))
    run(repo, ui_contract(repo), *extra)
    assert order[:2] == ["packages-build", "control-add"], "the control ran against an old package build"
    assert order.count("packages-build") == 1


@pytest.mark.parametrize(("state", "expected"), [("", "PASS"), ("<skipped/>", "NOT_RUN")])
def test_only_selected_interface_tests_count_as_skipped(repo, monkeypatch, state, expected):
    report = f"<testsuites><testcase name='File list &gt; says so'>{state}</testcase>" \
             "<testcase name='File list &gt; other'><skipped/></testcase></testsuites>"

    def argv(_root: Path, _runner: str, _target: str, _select: str | None, junit: Path) -> tuple[str, ...]:
        return sys.executable, "-c", f"import pathlib; pathlib.Path({str(junit)!r}).write_text({report!r})"

    (repo / ap.OUT).mkdir(exist_ok=True)
    monkeypatch.setattr(ap, "test_argv", argv)
    monkeypatch.setattr(ap, "run_baseline", lambda *_: ("PASS", "failed on the baseline"))
    result = ap.run_control(repo, "master", {"id": "a", **UI})
    assert result.status == expected, f"tests that were not selected decided the result: {result.detail}"


def test_rewriting_the_contract_does_not_reset_the_round_limit(repo):
    for n in range(ap.MAX_ROUNDS):
        put(repo, SOURCE, f"def add(a, b):\n    return {n}\n")
        assert run(repo, contract(repo, scope=["services/langgraph/*", f"round-{n}"]), "--only", "control-add")[0] == 1
    put(repo, SOURCE, "def add(a, b):\n    return 9\n")
    again = contract(repo, scope=["services/langgraph/*", "one-more"])
    assert ap.main(["run", "--contract", str(again), "--fresh"], root=repo) == 4, "a rewritten contract reset the round limit"
    assert run(repo, contract(repo, objective="another task"), "--only", "gates")[0] == 3


def test_a_verified_change_clears_its_failed_rounds(repo):
    put(repo, SOURCE, "def add(a, b):\n    return 1\n")
    assert run(repo, contract(repo))[2]["failed_trees"]
    put(repo, SOURCE, "def add(a, b):\n    return a + b\n")
    assert run(repo, contract(repo))[0] == 0
    put(repo, SOURCE, "def add(a, b):\n    return b + a\n")
    assert run(repo, contract(repo), "--only", "gates")[2]["failed_trees"] == []


@pytest.mark.parametrize("guard", ["scripts/verify_x.py", ".github/workflows/ci.yml", ".claude/amcos/engineering.md", "Makefile"])
def test_a_wide_scope_never_covers_the_checks_themselves(repo, guard):
    put(repo, guard, "gates:\n\t@true\n# weaker\n")
    _, results, _ = run(repo, contract(repo, scope=["*"]), "--only", "whitespace")
    assert results["scope"]["status"] == "FAIL", "a wildcard scope let a change edit its own checks"
    assert guard in results["scope"]["detail"]
    _, results, _ = run(repo, contract(repo, scope=["*", guard]), "--only", "whitespace")
    assert results["scope"]["status"] == "PASS"


def test_removing_a_test_has_to_be_named_in_the_scope(repo):
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "with a test")
    (repo / TEST).unlink()
    assert ap.scope_result(repo, [TEST], ["*"]).status == "FAIL"
    assert ap.scope_result(repo, [TEST], [TEST]).status == "PASS"


def test_the_plan_reads_the_contract_and_runs_nothing(repo, capsys):
    assert ap.main(["plan", "--contract", str(contract(repo))], root=repo) == 0
    shown = capsys.readouterr().out
    assert "control-add" in shown and "assert 0 == 4" in shown and "2 files in scope" in shown
    assert not (repo / ap.OUT / "receipt.json").exists()
    put(repo, "README.md", "surprise")
    assert ap.main(["plan", "--contract", str(contract(repo))], root=repo) == 1


DB_MODULE, DB_TEST = "services/langgraph/persistence/things.py", "services/langgraph/tests/test_things.py"


def test_code_that_stores_work_is_also_checked_on_postgres(repo):
    put(repo, DB_MODULE, "def save(db):\n    db.execute('SELECT 1')\n")
    put(repo, DB_TEST, "from services.langgraph.persistence import things\n")
    plan, _ = ap.build_plan(repo, ap.git(repo, "rev-parse", "master"), ap.content_tree(repo))
    postgres = [c for c in plan if c.id.startswith("postgres")]
    assert postgres, "stored work was only checked on SQLite"
    assert DB_TEST in postgres[0].argv and TEST not in postgres[0].argv


def test_postgres_checks_get_their_own_migrated_server(repo, monkeypatch):
    if ap.postgres_tools() is None:
        pytest.skip("PostgreSQL server programs are not installed")
    monkeypatch.setenv("DATABASE_URL", "postgresql://live.example.invalid/live")
    put(repo, "supabase/ci/supabase_shim.sql", "CREATE SCHEMA amc;\n")
    put(repo, "supabase/migrations/0001_things.sql", "CREATE TABLE amc.things (name text);\n")
    code = "import os, psycopg\nurl = os.environ['DATABASE_URL']\nassert '127.0.0.1' in url\nwith psycopg.connect(url) as db:\n" \
           "    db.execute('INSERT INTO amc.things VALUES (%s)', ('\\u00e9',))\n    print(url, db.execute('SHOW server_encoding').fetchone())\n"
    (repo / ap.OUT).mkdir(exist_ok=True)
    result = ap.run_check(repo, ap.Check("postgres-1", (sys.executable, "-c", code), "", postgres=True))
    log = (repo / ap.OUT / "postgres-1.log").read_text()
    assert result.status == "PASS" and "UTF8" in log, log
    put(repo, "supabase/migrations/0002_bad.sql", "SELECT nope;\n")
    broken = ap.run_check(repo, ap.Check("postgres-1", ("true",), "", postgres=True))
    assert broken.status == "FAIL" and "0002_bad.sql" in broken.detail


def test_without_postgres_the_check_is_not_a_pass(repo, monkeypatch):
    (repo / ap.OUT).mkdir(exist_ok=True)
    monkeypatch.setattr(ap, "postgres_tools", lambda: None)
    assert ap.run_check(repo, ap.Check("postgres-1", ("true",), "", postgres=True)).status == "NOT_RUN"


# ---- a control needs the installed tools, and a change reaches tests that never name it

def test_a_baseline_can_use_the_installed_tools(repo):
    put(repo, ".gitignore", ".amc-pipeline/\n__pycache__/\nnode_modules/\n")
    put(repo, "node_modules/browser/ok", "")
    sh(repo, "git", "add", ".gitignore")
    sh(repo, "git", "commit", "-qm", "ignore tools")
    guard = "import pytest\nTOOL = P.parents[2] / 'node_modules/browser/ok'\n"
    put(repo, TEST, LOADER + guard + "\n\n@pytest.mark.skipif(not TOOL.exists(), reason='no browser')\ndef test_add():\n    assert calc.add(2, 2) == 4\n")
    path = contract(repo, scope=["services/langgraph/*", ".gitignore"])
    _, results, _ = run(repo, path, "--only", "control-add")
    assert results["control-add"]["status"] == "PASS", f"the control could not run: {results['control-add']['detail']}"
    assert (repo / "node_modules/browser/ok").exists(), "removing the baseline removed the installed tools"


def test_a_control_that_skipped_says_why(repo):
    put(repo, TEST, "import pytest\n\n\ndef test_add():\n    pytest.skip('no browser')\n")
    _, results, _ = run(repo, contract(repo), "--only", "control-add")
    assert results["control-add"]["status"] == "BLOCKED"
    assert "no browser" in results["control-add"]["detail"], "the reason for the skip is lost"


RUNNER, WRAPPER, USER = (f"services/langgraph/agency/{n}" for n in ("visual/runner.cjs", "visual/browser.py", "avic/render.py"))
USER_TEST = "services/langgraph/tests/test_avic.py"


def layered(root: Path) -> None:
    """A script, the module that runs it, a module that imports that one, and one test of the last."""
    put(root, RUNNER, "// v1\n")
    put(root, WRAPPER, "RUNNER = 'runner.cjs'\n")
    put(root, USER, "from ..visual.browser import RUNNER\n")
    put(root, USER_TEST, "from services.langgraph.agency.avic import render\n")


@pytest.mark.parametrize("changed", [RUNNER, WRAPPER])
def test_a_change_selects_the_tests_of_the_modules_that_import_it(repo, changed):
    layered(repo)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "layers")
    put(repo, changed, (repo / changed).read_text() + "\n")
    plan, _ = ap.build_plan(repo, ap.git(repo, "rev-parse", "HEAD"), ap.content_tree(repo))
    assert any(USER_TEST in c.argv for c in plan), "a test behind an importing module was not selected"


def test_tests_too_slow_to_add_are_a_named_gap_until_asked_for(repo):
    layered(repo)
    put(repo, ".github/test-timings.json", json.dumps({"files": {USER_TEST: ap.INDIRECT_SECONDS + 1}}))
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "layers")
    base = ap.git(repo, "rev-parse", "HEAD")
    put(repo, WRAPPER, "RUNNER = 'runner.cjs'\nX = 1\n")
    tree = ap.content_tree(repo)
    plan, gaps = ap.build_plan(repo, base, tree)
    assert "indirect-tests" in {g.id for g in gaps} and not any(USER_TEST in c.argv for c in plan)
    plan, gaps = ap.build_plan(repo, base, tree, wide=True)
    assert "indirect-tests" not in {g.id for g in gaps} and any(USER_TEST in c.argv for c in plan)


def test_a_skipped_test_in_an_edited_file_is_never_verified(repo):
    put(repo, TEST, (repo / TEST).read_text() + "\n\nimport pytest\n\n\n@pytest.mark.skip(reason='no sandbox here')\ndef test_real():\n    pass\n")
    code, results, receipt = run(repo, contract(repo, regression={"select": "test_add"}))
    assert (code, receipt["status"]) == (3, "IMPLEMENTED_PARTIALLY_VERIFIED")
    assert "no sandbox here" in results["skipped:test_real"]["detail"]


def test_a_conflict_with_the_target_is_reported_before_the_push(repo, capsys):
    path = contract(repo, base="old", target="master")
    sh(repo, "git", "branch", "old")
    sh(repo, "git", "stash", "-u")
    put(repo, SOURCE, "def add(a, b):\n    return sum([a, b])\n")
    sh(repo, "git", "commit", "-qam", "someone else")
    sh(repo, "git", "checkout", "-q", "-b", "work", "old")
    sh(repo, "git", "stash", "pop")
    ap.main(["plan", "--contract", str(path)], root=repo)
    assert "BLOCKED  merges: conflicts with master" in capsys.readouterr().out  # shown before anything runs
    _, results, _ = run(repo, path)
    assert results["merges"]["status"] == "BLOCKED" and SOURCE in results["merges"]["detail"]
    assert results["control-add"]["status"] == "PASS"  # proven, and still not ready to hand off


def ablation(root: Path, path: Path) -> tuple[int, dict[str, dict]]:
    code = ap.main(["ablate", "--contract", str(path)], root=root)
    return code, {r["id"]: r for r in json.loads((root / ap.OUT / "ablation.json").read_text())["results"]}


def test_an_edit_no_test_notices_is_named_and_the_checkout_is_untouched(repo):
    lines = ["def add(a, b):", "    return a - b", "", "", "def other():", "    return 1", "", "", "", "# end"]
    put(repo, SOURCE, "\n".join(lines) + "\n")
    sh(repo, "git", "commit", "-qm", "wider base", "--", SOURCE)
    edited = "\n".join(lines).replace("a - b", "a + b").replace("return 1", "return 2").replace("# end", "# the end") + "\n"
    put(repo, SOURCE, edited)
    code, results = ablation(repo, contract(repo))
    assert code == 3
    assert "assert 0 == 4" in results[f"ablate:{SOURCE}:1"]["detail"]
    assert results[f"ablate:{SOURCE}:5"]["status"] == "NOT_RUN" and "unproven" in results[f"ablate:{SOURCE}:5"]["detail"]
    assert results[f"ablate:{SOURCE}:9"]["detail"] == "documentation or layout only"
    assert (repo / SOURCE).read_text() == edited
    listed = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True)
    assert len(listed.stdout.splitlines()) == 1


def test_the_report_comes_from_the_receipt_and_refuses_other_content(repo, capsys):
    run(repo, contract(repo, cause="minus for plus", ruled_out="argument order"))
    capsys.readouterr()
    assert ap.main(["compile"], root=repo) == 0
    text = capsys.readouterr().out
    assert "**VERIFIED_COMPLETE**: add adds" in text and "Cause: minus for plus" in text and "| `control-add` | PASS |" in text
    put(repo, SOURCE, "def add(a, b):\n    return b + a\n")
    assert ap.main(["compile"], root=repo) == 3
    assert "VERIFIED_COMPLETE" not in capsys.readouterr().out


def test_the_graph_shows_who_uses_and_tests_a_change(repo, capsys):
    put(repo, "services/langgraph/user.py", "from services.langgraph import calc\n")
    assert ap.main(["graph", "--base", "master"], root=repo) == 0
    shown = capsys.readouterr().out
    assert "imported by  user.py" in shown and "tested by    test_calc.py" in shown


def test_the_graph_lists_the_places_that_still_make_a_call_the_change_took_out(repo, capsys):
    """One caller is fixed. The others, which may have the same fault, are shown with their arguments."""
    use = "from services.langgraph import store\n\n\ndef show(p):\n    return store.read(p), len(p)\n"
    put(repo, "services/langgraph/store.py", "def read(p, limit=200):\n    return p[:limit]\n\n\ndef read_all(p):\n    return p\n")
    for name in ("a", "b"):
        put(repo, f"services/langgraph/{name}.py", use)
    put(repo, "services/langgraph/c.py", "from services.langgraph.store import read as r, read_all\n\nX = r([], limit=1000)\nY = read_all([])\n")
    put(repo, "services/langgraph/other.py", "def read(p):\n    return p\n\n\nZ = read([])\n")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-qm", "base with callers")
    assert ap.main(["graph", "--base", "master"], root=repo) == 0
    assert "still calls" not in capsys.readouterr().out                     # nothing was taken out
    put(repo, "services/langgraph/a.py", use.replace("store.read(p), len(p)", "store.read_all(p)"))
    assert ap.main(["graph", "--base", "master"], root=repo) == 0
    shown = [line.strip() for line in capsys.readouterr().out.splitlines() if "still calls" in line]
    assert shown == ["services/langgraph/b.py:5  still calls store.read(p)",
                     "services/langgraph/c.py:3  still calls r([], limit=1000)"]   # not `other.py`, and not `len`


def test_a_target_cannot_be_a_command_line_option(repo):
    assert ap.main(["run", "--contract", str(contract(repo, target="--output=x"))], root=repo) == 2
    assert not (repo / ap.OUT / "receipt.json").exists()


def test_a_target_that_does_not_exist_is_not_a_clean_merge(repo):
    _, results, _ = run(repo, contract(repo, target="mastre"), "--only", "control-add")
    assert results["merges"]["status"] == "BLOCKED" and "mastre" in results["merges"]["detail"]


def test_a_skip_is_not_hidden_by_a_test_of_the_same_name_in_another_file(repo):
    other = "services/langgraph/tests/test_other.py"
    put(repo, other, "import pytest\n\n\n@pytest.mark.skip(reason='no database')\ndef test_add():\n    pass  # calc\n\n\ndef test_runs():\n    pass\n")
    code, results, _ = run(repo, contract(repo))
    assert code == 3 and "no database" in results["skipped:test_add"]["detail"]


def test_a_lost_report_does_not_hide_a_skip(repo):
    path = contract(repo)
    assert run(repo, path)[0] == 0
    for report in (repo / ap.OUT).glob("backend-*.xml"):
        report.unlink()
    code, results, _ = run(repo, path)
    assert code == 3 and any(name.startswith("skips:backend-") for name in results)


def test_an_old_report_of_a_check_that_did_not_run_counts_for_nothing(repo):
    path = contract(repo)
    run(repo, path)
    put(repo, SOURCE, "def add(a, b):\n    return b + a\n")
    old = repo / ap.OUT / "backend-1.xml"
    old.write_text('<testsuite><testcase classname="services.langgraph.tests.test_calc" name="test_old"><skipped message="old"/></testcase></testsuite>')
    _, results, _ = run(repo, path, "--only", "control-add")
    assert results["backend-1"]["status"] == "NOT_RUN" and "skipped:test_old" not in results
