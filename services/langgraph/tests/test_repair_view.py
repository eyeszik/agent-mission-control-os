"""The repairs API over real repairs: what a person is shown, and that a decision reaches the right record.

The repairs come from the real controller (see ``test_engineering_repair.py`` for the sandbox stand-in), and every
decision goes through the real ``/approvals/{id}/decide`` route as a second person. The recorded fixture is parsed by
the Zod twin in ``packages/shared/tests/repairs.test.ts`` (regenerate with AMC_REGENERATE_FIXTURES=1).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

import pytest

from services.langgraph.agency.engineering import ci_intake, repair, repair_view
from services.langgraph.agency.intake.release import open_artifact_approval
from services.langgraph.persistence import durable_runs
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests.test_ci_intake import Hub, red
from services.langgraph.tests.test_engineering_repair import (  # noqa: F401 - `who` and `world` are fixtures
    GOOD,
    WRONG,
    Fixture,
    git,
    project,
    report,
    who,
    world,
)

FIXTURE = Path(__file__).resolve().parents[3] / "packages/shared/tests/fixtures/repairs.json"


@pytest.fixture
def owner(who, monkeypatch):  # noqa: F811
    """A second person: the one who submitted a repair may not approve it."""
    as_user(monkeypatch, "owner-1", role="owner", tenant=who.tenant_id, projects=project(who))
    return who


def submit(who, world, check="unittest:test_add", **changes) -> str:  # noqa: F811
    return repair.submit_failure(who, project(who), report(world, check_id=check, **changes))["job_id"]


def proposed(who, world, **changes) -> str:  # noqa: F811
    job_id = submit(who, world, **changes)
    (outcome,) = repair.run_once("w1", proposer=Fixture(GOOD))
    assert outcome["outcome"] == "COMMITTED", outcome
    return job_id


def queue(who) -> dict:  # noqa: F811
    response = client.get(f"/projects/{project(who)}/repairs")
    assert response.status_code == 200, response.text
    return response.json()


def detail(who, job_id: str) -> dict:  # noqa: F811
    response = client.get(f"/projects/{project(who)}/repairs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def decide(approval_id: str, decision: str, key: dict | None = None):
    return client.post(f"/approvals/{approval_id}/decide", json={"decision": decision}, headers=key or headers())


def test_a_waiting_repair_shows_the_evidence_its_approval_is_bound_to(world, owner):  # noqa: F811
    job_id = proposed(owner, world)
    (item,) = queue(owner)["items"]
    assert (item["job_id"], item["stage"], item["check_id"]) == (job_id, "DECISION_NEEDED", "unittest:test_add")
    assert "patch" not in json.dumps(item)  # the queue never carries the evidence itself
    found = detail(owner, job_id)
    evidence, approval = found["evidence"], found["approval"]
    assert evidence["state"] == "VERIFIED" and evidence["proposal"]["patch"] == {"text": GOOD, "hidden": False, "cut": False}
    assert (evidence["content_hash"], str(evidence["version"])) == (approval["content_hash"], approval["artifact_version"])
    assert evidence["validation"]["before"] == {"unittest:test_add": "FAIL"}
    assert evidence["validation"]["after"] == {"unittest:test_add": "PASS", "unittest:test_double": "PASS"}
    assert found["may_decide"] == {"approve": True, "reject": True, "reason": None}
    assert found["attempts"][0]["hypothesis"]["text"] == "add subtracts" and found["delivered"] is False


@pytest.mark.parametrize("decision, stage", [("approve", "APPROVED"), ("reject", "REJECTED")])
def test_a_decision_is_read_back_and_is_not_execution(world, owner, decision, stage):  # noqa: F811
    job_id = proposed(owner, world)
    before = (world / "calc.py").read_text()
    assert decide(detail(owner, job_id)["approval"]["approval_id"], decision).status_code == 200
    found = detail(owner, job_id)
    assert (found["stage"], found["approval"]["decision"], found["approval"]["reviewer"]) == (stage, decision, "owner-1")
    assert found["acknowledged"] is False and found["delivered"] is False
    repair.run_once("w1")
    settled = detail(owner, job_id)
    assert settled["stage"] == stage and settled["acknowledged"] is True and settled["delivered"] is False
    assert (world / "calc.py").read_text() == before and queue(owner)["items"][0]["stage"] == stage


def test_a_repeated_or_opposite_decision_changes_nothing(world, owner):  # noqa: F811
    job_id, key = proposed(owner, world), headers()
    approval_id = detail(owner, job_id)["approval"]["approval_id"]
    first = decide(approval_id, "reject", key)
    assert decide(approval_id, "reject", key).json() == first.json()
    assert decide(approval_id, "approve").status_code == 409
    assert detail(owner, job_id)["stage"] == "REJECTED"


def test_a_superseded_proposal_cannot_be_approved(world, owner):  # noqa: F811
    job_id = proposed(owner, world)
    seen = detail(owner, job_id)
    open_artifact_approval(
        owner, tenant_id=owner.tenant_id, project_id=project(owner), mission_id=job_id, contract_hash="c" * 64,
        artifact_id=seen["artifact_id"], version=2, content_hash="d" * 64, run_pipeline=repair.KIND,
        policy_version=repair.REPAIR_POLICY_VERSION, subject_type="REPAIR_CANDIDATE", reason="A newer proposal.")
    now = detail(owner, job_id)
    assert now["stage"] == "SUPERSEDED" and now["approval"]["stale_reason"] and now["may_decide"]["approve"] is False
    assert decide(seen["approval"]["approval_id"], "approve").status_code == 409


def test_the_submitter_and_a_role_without_authority_are_told_why(world, owner, monkeypatch):  # noqa: F811
    job_id = proposed(owner, world)
    as_user(monkeypatch, owner.user_id, role="owner", tenant=owner.tenant_id, projects=project(owner))
    mine = detail(owner, job_id)
    assert mine["may_decide"]["approve"] is False and "cannot approve" in mine["may_decide"]["reason"]
    assert decide(mine["approval"]["approval_id"], "approve").status_code == 403
    as_user(monkeypatch, "someone", role="operator", tenant=owner.tenant_id, projects=project(owner))
    viewer = detail(owner, job_id)
    assert (viewer["may_decide"]["approve"], viewer["may_decide"]["reject"]) == (False, False)
    assert decide(viewer["approval"]["approval_id"], "reject").status_code == 403


def test_other_tenants_and_projects_see_nothing(world, owner, monkeypatch):  # noqa: F811
    job_id, here = proposed(owner, world), project(owner)
    as_user(monkeypatch, "x", role="owner", tenant="tenant-other", projects="*")
    assert client.get(f"/projects/{here}/repairs").status_code == 403
    assert client.get(f"/projects/{here}/repairs/{job_id}").status_code == 403
    as_user(monkeypatch, "x", role="owner", tenant=owner.tenant_id, projects="another-project")
    assert client.get(f"/projects/{here}/repairs/{job_id}").status_code == 403
    as_user(monkeypatch, "x", role="owner", tenant=owner.tenant_id, projects="*")
    assert client.get(f"/projects/{here}/repairs/rep-missing").status_code == 404
    assert client.get(f"/projects/not-a-project/repairs/{job_id}").status_code == 404


@pytest.mark.parametrize("damage, state", [("delete", "UNAVAILABLE"), ("change", "UNAVAILABLE"), ("rebind", "MISMATCH")])
def test_evidence_that_is_not_the_approved_evidence_is_never_shown(world, owner, damage, state, monkeypatch):  # noqa: F811
    job_id = proposed(owner, world)
    content_hash = detail(owner, job_id)["evidence"]["content_hash"]
    (stored,) = Path(os.environ["AMC_EXPORT_ROOT"]).rglob(content_hash)
    if damage == "delete":
        stored.unlink()
    elif damage == "change":
        stored.write_bytes(stored.read_bytes() + b" ")
    else:
        real = repair_view.get_approval
        monkeypatch.setattr(repair_view, "get_approval", lambda ref: {**real(ref), "subject_hash": "e" * 64})
    evidence = detail(owner, job_id)["evidence"]
    assert evidence["state"] == state and evidence["proposal"] is None and evidence["validation"] is None


def test_evidence_is_read_from_the_root_every_project_file_uses(world, owner, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.delenv("AMC_EXPORT_ROOT")
    monkeypatch.setattr("services.langgraph.agency.exporter.resolve_export_root", lambda: tmp_path / "default")
    job_id = proposed(owner, world)
    assert detail(owner, job_id)["evidence"]["state"] == "VERIFIED"
    assert list((tmp_path / "default").rglob(detail(owner, job_id)["evidence"]["content_hash"]))


def test_a_repair_that_stopped_says_why_and_offers_no_decision(world, owner):  # noqa: F811
    blocked = submit(owner, world)
    repair.run_once("w1")
    found = detail(owner, blocked)
    assert found["stage"] == "BLOCKED" and "NO_AUTHORIZED_PROPOSER" in found["reasons"]
    assert found["approval"] is None and found["evidence"]["state"] == "NOT_PRODUCED"
    assert found["may_decide"] == {"approve": False, "reject": False, "reason": None}


def test_failed_attempts_stay_visible(world, owner):  # noqa: F811
    job_id = submit(owner, world)
    repair.run_once("w1", proposer=Fixture(WRONG, WRONG))
    found = detail(owner, job_id)
    assert found["stage"] == "NO_REPAIR" and [a["status"] for a in found["attempts"]] == ["CHECKS_FAILED", "PATCH_REJECTED"]
    assert found["attempts_allowed"] == 2 and "FAIL" in found["attempts"][0]["output"]["text"]


def test_the_queue_puts_decisions_first_and_counts_everything(world, owner, monkeypatch):  # noqa: F811
    waiting = proposed(owner, world)
    newer = submit(owner, world, check="unittest:test_double", regression_checks=())
    assert [(i["job_id"], i["stage"]) for i in queue(owner)["items"]] == [(waiting, "DECISION_NEEDED"), (newer, "WORKING")]
    monkeypatch.setattr(repair_view, "QUEUE_LIMIT", 1)
    short = queue(owner)
    assert [i["job_id"] for i in short["items"]] == [waiting] and short["total"] == 2


def test_sensitive_text_is_hidden_and_marked(world, owner):  # noqa: F811
    token = "ghp_" + "a1B2c3D4" * 4
    job_id = submit(owner, world, message=f"boom {token}")
    for text in (queue(owner)["items"][0]["message"], detail(owner, job_id)["report"]["message"]):
        assert token not in text["text"] and text["hidden"] is True


def test_sensitive_text_is_hidden_wherever_a_report_or_an_answer_can_put_it(world, owner):  # noqa: F811
    token = "ghp_" + "a1B2c3D4" * 4
    job_id = submit(owner, world, event_id=f"ci-{token}", message=token)
    repair.run_once("w1", proposer=Fixture(lambda envelope: json.dumps({token: 1}), lambda envelope: token))
    job = durable_runs.get_job(job_id)
    with transaction(write=True) as db:  # what a refusal that quotes the answer would leave behind
        db.execute(f"UPDATE {table('durable_jobs')} SET last_reasons = ? WHERE job_id = ?", (json.dumps([*job["last_reasons"], token]), job_id))
    found = detail(owner, job_id)
    assert found["attempts"] and token not in json.dumps(found)


def test_a_patch_is_shown_exactly_unless_something_in_it_is_hidden():
    source = '+    return "a\\n"\n'  # an escape the redactor would turn into a line break
    assert repair_view.shown(source).model_dump() == {"text": source, "hidden": False, "cut": False}
    assert repair_view.shown("x" * 5, 3).model_dump() == {"text": "xxx", "hidden": False, "cut": True}


@pytest.mark.parametrize("state, approval, stage", [
    ("DORMANT", None, "UNCONFIRMED"), ("WAITING_APPROVAL", None, "UNCONFIRMED"),
    ("DORMANT", {"status": "pending", "decision": None}, "UNCONFIRMED"),
    ("WAITING_APPROVAL", {"status": "resolved", "decision": None}, "UNCONFIRMED"),
    ("RECONCILING", None, "WORKING"), ("INCONCLUSIVE", None, "NO_REPAIR"), ("PAUSED", None, "STOPPED")])
def test_a_state_the_records_do_not_explain_is_never_guessed(state, approval, stage):
    assert repair_view.stage_of({"state": state}, approval) == stage


def test_reads_work_while_repairs_are_switched_off(world, owner, monkeypatch):  # noqa: F811
    job_id = proposed(owner, world)
    monkeypatch.setenv("AMC_REPAIR_MODE", "disabled")
    assert queue(owner)["mode"] == "disabled" and detail(owner, job_id)["stage"] == "DECISION_NEEDED"


def _scrubbed(value: dict, who) -> dict:  # noqa: F811
    text = json.dumps(value, sort_keys=True).replace(project(who), "project-1").replace(who.user_id, "operator-1")
    for pattern, stand_in in ((r"rep-[0-9a-f]{48}", "rep-" + "0" * 48), (r"\b[0-9a-f]{64}\b", "0" * 64), (r"\b[0-9a-f]{40}\b", "0" * 40),
                              (r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[0-9a-f]{4}-[0-9a-f]{12}", "00000000-0000-4000-8000-000000000000"),
                              (r'"artifact_id": "[^"]+"', '"artifact_id": "art-1"'), (r"Ran (\d) tests? in [0-9.]+s", r"Ran \1 test in 0.000s"),
                              (r"20\d\d-\d\d-\d\dT[0-9:.]+(Z|\+00:00)", "2027-01-01T00:00:00Z"), (r"/tmp/[^\\\" ]+/", "/tmp/x/")):
        text = re.sub(pattern, stand_in, text)
    return json.loads(text)


def test_recorded_fixture_matches_live_responses(world, owner):  # noqa: F811
    job_id = proposed(owner, world)
    live = {"waiting": detail(owner, job_id), "queue": queue(owner)}
    decide(live["waiting"]["approval"]["approval_id"], "approve")
    live["approved"] = detail(owner, job_id)
    blocked = submit(owner, world, check="unittest:test_double", regression_checks=())
    repair.run_once("w1")
    live["stopped"] = detail(owner, blocked)
    git(world, "remote", "add", "origin", "https://github.com/acme/site")
    (failing,) = ci_intake.sync(owner, project(owner), read=Hub(red(7)))["failing"]
    live["failing_in_ci"] = detail(owner, failing)
    for name in ("waiting", "approved"):  # wording and timing of the host's unittest run are not part of the contract
        live[name]["attempts"][0]["output"]["text"] = "ok"
    scrubbed = _scrubbed(live, owner)
    if os.environ.get("AMC_REGENERATE_FIXTURES") == "1":
        FIXTURE.write_text(json.dumps(scrubbed, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert scrubbed == json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_a_link_by_evidence_file_opens_a_repair_the_list_has_no_room_for(world, owner, monkeypatch):  # noqa: F811
    job_id = proposed(owner, world)
    artifact_id = detail(owner, job_id)["artifact_id"]
    monkeypatch.setattr(repair_view, "QUEUE_LIMIT", 0)
    assert (queue(owner)["items"], queue(owner)["total"]) == ([], 1)
    assert detail(owner, artifact_id)["job_id"] == job_id
    for unknown in (artifact_id[:-1] + ("0" if artifact_id[-1] != "0" else "1"), "art-other" + artifact_id[artifact_id.index("-foundry-"):]):
        assert client.get(f"/projects/{project(owner)}/repairs/{unknown}").status_code == 404
    as_user(monkeypatch, "stranger", role="owner", tenant="other-tenant", projects=project(owner))
    assert client.get(f"/projects/{project(owner)}/repairs/{artifact_id}").status_code in (403, 404)


def test_evidence_written_before_the_shared_root_is_still_read_and_still_checked(world, owner, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("AMC_EXPORT_ROOT", str(tmp_path / "amc_artifacts"))
    job_id = proposed(owner, world)
    monkeypatch.delenv("AMC_EXPORT_ROOT")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "elsewhere"))
    monkeypatch.setattr(repair, "EARLIER_EVIDENCE_ROOT", tmp_path / "amc_artifacts", raising=False)
    found = detail(owner, job_id)["evidence"]
    assert found["state"] == "VERIFIED" and found["proposal"]["patch"]["text"] == GOOD
    (stored,) = (tmp_path / "amc_artifacts").rglob(found["content_hash"])
    stored.write_bytes(stored.read_bytes() + b" ")
    assert detail(owner, job_id)["evidence"]["state"] == "UNAVAILABLE"
