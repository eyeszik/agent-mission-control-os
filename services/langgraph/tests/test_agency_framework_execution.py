"""UALO A04: a framework task is executed by its qualified local method and the stored output feeds verification."""

from __future__ import annotations

import json

from services.langgraph.agency.operating_framework import execution
from services.langgraph.agency.operating_framework.execution import LocalMethod
from services.langgraph.tests.framework_support import (
    afw,  # noqa: F401 - fixture
    apply,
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
    verify,
    version,
)

SEO_TASK = "AGM-11-004"
A11Y_TASK = "AGM-11-010"

HOME = ("<!doctype html><html lang='en'><head><title>Fictional Lighting Co - Home</title>"
        "<meta name='viewport' content='width=device-width'>"
        "<meta name='description' content='Architectural lighting for fictional studios, described for a test fixture only.'>"
        "<link rel='canonical' href='/home'></head><body><h1>Light for rooms</h1>"
        "<a href='/about'>About</a><a href='/missing'>Gone</a><img src='a.png' alt='Lamp'></body></html>")
ABOUT = ("<!doctype html><html lang='en'><head><title>About Fictional Lighting Co</title>"
         "<meta name='viewport' content='width=device-width'></head><body><h1>About</h1><img src='b.png'></body></html>")


def _active(plan_id: str, task_id: str) -> None:
    apply(plan_id, [(task_id, "REQUIRED", "site audit")])
    ok(move(plan_id, task_id, "READY"))
    ok(move(plan_id, task_id, "ACTIVE"))


def _execute(plan_id: str, task_id: str, inputs: list[str]):
    return client.post(f"/agency-framework/plans/{plan_id}/tasks/{task_id}/execute",
                       json={"expected_version": version(plan_id, task_id), "input_refs": inputs}, headers=key())


def _setup(task_id: str = SEO_TASK) -> tuple[str, str]:
    project_id = create_project()
    plan_id = instantiate(project_id)["plan"]["plan_id"]
    _active(plan_id, task_id)
    return project_id, plan_id


def _report(project_id: str, ref: str) -> dict:
    artifact_id = ref.removeprefix("artifact:").rpartition("@v")[0]
    response = client.get(f"/foundry/projects/{project_id}/artifacts/{artifact_id}/content")
    assert response.status_code == 200, response.text
    return json.loads(response.content)


def _foundry_count(project_id: str) -> int:
    return len(ok(client.get(f"/foundry/projects/{project_id}/artifacts"))["artifacts"])


def test_a_qualified_task_runs_its_local_method_and_the_stored_report_passes_a_second_persons_verify(afw, monkeypatch):
    project_id, plan_id = _setup()
    home = artifact(project_id, "home", "app_build_spec", HOME)
    about = artifact(project_id, "about", "app_build_spec", ABOUT)
    out = ok(_execute(plan_id, SEO_TASK, [home, about]))
    receipt = out["execution"]
    assert receipt["skill"] == "seo_audit" and receipt["role"] == "brand_safety_reviewer"
    assert all(v["passed"] for v in receipt["validators"]) and receipt["report_passed"] is False
    assert out["task"]["state"] == "ACTIVE" and out["task"]["artifact_refs"] == [receipt["output_ref"]]
    report = _report(project_id, receipt["output_ref"])
    rules = {(f["page"], f["rule"]) for f in report["findings"]}
    assert ("/home", "broken-internal-link") in rules and ("/about", "img-alt") in rules
    assert report["search_demand"]["status"] == "GAP_NO_SEARCH_PROVIDER"
    head = next(a for a in ok(client.get(f"/foundry/projects/{project_id}/artifacts"))["artifacts"]
                if receipt["output_ref"].startswith(f"artifact:{a['artifact_id']}@"))
    assert head["artifact_type"] == "qa_report"
    events = ok(client.get(f"/agency-framework/plans/{plan_id}/audit"))["events"]
    assert any((e.get("payload") or {}).get("kind") == "agency_framework.executed" for e in events)
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    assert verify(monkeypatch, plan_id, SEO_TASK, user="afw-author").status_code == 403
    assert ok(verify(monkeypatch, plan_id, SEO_TASK))["state"] == "VERIFIED"


def test_registration_is_not_qualification_and_refusals_store_nothing(afw):
    project_id = create_project()
    plan_id = instantiate(project_id)["plan"]["plan_id"]
    page = artifact(project_id, "home", "app_build_spec", HOME)
    for task_id, code in (("AGM-01-001", "NOT_LOCALLY_EXECUTABLE"), ("AGM-11-003", "NO_QUALIFIED_METHOD"),
                          ("AGM-24-001", "NO_QUALIFIED_METHOD")):
        _active(plan_id, task_id)
        response = _execute(plan_id, task_id, [page])
        assert response.status_code == 422 and response.json()["error"]["code"] == code, response.text
        assert task(plan_id, task_id)["instance"]["artifact_refs"] == []
    assert _foundry_count(project_id) == 0


