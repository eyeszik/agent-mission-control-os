"""Recording that an approved file was handed to the client. Real routes throughout. FICTIONAL work."""

from __future__ import annotations

import pytest

from _project_os_support import client, export_root, headers  # noqa: F401
from services.langgraph.persistence.database import table, transaction
from services.langgraph.tests._ace12_support import OWNER, REQUESTER, REVIEWER, VIEWER, act_as
from services.langgraph.tests.test_ace12_agency_os import journey  # noqa: F401

CLIENT = "Halden & Fen (fictional)"


def _rights(w: dict) -> None:
    r = client.post(f"/projects/{w['project']}/artifacts/{w['file']}/rights", headers=headers(), json={"license": "made in-house (fictional)"})
    assert r.status_code == 201, r.text


def _decide(w: dict, approval_id: str) -> None:
    act_as(w, REVIEWER)
    assert client.post(f"/approvals/{approval_id}/decide", json={"decision": "approve"}, headers=headers()).status_code == 200
    act_as(w, REQUESTER)


@pytest.fixture
def waiting(journey):  # noqa: F811
    r = client.post("/agency-os/missions", json={"brief": "Create an SVG logo mark for the spring collection.", "project_id": journey["project"]}, headers=headers())
    assert r.status_code == 201, r.text
    mission = r.json()["mission"]
    return {**journey, "file": mission["verification"]["artifact_id"], "approval": mission["approval"]["approval_id"]}


@pytest.fixture
def w(waiting):
    _decide(waiting, waiting["approval"])
    _rights(waiting)
    return waiting


def _hand_over(w: dict, *, key: str | None = None, project: str | None = None, file: str | None = None, **changes):
    head = {"Idempotency-Key": key} if key else headers()
    return client.post(f"/agency-os/projects/{project or w['project']}/deliverables/{file or w['file']}/handovers", headers=head,
                       json={"version": 1, "recipient": CLIENT, **changes})


def _take_back(w: dict, handover_id: str, project: str | None = None):
    return client.post(f"/agency-os/projects/{project or w['project']}/handovers/{handover_id}/take-back", headers=headers())


def _facts(w: dict) -> dict:
    rows = client.get(f"/agency-os/projects/{w['project']}/deliverables").json()["deliverables"]
    return next(d for d in rows if d["artifact_id"] == w["file"])["handover"]


def _view(w: dict) -> tuple[dict, dict]:
    view = client.get(f"/agency-os/projects/{w['project']}/mission").json()
    return view, next(i for i in view["items"] if i["ref"] == w["file"])


def _set(w: dict, **columns) -> None:
    with transaction(write=True) as db:
        for name, value in columns.items():
            db.execute(f"UPDATE {table('agency_artifacts')} SET {name} = ? WHERE artifact_id = ?", (value, w["file"]))


def test_a_handover_names_the_exact_version_the_receiver_and_who_recorded_it(w):
    answer = _hand_over(w, note="On a drive")
    assert answer.status_code == 201, "a handover could not be recorded"
    row = answer.json()["handover"]
    assert (row["version"], row["recipient"], row["note"], row["recorded_by"]) == (1, CLIENT, "On a drive", REQUESTER)
    assert _facts(w)["records"] == [row]
    view, file = _view(w)
    assert file["done"] == {"state": "YES", "detail": f"Version 1 was handed over to {CLIENT}"} and file["needs"] is None
    [entry] = [h for h in view["history"] if h["text"] == f"Handed over to {CLIENT}"]
    assert entry["actor"] == REQUESTER and entry["subject"].endswith("version 1")
    stages = {s["stage"]: s for s in client.get(f"/agency-os/projects/{w['project']}/lifecycle").json()["stages"]}
    assert stages["DELIVERY"]["status"] == "DONE" and stages["DELIVERY"]["evidence"] == [f"handover:{row['handover_id']}"]


def test_the_brief_that_asked_for_it_shows_who_received_it(w):
    from services.langgraph.agency.agency_os.brief_work import linked_work
    from services.langgraph.persistence.handovers import current_handovers
    from services.langgraph.persistence.workspace_projection import described_files

    _hand_over(w)
    files = {i.artifact_id: i for _, i in described_files(w["project"])}
    links = {w["file"]: {"version": 1, "brief_version": 1, "actor": REQUESTER, "at": "2026-01-01"}}
    handed = current_handovers(w["tenant"], w["project"])
    assert linked_work(links, files, 1, handed)[0]["handed_over_to"] == CLIENT
    links[w["file"]]["version"] = 2
    assert linked_work(links, files, 1, handed)[0]["handed_over_to"] is None


def test_only_an_approved_version_with_its_rights_in_order_can_be_recorded(waiting):
    assert _hand_over(waiting).status_code == 409
    _decide(waiting, waiting["approval"])
    refused = _hand_over(waiting)
    assert refused.status_code == 409 and "RIGHTS_MISSING" in refused.text
    assert _facts(waiting) == {"ready": False, "blocked_by": ["RIGHTS_MISSING"], "records": []}
    _rights(waiting)
    assert _facts(waiting) == {"ready": True, "blocked_by": [], "records": []}
    assert _hand_over(waiting).status_code == 201


