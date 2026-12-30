"""A person cannot accept a source they supplied: a verified answer needs a second pair of eyes."""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.persistence.database import table, transaction

TEXT = "Independent studios compare class prices online before they choose where to book."


@pytest.fixture()
def pid(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "supplier")
    return new_project()["project_id"]


def supply(pid: str, route: str, uri: str = "https://example.com/a", text: str = TEXT) -> str:
    body = {"domain": "market", "source_uri": uri, "text": text, "rights_declared": "LICENSED"}
    if route == "research/sources":
        body["method"] = "IMPORTED"
    response = client.post(f"/projects/{pid}/{route}", json=body)
    assert response.status_code == 201, response.text
    item = response.json()["item"]
    assert item["status"] == "AWAITING_REVIEW", item
    return item["item_id"]


def review(pid: str, item_id: str, accept: bool = True):
    return client.post(f"/projects/{pid}/knowledge/{item_id}/review", json={"accept": accept})


def status_of(pid: str, item_id: str) -> str:
    return next(i["status"] for i in client.get(f"/projects/{pid}/knowledge").json()["items"] if i["item_id"] == item_id)


@pytest.mark.parametrize("route", ["research/sources", "knowledge"])
def test_the_supplier_cannot_accept_their_own_source_and_someone_else_can(monkeypatch, pid, route):
    item_id = supply(pid, route)
    refused = review(pid, item_id)
    assert refused.status_code == 403
    assert "who added a source cannot approve it" in refused.text
    assert status_of(pid, item_id) == "AWAITING_REVIEW"
    assert not [m for m in client.get(f"/projects/{pid}/memory").json()["memory"] if m["subject_key"] == f"knowledge:market:{item_id}"]
    as_user(monkeypatch, "second-reviewer")
    assert review(pid, item_id).json()["status"] == "PROMOTED"


def test_the_supplier_may_withdraw_their_own_source(pid):
    item_id = supply(pid, "research/sources")
    assert review(pid, item_id, accept=False).json()["status"] == "REJECTED"


def test_a_fetched_page_counts_as_supplied_by_whoever_asked_for_it(monkeypatch, pid):
    import hashlib

    from services.langgraph.persistence import project_research

    html = f"<html><title>Prices</title><body><p>{TEXT}</p></body></html>"
    page = {"html": html, "source_sha256": hashlib.sha256(html.encode()).hexdigest(), "final_url": "https://example.com/p",
            "retrieved_at": "2026-12-29T00:00:00+00:00"}
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: page)
    response = client.post(f"/projects/{pid}/research/acquire", json={"url": "https://example.com/p", "domain": "market"})
    assert response.status_code == 201, response.text
    assert review(pid, response.json()["item"]["item_id"]).status_code == 403


def test_promoting_the_record_of_who_added_it_does_not_change_who_added_it(monkeypatch, pid):
    item_id = supply(pid, "research/sources")
    receipt = next(m for m in client.get(f"/projects/{pid}/memory").json()["memory"] if m["subject_key"] == f"research.acquisition:{item_id}")
    as_user(monkeypatch, "helper")
    promoted = client.post(f"/projects/{pid}/memory/{receipt['memory_id']}/promote", json={"to_authority": "VERIFIED_EVIDENCE"})
    assert promoted.status_code == 200, promoted.text
    as_user(monkeypatch, "supplier")
    assert review(pid, item_id).status_code == 403


def test_a_source_with_no_record_of_who_added_it_cannot_be_accepted(monkeypatch, pid):
    item_id = supply(pid, "research/sources")
    with transaction(write=True) as db:
        db.execute(f"DELETE FROM {table('memory_records')} WHERE subject_key = ?", (f"research.acquisition:{item_id}",))
    as_user(monkeypatch, "second-reviewer")
    refused = review(pid, item_id)
    assert refused.status_code == 403 and "not recorded" in refused.text
    assert review(pid, item_id, accept=False).status_code == 200


def test_the_wrong_project_and_a_second_decision_are_still_named_as_such(monkeypatch, pid):
    item_id = supply(pid, "research/sources")
    other = new_project()["project_id"]
    as_user(monkeypatch, "second-reviewer")
    assert review(other, item_id).status_code == 404
    assert review(pid, item_id).status_code == 200
    assert review(pid, item_id).status_code == 409
