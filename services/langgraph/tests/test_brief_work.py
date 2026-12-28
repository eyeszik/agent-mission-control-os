"""Finished work linked back to the brief that asked for it. Real routes throughout. FICTIONAL work."""

from __future__ import annotations

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._ace12_support import OWNER, REQUESTER, REVIEWER, VIEWER, act_as, make_world

ASK = "Write our brand strategy"


def _add_file(project: str, text: str, kind: str = "positioning_statement") -> str:
    r = client.post(f"/projects/{project}/artifacts", headers=headers(), json={"artifact_key": kind, "artifact_type": kind, "content_text": text})
    assert r.status_code == 201, r.text
    return r.json()["artifact"]["artifact_id"]


def _save(project: str, text: str = ASK, **extra) -> dict:
    r = client.post(f"/agency-os/projects/{project}/briefs", headers=headers(), json={"brief": text, **extra})
    assert r.status_code == 201, r.text
    return r.json()["brief"]


@pytest.fixture
def w(monkeypatch, tmp_path):
    world = make_world(monkeypatch, tmp_path)
    return {**world, "file": _add_file(world["project"], "For first homes (fictional)."), "brief": _save(world["project"])}


def _link(w: dict, *, key: str | None = None, project: str | None = None, **changes):
    body = {"artifact_id": w["file"], "version": 1, "brief_version": 1, **changes}
    head = {"Idempotency-Key": key} if key else headers()
    return client.post(f"/agency-os/projects/{project or w['project']}/briefs/{w['brief']['artifact_id']}/work", headers=head, json=body)


def _brief(w: dict) -> dict:
    return next(b for b in client.get(f"/agency-os/projects/{w['project']}/briefs").json()["briefs"] if b["artifact_id"] == w["brief"]["artifact_id"])


def _view(w: dict) -> tuple[dict, dict, dict]:
    view = client.get(f"/agency-os/projects/{w['project']}/mission").json()
    return view, *(next(i for i in view["items"] if i["ref"] == ref) for ref in (w["brief"]["artifact_id"], w["file"]))


def _new_version(w: dict) -> None:
    r = client.post(f"/projects/{w['project']}/artifacts/{w['file']}/revisions", headers=headers(), json={"expected_version": 1, "content_text": "Changed (fictional)."})
    assert r.status_code in (200, 201), r.text


def _links_recorded() -> int:
    with transaction() as db:
        return sum("brief.work_" in str(r["payload"]) for r in db.execute(f"SELECT payload FROM {table('project_events')}").fetchall())


def test_nothing_is_linked_until_a_person_says_so(w):
    assert w["brief"]["work"] == [] and [e["artifact_id"] for e in w["brief"]["handoff"]["existing_work"]] == [w["file"]]
    _, brief, file = _view(w)
    assert brief["done"] == {"state": "NOT_RECORDED", "detail": "No finished work is linked to this brief"} and brief["needs"] is None
    assert file["asked"]["state"] == "NOT_RECORDED"


def test_a_link_is_shown_from_the_brief_from_the_file_and_in_the_history(w):
    answer = _link(w)
    assert answer.status_code == 200, "a finished file could not be linked to its brief"
    [row] = answer.json()["brief"]["work"]
    assert (row["artifact_id"], row["version"], row["state"], row["linked_by"]) == (w["file"], 1, "CURRENT", REQUESTER)
    view, brief, file = _view(w)
    assert brief["done"] == {"state": "YES", "detail": "Linked work: positioning_statement version 1"}
    assert file["asked"] == {"state": "YES", "detail": f"Linked to the brief: {ASK}"}
    [entry] = [h for h in view["history"] if h["text"] == "Linked to a brief"]
    assert entry["subject"] == "positioning_statement, version 1" and entry["actor"] == REQUESTER


def test_linking_approves_and_releases_nothing(w):
    [row] = _link(w).json()["brief"]["work"]
    assert row["approval"] == "none" and row["deliverable"] is False
    _, _, file = _view(w)
    assert file["allowed"]["state"] == "NO" and client.get("/approvals").json() == []


