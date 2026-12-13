"""C02 change preview: what a change would affect, computed without writing.

One semantics: the closure is ``agency_kernel.affected_closure`` (the BFS a
real revision runs), approval selection is ``approval_by_subject`` and
``staleness_target`` (what a real revision stales). The preview reads a
project snapshot with no LIMIT, assembles the result with a pure function,
and re-reads the basis to prove nothing moved underneath it.

Declared domain: this project, ``hard`` and ``soft`` edges, and the
``ContentItem`` claim join (C01). ``coverage`` is COMPLETE only inside that
domain and only when no unknown edge was found. A preview authorizes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence
from urllib.parse import quote, unquote

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.project_os.models import (
    AffectedArtifact,
    ChangePreview,
    PreviewApprovalBinding,
    PreviewArtifactHead,
    PreviewBasis,
    PreviewBlocker,
    PreviewEdge,
    PreviewEvidenceBinding,
    PreviewRightsBinding,
    PreviewSubjectRef,
    SemanticArtifactRef,
    UnknownEdge,
)
from services.langgraph.persistence.agency_kernel import (
    AffectedClosure,
    _row_to_record,
    affected_closure,
    approval_by_subject,
    get_artifact,
    staleness_target,
)
from services.langgraph.persistence.approvals import list_approvals_for_subject_refs
from services.langgraph.persistence.database import normalize_record, table, transaction
from services.langgraph.persistence.project_ops import (
    _item_links,
    artifacts_expressing_claim,
    get_content_atom,
    semantic_refs_for_artifact,
)
from services.langgraph.persistence.projects import (
    ProjectNotFoundError,
    _scoped_artifact,
    list_asset_rights,
    require_project_workspace,
)

BASIS_READ_ATTEMPTS = 3  # the first read plus at most two retries


class ChangePreviewConflict(RuntimeError):
    """The basis kept moving while it was being read (CONFLICT_RETRY_EXHAUSTED)."""


class StalePreviewBasis(RuntimeError):
    """The project changed since the preview was computed (STALE_BASIS)."""


Edge = tuple[str, str, str]  # (artifact_id, depends_on_artifact_id, relationship)


@dataclass(frozen=True)
class PreviewSnapshot:
    project_id: str
    artifacts: dict[str, dict]
    edges: tuple[Edge, ...]
    approvals: tuple[dict, ...]
    rights: tuple[PreviewRightsBinding, ...]
    evidence: tuple[PreviewEvidenceBinding, ...]
    in_project: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Seed:
    artifact_id: str
    via: str  # "dependency" for the revised subject, "claim_join" for a C01 seed


# ------------------------------------------------------------------ basis


def _head(row: Mapping[str, Any]) -> PreviewArtifactHead:
    return PreviewArtifactHead(
        artifact_id=row["artifact_id"], version=int(row["version"]),
        content_hash=row.get("content_hash") or None, status=str(row["status"]),
    )


def _approval_binding(row: Mapping[str, Any]) -> PreviewApprovalBinding:
    return PreviewApprovalBinding(
        approval_id=row["approval_id"], subject_ref=row["subject_ref"], subject_version_ref=row.get("subject_version_ref"),
        subject_hash=row.get("subject_hash"), status=str(row.get("status") or "pending"), decision=row.get("decision"),
    )


def compile_basis(snapshot: PreviewSnapshot) -> PreviewBasis:
    """The facts a preview depends on, with digests that change if any of them do."""
    heads = tuple(_head(snapshot.artifacts[a]) for a in sorted(snapshot.in_project))
    body = {
        "artifact_heads": heads,
        "edge_digest": canonical_hash([list(edge) for edge in snapshot.edges]),
        "approval_bindings": tuple(sorted((_approval_binding(a) for a in snapshot.approvals), key=lambda b: b.approval_id)),
        "rights_bindings": tuple(sorted(snapshot.rights, key=lambda r: r.rights_id)),
        "evidence_bindings": tuple(sorted(snapshot.evidence, key=lambda e: (e.artifact_id, e.claim_id, e.evidence_ref))),
    }
    return PreviewBasis(**body, basis_digest=canonical_hash(body))


# ------------------------------------------------------------------ closure


def _lookup(edges: Iterable[Edge]):
    by_upstream: dict[str, list[tuple[str, str]]] = {}
    for dependent, upstream, relationship in edges:
        by_upstream.setdefault(upstream, []).append((dependent, relationship))
    for rows in by_upstream.values():
        rows.sort()
    return lambda upstream_id: by_upstream.get(upstream_id, [])


def _rank(severity: str) -> int:
    return 2 if severity == "invalidated" else 1


def _merge_closures(seeds: Sequence[Seed], edges: Sequence[Edge]) -> dict[str, tuple[str, str, tuple[Edge, ...]]]:
    """``artifact_id -> (severity, via, path)``; the strongest severity wins, then seed order."""
    lookup = _lookup(edges)
    merged: dict[str, tuple[str, str, tuple[Edge, ...]]] = {}
    for seed in seeds:
        if seed.via == "claim_join":
            merged[seed.artifact_id] = ("invalidated", "claim_join", ())
    for seed in seeds:
        closure: AffectedClosure = affected_closure(seed.artifact_id, lookup)
        for artifact_id, severity in closure.severity.items():
            prior = merged.get(artifact_id)
            if prior is None or _rank(severity) > _rank(prior[0]):
                merged[artifact_id] = (severity, "dependency", tuple(closure.path(artifact_id)))
    return merged


# ------------------------------------------------------------------ classification


@dataclass
class _Findings:
    unknown: list[UnknownEdge] = field(default_factory=list)
    blockers: list[PreviewBlocker] = field(default_factory=list)


def _classify(snapshot: PreviewSnapshot, artifact_id: str, path: tuple[Edge, ...], findings: _Findings) -> bool:
    """Record what can't be trusted about one affected node; ``False`` drops it from ``affected``."""
    upstream = path[-1][1] if path else None
    row = snapshot.artifacts.get(artifact_id)
    if row is None:
        findings.unknown.append(UnknownEdge(from_ref=upstream or artifact_id, to_ref=artifact_id, reason="UNREADABLE"))
        return False
    if artifact_id not in snapshot.in_project:
        findings.unknown.append(UnknownEdge(from_ref=upstream or artifact_id, to_ref=artifact_id, reason="CROSS_ENGAGEMENT"))
        findings.blockers.append(PreviewBlocker(code="CROSS_PROJECT_REF", ref=artifact_id, detail="dependent lies outside this project"))
        return False
    parent = snapshot.artifacts.get(upstream) if upstream else None
    if parent is not None and parent.get("engagement_id") != row.get("engagement_id"):
        findings.unknown.append(UnknownEdge(from_ref=upstream, to_ref=artifact_id, reason="CROSS_ENGAGEMENT"))
    return True


