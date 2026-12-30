"""An archived client can be restored, and who changed its status is kept. Real routes throughout. FICTIONAL client."""

from __future__ import annotations

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.persistence import actions as adb
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._ace12_support import FINANCE, OWNER, OWNER2, REQUESTER, REVIEWER, VIEWER, act_as, make_world


@pytest.fixture
def w(monkeypatch, tmp_path):
    world = make_world(monkeypatch, tmp_path)
    act_as(world, OWNER)
    client_id = client.post("/agency-os/clients", json={"display_name": "Halden (fictional)", "notes": ""}).json()["client"]["client_id"]
    for project in (world["project"], world["other"]):
        assert client.post(f"/agency-os/clients/{client_id}/projects", json={"project_id": project}).status_code == 201
    return {**world, "client": client_id, "url": f"/agency-os/clients/{client_id}"}


def _step(w: dict, step: str, user: str = OWNER, **body):
    act_as(w, user)
    return client.post(f"{w['url']}/{step}", json=body)


def _archive(w: dict) -> None:
    assert _step(w, "offboarding").status_code == 200 and _step(w, "archive").status_code == 200


def _restore(w: dict, user: str = OWNER, from_status: str = "ARCHIVED", seen: str | None = None):
    return _step(w, "restore", user, from_status=from_status, seen_at=seen or adb.get_client(w["client"])["updated_at"])


def _save_brief(w: dict) -> int:
    act_as(w, REQUESTER)
    return client.post(f"/agency-os/projects/{w['project']}/briefs", headers=headers(), json={"brief": "Write our brand strategy"}).status_code


def _history(w: dict, project: str) -> list[tuple[str, str]]:
    act_as(w, OWNER)
    rows = client.get(f"/agency-os/projects/{project}/mission").json()["history"]
    return [(h["text"], h["actor"]) for h in reversed(rows) if h["text"].startswith("Client ")]


def _count(name: str) -> int:
    with transaction() as db:
        return int(db.execute(f"SELECT COUNT(*) AS n FROM {table(name)}").fetchone()["n"])


def test_an_archived_client_is_restored_and_new_work_can_start_again(w):
    _archive(w)
    assert _save_brief(w) == 403
    answer = _restore(w)
    assert answer.status_code == 200, "an archived client could not be restored"
    assert answer.json()["client"]["status"] == "ACTIVE" and _save_brief(w) == 201
    assert _restore(w).status_code == 409


def test_offboarding_can_be_cancelled(w):
    assert _step(w, "offboarding").status_code == 200 and _save_brief(w) == 403
    assert _restore(w, from_status="OFFBOARDING").json()["client"]["status"] == "ACTIVE"
    assert _save_brief(w) == 201


def test_every_step_is_in_the_history_of_every_project_with_who_did_it(w):
    _archive(w)
    assert _restore(w, OWNER2).status_code == 200
    _step(w, "offboarding", FINANCE)
    _restore(w, from_status="OFFBOARDING")
    expected = [("Client offboarding started", OWNER), ("Client archived", OWNER), ("Client restored", OWNER2),
                ("Client offboarding started", FINANCE), ("Client offboarding cancelled", OWNER)]
    assert _history(w, w["project"]) == expected and _history(w, w["other"]) == expected


def test_a_restore_does_not_undo_what_someone_else_changed_since(w):
    _archive(w)
    assert _restore(w, OWNER2).status_code == 200 and _step(w, "offboarding", OWNER2).status_code == 200
    assert _restore(w).status_code == 409
    assert client.get(w["url"]).json()["client"]["status"] == "OFFBOARDING"
    assert _restore(w, from_status="ACTIVE").status_code == 422


@pytest.mark.parametrize("status", ["OFFBOARDING", "ARCHIVED"])
def test_a_restore_from_an_old_screen_does_not_undo_a_newer_offboarding(w, status):
    """Someone else restored the client and let it leave again. The status looks the same, but it isn't what was on screen."""
    def leave() -> None:
        assert _step(w, "offboarding", OWNER2).status_code == 200
        assert status == "OFFBOARDING" or _step(w, "archive", OWNER2).status_code == 200

    leave()
    seen = adb.get_client(w["client"])["updated_at"]
    adb.set_client_status(w["client"], "ACTIVE", expected=status, actor=OWNER2)
    leave()
    unsaid = _step(w, "restore", from_status=status)
    assert adb.get_client(w["client"])["status"] == status, "a restore undid an offboarding the person had not seen"
    refused = _restore(w, from_status=status, seen=seen)
    assert unsaid.status_code == 422 and refused.status_code == 409 and "has changed since" in refused.text, refused.text
    assert adb.get_client(w["client"])["status"] == status
    assert _restore(w, from_status=status).status_code == 200  # after looking again


def test_only_an_owner_or_an_admin_of_this_agency_can_restore(w):
    _archive(w)
    for user in (REQUESTER, REVIEWER, VIEWER):
        assert _restore(w, user).status_code == 403
    act_as(w, OWNER, tenant="tenant-elsewhere")
    assert client.post(f"{w['url']}/restore", json={"from_status": "ARCHIVED", "seen_at": "now"}).status_code == 404
    assert _restore(w, FINANCE).status_code == 200


def test_restoring_starts_nothing(w):
    _archive(w)
    kept = ("runs", "approvals", "agency_artifacts", "action_requests", "durable_jobs", "scheduled_jobs")
    before = {name: _count(name) for name in kept}
    assert _restore(w).status_code == 200
    assert {name: _count(name) for name in kept} == before


def test_the_status_and_its_history_are_saved_both_or_neither(w, monkeypatch):
    from services.langgraph.persistence import projects

    def fails(*args, **kwargs):
        raise RuntimeError("the log can't be written")

    monkeypatch.setattr(projects, "_append_event", fails)
    with pytest.raises(RuntimeError):
        adb.set_client_status(w["client"], "OFFBOARDING", expected="ACTIVE", actor=OWNER)
    assert adb.get_client(w["client"])["status"] == "ACTIVE"
