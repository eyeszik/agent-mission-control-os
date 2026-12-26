"""Someone who can open one project sees nothing from another project in the same organization. FICTIONAL work.

The second test asks every list address the API publishes, so a new list that forgets the project check fails here.
"""

from __future__ import annotations

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.app.main import app
from services.langgraph.tests._ace12_support import CMS, OWNER, REQUESTER, REVIEWER, act_as, approvals_of, make_world, propose

SECRET = "zebra-launch"


@pytest.fixture
def w(monkeypatch, tmp_path):
    """Work waiting in both projects; only the ``other`` project's work carries the secret name."""
    world = make_world(monkeypatch, tmp_path)
    hidden = propose(world, "sandbox.cms.publish_page", {**CMS, "path": f"/{SECRET}"}, project=world["other"], ttl_seconds=3600)["action"]
    mine = propose(world, "sandbox.cms.publish_page", CMS)["action"]
    stored = client.post(f"/projects/{world['other']}/artifacts", headers=headers(),
                         json={"artifact_key": SECRET, "artifact_type": "copy_variant", "content_text": SECRET})
    idea = client.post("/missions/ideas", json={"project_id": world["other"], "title": SECRET, "description": f"A dashboard for {SECRET}"}, headers=headers())
    act_as(world, OWNER)
    made = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""})
    linked = client.post(f"/agency-os/clients/{made.json()['client']['client_id']}/projects", json={"project_id": world["other"]})
    assert [r.status_code for r in (stored, idea, made, linked)] == [201] * 4
    hidden_ids = (SECRET, world["other"], hidden["action_id"], *approvals_of(hidden).values())
    return {**world, "hidden": hidden_ids, "mine": approvals_of(mine)["ACTION_EXECUTION"], "theirs": approvals_of(hidden)["ACTION_EXECUTION"]}


def _inbox() -> set[str]:
    return {a["approval_id"] for a in client.get("/approvals").json()}


def test_the_inbox_shows_only_requests_from_projects_the_reader_can_open(w):
    act_as(w, REVIEWER, projects=w["project"])
    assert _inbox() == {w["mine"]}, "the inbox shows another project's request"
    act_as(w, REVIEWER, projects=f"{w['project']},{w['other']}")
    assert _inbox() == {w["mine"], w["theirs"]}
    act_as(w, REVIEWER)
    assert _inbox() == {w["mine"], w["theirs"]}


def _lists_naming(hidden: tuple[str, ...], other: str) -> tuple[list[str], int]:
    """Every published GET without a path parameter, plain and asking for the other project by name."""
    named, asked = [], 0
    for path, operations in app.openapi()["paths"].items():
        if "get" not in operations or "{" in path:
            continue
        takes_project = any(p["name"] == "project_id" for p in operations["get"].get("parameters", []))
        for query in ({}, {"project_id": other}) if takes_project else ({},):
            response, asked = client.get(path, params=query), asked + 1
            if response.status_code == 200 and any(word in response.text for word in hidden):
                named.append(path)
    return sorted(set(named)), asked


def test_no_list_in_the_api_names_another_projects_work(w):
    act_as(w, REVIEWER, projects=w["project"])
    named, asked = _lists_naming(w["hidden"], w["other"])
    assert named == [], "these lists show another project's work"
    assert asked > 40, "the sweep no longer reaches the API's lists"
    act_as(w, REQUESTER)  # the same sweep does find the work for somebody who may see it
    assert {"/approvals", "/agency-os/attention", "/missions/ideas"} <= set(_lists_naming(w["hidden"], w["other"])[0])
