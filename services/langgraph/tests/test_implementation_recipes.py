"""A recipe is saved from a verified run and checked again on every use, here and in a second project (AC32, AC33).

Real API, real execution, real package. FICTIONAL content.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.langgraph.agency.operating_framework import execution
from services.langgraph.tests.framework_support import (
    AUTHOR,
    afw,  # noqa: F401 - fixture
    artifact,
    as_user,
    client,
    create_project,
    instantiate,
    key,
    move,
    ok,
    revise,
    task,
    use_tenant,
    verify,
    version,
)
from services.langgraph.tests.test_agency_framework_execution import ABOUT, HOME, SEO_TASK, _active, _execute, _setup

NOTES = {"title": "Check a small site before launch", "problem": "Pages went live with missing descriptions.",
         "use_when": "A site of a few static pages.", "known_failures": "A page without a title hides the others.", "reuse": "ANY_PROJECT"}


@pytest.fixture
def recipes():
    from services.langgraph.agency.operating_framework import recipes as module

    return module


def _save(plan_id: str, task_id: str = SEO_TASK, **notes):
    return client.post(f"/agency-framework/plans/{plan_id}/tasks/{task_id}/recipe", headers=key(),
                       json={"expected_version": version(plan_id, task_id), "notes": {**NOTES, **notes}})


def _listed(project_id: str) -> list[dict]:
    response = client.get("/agency-framework/recipes", params={"project_id": project_id})
    assert response.status_code == 200, f"RECIPES_NOT_AVAILABLE {response.text}"
    return response.json()["items"]


def _run(plan_id: str, inputs: list[str], recipe: str, task_id: str = SEO_TASK):
    return client.post(f"/agency-framework/plans/{plan_id}/tasks/{task_id}/execute", headers=key(),
                       json={"expected_version": version(plan_id, task_id), "input_refs": inputs, "recipe_ref": recipe})


def _verified(monkeypatch) -> tuple[str, str, str]:
    """A project whose site check ran and was verified by a second person."""
    project_id, plan_id = _setup()
    page = artifact(project_id, "home", "app_build_spec", HOME)
    ok(_execute(plan_id, SEO_TASK, [page]))
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    ok(verify(monkeypatch, plan_id, SEO_TASK))
    return project_id, plan_id, page


def _package(monkeypatch, project_id: str) -> bytes:
    as_user(monkeypatch, AUTHOR, "owner")
    response = client.post(f"/projects/{project_id}/workspace/package", json={"scope": "working"}, headers=key())
    assert response.status_code == 200, response.text
    return response.content


def _bring_in(monkeypatch, data: bytes, project_id: str) -> dict:
    as_user(monkeypatch, AUTHOR, "owner")
    url, zipped = f"/projects/{project_id}/workspace/package", {"Content-Type": "application/zip"}
    plan = ok(client.post(f"{url}/inspect", content=data, headers=zipped))
    ok(client.post(f"{url}/import", content=data, params={"plan_hash": plan["plan_hash"]}, headers=zipped), 201)
    as_user(monkeypatch, AUTHOR)
    return _listed(project_id)[0]


def _second_project(monkeypatch, project_id: str, tenant: str | None = None) -> tuple[str, str, dict]:
    data = _package(monkeypatch, project_id)
    if tenant:
        use_tenant(monkeypatch, tenant)
    other, plan_id = _setup()
    return other, plan_id, _bring_in(monkeypatch, data, other)


def test_a_verified_run_becomes_a_recipe_that_names_its_proof(afw, monkeypatch):
    project_id, plan_id, _ = _verified(monkeypatch)
    saved = ok(_save(plan_id), 201)
    assert saved["usable"] and saved["proven_here"] and saved["problems"] == []
    recipe, instance = saved["recipe"], task(plan_id, SEO_TASK)["instance"]
    assert recipe["proof"]["proof_hash"] == instance["verification"]["proof_hash"]
    assert recipe["proof"]["report_ref"] in instance["artifact_refs"]
    assert recipe["method"]["skill"] == "seo_audit" and "not content quality" in recipe["method"]["scope"]
    assert recipe["inputs"][0]["artifact_type"] == "app_build_spec" and recipe["report_passed"] is False
    assert _listed(project_id) == [saved]
    assert "afw-" not in json.dumps(recipe).replace(project_id, "").replace("foundry-afw", ""), "a recipe can leave the project: it names no person"


def test_nothing_unproven_becomes_a_recipe(afw, monkeypatch):
    project_id, plan_id = _setup()
    page = artifact(project_id, "home", "app_build_spec", HOME)
    ok(_execute(plan_id, SEO_TASK, [page]))
    assert _save(plan_id).json()["error"]["code"] == "NOT_VERIFIED"
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    assert _save(plan_id).json()["error"]["code"] == "NOT_VERIFIED"
    assert _listed(project_id) == []


def test_a_task_with_an_attached_file_but_no_run_is_not_a_recipe(afw, monkeypatch):
    project_id, plan_id = _setup()
    page = artifact(project_id, "home", "app_build_spec", HOME)
    ok(client.put(f"/agency-framework/plans/{plan_id}/tasks/{SEO_TASK}/refs", headers=key(), json={
        "expected_version": version(plan_id, SEO_TASK), "evidence_refs": [], "artifact_refs": [page], "decision_refs": []}))
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    ok(verify(monkeypatch, plan_id, SEO_TASK))
    assert _save(plan_id).json()["error"]["code"] == "NOT_EXECUTED"


def test_a_recipe_is_refused_once_its_proof_moves_on_and_returns_after_a_new_verified_run(afw, monkeypatch):
    project_id, plan_id, page = _verified(monkeypatch)
    first = ok(_save(plan_id), 201)
    ok(move(plan_id, SEO_TASK, "ACTIVE"))  # reopened: no longer verified
    assert _listed(project_id)[0]["problems"] == ["PROOF_CHANGED"]
    refused = _run(plan_id, [page], first["ref"])
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "RECIPE_NOT_USABLE"
    revised = revise(project_id, page, HOME.replace("Light for rooms", "Light for every room"))
    stale = _listed(project_id)[0]
    assert stale["problems"] == ["OUT_OF_DATE"] and not stale["proven_here"]
    ok(_execute(plan_id, SEO_TASK, [revised]))
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    ok(verify(monkeypatch, plan_id, SEO_TASK))
    again = ok(_save(plan_id), 201)
    assert again["usable"] and again["artifact_id"] == first["artifact_id"] and again["version"] > first["version"]


def test_a_changed_method_or_an_old_proof_stops_the_recipe(afw, monkeypatch, recipes):
    project_id, plan_id, _ = _verified(monkeypatch)
    ok(_save(plan_id), 201)
    with monkeypatch.context() as patched:
        method = execution.LOCAL_METHODS[SEO_TASK]
        patched.setitem(execution.LOCAL_METHODS, SEO_TASK, execution.LocalMethod(method.skill_id, single_input=False, scope="something else"))
        assert _listed(project_id)[0]["problems"] == ["METHOD_CHANGED"]

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(timezone.utc) + timedelta(days=recipes.DEFAULT_FRESHNESS_DAYS + 1)

    monkeypatch.setattr(recipes, "datetime", Later)
    assert _listed(project_id)[0]["problems"] == ["TOO_OLD"]


@pytest.mark.parametrize("tenant", [None, "tenant-recipes-elsewhere"])
def test_a_second_project_reuses_the_recipe_and_proves_it_again(afw, monkeypatch, tenant):
    project_id, plan_id, _ = _verified(monkeypatch)
    ok(_save(plan_id), 201)
    other, other_plan, arrived = _second_project(monkeypatch, project_id, tenant)
    assert arrived["from_package"] and arrived["usable"] and not arrived["proven_here"]
    pages = [artifact(other, "home", "app_build_spec", HOME), artifact(other, "about", "app_build_spec", ABOUT)]
    out = ok(_run(other_plan, pages, arrived["ref"]))
    used = out["execution"]["recipe"]
    assert used["source_project_id"] == project_id and used["proven_here"] is False
    assert used["differences"] == [{"what": "inputs", "recipe": "1 × app build spec", "here": "2 × app build spec"}]
    assert out["task"]["state"] == "ACTIVE", "using a recipe verifies nothing"
    ok(move(other_plan, SEO_TASK, "IN_REVIEW"))
    ok(verify(monkeypatch, other_plan, SEO_TASK))
    own = ok(_save(other_plan), 201)
    assert own["proven_here"] and own["recipe"]["proof"]["project_id"] == other


def test_a_recipe_kept_to_its_project_or_out_of_date_there_is_not_used_elsewhere(afw, monkeypatch):
    project_id, plan_id, page = _verified(monkeypatch)
    ok(_save(plan_id, reuse="THIS_PROJECT"), 201)
    other, other_plan, arrived = _second_project(monkeypatch, project_id)
    assert arrived["problems"] == ["NOT_SHARED"]
    ok(_save(plan_id), 201)
    revise(project_id, page, HOME.replace("Light", "Lamps"))
    _, plan_there, late = _second_project(monkeypatch, project_id)
    assert late["problems"] == ["SENDER_WARNING"]
    mine = artifact(other, "home", "app_build_spec", HOME)
    assert _run(other_plan, [mine], arrived["ref"]).json()["error"]["code"] == "RECIPE_NOT_USABLE"
    assert task(other_plan, SEO_TASK)["instance"]["artifact_refs"] == []


def test_an_edited_or_hand_written_recipe_is_refused(afw, monkeypatch):
    project_id, plan_id, _ = _verified(monkeypatch)
    saved = ok(_save(plan_id), 201)
    body = json.dumps({**saved["recipe"], "report_passed": True})
    other, _, arrived = _second_project(monkeypatch, project_id)
    revise(other, arrived["ref"], body)
    assert _listed(other)[0]["problems"] == ["FILE_CHANGED"]
    revise(project_id, saved["ref"], body)
    assert _listed(project_id)[0]["problems"] == ["PROOF_CHANGED"]
    revise(project_id, f"artifact:{saved['artifact_id']}@v2", "{}")
    assert _listed(project_id)[0] | {"ref": ""} == {
        "ref": "", "artifact_id": saved["artifact_id"], "version": 3, "proven_here": False, "from_package": False, "usable": False,
        "problems": ["UNREADABLE"], "recipe": None}


def test_a_recipe_is_only_for_its_own_task_version_and_project(afw, monkeypatch):
    project_id, plan_id, page = _verified(monkeypatch)
    saved = ok(_save(plan_id), 201)
    _active(plan_id, "AGM-11-002")
    assert _run(plan_id, [page], saved["ref"], "AGM-11-002").json()["error"]["code"] == "RECIPE_FOR_OTHER_TASK"
    assert _run(plan_id, [page], saved["ref"].replace("@v1", "@v9"), "AGM-11-002").json()["error"]["code"] == "RECIPE_CHANGED"
    assert _run(plan_id, [page], page, "AGM-11-002").json()["error"]["code"] == "RECIPE_NOT_FOUND"
    other, other_plan = _setup()
    mine = artifact(other, "home", "app_build_spec", HOME)
    assert _run(other_plan, [mine], saved["ref"]).json()["error"]["code"] == "RECIPE_NOT_FOUND"


def test_viewers_other_tenants_stale_clicks_and_secrets_are_refused(afw, monkeypatch):
    project_id, plan_id, _ = _verified(monkeypatch)
    url, now = f"/agency-framework/plans/{plan_id}/tasks/{SEO_TASK}/recipe", version(plan_id, SEO_TASK)
    stale = client.post(url, headers=key(), json={"expected_version": now - 1, "notes": NOTES})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_VERSION"
    leaked = _save(plan_id, problem="Sign in with ghp_" + "a1" * 18)
    assert leaked.status_code == 422 and leaked.json()["error"]["code"] == "SECRET_SUSPECTED"
    as_user(monkeypatch, "afw-viewer", "viewer")
    assert client.post(url, headers=key(), json={"expected_version": now, "notes": NOTES}).status_code == 403
    as_user(monkeypatch, AUTHOR, tenant="tenant-someone-else")
    assert client.post(url, headers=key(), json={"expected_version": now, "notes": NOTES}).status_code == 404
    leak = client.get("/agency-framework/recipes", params={"project_id": project_id})
    assert leak.status_code == 404 or leak.json() == {"items": []}
    as_user(monkeypatch, AUTHOR, projects="some-other-project")
    assert client.get("/agency-framework/recipes", params={"project_id": project_id}).status_code == 404


def test_the_recipe_travels_as_an_ordinary_file_of_the_package(afw, monkeypatch, recipes):
    project_id, plan_id, _ = _verified(monkeypatch)
    ok(_save(plan_id), 201)
    with zipfile.ZipFile(io.BytesIO(_package(monkeypatch, project_id))) as archive:
        files = json.loads(archive.read("package-manifest.json"))["files"]
        entry = next(f for f in files if f["subtype"] == recipes.SUBTYPE)
        assert json.loads(archive.read(entry["path"]))["notes"]["title"] == NOTES["title"]


def test_the_app_words_every_problem_the_server_can_report(recipes):
    source = (Path(__file__).resolve().parents[3] / "apps/web/lib/framework/recipes.ts").read_text(encoding="utf-8")
    for code, text in recipes.PROBLEMS.items():
        assert f'{code}: "{text}"' in source, code
