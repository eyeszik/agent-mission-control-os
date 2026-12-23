"""A08: the generated application works in real Chromium, and a broken one is caught. NOT_RUN skips never pass."""
from __future__ import annotations

import pytest

from services.langgraph.agency.ucpo import build as build_mod
from services.langgraph.agency.ucpo import service
from services.langgraph.agency.ucpo.application import runner_journeys
from services.langgraph.agency.ucpo.qa import verify_build
from services.langgraph.agency.ucpo.sandbox import probe_isolation
from services.langgraph.agency.ucpo.source import SourceFile, _sha, tree_hash
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import _approve, _draft
from services.langgraph.tests.test_brand_web_handoff import MAPPING, request
from services.langgraph.tests.test_ucpo_application import APP_MAPPING, KEYS, app_line
from services.langgraph.tests.test_ucpo_brand_palette import BRAND, world  # noqa: F401

pytestmark = pytest.mark.skipif(not probe_isolation().available, reason="NOT_RUN: sandbox isolation unavailable")


def browse(ir, files, manifest):
    routes = [p.route for p in ir.pages]
    result, out = build_mod.build_site(files, manifest, routes=routes, keep_output=True)
    assert result.status == "PASSED", result.steps
    try:
        return verify_build(out, routes=[ir.application.route], expected_output_hash=result.output_hash,
                            journeys=runner_journeys(ir.application))
    finally:
        build_mod.cleanup(out.parent.parent)


def test_every_journey_passes_in_the_house_look():
    *_, ir, files, manifest = app_line()
    qa = browse(ir, files, manifest)
    assert not [c for c in qa.checks if c.result != "PASS" and c.check != "nav_navigation"]
    assert sum(c.check == "app_journey" for c in qa.checks) == 10
    assert sum(c.check == "app_state_axe" for c in qa.checks) == 4


@pytest.mark.parametrize("path,old,new,broken", [
    ("lib/repository.ts", "window.localStorage.setItem(app.storage_key, JSON.stringify(entries));", "void entries;",
     {"create", "persist", "delete", "refused"}),                       # claims success without storing
    ("lib/app-contract.ts", "return field.required ? `${field.label} is required.` : null;", "return null;", {"invalid"}),
])
def test_a_page_that_only_looks_finished_is_caught(path, old, new, broken):
    *_, ir, files, manifest = app_line()
    text = files[path].decode()
    assert text.count(old) == 1
    files = {**files, path: text.replace(old, new).encode()}
    entries = tuple(SourceFile(**{**f.model_dump(), "sha256": _sha(files[f.path]), "bytes": len(files[f.path])}) for f in manifest.files)
    qa = browse(ir, files, manifest.model_copy(update={"files": entries, "tree_hash": tree_hash(entries)}))
    failed = {c.req_refs[0].rsplit(".", 1)[1] for c in qa.checks if c.check == "app_journey" and c.result == "FAIL"}
    assert qa.status == "FAILED" and broken <= failed


def test_a_branded_site_with_an_application_reaches_an_independent_approval(world):  # noqa: F811
    w = world
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat({**BRAND, **KEYS})))
    made = request(w, mapping={**MAPPING, "application": APP_MAPPING})
    assert made.status_code == 201, made.text
    tick = service.run_build_tick(made.json()["site"]["job_id"])
    url = f"/ucpo/projects/{w['owner']}/sites/northline"
    view = client.get(url).json()
    assert tick.final_state == "WAITING_APPROVAL", (tick, [c for c in (view["browser_qa"] or {}).get("checks", []) if c["result"] != "PASS"])
    assert view["coverage"]["coverage"] == 1.0
    as_user(w["mp"], "bob", role="reviewer", tenant=w["tenant"])
    assert client.post(f"/approvals/{view['approval']['approval_id']}/decide", json={"decision": "approve"}, headers=headers()).status_code == 200
    as_user(w["mp"], "alice", role="operator", tenant=w["tenant"])
    assert client.get(url).json()["release"]["allowed"] is True
