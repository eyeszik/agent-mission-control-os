"""WP02 / C02: a pure, complete, project-scoped change preview.

Three kinds of evidence:
- the factored BFS (``affected_closure``) is checked against a verbatim copy
  of the pre-refactor algorithm on random DAGs, so propagation semantics did
  not move;
- pure-unit cases drive ``compile_change_preview`` with hand-built snapshots
  for the edge cases product code cannot create (dangling, cross-engagement,
  cross-project rows);
- DB-backed cases build an E02-style graph through the real API, preview a
  change, then perform the real revision and require the prediction to match
  what actually happened: recall 1.0, no false positives, no writes.
"""

from __future__ import annotations

import random
from collections import deque

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os.models import PreviewRightsBinding, PreviewSubjectRef
from services.langgraph.persistence import change_preview as cp
from services.langgraph.persistence.agency_kernel import add_artifact_dependency, affected_closure, get_artifact
from services.langgraph.persistence.database import table, transaction
from services.langgraph.persistence.projects import ProjectNotFoundError

H = "c" * 64


# ---------------------------------------------------------------- refactor equivalence


def _reference_bfs(source: str, edges: list[tuple[str, str, str]]) -> dict[str, str]:
    """Verbatim semantics of propagate_artifact_change before WP02 factored it."""
    severity: dict[str, str] = {}
    queue = deque([(source, "invalidated")])
    visited: set[tuple[str, str]] = set()
    while queue:
        current, current_severity = queue.popleft()
        if (current, current_severity) in visited:
            continue
        visited.add((current, current_severity))
        for dependent, upstream, relationship in sorted(edges):
            if upstream != current:
                continue
            nxt = "invalidated" if current_severity == "invalidated" and relationship == "hard" else "review_required"
            prior = severity.get(dependent)
            if prior == "invalidated" or prior == nxt:
                continue
            if prior == "review_required" and nxt == "invalidated":
                severity[dependent] = "invalidated"
            elif prior is None:
                severity[dependent] = nxt
            queue.append((dependent, severity[dependent]))
    return severity


def _random_dag(rng: random.Random, n: int) -> list[tuple[str, str, str]]:
    edges = []
    for lower in range(n):
        for upper in range(lower + 1, n):
            if rng.random() < 0.3:
                edges.append((f"n{upper:02d}", f"n{lower:02d}", rng.choice(("hard", "soft"))))
    return edges


def test_factored_closure_matches_the_pre_refactor_bfs_on_random_dags():
    rng = random.Random(20261210)
    for _ in range(300):
        edges = _random_dag(rng, rng.randint(2, 14))
        lookup = cp._lookup(edges)
        closure = affected_closure("n00", lookup)
        assert closure.severity == _reference_bfs("n00", edges)
        for node, severity in closure.severity.items():
            path = closure.path(node)
            assert path[0][1] == "n00" and path[-1][0] == node
            assert all(edge in edges for edge in path)
            if severity == "invalidated":
                assert all(rel == "hard" for _, _, rel in path)


# ---------------------------------------------------------------- pure unit


def _row(artifact_id: str, engagement: str = "e1", project: str = "p1", version: int = 1, metadata=None) -> dict:
    return {"artifact_id": artifact_id, "project_id": project, "engagement_id": engagement, "version": version,
            "content_hash": H, "status": "draft", "metadata": metadata or {}}


def _snapshot(artifacts: dict, edges, approvals=(), outside=()) -> cp.PreviewSnapshot:
    in_project = frozenset(a for a in artifacts if a not in outside)
    return cp.PreviewSnapshot(project_id="p1", artifacts=artifacts, edges=tuple(sorted(edges)), approvals=tuple(approvals),
                              rights=(), evidence=(), in_project=in_project)


def _preview(snapshot, seed="s", via="dependency", **kwargs):
    return cp.compile_change_preview(snapshot, subject_ref=PreviewSubjectRef(ref=seed, version=1, content_hash=H),
                                     proposed_change={"content_hash": "d" * 64}, seeds=(cp.Seed(seed, via),),
                                     subject_artifact_id=seed if via == "dependency" else None, **kwargs)


def test_hard_soft_mix_gives_native_severities_paths_and_preserved_set():
    snap = _snapshot({k: _row(k) for k in "sabcu"}, [("a", "s", "hard"), ("b", "s", "soft"), ("c", "a", "hard")])
    preview = _preview(snap)
    got = {a.artifact_id: (a.severity, a.edit_request_will_open, len(a.path)) for a in preview.affected}
    assert got == {"a": ("invalidated", True, 1), "b": ("review_required", False, 1), "c": ("invalidated", True, 2)}
    assert preview.coverage == "COMPLETE" and [p.artifact_id for p in preview.preserved] == ["u"]
    assert preview.unknown_edges == () and preview.blockers == ()


