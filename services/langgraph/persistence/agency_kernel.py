from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from services.langgraph.agency.kernel.ontology import (
    assert_department_owns,
    resolve_artifact_type,
    resolve_department,
)
from services.langgraph.agency.reliability import PolicyEffect, ProductionTrustKernel
from services.langgraph.persistence.tenancy import ensure_tenant_project
from services.langgraph.persistence.database import (
    atomic_transaction,
    decode_json,
    json_param,
    normalize_record,
    table,
    transaction,
)
from services.langgraph.persistence.idempotency import hash_payload
from services.langgraph.persistence.trust_kernel import DatabaseReliabilityStore

_JSON_FIELDS = {
    "engagements": ("constraints", "permissions", "metadata"),
    "workstreams": ("dependencies", "acceptance_criteria", "permissions", "metadata"),
    "agency_evidence": ("payload", "metadata"),
    "agency_decisions": ("alternatives", "selected_option", "evidence_ids", "assumptions", "affected_artifact_ids", "confidence"),
    "agency_artifacts": ("assumptions", "validation", "approval", "metadata"),
}

# Dynamic SQL identifiers (table/column names) cannot be bound as parameters.
# Every dynamic identifier used below is constrained to these closed allowlists
# so an unexpected value can never reach statement construction (defense in
# depth: callers use these helpers only with the same literal constants).
_KERNEL_ENTITIES = frozenset(_JSON_FIELDS)
_KERNEL_ID_COLUMNS = frozenset({"engagement_id", "workstream_id", "evidence_id", "decision_id", "artifact_id"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_record(row: Any, entity: str) -> dict:
    record = normalize_record(row)
    for field in _JSON_FIELDS.get(entity, ()):
        if field in record:
            default = [] if field in {"dependencies", "acceptance_criteria", "permissions", "alternatives", "evidence_ids", "assumptions", "affected_artifact_ids"} else {}
            record[field] = decode_json(record.get(field), default)
    return record


def _get(entity: str, id_column: str, value: str) -> Optional[dict]:
    if entity not in _KERNEL_ENTITIES:
        raise ValueError(f"Unknown agency kernel entity: {entity}")
    if id_column not in _KERNEL_ID_COLUMNS:
        raise ValueError(f"Unknown agency kernel id column: {id_column}")
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table(entity)} WHERE {id_column} = ?", (value,)).fetchone()
    return _row_to_record(row, entity) if row else None


def _trust_kernel() -> ProductionTrustKernel:
    return ProductionTrustKernel(DatabaseReliabilityStore())


def _record_trust_policy(
    *,
    decision_id: str,
    tenant_id: str,
    project_id: str,
    subject_ref: str,
    action: str,
    target: str,
    policy_input: dict[str, Any],
) -> None:
    trust = _trust_kernel()
    trust.bind_project(tenant_id=tenant_id, project_id=project_id)
    trust.record_policy_decision(
        tenant_id=tenant_id,
        project_id=project_id,
        decision_id=decision_id,
        subject_ref=subject_ref,
        action=action,
        target=target,
        policy_version="amc-trust/v1",
        policy_input=policy_input,
        effect=PolicyEffect.ALLOW,
    )


def create_engagement(
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    objective: str,
    desired_outcome: str,
    *,
    status: str = "intake",
    constraints: Optional[dict] = None,
    permissions: Optional[dict] = None,
    metadata: Optional[dict] = None,
) -> dict:
    now = _now()
    with transaction(write=True) as db:
        ensure_tenant_project(db, tenant_id, project_id)
        db.execute(
            f"""
            INSERT INTO {table('engagements')}
            (engagement_id, tenant_id, project_id, objective, desired_outcome, status, constraints, permissions, metadata, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                engagement_id,
                tenant_id,
                project_id,
                objective,
                desired_outcome,
                status,
                json_param(constraints or {}),
                json_param(permissions or {}),
                json_param(metadata or {}),
                now,
                now,
            ),
        )
    record = get_engagement(engagement_id)
    if record is None:
        raise RuntimeError("Engagement insert succeeded but record could not be read back")
    _record_trust_policy(
        decision_id=f"policy-engagement-create-{engagement_id}",
        tenant_id=tenant_id,
        project_id=project_id,
        subject_ref=engagement_id,
        action="engagement.create",
        target=status,
        policy_input={"objective": objective, "desired_outcome": desired_outcome, "status": status},
    )
    return record


def get_engagement(engagement_id: str) -> Optional[dict]:
    return _get("engagements", "engagement_id", engagement_id)


def list_engagements(tenant_id: str, project_id: Optional[str] = None, limit: int = 100) -> list[dict]:
    query = f"SELECT * FROM {table('engagements')} WHERE tenant_id = ?"
    params: list[Any] = [tenant_id]
    if project_id is not None:
        query += " AND project_id = ?"
        params.append(project_id)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(limit, 500)))
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_row_to_record(row, "engagements") for row in rows]


def create_workstream(
    workstream_id: str,
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    department: str,
    objective: str,
    *,
    status: str = "ready",
    dependencies: Optional[list[str]] = None,
    acceptance_criteria: Optional[list[str]] = None,
    permissions: Optional[list[str]] = None,
    metadata: Optional[dict] = None,
) -> dict:
    _assert_engagement_scope(engagement_id, tenant_id, project_id)
    # N1: the department must belong to the closed agency vocabulary. Storing an
    # unrecognized department would make downstream ownership and release
    # questions unanswerable.
    department = resolve_department(department).value
    now = _now()
    with transaction(write=True) as db:
        ensure_tenant_project(db, tenant_id, project_id)
        db.execute(
            f"""
            INSERT INTO {table('workstreams')}
            (workstream_id, engagement_id, tenant_id, project_id, department, objective, status, dependencies, acceptance_criteria, permissions, metadata, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workstream_id,
                engagement_id,
                tenant_id,
                project_id,
                department,
                objective,
                status,
                json_param(dependencies or []),
                json_param(acceptance_criteria or []),
                json_param(permissions or []),
                json_param(metadata or {}),
                now,
                now,
            ),
        )
    record = get_workstream(workstream_id)
    if record is None:
        raise RuntimeError("Workstream insert succeeded but record could not be read back")
    _record_trust_policy(
        decision_id=f"policy-workstream-create-{workstream_id}",
        tenant_id=tenant_id,
        project_id=project_id,
        subject_ref=workstream_id,
        action="workstream.create",
        target=department,
        policy_input={"engagement_id": engagement_id, "department": department, "status": status},
    )
    return record


def get_workstream(workstream_id: str) -> Optional[dict]:
    return _get("workstreams", "workstream_id", workstream_id)


def create_evidence(
    evidence_id: str,
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    evidence_type: str,
    claim: str,
    epistemic_status: str,
    confidence: float,
    *,
    source_ref: Optional[str] = None,
    collected_at: Optional[str] = None,
    freshness_seconds: Optional[int] = None,
    payload: Optional[dict] = None,
    metadata: Optional[dict] = None,
) -> dict:
    _assert_engagement_scope(engagement_id, tenant_id, project_id)
    collected_at = collected_at or _now()
    with transaction(write=True) as db:
        ensure_tenant_project(db, tenant_id, project_id)
        db.execute(
            f"""
            INSERT INTO {table('agency_evidence')}
            (evidence_id, engagement_id, tenant_id, project_id, evidence_type, source_ref, claim, epistemic_status, confidence, collected_at, freshness_seconds, payload, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evidence_id,
                engagement_id,
                tenant_id,
                project_id,
                evidence_type,
                source_ref,
                claim,
                epistemic_status,
                confidence,
                collected_at,
                freshness_seconds,
                json_param(payload or {}),
                json_param(metadata or {}),
            ),
        )
    record = get_evidence(evidence_id)
    if record is None:
        raise RuntimeError("Evidence insert succeeded but record could not be read back")
    return record


def get_evidence(evidence_id: str) -> Optional[dict]:
    return _get("agency_evidence", "evidence_id", evidence_id)


def create_decision(
    decision_id: str,
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    question: str,
    confidence: dict,
    *,
    alternatives: Optional[list] = None,
    selected_option: Any = None,
    evidence_ids: Optional[list[str]] = None,
    assumptions: Optional[list[str]] = None,
    affected_artifact_ids: Optional[list[str]] = None,
    status: str = "proposed",
    approver: Optional[str] = None,
) -> dict:
    _assert_engagement_scope(engagement_id, tenant_id, project_id)
    now = _now()
    with transaction(write=True) as db:
        ensure_tenant_project(db, tenant_id, project_id)
        db.execute(
            f"""
            INSERT INTO {table('agency_decisions')}
            (decision_id, engagement_id, tenant_id, project_id, question, alternatives, selected_option, evidence_ids, assumptions, affected_artifact_ids, confidence, status, approver, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision_id,
                engagement_id,
                tenant_id,
                project_id,
                question,
                json_param(alternatives or []),
                json_param(selected_option),
                json_param(evidence_ids or []),
                json_param(assumptions or []),
                json_param(affected_artifact_ids or []),
                json_param(confidence),
                status,
                approver,
                now,
                now,
            ),
        )
    record = get_decision(decision_id)
    if record is None:
        raise RuntimeError("Decision insert succeeded but record could not be read back")
    return record


def get_decision(decision_id: str) -> Optional[dict]:
    return _get("agency_decisions", "decision_id", decision_id)


def create_artifact(
    artifact_id: str,
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    artifact_type: str,
    owner_department: str,
    *,
    workstream_id: Optional[str] = None,
    subtype: Optional[str] = None,
    version: int = 1,
    status: str = "draft",
    content_location: Optional[str] = None,
    content_hash: Optional[str] = None,
    semantic_fingerprint: Optional[str] = None,
    assumptions: Optional[list[str]] = None,
    validation: Optional[dict] = None,
    approval: Optional[dict] = None,
    metadata: Optional[dict] = None,
) -> dict:
    _assert_engagement_scope(engagement_id, tenant_id, project_id)
    # N1: artifact type and owning department must both be known, and the
    # department must actually own that type. Ownership is exclusive, so this
    # is decidable at write time rather than argued about at release time.
    artifact_type = resolve_artifact_type(artifact_type).value
    owner_department = resolve_department(owner_department).value
    assert_department_owns(owner_department, artifact_type)
    if workstream_id is not None:
        workstream = get_workstream(workstream_id)
        if not workstream or workstream["engagement_id"] != engagement_id:
            raise ValueError("workstream_id must belong to the artifact engagement")
    now = _now()
    with transaction(write=True) as db:
        ensure_tenant_project(db, tenant_id, project_id)
        db.execute(
            f"""
            INSERT INTO {table('agency_artifacts')}
            (artifact_id, engagement_id, tenant_id, project_id, workstream_id, artifact_type, subtype, owner_department, version, status, content_location, content_hash, semantic_fingerprint, assumptions, validation, approval, metadata, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                engagement_id,
                tenant_id,
                project_id,
                workstream_id,
                artifact_type,
                subtype,
                owner_department,
                version,
                status,
                content_location,
                content_hash,
                semantic_fingerprint,
                json_param(assumptions or []),
                json_param(validation or {}),
                json_param(approval or {}),
                json_param(metadata or {}),
                now,
                now,
            ),
        )
    record = get_artifact(artifact_id)
    if record is None:
        raise RuntimeError("Artifact insert succeeded but record could not be read back")
    _record_trust_policy(
        decision_id=f"policy-artifact-create-{artifact_id}-v{version}",
        tenant_id=tenant_id,
        project_id=project_id,
        subject_ref=artifact_id,
        action="artifact.create",
        target=artifact_type,
        policy_input={
            "engagement_id": engagement_id,
            "workstream_id": workstream_id,
            "owner_department": owner_department,
            "version": version,
            "status": status,
            "content_hash": content_hash,
            "semantic_fingerprint": semantic_fingerprint,
        },
    )
    return record


def get_artifact(artifact_id: str) -> Optional[dict]:
    return _get("agency_artifacts", "artifact_id", artifact_id)


def ensure_artifact_dependency(artifact_id: str, depends_on_artifact_id: str, relationship: str = "hard") -> dict:
    with transaction() as db:
        row = db.execute(
            f"SELECT artifact_id, depends_on_artifact_id, relationship FROM {table('artifact_dependencies')} WHERE artifact_id = ? AND depends_on_artifact_id = ?",
            (artifact_id, depends_on_artifact_id),
        ).fetchone()
    if row:
        return normalize_record(row)
    return add_artifact_dependency(artifact_id, depends_on_artifact_id, relationship)


def _dependency_would_cycle(artifact_id: str, depends_on_artifact_id: str) -> bool:
    queue: deque[str] = deque([depends_on_artifact_id])
    visited: set[str] = set()
    with transaction() as db:
        while queue:
            current = queue.popleft()
            if current == artifact_id:
                return True
            if current in visited:
                continue
            visited.add(current)
            rows = db.execute(
                f"SELECT depends_on_artifact_id FROM {table('artifact_dependencies')} WHERE artifact_id = ? ORDER BY depends_on_artifact_id",
                (current,),
            ).fetchall()
            queue.extend(row["depends_on_artifact_id"] for row in rows)
    return False


def add_artifact_dependency(artifact_id: str, depends_on_artifact_id: str, relationship: str = "hard") -> dict:
    if artifact_id == depends_on_artifact_id:
        raise ValueError("An artifact cannot depend on itself")
    artifact = get_artifact(artifact_id)
    upstream = get_artifact(depends_on_artifact_id)
    if not artifact or not upstream:
        raise ValueError("Both artifacts must exist before a dependency can be added")
    if artifact["engagement_id"] != upstream["engagement_id"]:
        raise ValueError("Artifact dependencies cannot cross engagement boundaries")
    if relationship not in {"hard", "soft"}:
        raise ValueError("relationship must be 'hard' or 'soft'")
    if _dependency_would_cycle(artifact_id, depends_on_artifact_id):
        raise ValueError("Artifact dependency would create a cycle")
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('artifact_dependencies')} (artifact_id, depends_on_artifact_id, relationship, created_at) VALUES (?, ?, ?, ?)",
            (artifact_id, depends_on_artifact_id, relationship, _now()),
        )
    _record_trust_policy(
        decision_id=f"policy-artifact-dependency-{artifact_id}-{depends_on_artifact_id}",
        tenant_id=artifact["tenant_id"],
        project_id=artifact["project_id"],
        subject_ref=artifact_id,
        action="artifact.add_dependency",
        target=depends_on_artifact_id,
        policy_input={"relationship": relationship, "engagement_id": artifact["engagement_id"]},
    )
    return {
        "artifact_id": artifact_id,
        "depends_on_artifact_id": depends_on_artifact_id,
        "relationship": relationship,
    }


def artifact_dependency_graph(engagement_id: str) -> dict:
    with transaction() as db:
        nodes = db.execute(
            f"SELECT artifact_id, artifact_type, version, status FROM {table('agency_artifacts')} WHERE engagement_id = ? ORDER BY artifact_id",
            (engagement_id,),
        ).fetchall()
        edges = db.execute(
            f"""
            SELECT d.artifact_id, d.depends_on_artifact_id, d.relationship
            FROM {table('artifact_dependencies')} d
            JOIN {table('agency_artifacts')} a ON a.artifact_id = d.artifact_id
            WHERE a.engagement_id = ?
            ORDER BY d.depends_on_artifact_id, d.artifact_id
            """,
            (engagement_id,),
        ).fetchall()
    return {
        "engagement_id": engagement_id,
        "nodes": [normalize_record(row) for row in nodes],
        "edges": [normalize_record(row) for row in edges],
    }


def _propagation_decision_id(artifact_id: str, version: int, severity: dict[str, str]) -> str:
    return f"policy-artifact-propagation-{artifact_id}-v{version}-{hash_payload(severity)}"


DependentsLookup = Callable[[str], Iterable[tuple[str, str]]]


@dataclass(frozen=True)
class AffectedClosure:
    """Result of the one propagation semantics, shared by revision and preview.

    ``severity`` maps each descendant to ``invalidated`` or ``review_required``.
    ``parent`` maps it to the ``(upstream_id, relationship)`` edge that set its
    final severity, so a path back to the source can be reconstructed.
    """

    severity: dict[str, str]
    parent: dict[str, tuple[str, str]]

    def path(self, artifact_id: str) -> list[tuple[str, str, str]]:
        """Edges ``(dependent, upstream, relationship)`` from the source down to ``artifact_id``."""
        edges: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        current = artifact_id
        while current in self.parent and current not in seen:
            seen.add(current)
            upstream, relationship = self.parent[current]
            edges.append((current, upstream, relationship))
            current = upstream
        return list(reversed(edges))


def affected_closure(source_id: str, dependents: DependentsLookup) -> AffectedClosure:
    """Pure BFS over reverse dependency edges; performs no reads or writes itself.

    ``dependents(id)`` yields ``(dependent_id, relationship)`` for every edge
    whose upstream is ``id``. A hard edge from an invalidated node invalidates;
    anything else is review_required; the strongest result wins.
    """
    severity: dict[str, str] = {}
    parent: dict[str, tuple[str, str]] = {}
    queue: deque[tuple[str, str]] = deque([(source_id, "invalidated")])
    visited_states: set[tuple[str, str]] = set()
    while queue:
        current_id, current_severity = queue.popleft()
        if (current_id, current_severity) in visited_states:
            continue
        visited_states.add((current_id, current_severity))
        for dependent_id, relationship in dependents(current_id):
            next_severity = "invalidated" if current_severity == "invalidated" and relationship == "hard" else "review_required"
            prior = severity.get(dependent_id)
            if prior == "invalidated" or prior == next_severity:
                continue
            severity[dependent_id] = next_severity
            parent[dependent_id] = (current_id, relationship)
            queue.append((dependent_id, next_severity))
    return AffectedClosure(severity=severity, parent=parent)


def dependents_reader(db: Any) -> DependentsLookup:
    """Unbounded reverse-edge reader for ``affected_closure`` inside one transaction."""
    def read(upstream_id: str) -> list[tuple[str, str]]:
        rows = db.execute(
            f"SELECT artifact_id, relationship FROM {table('artifact_dependencies')} WHERE depends_on_artifact_id = ? ORDER BY artifact_id",
            (upstream_id,),
        ).fetchall()
        return [(row["artifact_id"], row["relationship"]) for row in rows]
    return read


def propagate_artifact_change(artifact_id: str) -> list[dict]:
    source = get_artifact(artifact_id)
    if not source:
        raise ValueError("Artifact not found")

    with transaction() as db:
        severity = affected_closure(artifact_id, dependents_reader(db)).severity

    now = _now()
    with transaction(write=True) as db:
        for dependent_id in sorted(severity):
            db.execute(
                f"UPDATE {table('agency_artifacts')} SET status = ?, updated_at = ? WHERE artifact_id = ? AND engagement_id = ?",
                (severity[dependent_id], now, dependent_id, source["engagement_id"]),
            )
    if severity:
        _record_trust_policy(
            # Bound to the source version: revising the same upstream twice
            # invalidates the same descendants, and an unversioned id collided
            # with the first (immutable) decision.
            decision_id=_propagation_decision_id(artifact_id, int(source["version"]), severity),
            tenant_id=source["tenant_id"],
            project_id=source["project_id"],
            subject_ref=artifact_id,
            action="artifact.propagate_change",
            target=source["status"],
            policy_input={"affected": severity, "engagement_id": source["engagement_id"]},
        )

    return [
        {"artifact_id": dependent_id, "status": severity[dependent_id]}
        for dependent_id in sorted(severity)
    ]


def approval_by_subject(approvals: Iterable[dict]) -> dict[str, dict]:
    """One approval per subject_ref, as revision selects it.

    ``approvals`` arrive newest first, and a later entry overwrites an earlier
    one, so the oldest non-stale approval per subject is the one acted on.
    The preview reuses this so it cannot disagree with a real revision.
    """
    return {approval["subject_ref"]: approval for approval in approvals}


def staleness_target(impacted: dict, approval: Optional[dict]) -> tuple[Optional[str], Optional[str]]:
    """``(run_id, approval_id)`` a revision touching ``impacted`` would act on.

    Shared by ``record_artifact_revision`` and the read-only change preview, so
    the preview predicts exactly the approvals a real revision stales: none
    unless a run is known, and only the approval named here.
    """
    metadata = impacted.get("metadata") or {}
    run_id = metadata.get("protected_run_id") or (approval or {}).get("run_id")
    approval_id = metadata.get("protected_approval_id") or (approval or {}).get("approval_id")
    return run_id, approval_id


class StaleArtifactVersionError(ValueError):
    """A revision was based on a version that is no longer the head."""


def record_artifact_revision(
    artifact_id: str,
    *,
    content_hash: Optional[str] = None,
    semantic_fingerprint: Optional[str] = None,
    content_location: Optional[str] = None,
    expected_version: Optional[int] = None,
) -> dict:
    """Revise an artifact and everything the change touches as ONE commit.

    The version CAS, descendant statuses, approval staleness, lineage
    remediation and trust-policy records join a single ``atomic_transaction``:
    a crash at any point leaves either all of them or none (R06). Callers
    already inside an atomic scope join it, so their own writes commit with it.
    """
    with atomic_transaction():
        return _record_artifact_revision_in_scope(
            artifact_id, content_hash=content_hash, semantic_fingerprint=semantic_fingerprint,
            content_location=content_location, expected_version=expected_version,
        )


def _record_artifact_revision_in_scope(
    artifact_id: str,
    *,
    content_hash: Optional[str],
    semantic_fingerprint: Optional[str],
    content_location: Optional[str],
    expected_version: Optional[int],
) -> dict:
    source = get_artifact(artifact_id)
    if not source:
        raise ValueError("Artifact not found")
    base_version = int(source["version"]) if expected_version is None else int(expected_version)
    if base_version != int(source["version"]):
        raise StaleArtifactVersionError(
            f"artifact {artifact_id} is at v{source['version']}, edit was based on v{base_version}"
        )

    next_version = base_version + 1
    changed_version_ref = f"{artifact_id}:v{next_version}"
    now = _now()
    with transaction(write=True) as db:
        # Compare-and-set on the version: two concurrent edits based on the
        # same head cannot both win. The losing writer sees rowcount 0.
        cursor = db.execute(
            f"""
            UPDATE {table('agency_artifacts')}
            SET version = ?, status = ?, content_hash = COALESCE(?, content_hash),
                semantic_fingerprint = COALESCE(?, semantic_fingerprint),
                content_location = COALESCE(?, content_location),
                updated_at = ?
            WHERE artifact_id = ? AND version = ?
            """,
            (
                next_version,
                "draft",
                content_hash,
                semantic_fingerprint,
                content_location,
                now,
                artifact_id,
                base_version,
            ),
        )
        if cursor.rowcount != 1:
            raise StaleArtifactVersionError(
                f"artifact {artifact_id} changed concurrently; edit was based on v{base_version}"
            )

    updated = get_artifact(artifact_id)
    if updated is None:
        raise RuntimeError("Artifact revision succeeded but record could not be read back")

    affected = propagate_artifact_change(artifact_id)
    impacted_ids = [artifact_id, *[item["artifact_id"] for item in affected]]

    from services.langgraph.persistence.approvals import list_approvals_for_subject_refs, mark_approval_stale
    from services.langgraph.persistence.lineage import create_lineage_remediation

    approvals = list_approvals_for_subject_refs(updated["project_id"], impacted_ids)
    approvals_by_subject = approval_by_subject(approvals)
    staled_approval_ids: list[str] = []

    for impacted_id in impacted_ids:
        impacted = get_artifact(impacted_id)
        if not impacted:
            continue
        run_id, approval_id = staleness_target(impacted, approvals_by_subject.get(impacted_id))
        if not run_id:
            continue
        if approval_id:
            mark_approval_stale(
                approval_id,
                f"artifact_version_changed:{changed_version_ref}",
            )
            staled_approval_ids.append(approval_id)
        create_lineage_remediation(
            tenant_id=updated["tenant_id"],
            project_id=updated["project_id"],
            run_id=run_id,
            approval_id=approval_id,
            artifact_id=impacted_id,
            artifact_version_ref=f"{impacted_id}:v{impacted['version']}",
            changed_artifact_id=artifact_id,
            changed_version_ref=changed_version_ref,
            reason="PROTECTED_ARTIFACT_VERSION_CHANGED",
            payload={
                "changed_artifact_id": artifact_id,
                "changed_version_ref": changed_version_ref,
                "affected_artifact_id": impacted_id,
                "affected_artifact_status": impacted["status"],
            },
        )

    _record_trust_policy(
        decision_id=f"policy-artifact-revision-{artifact_id}-v{next_version}",
        tenant_id=updated["tenant_id"],
        project_id=updated["project_id"],
        subject_ref=artifact_id,
        action="artifact.record_revision",
        target=changed_version_ref,
        policy_input={
            "artifact_id": artifact_id,
            "version": next_version,
            "content_hash": content_hash,
            "semantic_fingerprint": semantic_fingerprint,
            "affected_artifact_ids": impacted_ids,
        },
    )
    from services.langgraph.agency.delivery.blast_radius import blast_radius_certificate
    from services.langgraph.persistence.delivery import dependency_edges

    decision_refs = [f"policy-artifact-revision-{artifact_id}-v{next_version}"]
    if affected:
        decision_refs.append(
            _propagation_decision_id(artifact_id, next_version, {item["artifact_id"]: item["status"] for item in affected})
        )
    return {
        "artifact": updated,
        "changed_version_ref": changed_version_ref,
        "affected": affected,
        # A record of the decision above, built after it was made; it cannot
        # change what was invalidated.
        "certificate": blast_radius_certificate(
            changed_artifact_id=artifact_id,
            changed_version_ref=changed_version_ref,
            before_hash=source.get("content_hash"),
            after_hash=updated.get("content_hash"),
            affected=affected,
            reason_edges=dependency_edges(impacted_ids),
            staled_approval_ids=staled_approval_ids,
            projectos_decision_refs=decision_refs,
        ),
    }


def create_or_revise_protected_run_artifact(
    *,
    run_id: str,
    tenant_id: str,
    project_id: str,
    approval_id: Optional[str],
    content_hash: str,
    synthetic: bool = False,
) -> dict:
    engagement_id = f"eng-lineage-{run_id}"
    artifact_id = f"art-protected-{run_id}"
    if not get_engagement(engagement_id):
        create_engagement(
            engagement_id,
            tenant_id,
            project_id,
            "Protected runtime artifact lineage",
            "Canonical protected artifact for ambient lineage invalidation",
            status="active",
        )
    artifact = get_artifact(artifact_id)
    if artifact is None:
        created = create_artifact(
            artifact_id,
            engagement_id,
            tenant_id,
            project_id,
            "campaign_package",
            "growth",
            status="approved",
            content_hash=content_hash,
            metadata={
                "protected_run_id": run_id,
                "protected_approval_id": approval_id,
                "canonical_protected_artifact": True,
                **({"synthetic_protected_artifact": True} if synthetic else {}),
            },
        )
        return {
            "artifact": created,
            "changed_version_ref": f"{artifact_id}:v{created['version']}",
            "affected": [],
            "created": True,
            "changed": True,
        }
    if artifact.get("content_hash") == content_hash:
        return {
            "artifact": artifact,
            "changed_version_ref": f"{artifact_id}:v{artifact['version']}",
            "affected": [],
            "created": False,
            "changed": False,
        }
    revised = record_artifact_revision(artifact_id, content_hash=content_hash)
    revised["created"] = False
    revised["changed"] = True
    return revised


def create_or_revise_artifact(
    *,
    artifact_id: str,
    engagement_id: str,
    tenant_id: str,
    project_id: str,
    artifact_type: str,
    owner_department: str,
    content_hash: str,
    content_location: Optional[str] = None,
    semantic_fingerprint: Optional[str] = None,
    status_on_create: str = "draft",
    subtype: Optional[str] = None,
    metadata: Optional[dict] = None,
) -> dict:
    artifact = get_artifact(artifact_id)
    if artifact is None:
        created = create_artifact(
            artifact_id,
            engagement_id,
            tenant_id,
            project_id,
            artifact_type,
            owner_department,
            subtype=subtype,
            status=status_on_create,
            content_hash=content_hash,
            content_location=content_location,
            semantic_fingerprint=semantic_fingerprint,
            metadata=metadata,
        )
        return {
            "artifact": created,
            "changed_version_ref": f"{artifact_id}:v{created['version']}",
            "affected": [],
            "created": True,
            "changed": True,
        }
    if (
        artifact.get("content_hash") == content_hash
        and artifact.get("content_location") == content_location
        and artifact.get("semantic_fingerprint") == semantic_fingerprint
    ):
        return {
            "artifact": artifact,
            "changed_version_ref": f"{artifact_id}:v{artifact['version']}",
            "affected": [],
            "created": False,
            "changed": False,
        }
    revised = record_artifact_revision(
        artifact_id,
        content_hash=content_hash,
        semantic_fingerprint=semantic_fingerprint,
        content_location=content_location,
    )
    revised["created"] = False
    revised["changed"] = True
    return revised


def _assert_engagement_scope(engagement_id: str, tenant_id: str, project_id: str) -> None:
    engagement = get_engagement(engagement_id)
    if not engagement:
        raise ValueError("Engagement not found")
    if engagement["tenant_id"] != tenant_id or engagement["project_id"] != project_id:
        raise ValueError("Engagement tenant/project scope mismatch")