def _will_stale(snapshot: PreviewSnapshot, approvals: Mapping[str, dict], artifact_id: str) -> bool:
    row = snapshot.artifacts.get(artifact_id)
    if row is None:
        return False
    run_id, approval_id = staleness_target(row, approvals.get(artifact_id))
    return bool(run_id and approval_id)


def _affected_entry(snapshot, approvals, artifact_id, severity, via, path) -> AffectedArtifact:
    return AffectedArtifact(
        artifact_id=artifact_id, version=int(snapshot.artifacts[artifact_id]["version"]), severity=severity, via=via,
        path=tuple(PreviewEdge(artifact_id=a, depends_on_artifact_id=u, relationship=r) for a, u, r in path),
        approval_will_stale=_will_stale(snapshot, approvals, artifact_id),
        edit_request_will_open=severity == "invalidated" and via == "dependency",
    )


def _preserved(snapshot: PreviewSnapshot, touched: set[str]) -> tuple[SemanticArtifactRef, ...]:
    return tuple(
        SemanticArtifactRef(artifact_id=a, version=int(snapshot.artifacts[a]["version"]),
                            content_hash=snapshot.artifacts[a].get("content_hash") or None)
        for a in sorted(snapshot.in_project - touched)
    )


def _dedupe(items: Iterable[Any], key) -> tuple:
    unique = {key(item): item for item in items}
    return tuple(unique[k] for k in sorted(unique))


# ------------------------------------------------------------------ assembly (pure)