def test_preview_hash_is_deterministic_and_bound_to_the_basis():
    artifacts = {k: _row(k) for k in "sa"}
    first = _preview(_snapshot(artifacts, [("a", "s", "hard")]))
    assert first.preview_hash == _preview(_snapshot(artifacts, [("a", "s", "hard")])).preview_hash
    moved = _preview(_snapshot({**artifacts, "a": _row("a", version=2)}, [("a", "s", "hard")]))
    assert moved.basis.basis_digest != first.basis.basis_digest and moved.preview_hash != first.preview_hash


@pytest.mark.parametrize("case, reason, blocker", [
    ("dangling", "UNREADABLE", None),
    ("cross_engagement", "CROSS_ENGAGEMENT", None),
    ("cross_project", "CROSS_ENGAGEMENT", "CROSS_PROJECT_REF"),
])
def test_untrusted_edges_make_coverage_partial_and_withhold_preserved(case, reason, blocker):
    artifacts = {"s": _row("s"), "u": _row("u")}
    outside = ()
    if case == "cross_engagement":
        artifacts["x"] = _row("x", engagement="e2")
    if case == "cross_project":
        artifacts["x"] = _row("x", engagement="e9", project="p9")
        outside = ("x",)
    preview = _preview(_snapshot(artifacts, [("x", "s", "hard")], outside=outside))
    assert [(u.reason, u.to_ref) for u in preview.unknown_edges] == [(reason, "x")]
    assert preview.coverage == "PARTIAL" and preview.preserved == ()
    codes = [b.code for b in preview.blockers]
    assert "PRESERVATION_UNPROVEN" in codes
    assert (blocker in codes) if blocker else codes == ["PRESERVATION_UNPROVEN"]


def test_approval_prediction_uses_the_revision_rule():
    protected = _row("a", metadata={"protected_run_id": "run-1", "protected_approval_id": "apr-1"})
    via_row = _row("b")
    approvals = [{"approval_id": "apr-2", "subject_ref": "b", "run_id": "run-2", "status": "pending"}]
    snap = _snapshot({"s": _row("s"), "a": protected, "b": via_row, "c": _row("c")},
                     [("a", "s", "hard"), ("b", "s", "hard"), ("c", "s", "hard")], approvals=approvals)
    stale = {a.artifact_id: a.approval_will_stale for a in _preview(snap).affected}
    assert stale == {"a": True, "b": True, "c": False}


def test_claim_seeds_are_invalidated_without_native_edit_requests():
    snap = _snapshot({k: _row(k) for k in "sd"}, [("d", "s", "hard")])
    preview = _preview(snap, via="claim_join")
    got = {a.artifact_id: (a.via, a.severity, a.edit_request_will_open) for a in preview.affected}
    assert got == {"s": ("claim_join", "invalidated", False), "d": ("dependency", "invalidated", True)}
    assert preview.subject_approval_will_stale is False


def test_basis_that_keeps_moving_raises_conflict(monkeypatch):
    versions = iter(range(1, 10))
    monkeypatch.setattr(cp, "read_snapshot", lambda pid: _snapshot({"s": _row("s", version=next(versions))}, []))
    with pytest.raises(cp.ChangePreviewConflict):
        cp._stable_snapshot("p1")


def test_rights_are_part_of_the_basis():
    base = _snapshot({"s": _row("s")}, [])
    with_rights = cp.PreviewSnapshot(**{**base.__dict__, "rights": (PreviewRightsBinding(rights_id="r1", artifact_id="s", status="active"),)})
    assert cp.compile_basis(base).basis_digest != cp.compile_basis(with_rights).basis_digest


# ---------------------------------------------------------------- DB-backed (E02-style)


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")


def _artifact(pid: str, key: str, depends_on=(), v2=None) -> str:
    response = client.post(f"/projects/{pid}/artifacts", json={"artifact_key": key, "artifact_type": "copy_variant",
                                                              "content_text": key, "depends_on": list(depends_on), "v2": v2 or {}})
    assert response.status_code == 201, response.text
    return response.json()["artifact"]["artifact_id"]


def _graph(pid: str) -> dict[str, str]:
    ids = {"source": _artifact(pid, "source")}
    ids["landing"] = _artifact(pid, "landing", [ids["source"]])
    ids["social"] = _artifact(pid, "social", [ids["landing"]])
    ids["slide"] = _artifact(pid, "slide")
    add_artifact_dependency(ids["slide"], ids["source"], "soft")
    ids["motion"] = _artifact(pid, "motion", [ids["slide"]])
    ids["unrelated"] = _artifact(pid, "unrelated")
    return ids


