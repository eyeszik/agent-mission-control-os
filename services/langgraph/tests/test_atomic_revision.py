"""WP03 / R06: an artifact revision commits as one unit, and can be bound to a C02 preview.

Fault injection: each test replaces one step of the revision path with
"do the real step, then crash". Whatever step dies, the project's whole
persisted state must equal the state before the revision. No head can be
advanced while descendants, approvals, lineage, history or events are left
unchanged. Raising inside the transaction is the in-process image of a
killed process: either way the database discards the open transaction.
After every crash, the same edit (same expected_version) then succeeds in
full, which shows nothing half-applied blocks recovery.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from _project_os_support import TENANT, as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.delivery import blast_radius
from services.langgraph.api.routes._project_common import storage_adapter
from services.langgraph.persistence import agency_kernel, approvals, change_preview as cp, lineage, projects
from services.langgraph.persistence.agency_kernel import add_artifact_dependency, get_artifact
from services.langgraph.persistence.approvals import create_approval_request, get_approval
from services.langgraph.persistence.database import atomic_transaction, table, transaction
from services.langgraph.persistence.project_ops import save_content_atom
from services.langgraph.persistence.runs import create_run_record


class InjectedCrash(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")


def _artifact(pid: str, key: str, depends_on=()) -> str:
    response = client.post(f"/projects/{pid}/artifacts", json={"artifact_key": key, "artifact_type": "copy_variant",
                                                              "content_text": key, "depends_on": list(depends_on)})
    assert response.status_code == 201, response.text
    return response.json()["artifact"]["artifact_id"]


def _graph(pid: str) -> dict[str, str]:
    """source -> landing (hard, approved under a run) -> social (hard); source -> slide (soft)."""
    ids = {"source": _artifact(pid, "source")}
    ids["landing"] = _artifact(pid, "landing", [ids["source"]])
    ids["social"] = _artifact(pid, "social", [ids["landing"]])
    ids["slide"] = _artifact(pid, "slide")
    add_artifact_dependency(ids["slide"], ids["source"], "soft")
    run_id = f"run-wp03-{uuid4().hex[:12]}"
    create_run_record(run_id, TENANT, pid, "branding_marketing_agency", "completed", {})  # approvals.run_id is a FK on PostgreSQL
    approval = create_approval_request(run_id, TENANT, pid, "review landing", 0.8,
                                       subject_type="ARTIFACT", subject_ref=ids["landing"])
    ids["approval"] = approval["approval_id"]
    return ids


def _rows(db, sql: str, params: tuple) -> tuple:
    return tuple(tuple(row[key] for key in row.keys()) for row in db.execute(sql, params).fetchall())


def _state(pid: str) -> dict:
    """Every row the revision path can write, scoped to this project."""
    with transaction() as db:
        return {
            "artifacts": _rows(db, f"SELECT artifact_id, version, status, content_hash, metadata FROM {table('agency_artifacts')} "
                                   "WHERE project_id = ? ORDER BY artifact_id", (pid,)),
            "approvals": _rows(db, f"SELECT approval_id, status, stale_reason FROM {table('approvals')} "
                                   "WHERE project_id = ? ORDER BY approval_id", (pid,)),
            "lineage": _rows(db, f"SELECT artifact_id, changed_version_ref FROM {table('lineage_remediation_queue')} "
                                 "WHERE project_id = ? ORDER BY artifact_id", (pid,)),
            "versions": _rows(db, f"SELECT artifact_id, version FROM {table('artifact_versions')} "
                                  "WHERE project_id = ? ORDER BY artifact_id, version", (pid,)),
            "edit_requests": _rows(db, f"SELECT artifact_id, base_version_ref FROM {table('artifact_edit_requests')} "
                                       "WHERE project_id = ? ORDER BY artifact_id", (pid,)),
            "events": _rows(db, f"SELECT event_type, subject_ref FROM {table('project_events')} "
                                "WHERE project_id = ? ORDER BY event_type, subject_ref", (pid,)),
            "policy": _rows(db, f"SELECT decision_id FROM {table('policy_decision_records')} "
                                "WHERE project_id = ? ORDER BY decision_id", (pid,)),
        }


def _crash_after(monkeypatch, module, name: str, *, when=lambda *a, **k: True) -> None:
    original = getattr(module, name)

    def step(*args, **kwargs):
        result = original(*args, **kwargs)
        if when(*args, **kwargs):
            raise InjectedCrash(f"crash after {module.__name__}.{name}")
        return result

    monkeypatch.setattr(module, name, step)


def _revise(pid: str, artifact_id: str, *, text: str = "v2", **kwargs) -> dict:
    return projects.revise_project_artifact(project_id=pid, artifact_id=artifact_id, actor="writer-1",
                                            adapter=storage_adapter(), expected_version=1, content_text=text, **kwargs)


# Every commit point of the old, multi-transaction path (R06 steps 1-8), plus the new edit-request helper.
COMMIT_POINTS = [
    ("cas", agency_kernel, "propagate_artifact_change", "before"),
    ("propagation", agency_kernel, "propagate_artifact_change", "after"),
    ("approval_stale", approvals, "mark_approval_stale", "after"),
    ("lineage_remediation", lineage, "create_lineage_remediation", "after"),
    ("revision_policy", agency_kernel, "_record_trust_policy", "revision"),
    ("certificate", blast_radius, "blast_radius_certificate", "after"),
    ("metadata", projects, "_set_metadata", "after"),
    ("history", projects, "_insert_version", "after"),
    ("edit_requests", projects, "_open_remediation", "after"),
    ("event", projects, "_append_event", "after"),
]


def _inject(monkeypatch, module, name: str, mode: str) -> None:
    if mode == "before":
        def crash(*args, **kwargs):
            raise InjectedCrash(f"crash before {name}")
        monkeypatch.setattr(module, name, crash)
    elif mode == "revision":
        _crash_after(monkeypatch, module, name, when=lambda **k: k.get("action") == "artifact.record_revision")
    else:
        _crash_after(monkeypatch, module, name)


@pytest.mark.parametrize("label, module, name, mode", COMMIT_POINTS, ids=[c[0] for c in COMMIT_POINTS])
def test_a_crash_at_any_commit_point_leaves_no_partial_revision(monkeypatch, label, module, name, mode):
    pid = new_project()["project_id"]
    ids = _graph(pid)
    before = _state(pid)
    with monkeypatch.context() as patch:
        _inject(patch, module, name, mode)
        with pytest.raises(InjectedCrash):
            _revise(pid, ids["source"])
    assert _state(pid) == before, f"partial revision persisted after a crash at {label}"

    result = _revise(pid, ids["source"])  # the same edit, retried, applies in full
    assert get_artifact(ids["source"])["version"] == 2
    assert {a["artifact_id"]: a["status"] for a in result["blast_radius"]["affected"]} == {
        ids["landing"]: "invalidated", ids["social"]: "invalidated", ids["slide"]: "review_required"}
    assert get_approval(ids["approval"])["status"] == "stale"
    after = _state(pid)
    assert len(after["lineage"]) == 1 and len(after["edit_requests"]) == 2
    assert len(after["versions"]) == len(before["versions"]) + 1
    assert len(after["events"]) == len(before["events"]) + 1


def test_every_commit_point_is_reached_by_a_real_revision(monkeypatch):
    """Guards the table above: an injection point the path never calls would prove nothing."""
    pid = new_project()["project_id"]
    ids = _graph(pid)
    reached: set[str] = set()
    for label, module, name, _ in COMMIT_POINTS:
        original = getattr(module, name)

        def spy(*args, _label=label, _original=original, **kwargs):
            reached.add(_label)
            return _original(*args, **kwargs)
        monkeypatch.setattr(module, name, spy)
    _revise(pid, ids["source"])
    assert reached >= {c[0] for c in COMMIT_POINTS} - {"cas"}  # "cas" shares propagate_artifact_change


def test_an_outer_atomic_scope_rolls_the_revision_back_with_it():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    before = _state(pid)
    with pytest.raises(InjectedCrash):
        with atomic_transaction():
            _revise(pid, ids["source"])
            raise InjectedCrash("the caller's own later step failed")
    assert _state(pid) == before


def test_a_stale_cas_writes_nothing():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    _revise(pid, ids["source"])
    before = _state(pid)
    with pytest.raises(agency_kernel.StaleArtifactVersionError):
        _revise(pid, ids["source"], text="v2 again")  # still based on v1
    assert _state(pid) == before


# ---------------------------------------------------------------- binding a revision to a C02 preview


def test_a_current_preview_admits_the_revision():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={"content_text": "v2"})
    result = _revise(pid, ids["source"], preview=preview)
    assert {a["artifact_id"] for a in result["blast_radius"]["affected"]} == {a.artifact_id for a in preview.affected}


def test_a_stale_preview_is_refused_and_nothing_is_written():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={"content_text": "v2"})
    _revise(pid, ids["slide"], text="slide v2")  # the project moves after the preview
    before = _state(pid)
    with pytest.raises(cp.StalePreviewBasis):
        _revise(pid, ids["source"], preview=preview)
    assert _state(pid) == before


def test_a_preview_of_another_artifact_is_refused():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["landing"], proposed_change={})
    with pytest.raises(cp.StalePreviewBasis):
        _revise(pid, ids["source"], preview=preview)
    assert get_artifact(ids["source"])["version"] == 1


# ---------------------------------------------------------------- Codex review on #364


def test_artifact_subject_comes_from_the_stabilized_snapshot(monkeypatch):
    """A revision landing between the scope check and the snapshot can't split subject from basis."""
    pid = new_project()["project_id"]
    ids = _graph(pid)
    original = cp._stable_snapshot

    def revise_first(project_id):
        monkeypatch.setattr(cp, "_stable_snapshot", original)
        _revise(pid, ids["source"])
        return original(project_id)

    monkeypatch.setattr(cp, "_stable_snapshot", revise_first)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={})
    head = next(h for h in preview.basis.artifact_heads if h.artifact_id == ids["source"])
    assert preview.subject_ref.version == head.version == 2
    assert preview.subject_ref.content_hash == head.content_hash
    cp.assert_preview_current(preview)