def compile_change_preview(
    snapshot: PreviewSnapshot,
    *,
    subject_ref: PreviewSubjectRef,
    proposed_change: Mapping[str, Any],
    seeds: Sequence[Seed],
    unmodeled: Sequence[UnknownEdge] = (),
    subject_artifact_id: Optional[str] = None,
) -> ChangePreview:
    """Pure: the same snapshot and inputs always give the same ``preview_hash``."""
    approvals = approval_by_subject(snapshot.approvals)
    findings = _Findings(unknown=list(unmodeled))
    affected = []
    for artifact_id, (severity, via, path) in sorted(_merge_closures(seeds, snapshot.edges).items()):
        if _classify(snapshot, artifact_id, path, findings):
            affected.append(_affected_entry(snapshot, approvals, artifact_id, severity, via, path))
    unknown = _dedupe(findings.unknown, lambda u: (u.reason, u.from_ref, u.to_ref or ""))
    coverage = "COMPLETE" if not unknown else "PARTIAL"
    touched = {a.artifact_id for a in affected} | {s.artifact_id for s in seeds}
    if coverage != "COMPLETE":
        findings.blockers.append(PreviewBlocker(code="PRESERVATION_UNPROVEN", ref=subject_ref.ref,
                                                detail="unknown edges exist, so unaffected artifacts are not listed as preserved"))
    body = {
        "project_id": snapshot.project_id, "subject_ref": subject_ref,
        "proposed_change_digest": canonical_hash(dict(proposed_change)), "basis": compile_basis(snapshot),
        "subject_approval_will_stale": bool(subject_artifact_id) and _will_stale(snapshot, approvals, subject_artifact_id),
        "affected": tuple(affected), "preserved": _preserved(snapshot, touched) if coverage == "COMPLETE" else (),
        "unknown_edges": unknown, "coverage": coverage,
        "blockers": _dedupe(findings.blockers, lambda b: (b.code, b.ref, b.detail)),
    }
    return ChangePreview(**body, preview_hash=canonical_hash(body))


# ------------------------------------------------------------------ reads


def _project_artifacts(project_id: str) -> dict[str, dict]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('agency_artifacts')} WHERE project_id = ? ORDER BY artifact_id", (project_id,)).fetchall()
    return {record["artifact_id"]: record for record in (_row_to_record(row, "agency_artifacts") for row in rows)}


def _project_edges(project_id: str) -> tuple[Edge, ...]:
    """Every edge touching the project, unbounded: no LIMIT, so nothing is truncated."""
    scope = f"SELECT artifact_id FROM {table('agency_artifacts')} WHERE project_id = ?"
    with transaction() as db:
        rows = db.execute(
            f"SELECT artifact_id, depends_on_artifact_id, relationship FROM {table('artifact_dependencies')} "
            f"WHERE artifact_id IN ({scope}) OR depends_on_artifact_id IN ({scope}) "
            "ORDER BY depends_on_artifact_id, artifact_id",
            (project_id, project_id),
        ).fetchall()
    return tuple((r["artifact_id"], r["depends_on_artifact_id"], r["relationship"]) for r in map(normalize_record, rows))


def _evidence(project_id: str) -> tuple[PreviewEvidenceBinding, ...]:
    artifact_ids = sorted({link.item.artifact_id for link in _item_links(project_id) if link.item.artifact_id})
    bindings = []
    for artifact_id in artifact_ids:
        for claim in semantic_refs_for_artifact(project_id=project_id, artifact_id=artifact_id).claims:
            state = "RESOLVED" if claim.verification == "VERIFIED" else "UNRESOLVED"
            bindings.extend(PreviewEvidenceBinding(artifact_id=artifact_id, claim_id=claim.claim_id, evidence_ref=ref, state=state)
                            for ref in claim.evidence_refs)
    return tuple(bindings)


def read_snapshot(project_id: str) -> PreviewSnapshot:
    artifacts = _project_artifacts(project_id)
    in_project = frozenset(artifacts)
    edges = _project_edges(project_id)
    for endpoint in sorted({e for edge in edges for e in edge[:2]} - in_project):
        outside = get_artifact(endpoint)
        if outside is not None:
            artifacts[endpoint] = outside
    rights = tuple(PreviewRightsBinding(rights_id=r.rights_id, artifact_id=r.artifact_id, status=r.status, expires_at=r.expires_at)
                   for r in list_asset_rights(project_id))
    return PreviewSnapshot(
        project_id=project_id, artifacts=artifacts, edges=edges,
        approvals=tuple(list_approvals_for_subject_refs(project_id, sorted(in_project))),
        rights=rights, evidence=_evidence(project_id), in_project=in_project,
    )


def _stable_snapshot(project_id: str) -> PreviewSnapshot:
    """Read until two consecutive reads agree on the basis digest (at most 3 reads)."""
    snapshot = read_snapshot(project_id)
    for _ in range(BASIS_READ_ATTEMPTS - 1):
        again = read_snapshot(project_id)
        if compile_basis(again).basis_digest == compile_basis(snapshot).basis_digest:
            return again
        snapshot = again
    raise ChangePreviewConflict("CONFLICT_RETRY_EXHAUSTED: the project kept changing while the preview was read")


