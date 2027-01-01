"""A read-only member can read, comment and ask for a change, but never write a new version of an artifact.

The sweep covers every route that overwrites an existing artifact by id: revise, restore, merge, content edit and the
two run routes.
"""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, headers, new_project  # noqa: F401
from services.langgraph.persistence.runs import create_run_record

READ_ONLY_ROLES = ("auditor", "guest", "read_only", "readonly", "viewer")


@pytest.fixture(autouse=True)
def _owner(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "olga", role="owner")


def _post(path: str, body: dict):
    return client.post(path, json=body, headers=headers())


def _made(response) -> dict:
    assert response.status_code in (200, 201), response.text
    return response.json()


@pytest.fixture
def work():
    """A project with a twice-saved artifact, a branch of it, a content item and a run."""
    pid = new_project()["project_id"]
    base = f"/projects/{pid}"
    art = _made(_post(f"{base}/artifacts", {"artifact_key": "line", "artifact_type": "copy_variant", "content_text": "first"}))["artifact"]["artifact_id"]
    _made(_post(f"{base}/artifacts/{art}/revisions", {"expected_version": 1, "content_text": "second"}))
    side = _made(_post(f"{base}/artifacts/{art}/branch", {"branch_key": "line-b", "content_text": "branched"}))["artifact"]["artifact_id"]
    atom = _made(_post(f"{base}/content/atoms", {"title": "Fresh roast", "source_refs": ["src:ops"], "claims": [
        {"claim_id": "c1", "text": "Roasted daily.", "evidence_refs": ["ev:log"], "verification": "VERIFIED"}]}))["atom"]["atom_id"]
    item = _made(_post(f"{base}/content/items", {"atom_id": atom, "kind": "social_post", "channel": "linkedin"}))["item"]
    run_id = f"run-{pid}"
    create_run_record(run_id, "tenant-events-test", pid, "agency", "needs_approval", {"initiated_by": "olga"})
    return {"base": base, "art": art, "side": side, "item": item, "run": run_id}


def _writes(w: dict) -> dict[str, tuple[str, dict]]:
    art = f"{w['base']}/artifacts/{w['art']}"
    return {
        "revise": (f"{art}/revisions", {"expected_version": 2, "content_text": "third"}),
        "restore": (f"{art}/restore", {"version": 1, "expected_version": 2}),
        "merge": (f"{art}/merge", {"branch_id": w["side"], "expected_version": 2}),
        "content": (f"{w['base']}/content/items/{w['item']['content_item_id']}/revise", {"expected_version": 1, "body_patch": {"hook": "x"}}),
        "rebind": (f"/agency/runs/{w['run']}/artifacts/rebind", {"artifact_key": "logo", "revision_note": "x"}),
        "protected": (f"/runtime/runs/{w['run']}/artifacts/protected/revise", {"content_hash": "0" * 64}),
    }


def _stored(w: dict) -> tuple:
    history = [(v["version"], v["content_hash"]) for v in client.get(f"{w['base']}/artifacts/{w['art']}/history").json()["versions"]]
    items = client.get(f"{w['base']}/content/items").json()["items"]
    return history, [(i["content_item_id"], i["version"]) for i in items], client.get(f"{w['base']}/artifacts").json()["artifacts"]


@pytest.mark.parametrize("role", [*READ_ONLY_ROLES, " Viewer "])
def test_a_read_only_member_writes_no_version(work, monkeypatch, role):
    before = _stored(work)
    as_user(monkeypatch, "victor", role=role)
    for name, (url, body) in _writes(work).items():
        refused = _post(url, body)
        assert refused.status_code == 403 and "read-only" in refused.json()["detail"], (name, refused.status_code, refused.text)
    assert _stored(work) == before


def test_a_read_only_member_can_still_read_comment_and_ask(work, monkeypatch):
    as_user(monkeypatch, "victor", role="viewer")
    art = f"{work['base']}/artifacts/{work['art']}"
    assert client.get(f"{art}/content").content == b"second"
    assert client.get(f"{art}/compare?from=1&to=2").status_code == 200
    ref = f"{work['art']}:v2"
    assert _post(f"{art}/preview", {"content_text": "third"}).status_code == 200
    assert _post(f"{art}/comments", {"version_ref": ref, "body": "Shorter?"}).status_code == 201
    assert _post(f"{art}/edit-requests", {"base_version_ref": ref, "instruction": "Make it shorter"}).status_code == 201


@pytest.mark.parametrize("role", ["operator", "editor", "reviewer", "brand_lead"])
@pytest.mark.parametrize("name", ["revise", "restore", "merge", "content"])
def test_every_other_role_still_writes(work, monkeypatch, role, name):
    as_user(monkeypatch, "erin", role=role)
    url, body = _writes(work)[name]
    assert _post(url, body).status_code == 200


def test_another_tenant_learns_nothing_new(work, monkeypatch):
    as_user(monkeypatch, "mallory", role="viewer", tenant="tenant-other")
    for name, (url, body) in _writes(work).items():
        refused = _post(url, body)
        assert refused.status_code in (403, 404) and "read-only" not in refused.text, name
