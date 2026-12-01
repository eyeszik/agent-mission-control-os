"""D-01: a requester can never approve an approval they requested, under any ordering.

Driven through the real routes (Brand OS adoption request, /approvals/{id}/decide) on whichever backend the suite
targets. A different principal asking for a subject that already has a pending approval is refused (409
APPROVAL_CONFLICT) instead of being handed that approval, so every approval's separation-of-duties anchor (its run's
``initiated_by``) is the principal who actually requested it. Identities are synthetic fixtures.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.agency.intake import release
from services.langgraph.persistence.approvals import get_approval, list_approvals_for_subject_refs
from services.langgraph.persistence.projects import create_project_workspace, list_project_events
from services.langgraph.persistence.runs import get_run_record
from services.langgraph.security.approval_authority import run_initiator
from services.langgraph.tests._project_os_support import as_user, client


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("AMC_EXPORT_ROOT", str(tmp_path))
    monkeypatch.setenv("AMC_OBJECT_STORAGE_BACKEND", "local")
    monkeypatch.delenv("AMC_ALLOW_SELF_APPROVAL", raising=False)  # enforce separation of duties
    p = {"tenant": "tenant-sod-" + uuid4().hex[:8], "id": "prj-sod-" + uuid4().hex[:8]}
    create_project_workspace(tenant_id=p["tenant"], project_id=p["id"], actor="alice", display_name="sod",
                             export_root=tmp_path)
    return p


def _as(monkeypatch, p, user):
    as_user(monkeypatch, user, role="approver", tenant=p["tenant"], projects=p["id"])


def _request(monkeypatch, p, user, sop="F01"):
    _as(monkeypatch, p, user)
    return client.post(f"/brand-os/projects/{p['id']}/sops/{sop}/adoption", headers={"Idempotency-Key": str(uuid4())})


def _decide(monkeypatch, p, approval_id, user, decision="approve"):
    _as(monkeypatch, p, user)
    return client.post(f"/approvals/{approval_id}/decide", json={"decision": decision},
                       headers={"Idempotency-Key": str(uuid4())})


def _anchor(approval_id):
    return run_initiator(get_run_record(get_approval(approval_id)["run_id"]))


def _requesters(p, approval_id):
    return [e.actor for e in list_project_events(p["id"])
            if (e.payload or {}).get("approval_id") == approval_id and str(e.event_type).endswith("APPROVAL_REQUIRED")]


def _assert_attribution_consistent(p, artifact_id):
    """Every approval's anchor is exactly the principal recorded as requesting it."""
    for approval in list_approvals_for_subject_refs(p["id"], [artifact_id]):
        assert _requesters(p, approval["approval_id"]) == [_anchor(approval["approval_id"])], approval["approval_id"]


def test_a_second_requester_is_refused_not_handed_the_pending_approval(project, monkeypatch):
    first = _request(monkeypatch, project, "alice")
    assert first.status_code == 202, first.text
    second = _request(monkeypatch, project, "carol")
    assert second.status_code == 409 and "APPROVAL_CONFLICT" in second.text
    approval_id = first.json()["approval_id"]
    assert _anchor(approval_id) == "alice" and _requesters(project, approval_id) == ["alice"]
    # carol never requested it, so she may decide it as a distinct approver; alice may not.
    assert _decide(monkeypatch, project, approval_id, "alice").status_code == 403
    assert _decide(monkeypatch, project, approval_id, "carol").status_code == 200


def test_the_same_requester_still_converges_on_one_approval(project, monkeypatch):
    first = _request(monkeypatch, project, "alice").json()
    again = _request(monkeypatch, project, "alice")
    assert again.status_code == 202 and again.json()["approval_id"] == first["approval_id"]
    assert len(list_approvals_for_subject_refs(project["id"], [first["artifact_id"]])) == 1


def test_a_lost_insert_race_is_not_handed_to_the_other_requester(project, monkeypatch):
    """carol picks the free slot; alice then requests in full; carol's insert loses the unique-index race."""
    real_ensure = release._ensure_approval_run
    state = {"interleaved": False}

    def ensure(run_id, *args, **kwargs):
        if not state["interleaved"]:
            state["interleaved"] = True
            state["alice"] = _request(monkeypatch, project, "alice")
            _as(monkeypatch, project, "carol")
        return real_ensure(run_id, *args, **kwargs)

    monkeypatch.setattr(release, "_ensure_approval_run", ensure)
    carol = _request(monkeypatch, project, "carol")
    alice = state["alice"].json()
    assert carol.status_code == 409 and "APPROVAL_CONFLICT" in carol.text
    assert _anchor(alice["approval_id"]) == "alice"
    assert _decide(monkeypatch, project, alice["approval_id"], "alice").status_code == 403
    _assert_attribution_consistent(project, alice["artifact_id"])


def test_a_run_slot_taken_by_another_requester_is_never_used(project, monkeypatch):
    """Between carol choosing a slot and writing its run, alice writes that run: carol must not open her approval on it."""
    real_ensure = release._ensure_approval_run
    state = {"interleaved": False}

    def ensure(run_id, tenant_id, project_id, pipeline, metadata):
        if not state["interleaved"]:
            state["interleaved"] = True
            real_ensure(run_id, tenant_id, project_id, pipeline, {**metadata, "initiated_by": "alice"})
        return real_ensure(run_id, tenant_id, project_id, pipeline, metadata)

    monkeypatch.setattr(release, "_ensure_approval_run", ensure)
    carol = _request(monkeypatch, project, "carol")
    assert carol.status_code == 202, carol.text
    approval_id = carol.json()["approval_id"]
    assert _anchor(approval_id) == "carol" and _requesters(project, approval_id) == ["carol"]
    assert _decide(monkeypatch, project, approval_id, "carol").status_code == 403
    assert _decide(monkeypatch, project, approval_id, "alice").status_code == 200


def test_after_a_rejection_another_requester_gets_their_own_decidable_approval(project, monkeypatch):
    first = _request(monkeypatch, project, "alice").json()
    assert _decide(monkeypatch, project, first["approval_id"], "bob", "reject").status_code == 200
    again = _request(monkeypatch, project, "carol")
    assert again.status_code == 202, again.text
    approval_id = again.json()["approval_id"]
    assert approval_id != first["approval_id"] and _anchor(approval_id) == "carol"
    assert _decide(monkeypatch, project, approval_id, "carol").status_code == 403
    assert _decide(monkeypatch, project, approval_id, "alice").status_code == 200
    _assert_attribution_consistent(project, first["artifact_id"])


def test_different_sops_are_independent_requests(project, monkeypatch):
    assert _request(monkeypatch, project, "alice", "F01").status_code == 202
    assert _request(monkeypatch, project, "carol", "F02").status_code == 202