def test_inputs_must_be_current_readable_artifacts_of_this_project(afw):
    project_id, plan_id = _setup()
    other = artifact(create_project(), "home", "app_build_spec", HOME)
    page = artifact(project_id, "home", "app_build_spec", HOME)
    revise(project_id, page, HOME.replace("Home", "Start"))
    for inputs in ([other], [page]):
        response = _execute(plan_id, SEO_TASK, inputs)
        assert response.status_code == 422 and response.json()["error"]["code"] == "INPUT_REJECTED", response.text
    assert _foundry_count(project_id) == 0 and task(plan_id, SEO_TASK)["instance"]["artifact_refs"] == []


def test_only_an_active_task_runs_and_a_viewer_cannot_execute(afw, monkeypatch):
    project_id = create_project()
    plan_id = instantiate(project_id)["plan"]["plan_id"]
    page = artifact(project_id, "home", "app_build_spec", HOME)
    apply(plan_id, [(SEO_TASK, "REQUIRED", "site audit")])
    response = _execute(plan_id, SEO_TASK, [page])
    assert response.status_code == 409 and response.json()["error"]["code"] == "TASK_NOT_ACTIVE"
    ok(move(plan_id, SEO_TASK, "READY"))
    ok(move(plan_id, SEO_TASK, "ACTIVE"))
    as_user(monkeypatch, "afw-viewer", "viewer")
    response = _execute(plan_id, SEO_TASK, [page])
    assert response.status_code == 403 and response.json()["error"]["code"] == "EXECUTOR_ROLE_REQUIRED"
    as_user(monkeypatch, "afw-author")
    assert _foundry_count(project_id) == 0


def test_rerun_reuses_unchanged_output_and_revised_input_revises_the_same_report(afw):
    project_id, plan_id = _setup(A11Y_TASK)
    page = artifact(project_id, "about", "app_build_spec", ABOUT)
    assert _execute(plan_id, A11Y_TASK, [page, artifact(project_id, "home", "app_build_spec", HOME)]).json()["error"]["code"] \
        == "ONE_INPUT_REQUIRED"
    first = ok(_execute(plan_id, A11Y_TASK, [page]))["execution"]
    again = ok(_execute(plan_id, A11Y_TASK, [page]))
    assert again["execution"]["store_action"] == "reused_unchanged"
    assert again["task"]["artifact_refs"] == [first["output_ref"]]
    revised = revise(project_id, page, ABOUT.replace("<img src='b.png'>", "<img src='b.png' alt='Desk lamp'>"))
    third = ok(_execute(plan_id, A11Y_TASK, [revised]))
    assert third["execution"]["store_action"] == "revised"
    assert third["task"]["artifact_refs"] == [third["execution"]["output_ref"]] != [first["output_ref"]]
    assert not any(f["rule"] == "img-alt" for f in _report(project_id, third["execution"]["output_ref"])["findings"])


def test_a_role_without_the_capability_or_a_failing_handler_changes_nothing(afw, monkeypatch):
    project_id, plan_id = _setup()
    page = artifact(project_id, "home", "app_build_spec", HOME)
    monkeypatch.setitem(execution.LOCAL_METHODS, SEO_TASK, LocalMethod("brand_logo_svg", single_input=True, scope="test"))
    response = _execute(plan_id, SEO_TASK, [page])
    assert response.status_code == 403 and response.json()["error"]["code"] == "ROLE_LACKS_CAPABILITY"
    monkeypatch.setitem(execution.LOCAL_METHODS, SEO_TASK, LocalMethod("seo_audit", single_input=True, scope="test"))
    response = _execute(plan_id, SEO_TASK, [page])
    assert response.status_code == 422 and response.json()["error"]["code"] == "EXECUTION_FAILED"
    assert _foundry_count(project_id) == 0 and task(plan_id, SEO_TASK)["instance"]["artifact_refs"] == []


def test_every_qualified_task_maps_to_a_registered_skill_its_module_role_may_run():
    from services.langgraph.agency.execution_fabric.skills import FABRIC_SKILLS
    from services.langgraph.agency.kernel.roles import get_role
    from services.langgraph.agency.operating_framework import service
    from services.langgraph.agency.operating_framework.bindings import binding

    assert sorted(execution.LOCAL_METHODS) == ["AGM-11-001", "AGM-11-002", "AGM-11-004", "AGM-11-005", "AGM-11-006",
                                               "AGM-11-010"]
    for task_id, method in execution.LOCAL_METHODS.items():
        bound = binding(service._catalog().task(task_id).module_id)
        spec = FABRIC_SKILLS[method.skill_id]
        assert bound.capability == "LOCAL_AVAILABLE" and spec.skill.provider_requirement is None
        assert spec.skill.capability in get_role(bound.n3_role).capabilities
        assert spec.skill.validator_ids and method.scope.count(" not ") + method.scope.count("; not") >= 1