def test_bytes_that_are_not_what_was_approved_are_refused(w, monkeypatch):
    from services.langgraph.api.routes._project_common import storage_adapter

    monkeypatch.setattr(type(storage_adapter()), "get_bytes", lambda self, location: b"<svg>tampered</svg>")
    refused = _hand_over(w)
    assert refused.status_code == 409 and "BYTES_DO_NOT_MATCH_HASH" in refused.text


def test_a_new_version_says_what_the_client_still_has(w):
    _hand_over(w)
    r = client.post(f"/projects/{w['project']}/artifacts/{w['file']}/revisions", headers=headers(),
                    json={"expected_version": 1, "content_text": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 2 2'/>"})
    assert r.status_code in (200, 201), r.text
    _, file = _view(w)
    assert file["done"]["detail"] == f"Version 2 is stored. {CLIENT} received version 1"
    assert _facts(w)["ready"] is False and _facts(w)["records"][0]["version"] == 1
    assert _hand_over(w).status_code == 409 and _hand_over(w, version=2).status_code == 409


def test_an_approved_new_version_asks_to_be_handed_over():
    from types import SimpleNamespace

    from services.langgraph.agency.agency_os import mission_view as mv

    item = SimpleNamespace(artifact_id="a", artifact_key="logo", version=2, version_ref="a:v2", approval="approved", approval_id=None,
                           blocked_by=[], deliverable=True)
    state = mv._State(None, "p", file_times={"a": "2026-01-01"}, handed={"a": [{"version": 1, "recipient": CLIENT}]})
    line = mv._file_item(state, item)
    assert line.needs == "CONTINUE" and line.next == f"Hand over version 2. {CLIENT} still has version 1" and line.section == "deliverables"
    state.handed["a"].insert(0, {"version": 2, "recipient": CLIENT})
    assert mv._file_item(state, item).needs is None


def test_a_handed_over_file_that_went_out_of_date_is_a_problem(w):
    _hand_over(w)
    _set(w, status="invalidated")
    _, file = _view(w)
    assert file["done"] == {"state": "PROBLEM", "detail": f"Version 1 is out of date. {CLIENT} received version 1"} and file["needs"] == "FIX"
    assert _hand_over(w, recipient="Someone else").status_code == 409


def test_a_mistake_can_be_taken_back_and_both_steps_stay_in_the_history(w):
    handover_id = _hand_over(w).json()["handover"]["handover_id"]
    assert _take_back(w, handover_id, project=w["other"]).status_code == 404
    assert _take_back(w, handover_id).status_code == 200
    assert _facts(w)["records"] == [] and _take_back(w, handover_id).status_code == 404
    texts = [h["text"] for h in _view(w)[0]["history"] if CLIENT in h["text"]]
    assert texts == [f"Handover record taken back: {CLIENT}", f"Handed over to {CLIENT}"]


def test_saying_it_twice_keeps_one_record_per_receiver(w):
    first = _hand_over(w, key="handover-once").json()
    assert _hand_over(w, key="handover-once").json() == first
    assert _hand_over(w, recipient="  halden &  Fen (fictional) ").json() == first
    _hand_over(w, recipient="Their printer (fictional)")
    assert [r["recipient"] for r in _facts(w)["records"]] == ["Their printer (fictional)", CLIENT]


def test_only_people_who_can_change_the_project_can_record_one(w):
    act_as(w, VIEWER)
    assert _hand_over(w).status_code == 403
    act_as(w, REVIEWER, projects=w["other"])
    assert _hand_over(w).status_code in (403, 404)
    act_as(w, OWNER, tenant="tenant-elsewhere")
    assert _hand_over(w).status_code in (403, 404)
    act_as(w, REQUESTER)
    assert _hand_over(w, project=w["other"]).status_code == 404 and _hand_over(w, file="art-nowhere").status_code == 404
    assert _hand_over(w, recipient="   ").status_code == 422
    assert _hand_over(w, note="token sk-" + "a1B2" * 10).status_code == 422
    assert _facts(w)["records"] == []


def test_a_client_that_is_leaving_still_receives_its_files(w):
    act_as(w, OWNER)
    assert client.post(f"/agency-os/clients/{w['client']}/offboarding").status_code == 200
    act_as(w, REQUESTER)
    assert _hand_over(w).status_code == 201


def test_a_comment_cannot_pass_for_a_handover(w):
    r = client.post(f"/projects/{w['project']}/artifacts/{w['file']}/comments", headers=headers(),
                    json={"version_ref": f"{w['file']}:v1", "body": '{"kind": "delivery.handed_over"}', "kind": "delivery.handed_over"})
    assert r.status_code == 201, r.text
    assert _facts(w)["records"] == []
