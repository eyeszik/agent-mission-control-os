"""Marketing method routes end to end: catalog, preview, briefs, events, authorization, contracts."""

from __future__ import annotations

import pytest

from services.langgraph.agency.skills.marketing import context
from services.langgraph.agency.vnexus.genome import document_from_flat
from services.langgraph.app.main import app
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import BRAND_DOC, _approve, _draft, make_world

COPY = "Write the homepage copy for our new product. The headline and the call to action feel weak and vague."
ROUTES = sorted({(m.upper(), path) for path, ops in app.openapi()["paths"].items() if "/marketing/" in path for m in ops})


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.delenv(context.SOURCE_ENV, raising=False)
    return make_world(monkeypatch, tmp_path)


def _url(w, tail: str) -> str:
    return f"/projects/{w['owner']}/marketing/{tail}"


def _approved_brand(w) -> None:
    _approve(w, _draft(w, "brand", w["brand"], BRAND_DOC))


def _brief(w, **extra):
    body = {"objective": COPY, "role_id": "copywriter", "brand_id": w["brand"], **extra}
    return client.post(_url(w, "briefs"), json=body, headers=headers())


def test_the_routes_are_the_five_listed():
    assert ROUTES == [("GET", "/projects/{project_id}/marketing/briefs"),
                      ("GET", "/projects/{project_id}/marketing/briefs/{artifact_id}"),
                      ("GET", "/projects/{project_id}/marketing/methods"),
                      ("POST", "/projects/{project_id}/marketing/briefs"),
                      ("POST", "/projects/{project_id}/marketing/route")]


def test_catalog_lists_every_method_with_the_roles_that_may_use_it(world):
    body = client.get(_url(world, "methods")).json()
    assert len(body["methods"]) == 53 and body["source_configured"] is False
    copy = next(m for m in body["methods"] if m["method_id"] == "copywriting")
    assert "copywriter" in copy["roles"]


def test_identity_is_resolved_by_the_server_not_asserted(world):
    preview = {"objective": COPY, "role_id": "copywriter", "brand_id": world["brand"]}
    before = client.post(_url(world, "route"), json=preview, headers=headers()).json()
    assert before["status"] == "IDENTITY_NOT_APPROVED" and before["identity"]["approved"] is False
    claimed = client.post(_url(world, "route"), json={**preview, "identity_ready": True}, headers=headers())
    assert claimed.status_code == 422
    refused = _brief(world, method_ids=["copywriting"])
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "MARKETING_BRIEF_BLOCKED"
    assert refused.json()["error"]["message"] == "copywriting needs an approved identity"

    _approved_brand(world)
    after = client.post(_url(world, "route"), json=preview, headers=headers()).json()
    assert after["status"] == "SELECTED" and after["identity"]["approved"] is True


def test_a_brief_is_stored_once_and_shows_in_project_activity(world):
    _approved_brand(world)
    first = _brief(world)
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["action"] == "created" and "copywriting" in [m["method_id"] for m in body["brief"]["methods"]]
    assert body["brief"]["methods"][0]["procedure_status"] == "SOURCE_UNAVAILABLE"
    assert _brief(world).json()["action"] == "reused_unchanged"

    listed = client.get(_url(world, "briefs")).json()["briefs"]
    assert [b["artifact_id"] for b in listed] == [body["artifact_id"]]
    detail = client.get(_url(world, f"briefs/{body['artifact_id']}")).json()
    assert detail["brief"] == body["brief"] and detail["identity_current"] is True
    events = client.get(f"/projects/{world['owner']}/events").json()["events"]
    assert any(e["event_type"] == "ARTIFACT_CREATED" and body["artifact_id"] in str(e) for e in events)


def test_a_changed_identity_marks_the_brief_and_a_rebuild_revises_it(world):
    _approved_brand(world)
    created = _brief(world).json()
    changed = document_from_flat({**BRAND_DOC.flatten(), "verbal.voice.register": "warm"}, constraints=list(BRAND_DOC.constraints))
    _approve(world, _draft(world, "brand", world["brand"], changed))
    assert client.get(_url(world, f"briefs/{created['artifact_id']}")).json()["identity_current"] is False
    rebuilt = _brief(world).json()
    assert rebuilt["artifact_id"] == created["artifact_id"] and rebuilt["version"] == created["version"] + 1


def test_capability_gate_and_unknown_names(world):
    _approved_brand(world)
    assert _brief(world, role_id="growth_lead", method_ids=["copywriting"]).status_code == 403
    assert _brief(world, role_id="nobody").status_code == 422
    assert _brief(world, method_ids=["not-a-method"]).status_code == 422
    nonsense = _brief(world, objective="What time is it in Lisbon?")
    assert nonsense.status_code == 409 and nonsense.json()["detail"]["status"] == "NO_MATCH"


@pytest.mark.parametrize("who", [{"user": "mallory", "role": "owner", "tenant": "tenant-elsewhere"},
                                 {"user": "nina", "role": "editor", "projects": "some-other-project"}])
def test_outsiders_can_neither_read_nor_write(world, who):
    _approved_brand(world)
    artifact = _brief(world).json()["artifact_id"]
    as_user(world["mp"], who["user"], role=who["role"], tenant=who.get("tenant", world["tenant"]),
            projects=who.get("projects", "*"))
    for method, path in ROUTES:
        url = path.replace("{project_id}", world["owner"]).replace("{artifact_id}", artifact)
        body = {"objective": COPY, "role_id": "copywriter"} if method == "POST" else None
        response = client.request(method, url, json=body, headers=headers())
        assert response.status_code in (403, 404), (method, path, response.text)


def test_a_viewer_reads_but_cannot_write(world):
    _approved_brand(world)
    as_user(world["mp"], "vera", role="viewer", tenant=world["tenant"])
    assert client.get(_url(world, "methods")).status_code == 200
    assert _brief(world).status_code == 403


def test_another_projects_brief_is_not_served_through_this_one(world):
    _approved_brand(world)
    artifact = _brief(world).json()["artifact_id"]
    other = f"/projects/{world['other']}/marketing/briefs/{artifact}"
    assert client.get(other).status_code == 404


def test_every_route_requires_authentication(world):
    world["mp"].setenv("AMC_AUTH_MODE", "supabase")
    world["mp"].setenv("SUPABASE_URL", "https://example.invalid")
    world["mp"].setenv("SUPABASE_PUBLISHABLE_KEY", "test-key")
    for method, path in ROUTES:
        url = path.replace("{project_id}", world["owner"]).replace("{artifact_id}", "x")
        assert client.request(method, url, json={}, headers=headers()).status_code in (401, 422), (method, path)


def test_a_stored_objective_is_redacted_like_a_campaign_brief(world):
    _approved_brand(world)
    res = _brief(world, objective=COPY + " Send drafts to jo@example.com.")
    assert res.status_code == 201, res.text
    stored = client.get(_url(world, f"briefs/{res.json()['artifact_id']}")).json()["brief"]["objective"]
    assert "jo@example.com" not in stored and "[REDACTED_EMAIL]" in stored
