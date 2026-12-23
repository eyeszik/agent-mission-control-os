"""A08: one answer to "do the website, its application and the media all follow the approved brand?". FICTIONAL brand."""
from __future__ import annotations

import pytest

from services.langgraph.agency.ucpo import inheritance
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import as_user, client
from services.langgraph.tests._vnexus_support import _approve, _draft
from services.langgraph.tests.test_brand_web_handoff import MAPPING, request
from services.langgraph.tests.test_ucpo_application import APP_MAPPING, KEYS
from services.langgraph.tests.test_ucpo_brand_palette import ROLES, _adapter, _with_master, world  # noqa: F401
from services.langgraph.tests.test_vnexus_master_production import ACCENT, GROUND, SHAPES, _produce, svg


def approved_site(w):
    _, values = _with_master(w, svg(GROUND + SHAPES.replace(ACCENT, ROLES["accent"])).encode())
    values = {**values, **KEYS}
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat(values)))
    made = request(w, mapping={**MAPPING, "application": APP_MAPPING})
    assert made.status_code == 201, made.text
    return values


def report(w):
    r = client.get(f"/ucpo/projects/{w['owner']}/sites/northline/inheritance")
    assert r.status_code == 200, r.text
    return r.json(), {(c["surface"], c["check"]): c["result"] for c in r.json()["checks"]}


def test_site_application_and_media_follow_the_same_approved_brand(world):  # noqa: F811
    w = world
    approved_site(w)
    body, results = report(w)
    assert body["status"] == "INCOMPLETE" and results[("media", "drift_scan")] == "NOT_RUN"      # nothing produced yet
    made = _produce(w, "identity", {"deliverables": ["logo_mark", "color_system"]})
    assert made.status_code == 200, made.text
    body, results = report(w)
    assert set(results.values()) == {"PASS"}, body
    assert set(results) == {("website", c) for c in ("current_brand", "words", "colours", "typefaces", "mark")} | {
        ("application", "words"), ("application", "colours"), ("media", "drift_scan")}
    assert body["status"] == "CONSISTENT" and body["external_effects"] == "none"


def test_a_brand_change_shows_up_on_every_surface_until_each_is_made_again(world):  # noqa: F811
    w = world
    values = approved_site(w)
    assert _produce(w, "identity", {"deliverables": ["color_system"]}).status_code == 200
    _approve(w, _draft(w, "brand", w["brand"], document_from_flat({
        **values, "visual.color.accent": "#7a1f5c", "verbal.messaging.app.title": "Review list"})))
    body, results = report(w)
    assert body["status"] == "DRIFTED"
    assert {k for k, v in results.items() if v == "FAIL"} == {
        ("website", "current_brand"), ("website", "colours"), ("application", "words"), ("media", "drift_scan")}


def test_stored_source_is_read_not_trusted(world):  # noqa: F811
    w = world
    approved_site(w)
    from services.langgraph.agency.ucpo import service

    s = service.load_stages(w["owner"], "northline", _adapter())
    s["files"]["components/AppView.tsx"] += b'\nexport const stray = "#ff00aa";\n'
    s["files"]["public/assets/brand-mark.svg"] = s["files"]["public/assets/brand-mark.svg"].replace(b"polygon", b"polyline")
    alice = Principal("alice", w["tenant"], "operator", frozenset({w["owner"]}))
    expected = inheritance.approved(alice, w["owner"], w["brand"], {**MAPPING, "application": APP_MAPPING})
    found = {(c["surface"], c["check"]): c["result"] for c in inheritance.site_checks(s, expected)}
    assert found[("application", "colours")] == "FAIL" and found[("website", "mark")] == "FAIL"
    assert found[("website", "typefaces")] == "PASS"


def test_a_site_without_a_brand_and_another_project_get_no_verdict(world):  # noqa: F811
    w = world
    assert client.get(f"/ucpo/projects/{w['owner']}/sites/northline/inheritance").status_code == 404
    approved_site(w)
    as_user(w["mp"], "mallory", role="operator", tenant="tenant-elsewhere")
    assert client.get(f"/ucpo/projects/{w['owner']}/sites/northline/inheritance").status_code in {403, 404}


def test_a_project_limited_member_is_told_media_was_not_checked(world):  # noqa: F811
    w = world
    approved_site(w)
    alice = Principal("alice", w["tenant"], "operator", frozenset({w["owner"]}))
    out = inheritance.inheritance_report(alice, w["owner"], "northline", _adapter())
    media = next(c for c in out["checks"] if c["surface"] == "media")
    assert media["result"] == "NOT_RUN" and "tenant-wide" in media["detail"] and out["status"] == "INCOMPLETE"


@pytest.mark.parametrize("raised, shown", [
    ("MISSING_APPROVED_COPY:verbal.messaging.title", "not checked: MISSING_APPROVED_COPY"),
    ("input_value='private text' at /srv/x", "not checked: BRAND_NOT_USABLE"),
])
def test_a_refusal_is_reported_by_its_code_only(world, monkeypatch, raised, shown):  # noqa: F811
    from services.langgraph.agency.ucpo import inheritance

    def refuse(*_args, **_kwargs):
        raise ValueError(raised)

    approved_site(world)
    monkeypatch.setattr(inheritance, "approved", refuse)
    body, results = report(world)
    assert results[("website", "words")] == "NOT_RUN" and body["status"] == "INCOMPLETE"
    assert next(c["detail"] for c in body["checks"] if c["check"] == "words") == shown