def _db_state(pid: str) -> tuple:
    with transaction() as db:
        arts = db.execute(f"SELECT artifact_id, version, status FROM {table('agency_artifacts')} WHERE project_id = ? ORDER BY artifact_id", (pid,)).fetchall()
        reqs = db.execute(f"SELECT COUNT(*) AS n FROM {table('artifact_edit_requests')} WHERE project_id = ?", (pid,)).fetchone()
        events = db.execute(f"SELECT COUNT(*) AS n FROM {table('project_events')} WHERE project_id = ?", (pid,)).fetchone()
    return tuple((r["artifact_id"], r["version"], r["status"]) for r in arts), reqs["n"], events["n"]


def test_preview_predicts_the_real_revision_exactly_and_writes_nothing():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    before = _db_state(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={"content_text": "v2"})
    assert _db_state(pid) == before, "a preview must not write"
    assert preview.coverage == "COMPLETE"
    assert [p.artifact_id for p in preview.preserved] == [ids["unrelated"]]

    revised = client.post(f"/projects/{pid}/artifacts/{ids['source']}/revisions", json={"expected_version": 1, "content_text": "v2"})
    assert revised.status_code == 200, revised.text
    actual = {a["artifact_id"]: a["status"] for a in revised.json()["blast_radius"]["affected"]}
    predicted = {a.artifact_id: a.severity for a in preview.affected}
    assert predicted == actual  # recall 1.0 and no false positives
    assert {ids["landing"], ids["social"], ids["slide"], ids["motion"]} == set(actual)
    assert actual[ids["slide"]] == actual[ids["motion"]] == "review_required"
    assert len(revised.json()["blast_radius"]["remediation_requests"]) == sum(a.edit_request_will_open for a in preview.affected)
    assert get_artifact(ids["unrelated"])["status"] == "draft"


def test_preview_goes_stale_once_the_project_changes():
    pid = new_project()["project_id"]
    ids = _graph(pid)
    preview = cp.preview_artifact_change(project_id=pid, artifact_id=ids["source"], proposed_change={"content_text": "v2"})
    cp.assert_preview_current(preview)
    client.post(f"/projects/{pid}/artifacts/{ids['unrelated']}/revisions", json={"expected_version": 1, "content_text": "x"})
    with pytest.raises(cp.StalePreviewBasis):
        cp.assert_preview_current(preview)


def test_other_projects_cannot_preview_this_artifact():
    pid = new_project()["project_id"]
    source = _artifact(pid, "source")
    other = new_project("Other")["project_id"]
    with pytest.raises(ProjectNotFoundError):
        cp.preview_artifact_change(project_id=other, artifact_id=source, proposed_change={})


def _content_item(pid: str) -> tuple[dict, dict]:
    claims = [{"claim_id": "c1", "text": "Roasted within 48 hours.", "evidence_refs": ["ev:roast-log"], "verification": "VERIFIED"}]
    atom = client.post(f"/projects/{pid}/content/atoms", json={"title": "Roast", "claims": claims}).json()["atom"]
    item = client.post(f"/projects/{pid}/content/items", json={"atom_id": atom["atom_id"], "kind": "social_post", "channel": "linkedin"})
    assert item.status_code == 201, item.text
    return atom, item.json()["item"]


def test_claim_preview_seeds_from_the_join_and_follows_dependencies():
    pid = new_project()["project_id"]
    atom, item = _content_item(pid)
    derivative = _artifact(pid, "derivative", [item["artifact_id"]])
    preview = cp.preview_claim_change(project_id=pid, atom_id=atom["atom_id"], claim_id="c1", proposed_change={"text": "Roasted within 24 hours."})
    got = {a.artifact_id: (a.via, a.severity) for a in preview.affected}
    assert got == {item["artifact_id"]: ("claim_join", "invalidated"), derivative: ("dependency", "invalidated")}
    assert preview.subject_ref.ref == f"claim:{atom['atom_id']}#c1" and preview.coverage == "COMPLETE"
    assert [(e.claim_id, e.state) for e in preview.basis.evidence_bindings] == [("c1", "RESOLVED")]


def test_hidden_claim_edge_yields_partial_not_complete():
    pid = new_project()["project_id"]
    atom, _ = _content_item(pid)
    hidden = _artifact(pid, "brand-book-page", v2={"evidence_refs": ["ev:roast-log"]})
    preview = cp.preview_claim_change(project_id=pid, atom_id=atom["atom_id"], claim_id="c1", proposed_change={})
    assert [(u.reason, u.to_ref) for u in preview.unknown_edges] == [("UNMODELED_RELATION", hidden)]
    assert preview.coverage == "PARTIAL" and preview.preserved == ()


def test_unknown_claim_is_not_found():
    pid = new_project()["project_id"]
    atom, _ = _content_item(pid)
    with pytest.raises(ProjectNotFoundError):
        cp.preview_claim_change(project_id=pid, atom_id=atom["atom_id"], claim_id="ghost", proposed_change={})
