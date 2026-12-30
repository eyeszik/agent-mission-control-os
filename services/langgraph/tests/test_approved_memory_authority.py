"""Brand canon and approved project facts take two people: one proposes, another approves."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from _project_os_support import as_user, client, new_project
from services.langgraph.persistence import project_knowledge as knowledge
from services.langgraph.persistence.projects import ProjectConflictError

APPROVED, CANON, IDENTITY = "APPROVED_PROJECT_DECISION", "BRAND_CANON", "brand.identity"
PALETTE = {"primary": "#5b1a22", "secondary": "#665d52", "surface": "#ece6da", "text": "#121212"}
SOURCE = ["art:brand_core:v1"]


@pytest.fixture()
def pid(monkeypatch) -> str:
    as_user(monkeypatch, "designer")
    return new_project()["project_id"]


def write(pid: str, *, name: str = "Halden", subject: str = IDENTITY, scope: str = "M2_PROJECT", authority: str = "WORKING_CONTEXT",
          sources: list[str] | None = None, **extra):
    return client.post(f"/projects/{pid}/memory", json={
        "scope": scope, "authority": authority, "subject_key": subject, "body": {"brand_name": name, "palette": PALETTE},
        "source_refs": SOURCE if sources is None else sources, **extra})


def propose(pid: str, name: str = "Halden", **over) -> str:
    made = write(pid, name=name, **over)
    assert made.status_code == 201, made.text
    return made.json()["memory"]["memory_id"]


def promote(pid: str, memory_id: str, to: str = CANON):
    return client.post(f"/projects/{pid}/memory/{memory_id}/promote", json={"to_authority": to})


def winner(pid: str, subject: str = IDENTITY) -> dict:
    return client.get(f"/projects/{pid}/memory/resolve", params={"subject_key": subject}).json()["winner"]


def test_a_proposed_canon_is_confirmed_by_someone_else(monkeypatch, pid):
    memory_id = propose(pid)
    refused = promote(pid, memory_id)
    assert refused.status_code == 403 and "who proposed a brand canon cannot approve it" in refused.text
    assert winner(pid)["authority"] == "WORKING_CONTEXT"
    as_user(monkeypatch, "director", role="approver")
    confirmed = promote(pid, memory_id)
    assert confirmed.status_code == 200, confirmed.text
    now = winner(pid)
    assert (now["scope"], now["authority"], now["created_by"]) == ("M1_BRAND_CANON", CANON, "director")
    assert now["body"]["brand_name"] == "Halden" and now["body"]["palette"] == PALETTE
    assert "art:brand_core:v1" in now["source_refs"]


@pytest.mark.parametrize(("scope", "authority"), [("M1_BRAND_CANON", CANON), ("M2_PROJECT", APPROVED)])
def test_one_person_cannot_write_an_approved_fact_directly(pid, scope, authority):
    refused = write(pid, scope=scope, authority=authority)
    assert refused.status_code == 403 and "cannot approve it" in refused.text
    assert winner(pid) is None


def test_an_approved_project_fact_needs_someone_else(monkeypatch, pid):
    note = propose(pid, subject="decision.launch_date")
    assert promote(pid, note, APPROVED).status_code == 403
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, note, APPROVED).status_code == 200
    assert winner(pid, "decision.launch_date")["authority"] == APPROVED


def test_a_new_canon_replaces_the_old_one_the_same_way(monkeypatch, pid):
    first = propose(pid)
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, first).status_code == 200
    as_user(monkeypatch, "designer")
    earlier, later = propose(pid, "Halden & Fen"), propose(pid, "Halden and Fen")
    assert winner(pid)["body"]["brand_name"] == "Halden"
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, later).status_code == 200
    assert winner(pid)["body"]["brand_name"] == "Halden and Fen"
    # A screen that still shows the earlier proposal must not bring it back over the newer canon.
    stale = promote(pid, earlier)
    assert stale.status_code == 409 and "no longer open" in stale.text
    assert promote(pid, first).status_code == 409
    assert winner(pid)["body"]["brand_name"] == "Halden and Fen"


def test_a_newer_proposal_stays_open_when_an_older_one_is_confirmed(monkeypatch, pid):
    first = propose(pid)
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, first).status_code == 200
    as_user(monkeypatch, "designer")
    earlier, later = propose(pid, "Halden & Fen"), propose(pid, "Halden and Fen")
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, earlier).status_code == 200
    assert promote(pid, later).status_code == 200


def test_canon_still_needs_a_source_and_never_comes_from_a_conversation(monkeypatch, pid):
    unsourced = propose(pid, sources=[])
    said = propose(pid, subject="brand.voice", scope="M3_CONVERSATION", thread_id="t-1")
    as_user(monkeypatch, "director", role="approver")
    refused = promote(pid, unsourced)
    assert refused.status_code == 422 and "must cite its approved source" in refused.text
    assert promote(pid, said).status_code == 422


def test_an_operator_cannot_confirm_and_another_project_is_not_found(monkeypatch, pid):
    memory_id = propose(pid)
    as_user(monkeypatch, "operator-1", role="operator")
    assert promote(pid, memory_id).status_code == 403
    as_user(monkeypatch, "director")
    other = new_project()["project_id"]
    assert promote(other, memory_id).status_code == 404


def _two_open_proposals(monkeypatch, pid: str) -> tuple[str, str]:
    """An existing canon with an earlier and a later proposal to replace it."""
    first = propose(pid)
    as_user(monkeypatch, "director", role="approver")
    assert promote(pid, first).status_code == 200
    as_user(monkeypatch, "designer")
    return propose(pid, "Earlier"), propose(pid, "Later")


def _confirm(pid: str, memory_id: str, actor: str = "director") -> str:
    try:
        return knowledge.promote_memory(memory_id=memory_id, to_authority=CANON, actor=actor, project_id=pid).status.value
    except ProjectConflictError:
        return "REFUSED"


def test_a_proposal_settled_between_check_and_write_is_refused(monkeypatch, pid):
    earlier, later = _two_open_proposals(monkeypatch, pid)
    original, seen = knowledge.get_memory, []

    def read_then_lose_the_race(**kwargs):
        record = original(**kwargs)
        if not seen:
            seen.append(True)
            assert _confirm(pid, later, "producer") == "ACTIVE"
        return record

    monkeypatch.setattr(knowledge, "get_memory", read_then_lose_the_race)
    assert _confirm(pid, earlier) == "REFUSED"
    assert winner(pid)["body"]["brand_name"] == "Later"


def test_two_approvers_at_the_same_moment_never_bring_the_older_proposal_back(monkeypatch, pid):
    earlier, later = _two_open_proposals(monkeypatch, pid)
    for _ in range(5):
        start = threading.Barrier(2)

        def confirm(memory_id: str, start=start) -> str:
            start.wait(timeout=10)
            return _confirm(pid, memory_id)

        with ThreadPoolExecutor(2) as pool:
            older, newer = pool.map(confirm, (earlier, later))
        assert newer == "ACTIVE" and older in {"ACTIVE", "REFUSED"}
        assert winner(pid)["body"]["brand_name"] == "Later"
        earlier, later = propose(pid, "Earlier"), propose(pid, "Later")
