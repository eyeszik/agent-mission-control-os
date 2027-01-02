"""CI failures in the Repair Center: what a real run says is what a person reads, and nothing more.

The annotations below are copied from failed runs of this repository's own CI (52348912760, 53129007231 and a browser
run). ``Hub`` answers like the GitHub API from them, so no test reaches the network.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from services.langgraph.agency.durable.fsm import RunState
from services.langgraph.agency.engineering import ci_intake, repair
from services.langgraph.persistence import durable_runs
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import as_user, client
from services.langgraph.tests.test_engineering_repair import git, member, project, who, world  # noqa: F401 - fixtures

REPO_ID = 1247927317
EXIT = {"annotation_level": "failure", "title": "", "message": "Process completed with exit code 1."}
FRRE = {"annotation_level": "failure", "title": "test_frre_w1", "message":
        "test_w1_is_inert_no_live_code_references_frre::AssertionError: assert ['services/la...ng/repair.py'] == [] | + ]"
        " @ services/langgraph/tests/test_frre_w1.py:450: AssertionError"}
BROWSER = {"annotation_level": "failure", "title": "playwright | Compile", "message":
           "pending at spec line 66:38. [chromium] › websites.spec.ts:48:1 › Compile, build in the sandbox, and report the real"
           " outcome ── Error: expect(locator).toBeVisible() failed"}
NOISE = {"annotation_level": "warning", "title": "test_frre_w1", "message": "test_only_a_warning::not a failure"}
FILES = {"services/langgraph/tests/test_frre_w1.py", "apps/web/e2e/websites.spec.ts", ".github/workflows/ci.yml"}
SQLITE, SHARD = "Backend (compile + invariants + pytest)", "Backend on PostgreSQL (migrations + pytest) (shard 2/2)"


class Hub:
    """Runs, newest last. Each is ``(number, attempt, conclusion, {job: (failed step, annotations)})``."""

    def __init__(self, *runs, branch="master", head_repo=REPO_ID, repo_id=REPO_ID) -> None:
        self.runs, self.branch, self.head_repo, self.repo_id, self.asked = list(runs), branch, head_repo, repo_id, []

    def __call__(self, path: str):
        self.asked.append(path)
        rest = path.removeprefix("repos/acme/site")
        if not rest:
            return {"id": self.repo_id}
        if "/workflows/" in rest:
            return {"workflow_runs": [self._run(*run[:3]) for run in self.runs]}
        if "/contents/" in rest:
            return {"type": "file"} if rest.split("/contents/")[1].split("?")[0] in FILES else None
        number, attempt = self._position(rest)
        jobs = next(run[3] for run in self.runs if run[:2] == (number, attempt))
        if "/jobs" in rest:
            return {"jobs": [{"id": number * 1000 + attempt * 100 + i, "name": name, "conclusion": "failure",
                              "steps": [{"name": "Set up job", "conclusion": "success"}, {"name": step, "conclusion": "failure"}]}
                             for i, (name, (step, _)) in enumerate(jobs.items())] + [{"id": 1, "name": "Frontend", "conclusion": "success"}]}
        return list(jobs.values())[int(rest.split("/")[2]) % 100][1]

    def _run(self, number: int, attempt: int, conclusion: str) -> dict:
        return {"id": number, "run_number": number, "run_attempt": attempt, "conclusion": conclusion, "head_sha": f"{number:040x}",
                "head_branch": self.branch, "head_repository": {"id": self.head_repo}}

    @staticmethod
    def _position(rest: str) -> tuple[int, int]:
        parts = rest.split("/")
        if "/jobs" in rest:
            return int(parts[3]), int(parts[5])
        return int(parts[2]) // 1000, int(parts[2]) % 1000 // 100


def red(number: int, jobs: dict | None = None, attempt: int = 1):
    return number, attempt, "failure", jobs or {SHARD: ("Run backend tests against PostgreSQL", [NOISE, FRRE, EXIT])}


def green(number: int, attempt: int = 1):
    return number, attempt, "success", {}


@pytest.fixture
def ci(who, world, monkeypatch):  # noqa: F811
    git(world, "remote", "add", "origin", "https://x-access-token:not-a-real-secret@github.com/acme/site.git")
    as_user(monkeypatch, "owner-1", role="owner", tenant=who.tenant_id, projects=project(who))
    return who


def sync(who, *runs, **options) -> dict:  # noqa: F811
    branch = options.pop("branch", "master")
    return ci_intake.sync(who, project(who), branch=branch, read=Hub(*runs, branch=branch, **options))


def items(who) -> list[dict]:  # noqa: F811
    return client.get(f"/projects/{project(who)}/repairs").json()["items"]


def detail(who, item: dict) -> dict:  # noqa: F811
    response = client.get(f"/projects/{project(who)}/repairs/{item['job_id']}")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_failing_test_is_listed_with_its_run_and_says_no_repair_was_tried(ci):
    assert len(sync(ci, red(7))["failing"]) == 1
    (item,) = items(ci)
    assert (item["check_id"], item["stage"], item["source"]) == ("pytest:services/langgraph/tests/test_frre_w1.py", "FAILING_IN_CI", "CI")
    assert item["files"] == []  # nobody has said which file should change
    found = detail(ci, item)
    assert "test_w1_is_inert_no_live_code_references_frre: AssertionError" in found["report"]["message"]["text"]
    assert "only_a_warning" not in found["report"]["message"]["text"]
    assert found["ci"] == {"run_number": 7, "run_url": "https://github.com/acme/site/actions/runs/7", "jobs": [SHARD],
                           "command": "python -m pytest services/langgraph/tests/test_frre_w1.py -q", "first_run_number": 7, "passed_in_run": None}
    assert found["reasons"] == ["CHECK_NEEDS_A_PERSON"] and found["attempts"] == [] and found["approval"] is None
    assert found["may_decide"] == {"approve": False, "reject": False, "reason": None}


def test_a_failing_browser_test_names_its_file_and_command(ci):
    sync(ci, red(7, {"Browser E2E": ("Run browser release smoke", [BROWSER, EXIT])}))
    (item,) = items(ci)
    found = detail(ci, item)
    assert item["check_id"] == "playwright:apps/web/e2e/websites.spec.ts"
    assert "Compile, build in the sandbox, and report the real outcome" in found["report"]["message"]["text"]
    assert found["ci"]["command"] == "pnpm --filter @amc/web exec playwright test e2e/websites.spec.ts"


def test_a_job_that_names_no_test_is_still_listed_with_the_step_that_failed(ci):
    sync(ci, red(7, {SQLITE: ("Verify council constraints are coherent", [EXIT]), SHARD: ("Run tests", [FRRE, EXIT])}))
    unnamed = next(i for i in items(ci) if i["check_id"] == "workflow:.github/workflows/ci.yml")
    text = detail(ci, unnamed)["report"]["message"]["text"]
    assert f"{SQLITE}: failed at “Verify council constraints are coherent”" in text and SHARD not in text
    assert detail(ci, unnamed)["ci"]["command"] is None and len(items(ci)) == 2


def test_a_test_file_that_is_not_in_the_commit_is_not_shown_as_one(ci):
    made_up = {**FRRE, "title": "test_ghp_notarealfile", "message": "test_x::boom"}
    sync(ci, red(7, {SHARD: ("Run tests", [made_up, EXIT])}))
    (item,) = items(ci)
    assert item["check_id"] == "workflow:.github/workflows/ci.yml" and "ghp_" not in json.dumps(item)


def test_the_same_failure_is_one_item_until_ci_passes_and_a_new_one_after(ci):
    first = sync(ci, red(7))["failing"]
    assert sync(ci, red(7))["failing"] == first == sync(ci, red(7), red(8))["failing"]
    assert sync(ci, red(8), green(9))["passing_again"] == first
    (item,) = items(ci)
    found = detail(ci, item)
    assert item["stage"] == "PASSING_AGAIN" and found["ci"]["passed_in_run"] == 9
    assert sync(ci, green(9))["passing_again"] == sync(ci, green(10))["passing_again"] == []  # said once
    again = sync(ci, green(10), red(11))["failing"]
    assert again != first and [i["stage"] for i in items(ci)] == ["FAILING_IN_CI", "PASSING_AGAIN"]


def test_an_open_item_says_what_the_newest_failing_run_says(ci):
    job = "Backend"
    (job_id,) = sync(ci, red(7, {job: ("Verify constraints", [EXIT])}))["failing"]
    assert sync(ci, red(8, {job: ("Compile Python sources", [EXIT])}))["failing"] == [job_id]
    assert sync(ci, red(7, {job: ("Verify constraints", [EXIT])}))["failing"] == [job_id]  # an older answer changes nothing
    (item,) = items(ci)
    found = detail(ci, item)
    assert "Compile Python sources" in found["report"]["message"]["text"] and "Verify constraints" not in found["report"]["message"]["text"]
    assert "Compile Python sources" in item["message"]["text"] and found["report"]["baseline_sha"] == f"{8:040x}"
    assert (found["ci"]["first_run_number"], found["ci"]["run_number"], item["stage"]) == (7, 8, "FAILING_IN_CI")
    assert "CI run 8 failed too" in [step["reason"]["text"] for step in found["history"]]
    sync(ci, green(9))
    assert detail(ci, item)["ci"] == {**found["ci"], "passed_in_run": 9}


def test_old_news_never_reopens_or_closes_anything(ci):
    sync(ci, red(7))
    assert sync(ci, green(6))["passing_again"] == []  # an older pass says nothing about a newer failure
    sync(ci, red(7), green(7, attempt=2))  # the same run passed when it was run again
    assert [i["stage"] for i in items(ci)] == ["PASSING_AGAIN"]
    assert sync(ci, red(7))["failing"] == [] and len(items(ci)) == 1


def test_the_newest_finished_run_decides_and_a_cancelled_one_is_not_a_result(ci):
    sync(ci, green(9), red(7))
    assert items(ci) == []
    cancelled = (9, 1, "cancelled", {})
    assert sync(ci, red(8), cancelled)["run"] == 8


def test_a_run_that_ended_before_any_job_reported_is_still_a_failure(ci):
    sync(ci, (7, 1, "startup_failure", {}))
    (item,) = items(ci)
    assert "before any job reported" in item["message"]["text"]


def test_a_job_that_ran_out_of_time_is_listed(ci):
    hub = Hub(red(7, {SQLITE: ("Run backend tests", [EXIT])}))

    def timed_out(path):
        found = hub(path)
        return {"jobs": [{**job, "conclusion": "timed_out"} for job in found["jobs"] if job["conclusion"] == "failure"]} if "/jobs" in path else found

    ci_intake.sync(ci, project(ci), read=timed_out)
    (item,) = items(ci)
    assert "Run backend tests" in item["message"]["text"]


def test_a_test_that_fails_in_two_jobs_is_said_once_and_names_both(ci):
    sync(ci, red(7, {job: ("Run tests", [FRRE]) for job in (SQLITE, SHARD)}))
    (item,) = items(ci)
    found = detail(ci, item)
    assert found["ci"]["jobs"] == [SQLITE, SHARD] and found["report"]["message"]["text"].count("test_w1_is_inert") == 1


def test_another_branch_neither_closes_nor_joins_an_item(ci):
    sync(ci, red(7))
    assert sync(ci, green(9), branch="remediate/x")["passing_again"] == []
    sync(ci, red(10), branch="remediate/x")
    assert sorted(i["branch"] for i in items(ci) if i["stage"] == "FAILING_IN_CI") == ["master", "remediate/x"]


def test_a_failure_in_ci_is_listed_before_work_in_progress(ci, world):  # noqa: F811
    from services.langgraph.tests.test_repair_view import submit

    sync(ci, red(7))
    submit(ci, world)
    assert [i["stage"] for i in items(ci)] == ["FAILING_IN_CI", "WORKING"]


def test_a_fork_with_the_same_branch_name_is_ignored(ci):
    assert sync(ci, red(7), head_repo=99)["run"] is None and items(ci) == []


def test_a_different_repository_is_refused(ci):
    with pytest.raises(repair.RepairError, match="REPOSITORY_MISMATCH"):
        sync(ci, red(7), repo_id=99)


def test_many_failing_files_are_bounded_and_the_rest_are_counted(ci, monkeypatch):
    names = [f"test_n{i:02}" for i in range(ci_intake.MAX_FILES + 3)]
    monkeypatch.setitem(globals(), "FILES", FILES | {f"services/langgraph/tests/{n}.py" for n in names})
    sync(ci, red(7, {SHARD: ("Run tests", [{**FRRE, "title": n, "message": "test_a::boom"} for n in names])}))
    assert len(items(ci)) == ci_intake.MAX_FILES + 1
    unnamed = next(i for i in items(ci) if i["check_id"].startswith("workflow:"))
    text = detail(ci, unnamed)["report"]["message"]["text"]
    assert "3 more test files failed" in text and "at most 10" in text


def test_an_open_failure_is_listed_before_any_that_pass_again(ci, monkeypatch):
    from services.langgraph.agency.engineering import repair_view

    sync(ci, red(7))
    sync(ci, red(6, {"Browser E2E": ("Run", [BROWSER])}), branch="remediate/x")
    sync(ci, green(9), branch="remediate/x")  # the newest change, but no longer a problem
    monkeypatch.setattr(repair_view, "QUEUE_LIMIT", 1)
    assert [i["stage"] for i in items(ci)] == ["FAILING_IN_CI"]


@pytest.mark.parametrize("change, code", [({"AMC_REPAIR_MODE": "disabled"}, "REPAIR_DISABLED"), ({"AMC_ENV": "production"}, "REPAIR_DISABLED")])
def test_nothing_is_asked_or_stored_where_repairs_are_off(ci, monkeypatch, change, code):
    for name, value in change.items():
        monkeypatch.setenv(name, value)
    hub = Hub(red(7))
    with pytest.raises(repair.RepairError, match=code):
        ci_intake.sync(ci, project(ci), read=hub)
    assert hub.asked == [] and items(ci) == []


def test_a_viewer_or_a_stranger_cannot_import(ci):
    viewer = Principal(ci.user_id, ci.tenant_id, "viewer", ci.allowed_project_ids)
    for someone in (viewer, member()):
        hub = Hub(red(7))
        with pytest.raises(Exception, match="ROLE_MAY_NOT|PROJECT_NOT_FOUND|403|404"):
            ci_intake.sync(someone, project(ci), read=hub)
        assert hub.asked == []


def test_the_list_says_which_branch_even_when_its_name_ends_in_a_long_number(ci):
    branch = "claude/fix-protobuf-420-1797466451"  # a real branch of this repository; the number reads as a phone number
    sync(ci, red(7), branch=branch)
    (item,) = items(ci)
    assert item["branch"] == detail(ci, item)["branch"] == branch


def test_a_long_message_is_kept_and_says_when_only_part_is_shown(ci):
    sync(ci, red(7, {SHARD: ("Run tests", [{**FRRE, "message": "test_x::" + "a" * 880 + "the end"}])}))
    (item,) = items(ci)
    message = detail(ci, item)["report"]["message"]
    assert message["text"].endswith("the end") and message["cut"] is False
    sync(ci, red(8, {SHARD: ("Run tests", [{**FRRE, "message": f"test_{n}::" + "a" * 880} for n in range(6)])}))
    assert detail(ci, item)["report"]["message"]["cut"] is True


def test_a_secret_in_a_failure_message_is_hidden_on_screen(ci):
    token = "ghp_" + "a1B2c3D4" * 4  # not a credential: it only has the shape of one
    sync(ci, red(7, {SHARD: ("Run tests", [{**FRRE, "message": f"test_x::AssertionError: {token}"}])}))
    (item,) = items(ci)
    assert token not in json.dumps([item, detail(ci, item)]) and detail(ci, item)["report"]["message"]["hidden"] is True


def test_an_import_that_stopped_halfway_is_finished_by_the_next(ci, monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr(repair, "run_job", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stopped")))
        with pytest.raises(RuntimeError):
            sync(ci, red(7))
    assert [i["stage"] for i in items(ci)] == ["WORKING"]
    sync(ci, red(7))
    assert [i["stage"] for i in items(ci)] == ["FAILING_IN_CI"]


def test_the_worker_never_runs_or_repairs_a_ci_failure(ci):
    (job_id,) = sync(ci, red(7))["failing"]
    repair.run_once("w1")
    assert durable_runs.get_job(job_id)["state"] == RunState.BLOCKED_ENVIRONMENT.value and durable_runs.list_intents(job_id) == []


def test_the_reader_only_reads_and_never_repeats_the_remote_address(ci, monkeypatch):
    seen = {}

    def run(argv, **options):
        seen.update(argv=argv, env=options["env"])
        return subprocess.CompletedProcess(argv, 1, b"", b"gh: Not Found (HTTP 404)")

    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.setattr(ci_intake.subprocess, "run", run)
    assert ci_intake.github("repos/acme/site/contents/x") is None
    assert seen["argv"] == ["gh", "api", "--method", "GET", "repos/acme/site/contents/x"] and "OPENAI_API_KEY" not in seen["env"]
    monkeypatch.setattr(ci_intake.subprocess, "run", lambda argv, **o: subprocess.CompletedProcess(argv, 1, b"", b"HTTP 401 not-a-real-secret"))
    with pytest.raises(repair.RepairError) as refused:
        ci_intake.github("repos/acme/site")
    assert refused.value.code == "GITHUB_UNAVAILABLE" and "secret" not in str(refused.value)


def test_the_command_prints_what_it_found(ci, monkeypatch, capsys):
    for name, value in {"AMC_AUTH_MODE": "local", "AMC_LOCAL_USER_ID": ci.user_id, "AMC_LOCAL_TENANT_ID": ci.tenant_id,
                        "AMC_LOCAL_PROJECT_IDS": project(ci), "AMC_LOCAL_ROLE": "operator"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(ci_intake, "github", Hub(red(7)))
    assert ci_intake.main(["--project", project(ci)]) == 0
    assert json.loads(capsys.readouterr().out)["run"] == 7
    monkeypatch.setenv("AMC_REPAIR_MODE", "disabled")
    assert ci_intake.main(["--project", project(ci)]) == 1 and "REPAIR_DISABLED" in capsys.readouterr().out


def test_watching_survives_a_failed_pass(ci, monkeypatch, capsys):
    answers, waits = [repair.RepairError("GITHUB_UNAVAILABLE"), {"run": 7}], []

    def once(*_args, **_options):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def wait(seconds):
        waits.append(seconds)
        if not answers:
            raise KeyboardInterrupt

    monkeypatch.setattr(ci_intake, "sync", once)
    monkeypatch.setattr(ci_intake, "cli_principal", lambda: ci)
    monkeypatch.setattr(ci_intake.time, "sleep", wait)
    assert ci_intake.main(["--project", project(ci), "--every", "5"]) == 0
    first, second = capsys.readouterr().out.strip().splitlines()
    assert "GITHUB_UNAVAILABLE" in first and json.loads(second) == {"run": 7} and waits == [60, 60]