def _claim(pid: str) -> dict:
    claims = [{"claim_id": "c1", "text": "Roasted within 48 hours.", "evidence_refs": ["ev:roast-log"], "verification": "VERIFIED"}]
    atom = client.post(f"/projects/{pid}/content/atoms", json={"title": "Roast", "claims": claims}).json()["atom"]
    item = client.post(f"/projects/{pid}/content/items", json={"atom_id": atom["atom_id"], "kind": "social_post", "channel": "linkedin"})
    assert item.status_code == 201, item.text
    return atom


@pytest.mark.parametrize("new_claims", [
    [{"claim_id": "c1", "text": "Roasted within 24 hours.", "evidence_refs": ["ev:roast-log"], "verification": "VERIFIED"}],
    [{"claim_id": "c2", "text": "Single origin.", "evidence_refs": [], "verification": "UNVERIFIED"}],
], ids=["claim_changed", "claim_removed"])
def test_a_claim_preview_goes_stale_when_its_atom_moves(new_claims):
    pid = new_project()["project_id"]
    atom = _claim(pid)
    preview = cp.preview_claim_change(project_id=pid, atom_id=atom["atom_id"], claim_id="c1", proposed_change={})
    cp.assert_preview_current(preview)
    save_content_atom(tenant_id=TENANT, project_id=pid, actor="writer-1", title="Roast", claims=new_claims, atom_id=atom["atom_id"])
    with pytest.raises(cp.StalePreviewBasis):
        cp.assert_preview_current(preview)


