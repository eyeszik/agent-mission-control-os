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
