"""A08: a functional application page compiled from the brief: contract, journeys, boundary, lineage. FICTIONAL content.

The browser runs of these journeys are in test_ucpo_application_build.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from services.langgraph.agency.ucpo import application as appmod
from services.langgraph.agency.ucpo import service
from services.langgraph.agency.ucpo.contracts import WebsiteBrief
from services.langgraph.agency.ucpo.qa import interpret
from services.langgraph.agency.ucpo.requirements import compile_requirements
from services.langgraph.agency.ucpo.semantic import evaluate
from services.langgraph.agency.ucpo.site import check_colour_plan, compile_site
from services.langgraph.agency.ucpo.source import generate_source
from services.langgraph.agency.ucpo import palette as pal
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.tests._vnexus_support import _approve, _draft
from services.langgraph.tests.test_brand_web_handoff import MAPPING, request
from services.langgraph.tests.test_ucpo_brand_palette import BRAND, _adapter, world  # noqa: F401
from services.langgraph.tests.test_ucpo_pipeline import SAMPLE, line

BRIEF = json.loads((Path(__file__).resolve().parents[3] / "sample_ucpo_application.json").read_text())   # what docs and e2e use
APP = BRIEF["application"]


def app_line(brief=None):
    b = WebsiteBrief.model_validate(brief or BRIEF)
    pkg = compile_requirements(b, project_ref="prj-a")
    genome = pal.compile_brand_genome(b, pal.HOUSE, project_id="prj-a")
    _, css, source_hash = pal.compile_tokens(genome, pal.HOUSE)
    arch, ir = compile_site(b, pkg, genome, token_refs={"dtcg_source_hash": source_hash})
    files, manifest = generate_source(ir, genome, css)
    return b, pkg, genome, arch, ir, files, manifest


def test_a_site_without_an_application_keeps_its_exact_shape():
    b, _, _, _, ir, files, _ = line()
    assert "application" not in b.model_dump(mode="json") and "application" not in ir.model_dump(mode="json")
    assert not any("app-contract" in f or "AppView" in f for f in files)


def test_the_application_is_a_page_with_a_data_contract_and_an_honest_boundary():
    _, pkg, _, arch, ir, files, manifest = app_line()
    spec = ir.application
    assert spec.classification == "FRONTEND_ONLY"
    assert spec.backend_boundary["status"] == "NOT_IMPLEMENTED"
    assert {"authentication", "server-side validation"} <= set(spec.backend_boundary["required_before_integration"])
    assert "requests" in arch.navigation and "app/requests/page.tsx" in files
    contract = json.loads(files["content/app-contract.json"])
    record = contract["record"]
    assert record["required"] == ["workflow", "hours", "priority"] and record["additionalProperties"] is False
    assert record["properties"]["hours"]["type"] == "number"
    assert record["properties"]["priority"]["enum"] == ["Normal", "Urgent"]
    assert check_colour_plan(ir) == []
    report, stages = evaluate(pkg, arch=arch, ir=ir, files=files, manifest=manifest)
    assert not [e for e in report.entries if e.loss_stage]
    assert all(stages["source"][r.req_id][0] == "PASS" for r in pkg.requirements if r.kind.startswith("APP_"))


def test_every_core_behaviour_has_a_journey_requirement():
    _, pkg, _, _, ir, _, _ = app_line()
    ids = {j.journey_id for j in ir.application.journeys}
    assert ids == {"empty", "invalid", "create", "persist", "edit", "filter", "delete", "keyboard", "unreadable", "refused"}
    assert {f"req.app.journey.{j}" for j in ids} == {r.req_id for r in pkg.requirements if r.kind == "APP_JOURNEY"}
    assert all(r.mandatory for r in pkg.requirements if r.kind == "APP_JOURNEY")


def test_generated_application_code_uses_no_network_or_dynamic_code():
    *_, files, manifest = app_line()
    code = b"".join(v for k, v in files.items() if k.endswith((".ts", ".tsx"))).decode()
    for banned in ("fetch(", "XMLHttpRequest", "WebSocket", "eval(", "dangerouslySetInnerHTML", "process."):
        assert banned not in code
    assert "interface Repository" in code
    assert app_line()[-1].tree_hash == manifest.tree_hash


def observed(ir, *, drop=None, fail=None):
    rows = [{"id": j.journey_id, "ok": j.journey_id != fail, "steps": len(j.steps), "detail": "row missing" if j.journey_id == fail else "",
             "audits": [], "console": [], "aborted": []} for j in ir.application.journeys if j.journey_id != drop]
    return {"routes": {}, "journeys": rows}


def test_a_failed_journey_fails_and_a_missing_one_is_not_run():
    *_, ir, _, _ = app_line()
    journeys = appmod.runner_journeys(ir.application)

    def results(raw):
        checks, _, _ = interpret(raw, [], {}, journeys=journeys)
        return {c.req_refs[0].rsplit(".", 1)[1]: c.result for c in checks if c.check == "app_journey"}

    assert set(results(observed(ir)).values()) == {"PASS"}
    assert results(observed(ir, fail="persist"))["persist"] == "FAIL"
    assert results(observed(ir, drop="delete"))["delete"] == "NOT_RUN"
    assert set(results({"routes": {}}).values()) == {"NOT_RUN"}


def test_journeys_report_console_network_and_state_audits():
    *_, ir, _, _ = app_line()
    raw = observed(ir)
    raw["journeys"][0].update(console=["boom"], aborted=["http://example.invalid/x"],
                              audits=[{"violations": [{"id": "label"}], "overflow": {"overflow": True}, "colours": ["text|rgb(1, 2, 3)|rgb(4, 5, 6)|16|400"]}])
    checks, _, aborted = interpret(raw, [], {}, journeys=appmod.runner_journeys(ir.application))
    failed = {c.check for c in checks if c.result == "FAIL"}
    assert failed == {"console_clean", "no_external_requests", "app_state_axe", "app_state_reflow", "app_state_colours"}
    assert aborted == ("http://example.invalid/x",)


@pytest.mark.parametrize("change", [
    {"slug": "index"}, {"slug": SAMPLE["pages"][-1]["slug"]}, {"fields": []},
    {"fields": [{"name": "a", "label": "A", "kind": "number"}]},                                       # nothing names a record
    {"fields": [{"name": "a", "label": "A"}, {"name": "a", "label": "B"}]},
    {"fields": [{"name": "a", "label": "Same"}, {"name": "b", "label": "Same"}]},
    {"fields": [{"name": "a", "label": "Filter"}]}, {"fields": [{"name": "id", "label": "Id"}]},
    {"fields": [{"name": "a", "label": "A"}, {"name": "b", "label": "B", "kind": "choice", "options": ["One"]}]},
    {"fields": [{"name": "a", "label": "A", "options": ["One", "Two"]}]}, {"endpoint": "https://example.invalid"},
])
def test_unusable_applications_are_refused(change):
    with pytest.raises(ValidationError):
        WebsiteBrief.model_validate({**BRIEF, "application": {**APP, **change}})


def test_the_fixed_controls_are_english_so_other_locales_are_refused():
    with pytest.raises(ValidationError, match="APPLICATION_LOCALE_UNSUPPORTED"):
        WebsiteBrief.model_validate({**BRIEF, "locale": "de"})


# --------------------------------------------------------------------------- inherited from the approved brand

KEYS = {"verbal.messaging.app.title": APP["title"], "verbal.messaging.app.description": APP["description"],
        "verbal.messaging.app.noun": "request", "verbal.messaging.app.empty": APP["empty_text"],
        "verbal.messaging.app.workflow": "Workflow name", "verbal.messaging.app.priority": "Priority",
        "verbal.messaging.app.priorities": ["Normal", "Urgent"]}
APP_MAPPING = {"slug": "requests", "title_key": "verbal.messaging.app.title", "description_key": "verbal.messaging.app.description",
               "noun_key": "verbal.messaging.app.noun", "empty_key": "verbal.messaging.app.empty",
               "fields": [{"name": "workflow", "label_key": "verbal.messaging.app.workflow"},
                          {"name": "priority", "label_key": "verbal.messaging.app.priority", "kind": "choice",
                           "options_key": "verbal.messaging.app.priorities"}]}


def test_the_application_words_come_from_approved_brand_values(world):  # noqa: F811
    w = world
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat({**BRAND, **KEYS})))
    made = request(w, mapping={**MAPPING, "application": APP_MAPPING})
    assert made.status_code == 201, made.text
    s = service.load_stages(w["owner"], "northline", _adapter())
    assert s["ir"].application.texts["req.app.field.workflow"] == "Workflow name"
    assert s["ir"].application.fields[1].options == ("Normal", "Urgent")
    assert set(KEYS) <= set(made.json()["brand"]["keys_used"])
    from services.langgraph.tests._project_os_support import client

    view = client.get(f"/ucpo/projects/{w['owner']}/sites/northline").json()
    assert view["application"]["classification"] == "FRONTEND_ONLY" and view["application"]["route"] == "/requests/"


def test_missing_application_copy_is_refused_before_anything_is_written(world):  # noqa: F811
    w = world
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat(BRAND)))
    r = request(w, mapping={**MAPPING, "application": APP_MAPPING})
    assert r.status_code == 422 and "MISSING_APPROVED_COPY:verbal.messaging.app." in r.text
    with pytest.raises(LookupError):
        service.load_stages(w["owner"], "northline", _adapter())
