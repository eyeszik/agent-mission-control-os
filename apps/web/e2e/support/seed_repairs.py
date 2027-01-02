"""Real repairs for the browser stack's own database, made by the real controller in a second process.

Usage: ``seed_repairs.py make <project> <scenario>_<tag>...`` prints ``{name: job_id}``; a new tag makes new repairs.
``seed_repairs.py ci <project> <tag> red|green`` reads one CI run from recorded GitHub answers and prints the outcome.
``seed_repairs.py supersede <project> <job_id>`` replaces the proposal waiting for a decision.

The code being repaired is a fixed fixture in a temporary Git repository, and the proposals are fixed too. Where the
host has no isolation, the fixture runs in a plain temporary directory, as in ``test_engineering_repair.py``.
``AMC_DB_PATH`` and ``AMC_EXPORT_ROOT`` must be the ones the backend was started with.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "services" / "langgraph")]
os.environ.update(AMC_ENV="local", AMC_AUTH_MODE="local", AMC_LOCAL_TENANT_ID="tenant_1", AMC_REPAIR_MODE="local")

from services.langgraph.agency.engineering import repair  # noqa: E402
from services.langgraph.agency.intake.release import open_artifact_approval  # noqa: E402
from services.langgraph.security.auth import Principal  # noqa: E402
from services.langgraph.tests import test_engineering_repair as fixed  # noqa: E402

TOKEN = "ghp_" + "a1B2c3D4" * 4  # not a credential: it only has the shape of one
HOSTILE = "<img src=x onerror=\"document.title='owned'\"> AssertionError: -1 != 5"
# What a scenario changes: the proposals offered, and the message reported.
REPLIES = {"blocked": None, "working": None, "failed": (fixed.WRONG, fixed.WRONG)}
MESSAGES = {"hostile": HOSTILE, "secret": f"AssertionError: -1 != 5, token {TOKEN}"}


def reporter(project: str) -> Principal:
    return Principal("e2e-reporter", "tenant_1", "operator", frozenset({project}))


def repository(root: Path, scenarios: list[str]) -> None:
    files = {"calc.py": fixed.CALC, "test_double.py": fixed.TEST_DOUBLE, **{f"test_{name}.py": fixed.TEST_ADD for name in scenarios}}
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    fixed.git(root, "init", "-q")
    fixed.git(root, "add", ".")
    fixed.git(root, "commit", "-qm", "base")


def make(project: str, name: str, root: Path) -> str:
    scenario = name.split("_")[0]
    context = ("calc.py", "test_double.py", f"test_{name}.py")
    report = fixed.report(root, event_id=f"ci-{name}", check_id=f"unittest:test_{name}", context_paths=context,
                          message=MESSAGES.get(scenario, "AssertionError: -1 != 5"))
    job_id = repair.submit_failure(reporter(project), project, report)["job_id"]
    replies = [lambda envelope, diff=diff: fixed.answer(envelope, diff, required_tests=[f"unittest:test_{name}"])
               for diff in REPLIES.get(scenario, (fixed.GOOD,)) or ()]
    if scenario != "working":
        repair.run_once("e2e", proposer=fixed.Fixture(*replies) if replies else None)
    if scenario == "lost":
        found = repair.incident_status(reporter(project), job_id)["result"]["content_hash"]
        next(Path(os.environ["AMC_EXPORT_ROOT"]).rglob(found)).unlink()
    return job_id


def supersede(project: str, job_id: str) -> None:
    who, result = reporter(project), repair.incident_status(reporter(project), job_id)["result"]
    open_artifact_approval(
        who, tenant_id=who.tenant_id, project_id=project, mission_id=job_id, contract_hash="c" * 64,
        artifact_id=result["artifact_id"], version=result["version"] + 1, content_hash="d" * 64, run_pipeline=repair.KIND,
        policy_version=repair.REPAIR_POLICY_VERSION, subject_type="REPAIR_CANDIDATE", reason="A newer proposal.")


def read_ci(project: str, tag: str, colour: str) -> None:
    from services.langgraph.agency.engineering import ci_intake
    from services.langgraph.tests import test_ci_intake as recorded

    name = f"test_ci_{tag}"
    recorded.FILES.add(f"services/langgraph/tests/{name}.py")
    jobs = {recorded.SHARD: ("Run tests", [{**recorded.FRRE, "title": name}]), recorded.SQLITE: ("Compile Python sources", [recorded.EXIT])}
    run = recorded.red(7, jobs) if colour == "red" else recorded.green(8)
    with tempfile.TemporaryDirectory() as tmp:
        fixed.git(Path(tmp), "init", "-q")
        fixed.git(Path(tmp), "remote", "add", "origin", "https://github.com/acme/site")
        os.environ["AMC_REPAIR_REPOSITORY_ROOT"] = tmp
        print(json.dumps(ci_intake.sync(reporter(project), project, branch=f"e2e/{tag}", read=recorded.Hub(run, branch=f"e2e/{tag}"))))


def main(action: str, project: str, *names: str) -> None:
    if action == "supersede":
        return supersede(project, names[0])
    if action == "ci":
        return read_ci(project, *names)
    if not fixed.ISOLATED:
        repair.execute_synthetic_fixture_patch = fixed.unisolated_stand_in
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repository(root, list(names))
        os.environ["AMC_REPAIR_REPOSITORY_ROOT"] = str(root)
        print(json.dumps({name: make(project, name, root) for name in names}))


if __name__ == "__main__":
    for required in ("AMC_DB_PATH", "AMC_EXPORT_ROOT"):
        if not os.environ.get(required):
            raise SystemExit(f"{required} must match the running backend")
    main(*sys.argv[1:])