# ------------------------------------------------------------------ entry points


def _artifact_subject(snapshot: PreviewSnapshot, artifact_id: str) -> PreviewSubjectRef:
    """The subject as the stabilized snapshot saw it, so subject and basis name the same revision."""
    row = snapshot.artifacts[artifact_id]
    return PreviewSubjectRef(ref=artifact_id, version=int(row["version"]), content_hash=row.get("content_hash") or None)


def preview_artifact_change(*, project_id: str, artifact_id: str, proposed_change: Mapping[str, Any]) -> ChangePreview:
    """Preview revising ``artifact_id`` (the Project OS revision path). Writes nothing."""
    _scoped_artifact(artifact_id, project_id)  # scope check only: 404 parity for other projects
    snapshot = _stable_snapshot(project_id)
    if artifact_id not in snapshot.in_project:
        raise ProjectNotFoundError(f"artifact {artifact_id} not found in project")
    return compile_change_preview(
        snapshot, subject_ref=_artifact_subject(snapshot, artifact_id),
        proposed_change=proposed_change, seeds=(Seed(artifact_id, "dependency"),), subject_artifact_id=artifact_id,
    )


def _unmodeled_claim_edges(snapshot: PreviewSnapshot, claim_ref: str, evidence: set[str], seeds: set[str]) -> list[UnknownEdge]:
    """Artifacts that cite the claim's evidence without a content item joining them to it."""
    found = []
    for artifact_id in sorted(snapshot.in_project - seeds):
        v2 = (snapshot.artifacts[artifact_id].get("metadata") or {}).get("v2") or {}
        if evidence & set(v2.get("evidence_refs") or ()):
            found.append(UnknownEdge(from_ref=claim_ref, to_ref=artifact_id, reason="UNMODELED_RELATION"))
    return found


@dataclass(frozen=True)
class _ClaimInputs:
    subject_ref: PreviewSubjectRef
    evidence_refs: frozenset[str]
    seeds: tuple[str, ...]


def _claim_ref(atom_id: str, claim_id: str) -> str:
    """``claim:<atom_id>#<claim_id>`` with both parts percent-encoded, so ``#`` in an id can't split it wrongly."""
    return f"claim:{quote(atom_id, safe='')}#{quote(claim_id, safe='')}"


def _parse_claim_ref(ref: str) -> tuple[str, str]:
    encoded_atom, _, encoded_claim = ref[len("claim:"):].partition("#")
    return unquote(encoded_atom), unquote(encoded_claim)


def _read_claim(project_id: str, atom_id: str, claim_id: str) -> Optional[_ClaimInputs]:
    """The claim's head atom and its C01 seeds, or ``None`` when the claim is gone."""
    atom = get_content_atom(atom_id)
    claim = next((c for c in atom.claims if c.claim_id == claim_id), None) if atom and atom.project_id == project_id else None
    if claim is None:
        return None
    seeds = tuple(artifacts_expressing_claim(project_id=project_id, claim_id=claim_id, atom_id=atom_id))
    subject = PreviewSubjectRef(ref=_claim_ref(atom_id, claim_id), version=atom.version, content_hash=atom.content_hash)
    return _ClaimInputs(subject_ref=subject, evidence_refs=frozenset(claim.evidence_refs), seeds=seeds)


def _stable_claim(project_id: str, atom_id: str, claim_id: str) -> tuple[_ClaimInputs, PreviewSnapshot]:
    """Claim inputs and snapshot that agree: the claim is re-read after the snapshot and must not have moved."""
    for _ in range(BASIS_READ_ATTEMPTS):
        before = _read_claim(project_id, atom_id, claim_id)
        if before is None:
            raise ProjectNotFoundError("claim not found in project")
        snapshot = _stable_snapshot(project_id)
        if _read_claim(project_id, atom_id, claim_id) == before:
            return before, snapshot
    raise ChangePreviewConflict("CONFLICT_RETRY_EXHAUSTED: the claim kept changing while the preview was read")


def preview_claim_change(*, project_id: str, atom_id: str, claim_id: str, proposed_change: Mapping[str, Any]) -> ChangePreview:
    """Preview changing one claim: seeds are its C01 joins, then native propagation. Writes nothing."""
    require_project_workspace(project_id)
    claim, snapshot = _stable_claim(project_id, atom_id, claim_id)
    ref = claim.subject_ref.ref
    return compile_change_preview(
        snapshot, subject_ref=claim.subject_ref,
        proposed_change=proposed_change, seeds=tuple(Seed(a, "claim_join") for a in claim.seeds),
        unmodeled=_unmodeled_claim_edges(snapshot, ref, set(claim.evidence_refs), set(claim.seeds)),
    )