def test_a_claim_that_keeps_moving_raises_conflict(monkeypatch):
    pid = new_project()["project_id"]
    atom = _claim(pid)
    reads = iter(range(100))
    real = cp._read_claim

    def moving(project_id, atom_id, claim_id):
        inputs = real(project_id, atom_id, claim_id)
        return cp._ClaimInputs(subject_ref=inputs.subject_ref.model_copy(update={"version": next(reads)}),
                               evidence_refs=inputs.evidence_refs, seeds=inputs.seeds)

    monkeypatch.setattr(cp, "_read_claim", moving)
    with pytest.raises(cp.ChangePreviewConflict):
        cp.preview_claim_change(project_id=pid, atom_id=atom["atom_id"], claim_id="c1", proposed_change={})


# ---------------------------------------------------------------- Codex review on #365


def test_a_preview_of_a_different_edit_is_refused():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"],
                                         proposed_change=cp.revision_change_payload(content_text="v2"))
    before = _state(pid)
    with pytest.raises(cp.StalePreviewBasis, match="differs from the change that was previewed"):
        _revise(pid, ids["source"], text="something else", preview=preview)
    with pytest.raises(cp.StalePreviewBasis):
        _revise(pid, ids["source"], text="v2", v2_patch={"title": "renamed"}, preview=preview)
    assert _state(pid) == before
    _revise(pid, ids["source"], text="v2", preview=preview)  # exactly the previewed edit is admitted
    assert get_artifact(ids["source"])["version"] == 2