def test_a_newer_file_is_not_assumed_to_answer_the_brief(w):
    _link(w)
    _new_version(w)
    [row] = _brief(w)["work"]
    assert (row["version"], row["current_version"], row["state"]) == (1, 2, "NEWER_VERSION")
    _, brief, file = _view(w)
    assert brief["done"]["state"] == "WAITING" and brief["needs"] == "CONTINUE", "an unseen version was shown as the answer"
    assert file["asked"]["state"] == "NOT_RECORDED"
    assert _link(w).status_code == 409, "linked a version that is no longer current"
    assert _link(w, version=2).json()["brief"]["work"][0]["state"] == "CURRENT"


def test_a_changed_brief_asks_for_another_look(w):
    _link(w)
    assert _save(w["project"], details={"business_name": "Halden (fictional)"}, expected_version=1)["version"] == 2
    assert _brief(w)["work"][0]["state"] == "BRIEF_CHANGED"
    _, brief, _ = _view(w)
    assert brief["needs"] == "CONTINUE" and "link it again" in brief["next"]
    assert _link(w).status_code == 409
    assert _link(w, brief_version=2).json()["brief"]["work"][0]["state"] == "CURRENT"


def test_work_whose_source_changed_is_a_problem_and_cannot_be_linked(w):
    _link(w)
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_artifacts')} SET status = 'invalidated' WHERE artifact_id = ?", (w["file"],))
    assert _brief(w)["work"][0]["state"] == "OUT_OF_DATE"
    assert _view(w)[1]["done"]["state"] == "PROBLEM"
    assert _link(w).status_code == 409


def test_a_link_can_be_taken_back_and_both_steps_stay_in_the_history(w):
    _link(w)
    assert _link(w, linked=False).json()["brief"]["work"] == []
    view, brief, _ = _view(w)
    assert brief["done"]["state"] == "NOT_RECORDED"
    assert [h["text"] for h in view["history"] if "linked to a brief" in h["text"].lower()] == ["No longer linked to a brief", "Linked to a brief"]


def test_repeating_a_click_records_one_link(w):
    before = _links_recorded()
    assert _link(w, key="link-once-1").json() == _link(w, key="link-once-1").json()
    _link(w)
    assert _links_recorded() == before + 1


def test_only_this_projects_work_of_the_right_kind_can_be_linked(w):
    elsewhere = _add_file(w["other"], "Another project's file (fictional).")
    assert _link(w, artifact_id=elsewhere).status_code == 404
    assert _link(w, artifact_id=_add_file(w["project"], "Copy (fictional).", "copy_variant")).status_code == 422
    assert _link(w, artifact_id=w["brief"]["artifact_id"]).status_code == 422
    assert _link(w, project=w["other"]).status_code == 404
    assert _brief(w)["work"] == []


def test_only_people_who_can_change_the_project_can_link(w):
    act_as(w, VIEWER)
    assert _link(w).status_code == 403
    act_as(w, REVIEWER, projects=w["other"])
    assert _link(w).status_code in (403, 404)
    act_as(w, OWNER, tenant="tenant-elsewhere")
    assert _link(w).status_code in (403, 404)
    act_as(w, REQUESTER)
    assert _brief(w)["work"] == []


def test_a_comment_cannot_pass_for_a_link(w):
    fake = '{"kind": "brief.work_linked", "artifact_id": "%s", "version": 1, "brief_version": 1}' % w["file"]
    r = client.post(f"/projects/{w['project']}/artifacts/{w['brief']['artifact_id']}/comments", headers=headers(),
                    json={"version_ref": f"{w['brief']['artifact_id']}:v1", "body": fake, "kind": "brief.work_linked"})
    assert r.status_code == 201, r.text
    assert _brief(w)["work"] == []


def test_a_website_brief_offers_the_site_and_not_its_own_brief():
    from services.langgraph.agency.intake.contracts import HandoffFamily
    from services.langgraph.agency.intake.handoff import HANDOFFS

    kinds = HANDOFFS[HandoffFamily.WEBSITE].output_types
    assert "ucpo.source".startswith(kinds), "a finished site is not offered"
    assert not "ucpo.brief".startswith(kinds)