def _subject_current(preview: ChangePreview) -> bool:
    """Artifact subjects are in the basis heads; a claim subject is checked against its atom head."""
    ref = preview.subject_ref.ref
    if not ref.startswith("claim:"):
        return True
    atom_id, claim_id = _parse_claim_ref(ref)
    current = _read_claim(preview.project_id, atom_id, claim_id)
    return current is not None and current.subject_ref == preview.subject_ref


def assert_preview_current(preview: ChangePreview) -> None:
    """Raise ``StalePreviewBasis`` if anything the preview depended on has changed, its subject included."""
    if not _subject_current(preview):
        raise StalePreviewBasis("STALE_BASIS: the previewed claim changed or no longer exists")
    if compile_basis(read_snapshot(preview.project_id)).basis_digest != preview.basis.basis_digest:
        raise StalePreviewBasis("STALE_BASIS: the project changed after this preview was computed")


# ------------------------------------------------------------------ binding a revision to a preview


def revision_change_payload(
    *,
    content_text: Optional[str] = None,
    content_hash: Optional[str] = None,
    storage_uri: Optional[str] = None,
    v2_patch: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """The canonical ``proposed_change`` for an artifact revision.

    Preview a revision with exactly this payload: a revision bound to the
    preview recomputes it from its own arguments and refuses a mismatch, so
    a preview of one edit can't admit another.
    """
    payload = {"content_text": content_text, "content_hash": content_hash,
               "storage_uri": storage_uri, "v2_patch": dict(v2_patch) if v2_patch else None}
    return {key: value for key, value in payload.items() if value is not None}


def assert_revision_payload_matches(preview: ChangePreview, payload: Mapping[str, Any]) -> None:
    if canonical_hash(dict(payload)) != preview.proposed_change_digest:
        raise StalePreviewBasis("STALE_BASIS: the revision differs from the change that was previewed")


def _expected_outcome(preview: ChangePreview) -> tuple[dict[str, str], int, int]:
    """What the preview promised: in-project severities, edit requests, staled approvals."""
    affected = {a.artifact_id: a.severity for a in preview.affected}
    edit_requests = sum(a.edit_request_will_open for a in preview.affected)
    staled = sum(a.approval_will_stale for a in preview.affected) + int(preview.subject_approval_will_stale)
    return affected, edit_requests, staled


def _unclaimed_unknown(preview: ChangePreview) -> set[str]:
    """Unknown-edge nodes the preview did not also list as affected."""
    claimed = {a.artifact_id for a in preview.affected}
    return {edge.to_ref for edge in preview.unknown_edges if edge.to_ref and edge.to_ref not in claimed}


def _within(realized: int, expected: int, slack: int) -> bool:
    return expected <= realized <= expected + slack


def assert_revision_matches_preview(preview: ChangePreview, revision: Mapping[str, Any]) -> None:
    """Called inside the revision's transaction, after it ran: refuse a blast radius the preview didn't show.

    Under PostgreSQL READ COMMITTED a concurrent commit (a new edge, an
    approval) can become visible between the freshness check and
    propagation. Comparing what actually happened with what was previewed
    turns that race into ``StalePreviewBasis``, and the caller's transaction
    rolls the whole revision back.

    One inclusion policy on both sides: every artifact the preview listed in
    ``affected`` is compared, including one that is also an unknown edge (a
    cross-engagement dependent). Only unknown-edge nodes the preview did not
    list are left out, since it made no claim about them; each may account for
    at most one extra edit request and one extra staled approval.
    """
    radius = revision["blast_radius"]
    unclaimed = _unclaimed_unknown(preview)
    realized = {a["artifact_id"]: a["status"] for a in radius["affected"] if a["artifact_id"] not in unclaimed}
    slack = sum(1 for a in radius["affected"] if a["artifact_id"] in unclaimed)
    staled = len(radius["certificate"].get("staled_approval_ids") or ())
    expected, edit_requests, expected_staled = _expected_outcome(preview)
    if realized != expected or not _within(len(radius["remediation_requests"]), edit_requests, slack) \
            or not _within(staled, expected_staled, slack):
        raise StalePreviewBasis("STALE_BASIS: the revision's blast radius differs from the preview; recompute it")