def test_a_dependency_appearing_after_the_freshness_check_rolls_the_revision_back(monkeypatch):
    """The READ COMMITTED race: an edge committed between the check and propagation."""
    pid = new_project()["project_id"]
    ids = _graph(pid)
    late = _artifact(pid, "late-dependent")
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={"content_text": "v2"})
    assert late in {p.artifact_id for p in preview.preserved}
    before = _state(pid)
    original = agency_kernel.propagate_artifact_change

    def edge_lands_first(artifact_id):
        add_artifact_dependency(late, ids["source"], "hard")
        return original(artifact_id)

    monkeypatch.setattr(agency_kernel, "propagate_artifact_change", edge_lands_first)
    with pytest.raises(cp.StalePreviewBasis, match="blast radius differs"):
        _revise(pid, ids["source"], preview=preview)
    assert _state(pid) == before
    with transaction() as db:
        row = db.execute(f"SELECT COUNT(*) AS n FROM {table('artifact_dependencies')} WHERE artifact_id = ?", (late,)).fetchone()
    assert row["n"] == 0, "the edge written inside the refused revision's transaction rolled back with it"


@pytest.mark.parametrize("atom_id, claim_id", [("atom#custom", "c1"), ("atom-plain", "c#1"), ("a%23b", "c 1/x")])
def test_claim_refs_survive_reserved_characters(atom_id, claim_id):
    pid = new_project()["project_id"]
    atom_id = f"{atom_id}-{uuid4().hex[:8]}"  # atom ids are global: keep reruns on a persistent DB independent
    claims = [{"claim_id": claim_id, "text": "Roasted within 48 hours.", "evidence_refs": [], "verification": "UNVERIFIED"}]
    save_content_atom(tenant_id=TENANT, project_id=pid, actor="writer-1", title="Roast", claims=claims, atom_id=atom_id)
    preview = cp.preview_claim_change(project_id=pid, atom_id=atom_id, claim_id=claim_id, proposed_change={})
    assert cp._parse_claim_ref(preview.subject_ref.ref) == (atom_id, claim_id)
    cp.assert_preview_current(preview)  # an unchanged claim is current


def test_a_cross_engagement_dependent_the_preview_listed_does_not_block_the_revision():
    """Codex on #374: a dependent in another engagement of the same project is both an unknown edge and affected.

    Both sides of the outcome comparison must include it, or an unchanged graph
    and the exact previewed edit are refused forever.
    """
    pid = new_project("Cross engagement")["project_id"]
    source = _artifact(pid, "source")
    other = _artifact(pid, "other-engagement", [source])
    engagement = f"eng-x-{uuid4().hex[:10]}"
    agency_kernel.create_engagement(engagement, TENANT, pid, "second engagement", "test")
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('agency_artifacts')} SET engagement_id = ? WHERE artifact_id = ?", (engagement, other))
    payload = cp.revision_change_payload(content_text="v2")
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=source, proposed_change=payload)
    assert [(e.reason, e.to_ref) for e in preview.unknown_edges] == [("CROSS_ENGAGEMENT", other)]
    assert [a.artifact_id for a in preview.affected] == [other]
    result = _revise(pid, source, preview=preview)
    assert result["artifact"].version == 2
    assert {a["artifact_id"] for a in result["blast_radius"]["affected"]} == {other}