def test_indexability_task_reads_a_robots_txt_input_and_never_claims_index_coverage(afw):
    project_id, plan_id = _setup("AGM-11-001")
    home = artifact(project_id, "home", "app_build_spec", HOME)
    hidden = artifact(project_id, "about", "app_build_spec", ABOUT.replace("<head>", "<head><meta name='robots' content='noindex'>"))
    robots = artifact(project_id, "robots.txt", "app_build_spec", "User-agent: *\nDisallow: /home\n")
    receipt = ok(_execute(plan_id, "AGM-11-001", [home, hidden, robots]))["execution"]
    assert receipt["skill"] == "seo_indexability_audit" and all(v["passed"] for v in receipt["validators"])
    report = _report(project_id, receipt["output_ref"])
    assert report["robots_txt"] == "SUPPLIED" and report["pages"] == ["/about", "/home"]
    rules = {(f["page"], f["rule"]) for f in report["findings"]}
    assert {("/home", "robots-txt-disallow"), ("/about", "robots-noindex"), ("/home", "orphan-page")} <= rules
    assert report["index_status"]["status"] == "NOT_MEASURED"
    second = artifact(project_id, "extra/robots.txt", "app_build_spec", "User-agent: *\n")
    response = _execute(plan_id, "AGM-11-001", [home, robots, second])
    assert response.status_code == 422 and response.json()["error"]["code"] == "ONE_ROBOTS_TXT"


def test_canonical_and_structured_data_tasks_run_their_own_checks(afw):
    project_id, plan_id = _setup("AGM-11-002")
    _active(plan_id, "AGM-11-006")
    copy = HOME.replace("<link rel='canonical' href='/home'>", "")
    lamp = HOME.replace("</head>", "<script type='application/ld+json'>{\"@context\": \"https://schema.org\", "
                                   "\"@type\": \"Product\", \"name\": \"Light for rooms\", \"offers\": {\"price\": \"99\"}}</script></head>")
    home = artifact(project_id, "home", "app_build_spec", lamp)
    dup = artifact(project_id, "home-copy", "app_build_spec", copy)
    canon = ok(_execute(plan_id, "AGM-11-002", [home, dup]))["execution"]
    assert canon["skill"] == "seo_canonical_inventory"
    rules = {(f["page"], f["rule"]) for f in _report(project_id, canon["output_ref"])["findings"]}
    assert {("/home-copy", "canonical-missing"), ("/home", "duplicate-visible-text")} <= rules
    data = ok(_execute(plan_id, "AGM-11-006", [home]))["execution"]
    assert data["skill"] == "structured_data_audit" and data["report_passed"] is False
    findings = _report(project_id, data["output_ref"])["findings"]
    assert [f["detail"] for f in findings if f["rule"] == "jsonld-not-visible"] == [
        "JSON-LD item 1 offers.price = '99' does not appear in the visible page text"]
    assert canon["output_ref"] != data["output_ref"]


def test_mobile_usability_task_uses_the_dom_audit_with_its_own_scope(afw):
    project_id, plan_id = _setup("AGM-11-005")
    page = artifact(project_id, "wide", "app_build_spec", ABOUT.replace("<h1>", "<h1 style='width:900px'>"))
    receipt = ok(_execute(plan_id, "AGM-11-005", [page]))["execution"]
    assert receipt["skill"] == "uiux_dom_audit" and "Core Web Vitals" in receipt["scope"]
    assert any(f["rule"] == "fixed-width" for f in _report(project_id, receipt["output_ref"])["findings"])


def test_the_same_findings_over_a_revised_page_are_a_current_report_again(afw, monkeypatch):
    """The page changed, its report did not: the report must not stay out of date, or it could never be verified."""
    project_id, plan_id = _setup()
    page = artifact(project_id, "home", "app_build_spec", HOME)
    first = ok(_execute(plan_id, SEO_TASK, [page]))["execution"]
    revised = revise(project_id, page, HOME.replace("Light for rooms", "Light for every room"))
    again = ok(_execute(plan_id, SEO_TASK, [revised]))["execution"]
    assert again["content_hash"] == first["content_hash"]
    assert again["output_ref"] != first["output_ref"], "REPORT_STAYED_OUT_OF_DATE"
    ok(move(plan_id, SEO_TASK, "IN_REVIEW"))
    assert ok(verify(monkeypatch, plan_id, SEO_TASK))["state"] == "VERIFIED"
