"""Memory, KnowledgeOps, provider profiles, growth experiments, learning.

The learning ledger is the compiled-agency ``LearningLedger``, persisted: each
tenant's chain is replayed from ``learning_signals`` and every append goes
through ``LearningLedger.append`` so quarantine, protected-target and evidence
rules are exactly the ones the planner already enforces.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional
from uuid import uuid4

from services.langgraph.agency.compiled.learning import (
    ALLOWED_HEURISTICS,
    PROTECTED_TARGETS,
    LearningLedger,
    LearningSignal,
)
from services.langgraph.agency.project_os.knowledge import (
    PROMOTION_SCORE_FLOOR,
    PipelineOutcome,
    SourceDocument,
    promotion_authority,
    run_pipeline,
)
from services.langgraph.agency.project_os.calendar import parse_ts
from services.langgraph.agency.project_os.memory import (
    MemoryPolicyError,
    WriteDecision,
    can_promote,
    decide_write,
    resolve,
    validate_placement,
)
from services.langgraph.agency.project_os.research import (
    ACQUISITION_SUBJECT_PREFIX,
    DECISION_SUBJECT_PREFIX,
    EvidenceRefStatus,
    classify_evidence,
    decision_blockers,
    parse_evidence_ref,
)
from services.langgraph.agency.project_os.improvement import EXPERIMENT_METRIC
from services.langgraph.agency.project_os.models import (
    GrowthExperiment,
    KnowledgeCapsuleMeta,
    KnowledgeClaim,
    MemoryRecord,
    ProviderCapabilityProfile,
)
from services.langgraph.agency.project_os.vocabulary import LEARNING_PROMOTION_STAGES
from services.langgraph.agency.project_os.workspace import canonical_json, sha256_bytes
from services.langgraph.persistence.database import atomic_transaction, decode_json, is_postgres, json_param, normalize_record, table, transaction
from services.langgraph.persistence.learning_evidence import (
    EVIDENCE_PREFIX,
    assert_plain_refs,
    assert_shareable,
    holding_evidence,
)
from services.langgraph.persistence.performance_claims import PROMOTION_FIELDS, assert_measured, mark_outdated
from services.langgraph.persistence.projects import ProjectConflictError, ProjectNotFoundError, require_project_workspace


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _list(value: Any) -> list:
    return list(decode_json(value, []) or [])


def _dict(value: Any) -> dict:
    return dict(decode_json(value, {}) or {})


def _ensure_tenant(db: Any, tenant_id: str) -> None:
    db.execute(
        f"INSERT INTO {table('tenants')} (tenant_id, name) VALUES (?, ?) ON CONFLICT (tenant_id) DO NOTHING",
        (tenant_id, tenant_id),
    )


# --------------------------------------------------------------------------
# Memory
# --------------------------------------------------------------------------


def _memory(row: Any) -> MemoryRecord:
    r = normalize_record(row)
    return MemoryRecord(
        memory_id=r["memory_id"], tenant_id=r["tenant_id"], project_id=r.get("project_id"), thread_id=r.get("thread_id"),
        scope=r["scope"], authority=r["authority"], subject_key=r["subject_key"], body=_dict(r.get("body")),
        source_refs=tuple(_list(r.get("source_refs"))), fresh_until=str(r["fresh_until"]) if r.get("fresh_until") else None,
        status=r["status"], supersedes=r.get("supersedes"), content_hash=r["content_hash"], created_by=r["created_by"],
        created_at=str(r["created_at"]),
    )


def _active_for_subject(db: Any, *, tenant_id: str, project_id: Optional[str], subject_key: str) -> list[MemoryRecord]:
    if project_id is None:
        rows = db.execute(
            f"SELECT * FROM {table('memory_records')} WHERE tenant_id = ? AND project_id IS NULL AND subject_key = ? AND status = 'ACTIVE'",
            (tenant_id, subject_key),
        ).fetchall()
    else:
        rows = db.execute(
            f"SELECT * FROM {table('memory_records')} WHERE tenant_id = ? AND project_id = ? AND subject_key = ? AND status = 'ACTIVE'",
            (tenant_id, project_id, subject_key),
        ).fetchall()
    return [_memory(row) for row in rows]


def _lock_subject(db: Any, tenant_id: str, project_id: Optional[str], subject_key: str) -> None:
    """One writer at a time per subject. A SQLite write transaction already holds the whole database."""
    if is_postgres():
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-memory|{tenant_id}|{project_id}|{subject_key}",))


def _decide(authority: str, content_hash: str, active: list[MemoryRecord]) -> WriteDecision:
    """The same content confirmed again after its date has passed is a new record: reading already ignores the old one."""
    decision = decide_write(authority=authority, content_hash=content_hash, active=active)
    if decision.status != "DUPLICATE":
        return decision
    held = next(record for record in active if record.memory_id == decision.supersedes)
    expired = bool(held.fresh_until) and parse_ts(held.fresh_until) < datetime.now(timezone.utc)
    return WriteDecision("ACTIVE", held.memory_id, None) if expired else decision


def write_memory(
    *,
    tenant_id: str,
    actor: str,
    scope: str,
    authority: str,
    subject_key: str,
    body: Mapping[str, Any],
    project_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    source_refs: Iterable[str] = (),
    fresh_until: Optional[str] = None,
    promoted_from: Optional[str] = None,
) -> dict[str, Any]:
    if any(field in body for field in PROMOTION_FIELDS):
        raise MemoryPolicyError("promoted_from and promoted_by are filled in when a record is promoted; they cannot be written")
    validate_placement(scope=scope, authority=authority, project_id=project_id, thread_id=thread_id)
    if scope == "M1_BRAND_CANON" and not list(source_refs):
        raise MemoryPolicyError("brand canon must cite its approved source (e.g. the brand_core version ref)")
    guard_strategy_decision(tenant_id=tenant_id, project_id=project_id, authority=authority, subject_key=subject_key, body=body)
    if scope == "M0_AGENCY":
        assert_shareable(tenant_id, [subject_key, dict(body)])
        assert_plain_refs(source_refs := list(source_refs))
    if scope == "M5_PERFORMANCE" and authority == "VERIFIED_EVIDENCE":
        assert_measured(tenant_id, project_id, body, source_refs := list(source_refs))
    if project_id is not None:
        require_project_workspace(project_id)
    if promoted_from is not None:
        body = {**body, "promoted_from": promoted_from, "promoted_by": actor}
    content_hash = sha256_bytes(canonical_json({"scope": scope, "subject": subject_key, "body": dict(body)}))
    with atomic_transaction() as db:
        _ensure_tenant(db, tenant_id)
        _lock_subject(db, tenant_id, project_id, subject_key)
        active = mark_outdated(tenant_id, project_id, _active_for_subject(db, tenant_id=tenant_id, project_id=project_id, subject_key=subject_key))
        decision = _decide(authority, content_hash, active)
        if decision.status == "DUPLICATE":
            existing = next(record for record in active if record.memory_id == decision.supersedes)
            return {"memory": existing, "status": "DUPLICATE", "reason": decision.reason}
        if decision.supersedes:
            db.execute(f"UPDATE {table('memory_records')} SET status = 'SUPERSEDED' WHERE memory_id = ?", (decision.supersedes,))
        memory_id = f"mem-{uuid4().hex}"
        db.execute(
            f"""
            INSERT INTO {table('memory_records')}
            (memory_id, tenant_id, project_id, thread_id, scope, authority, subject_key, body, source_refs, fresh_until, status, supersedes, content_hash, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (memory_id, tenant_id, project_id, thread_id, scope, authority, subject_key, json_param(dict(body)),
             json_param(sorted(set(source_refs))), fresh_until, decision.status, decision.supersedes, content_hash, actor, _now()),
        )
        row = db.execute(f"SELECT * FROM {table('memory_records')} WHERE memory_id = ?", (memory_id,)).fetchone()
    return {"memory": _memory(row), "status": decision.status, "reason": decision.reason}


def list_memory(*, tenant_id: str, project_id: Optional[str], scope: Optional[str] = None, status: Optional[str] = None) -> list[MemoryRecord]:
    if project_id is None:
        query = f"SELECT * FROM {table('memory_records')} WHERE tenant_id = ? AND project_id IS NULL"
        params: list[Any] = [tenant_id]
    else:
        query = f"SELECT * FROM {table('memory_records')} WHERE tenant_id = ? AND project_id = ?"
        params = [tenant_id, project_id]
    if scope:
        query += " AND scope = ?"
        params.append(scope)
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY subject_key, created_at"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return mark_outdated(tenant_id, project_id, [_memory(row) for row in rows])


def resolve_memory(*, tenant_id: str, project_id: str, subject_key: str, now: Optional[datetime] = None) -> dict[str, Any]:
    """Project memory first; agency memory (M0) only fills a gap, never overrides."""
    with transaction() as db:
        rows = db.execute(
            f"""
            SELECT * FROM {table('memory_records')}
            WHERE tenant_id = ? AND subject_key = ? AND (project_id = ? OR project_id IS NULL)
            """,
            (tenant_id, subject_key, project_id),
        ).fetchall()
    records = mark_outdated(tenant_id, project_id, [_memory(row) for row in rows])
    result = resolve(records, now=now or datetime.now(timezone.utc))
    winner = result["winner"]
    return {**result, "winner": winner.model_dump(mode="json") if winner else None}


def get_memory(*, memory_id: str, project_id: Optional[str]) -> MemoryRecord:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('memory_records')} WHERE memory_id = ?", (memory_id,)).fetchone()
    if row is None:
        raise ProjectNotFoundError("memory record not found")
    record = _memory(row)
    if record.project_id != project_id:
        raise ProjectNotFoundError("memory record not found in this project")
    return record


def _promotion_scope(record: MemoryRecord, to_authority: str) -> str:
    """Canon is proposed as ordinary project memory, because its own scope holds nothing but canon."""
    if to_authority != "BRAND_CANON" or record.scope.value != "M2_PROJECT":
        return record.scope.value
    if not record.source_refs:
        raise MemoryPolicyError("brand canon must cite its approved source (e.g. the brand_core version ref)")
    return "M1_BRAND_CANON"


def _close_proposals(record: MemoryRecord) -> None:
    """The promoted proposal and any older one for the subject are settled; a newer one still waits for its own decision."""
    with transaction(write=True) as db:
        db.execute(
            f"""
            UPDATE {table('memory_records')} SET status = 'SUPERSEDED'
            WHERE tenant_id = ? AND project_id = ? AND subject_key = ? AND scope = 'M2_PROJECT' AND authority = 'WORKING_CONTEXT'
              AND status IN ('ACTIVE', 'QUARANTINED')
              AND created_at <= (SELECT p.created_at FROM {table('memory_records')} p WHERE p.memory_id = ?)
            """,
            (record.tenant_id, record.project_id, record.subject_key, record.memory_id),
        )


def promote_memory(*, memory_id: str, to_authority: str, actor: str, project_id: Optional[str]) -> MemoryRecord:
    """Check, write and close as one step, so two approvers cannot settle the same subject against each other."""
    seen = get_memory(memory_id=memory_id, project_id=project_id)
    with atomic_transaction() as db:
        _lock_subject(db, seen.tenant_id, project_id, seen.subject_key)
        return _promote_locked(get_memory(memory_id=memory_id, project_id=project_id), to_authority=to_authority, actor=actor)


def _promote_locked(record: MemoryRecord, *, to_authority: str, actor: str) -> MemoryRecord:
    scope = _promotion_scope(record, to_authority)
    can_promote(scope=scope, from_authority=record.authority.value, to_authority=to_authority)
    if record.status.value not in {"ACTIVE", "QUARANTINED"}:
        raise ProjectConflictError("this proposal is no longer open: it was already decided or replaced")
    result = write_memory(
        tenant_id=record.tenant_id, actor=actor, scope=scope, authority=to_authority, subject_key=record.subject_key,
        body={key: value for key, value in record.body.items() if key not in PROMOTION_FIELDS}, project_id=record.project_id,
        promoted_from=record.memory_id,
        thread_id=record.thread_id, source_refs=(*record.source_refs, f"memory:{record.memory_id}"), fresh_until=record.fresh_until,
    )
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('memory_records')} SET status = 'SUPERSEDED' WHERE memory_id = ? AND status <> 'SUPERSEDED'", (record.memory_id,))
    if record.scope.value == "M2_PROJECT" and result["status"] != "QUARANTINED":
        _close_proposals(record)
    return result["memory"]


def invalidate_memory(*, memory_id: str, project_id: Optional[str]) -> None:
    with transaction(write=True) as db:
        # Choose the predicate here: an untyped "? IS NULL" parameter is rejected by PostgreSQL.
        scope, params = ("project_id IS NULL", (memory_id,)) if project_id is None else ("project_id = ?", (memory_id, project_id))
        cursor = db.execute(f"UPDATE {table('memory_records')} SET status = 'INVALIDATED' WHERE memory_id = ? AND {scope}", params)
        if cursor.rowcount != 1:
            raise ProjectNotFoundError("memory record not found in this scope")


def guard_strategy_decision(*, tenant_id: str, project_id: Optional[str], authority: str, subject_key: str, body: Mapping[str, Any]) -> None:
    """A strategy decision becomes APPROVED_PROJECT_DECISION only when every
    evidence reference it cites resolves to VERIFIED knowledge in this project.
    Proposals (lower authority) may cite unresolved evidence; they are not decisions."""
    if not subject_key.startswith(DECISION_SUBJECT_PREFIX) or authority != "APPROVED_PROJECT_DECISION":
        return
    if project_id is None:
        raise MemoryPolicyError("a strategy decision belongs to a project")
    refs = [str(ref) for ref in (body.get("evidence_refs") or [])]
    blockers = decision_blockers(refs, resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=refs))
    if blockers:
        raise MemoryPolicyError("strategy decision cites evidence that is not verified: " + ", ".join(blockers))


# --------------------------------------------------------------------------
# KnowledgeOps
# --------------------------------------------------------------------------


def _knowledge(row: Any) -> KnowledgeCapsuleMeta:
    r = normalize_record(row)
    return KnowledgeCapsuleMeta(
        item_id=r["item_id"], tenant_id=r["tenant_id"], project_id=r.get("project_id"), domain=r["domain"], source_uri=r["source_uri"],
        rights_class=r["rights_class"], stage=r["stage"], status=r["status"],
        claims=tuple(KnowledgeClaim(**claim) for claim in _list(r.get("claims"))), evidence_score=float(r["evidence_score"]),
        rejection_reasons=tuple(_list(r.get("rejection_reasons"))), content_hash=r["content_hash"],
        fetched_at=str(r["fetched_at"]) if r.get("fetched_at") else None, created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def ingest_knowledge(*, tenant_id: str, document: SourceDocument, project_id: Optional[str] = None, now: Optional[datetime] = None) -> KnowledgeCapsuleMeta:
    if project_id is not None:
        require_project_workspace(project_id)
    with transaction() as db:
        if project_id is None:
            rows = db.execute(f"SELECT * FROM {table('knowledge_items')} WHERE tenant_id = ? AND project_id IS NULL AND status <> 'REJECTED'", (tenant_id,)).fetchall()
        else:
            rows = db.execute(f"SELECT * FROM {table('knowledge_items')} WHERE tenant_id = ? AND (project_id = ? OR project_id IS NULL) AND status <> 'REJECTED'", (tenant_id, project_id)).fetchall()
    existing = [_knowledge(row) for row in rows]
    outcome: PipelineOutcome = run_pipeline(
        document,
        now=now or datetime.now(timezone.utc),
        known_hashes=[item.content_hash for item in existing],
        corpus=[(item.source_uri, claim.text) for item in existing for claim in item.claims],
    )
    item_id = f"kn-{uuid4().hex[:20]}"
    now_s = _now()
    with transaction(write=True) as db:
        _ensure_tenant(db, tenant_id)
        db.execute(
            f"""
            INSERT INTO {table('knowledge_items')}
            (item_id, tenant_id, project_id, domain, source_uri, rights_class, stage, status, claims, evidence_score, rejection_reasons, content_hash, fetched_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, tenant_id, project_id, document.domain, document.source_uri, outcome.rights_class.value, outcome.stage, outcome.status,
             json_param([claim.model_dump(mode="json") for claim in outcome.claims]), outcome.evidence_score,
             json_param(list(outcome.rejection_reasons)), outcome.content_hash, document.fetched_at, now_s, now_s),
        )
        row = db.execute(f"SELECT * FROM {table('knowledge_items')} WHERE item_id = ?", (item_id,)).fetchone()
    return _knowledge(row)


def acquisition_method(db: Any, *, tenant_id: str, project_id: str, item_id: str) -> Optional[str]:
    row = db.execute(
        f"SELECT body FROM {table('memory_records')} WHERE tenant_id = ? AND project_id = ? AND subject_key = ? AND status = 'ACTIVE'",
        (tenant_id, project_id, f"{ACQUISITION_SUBJECT_PREFIX}{item_id}"),
    ).fetchone()
    return _dict(normalize_record(row)["body"]).get("method") if row is not None else None


def resolve_evidence_refs(*, tenant_id: str, project_id: str, refs: Iterable[str]) -> dict[str, EvidenceRefStatus]:
    """Resolve ``knowledge:<item>`` refs inside one tenant AND project. A ref to
    another project's (or tenant's) capsule is MISSING here, never borrowed."""
    statuses: dict[str, EvidenceRefStatus] = {}
    with transaction() as db:
        for ref in refs:
            item_id = parse_evidence_ref(ref)
            if item_id is None:
                statuses[ref] = EvidenceRefStatus.MALFORMED
                continue
            row = db.execute(
                f"SELECT * FROM {table('knowledge_items')} WHERE item_id = ? AND tenant_id = ? AND project_id = ?",
                (item_id, tenant_id, project_id),
            ).fetchone()
            capsule = _knowledge(row) if row is not None else None
            method = acquisition_method(db, tenant_id=tenant_id, project_id=project_id, item_id=item_id) if capsule else None
            statuses[ref] = classify_evidence(capsule, method)
    return statuses


def list_knowledge(*, tenant_id: str, project_id: Optional[str], status: Optional[str] = None) -> list[KnowledgeCapsuleMeta]:
    if project_id is None:
        query, params = f"SELECT * FROM {table('knowledge_items')} WHERE tenant_id = ? AND project_id IS NULL", [tenant_id]
    else:
        query, params = f"SELECT * FROM {table('knowledge_items')} WHERE tenant_id = ? AND project_id = ?", [tenant_id, project_id]
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY created_at DESC, item_id"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_knowledge(row) for row in rows]


def knowledge_for_review(*, item_id: str, tenant_id: str, project_id: Optional[str]) -> KnowledgeCapsuleMeta:
    """The source as it waits for a decision, or why there is nothing here to decide."""
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('knowledge_items')} WHERE item_id = ?", (item_id,)).fetchone()
    if row is None:
        raise ProjectNotFoundError("knowledge item not found")
    item = _knowledge(row)
    if item.tenant_id != tenant_id or item.project_id != project_id:
        raise ProjectNotFoundError("knowledge item not found in this scope")
    if item.status.value != "AWAITING_REVIEW":
        raise ProjectConflictError(f"knowledge item is {item.status.value}, not awaiting review")
    return item


def knowledge_supplier(*, item_id: str, tenant_id: str, project_id: str) -> Optional[str]:
    """Who added a source: the author of its first receipt. Later versions (a promotion) have another
    author and never change the answer. None when no receipt exists, so nothing can be proven."""
    with transaction() as db:
        row = db.execute(
            f"SELECT created_by FROM {table('memory_records')} WHERE tenant_id = ? AND project_id = ? AND subject_key = ?"
            " ORDER BY created_at, memory_id LIMIT 1",
            (tenant_id, project_id, f"{ACQUISITION_SUBJECT_PREFIX}{item_id}"),
        ).fetchone()
    return normalize_record(row)["created_by"] if row is not None else None


def review_knowledge(*, item_id: str, tenant_id: str, project_id: Optional[str], reviewer: str, accept: bool) -> dict[str, Any]:
    """Human REVIEW → PROMOTE. Promotion writes evidence memory; the score
    decides whether it is VERIFIED_EVIDENCE or only WORKING_CONTEXT."""
    item = knowledge_for_review(item_id=item_id, tenant_id=tenant_id, project_id=project_id)
    status = "PROMOTED" if accept else "REJECTED"
    with transaction(write=True) as db:
        db.execute(
            f"UPDATE {table('knowledge_items')} SET status = ?, stage = ?, updated_at = ? WHERE item_id = ? AND status = 'AWAITING_REVIEW'",
            (status, "PROMOTE" if accept else "REVIEW", _now(), item_id),
        )
    memory = None
    if accept and project_id is not None:
        authority = promotion_authority(item.evidence_score)
        memory = write_memory(
            tenant_id=tenant_id, actor=reviewer, scope="M4_EVIDENCE", authority=authority, subject_key=f"knowledge:{item.domain}:{item.item_id}",
            body={"claims": [claim.text for claim in item.claims], "evidence_score": item.evidence_score, "rights_class": item.rights_class.value},
            project_id=project_id, source_refs=(item.source_uri, f"knowledge:{item.item_id}"),
        )["memory"]
    return {"item_id": item_id, "status": status, "memory": memory.model_dump(mode="json") if memory else None,
            "authority_floor": PROMOTION_SCORE_FLOOR}


# --------------------------------------------------------------------------
# Provider capability profiles
# --------------------------------------------------------------------------


def upsert_provider_profile(*, tenant_id: str, profile: Mapping[str, Any]) -> ProviderCapabilityProfile:
    body = {**dict(profile), "tenant_id": tenant_id, "profile_id": profile.get("profile_id") or f"prov-{uuid4().hex[:16]}", "created_at": _now()}
    parsed = ProviderCapabilityProfile.model_validate(body)
    with transaction(write=True) as db:
        _ensure_tenant(db, tenant_id)
        existing = db.execute(
            f"SELECT profile_id, created_at FROM {table('provider_profiles')} WHERE tenant_id = ? AND provider = ? AND model = ? AND task = ?",
            (tenant_id, parsed.provider, parsed.model, parsed.task),
        ).fetchone()
        if existing is not None:
            prior = normalize_record(existing)
            parsed = parsed.model_copy(update={"profile_id": prior["profile_id"], "created_at": str(prior["created_at"])})
            db.execute(
                f"UPDATE {table('provider_profiles')} SET mode = ?, body = ?, last_verified_at = ? WHERE profile_id = ?",
                (parsed.mode.value, json_param(parsed.model_dump(mode="json")), parsed.last_verified_at, parsed.profile_id),
            )
        else:
            db.execute(
                f"INSERT INTO {table('provider_profiles')} (profile_id, tenant_id, provider, model, task, mode, body, last_verified_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (parsed.profile_id, tenant_id, parsed.provider, parsed.model, parsed.task, parsed.mode.value,
                 json_param(parsed.model_dump(mode="json")), parsed.last_verified_at, parsed.created_at),
            )
    return parsed


def list_provider_profiles(tenant_id: str, *, task: Optional[str] = None) -> list[ProviderCapabilityProfile]:
    query = f"SELECT body FROM {table('provider_profiles')} WHERE tenant_id = ?"
    params: list[Any] = [tenant_id]
    if task:
        query += " AND task = ?"
        params.append(task)
    query += " ORDER BY provider, model, task"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [ProviderCapabilityProfile.model_validate(_dict(normalize_record(row)["body"])) for row in rows]


# --------------------------------------------------------------------------
# Growth experiments
# --------------------------------------------------------------------------


def _experiment(row: Any) -> GrowthExperiment:
    r = normalize_record(row)
    return GrowthExperiment(
        experiment_id=r["experiment_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], hypothesis=r["hypothesis"],
        target_metric=r["target_metric"], segment=r["segment"], intervention=r["intervention"], asset_refs=tuple(_list(r.get("asset_refs"))),
        start_at=str(r["start_at"]) if r.get("start_at") else None, end_at=str(r["end_at"]) if r.get("end_at") else None,
        sample_requirement=int(r["sample_requirement"]), status=r["status"],
        observed_result=decode_json(r.get("observed_result"), None), decision=r.get("decision"),
        learning_signal_id=r.get("learning_signal_id"), created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def create_experiment(*, tenant_id: str, project_id: str, spec: Mapping[str, Any]) -> GrowthExperiment:
    require_project_workspace(project_id)
    experiment_id = f"exp-{uuid4().hex[:16]}"
    now = _now()
    with transaction(write=True) as db:
        db.execute(
            f"""
            INSERT INTO {table('growth_experiments')}
            (experiment_id, tenant_id, project_id, hypothesis, target_metric, segment, intervention, asset_refs, start_at, end_at, sample_requirement, status, observed_result, decision, learning_signal_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'DRAFT', NULL, NULL, NULL, ?, ?)
            """,
            (experiment_id, tenant_id, project_id, spec["hypothesis"], spec["target_metric"], spec.get("segment") or "all",
             spec["intervention"], json_param(list(spec.get("asset_refs") or [])), spec.get("start_at"), spec.get("end_at"),
             int(spec.get("sample_requirement") or 1), now, now),
        )
        row = db.execute(f"SELECT * FROM {table('growth_experiments')} WHERE experiment_id = ?", (experiment_id,)).fetchone()
    return _experiment(row)


def list_experiments(project_id: str) -> list[GrowthExperiment]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('growth_experiments')} WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    return [_experiment(row) for row in rows]


def _recorded_result(tenant_id: str, project_id: str, experiment_id: str, ref: str) -> Optional[dict]:
    """The lift and sample size recorded for this experiment under ``ref``, while that evidence holds."""
    if holding_evidence(tenant_id, [ref]).get(ref) != project_id:
        return None
    with transaction() as db:
        row = db.execute(f"SELECT evidence_type, payload FROM {table('agency_evidence')} WHERE evidence_id = ?", (ref[len(EVIDENCE_PREFIX):],)).fetchone()
    payload = _dict(row["payload"])
    matches = row["evidence_type"] == "measurement" and payload.get("metric_input") == EXPERIMENT_METRIC and payload.get("experiment_id") == experiment_id
    return payload if matches else None


def _experiment_decision(experiment: GrowthExperiment, observed: Mapping[str, Any]) -> tuple[str, str]:
    """ADOPT or REJECT only on a recorded, confirmed result of this experiment that says what the caller says."""
    sample, lift = int(observed.get("sample_size") or 0), observed.get("lift")
    if sample < experiment.sample_requirement or lift is None:
        return "INCONCLUSIVE", "SAMPLE_BELOW_REQUIREMENT" if lift is not None else "NO_RESULT"
    recorded = _recorded_result(experiment.tenant_id, experiment.project_id, experiment.experiment_id, str(observed["evidence_ref"]))
    if recorded is None:
        return "INCONCLUSIVE", "EVIDENCE_NOT_VERIFIED"
    if recorded["value"] != float(lift) or recorded["sample_size"] != sample:
        return "INCONCLUSIVE", "EVIDENCE_DOES_NOT_MATCH"
    return ("ADOPT" if float(lift) > 0 else "REJECT"), "MEASURED"


def _close_experiment(experiment_id: str, observed: Mapping[str, Any], decision: str) -> None:
    with transaction(write=True) as db:
        cursor = db.execute(
            f"UPDATE {table('growth_experiments')} SET status = 'CONCLUDED', observed_result = ?, decision = ?, updated_at = ? WHERE experiment_id = ? AND status IN ('DRAFT', 'RUNNING')",
            (json_param(dict(observed)), decision, _now(), experiment_id),
        )
        if cursor.rowcount != 1:
            raise ProjectConflictError("this experiment already has its result; start a new one to test again")


def conclude_experiment(*, project_id: str, experiment_id: str, observed: Mapping[str, Any], actor: str) -> GrowthExperiment:
    """Record an *observed* result, once. Below the declared sample requirement, or without a
    recorded result to check against, the decision is INCONCLUSIVE whatever effect is reported."""
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('growth_experiments')} WHERE experiment_id = ?", (experiment_id,)).fetchone()
    if row is None or _experiment(row).project_id != project_id:
        raise ProjectNotFoundError("experiment not found in project")
    experiment = _experiment(row)
    if not observed.get("evidence_ref"):
        raise ValueError("an observed result needs an evidence_ref (evidence:<id> of its recorded result)")
    decision, why = _experiment_decision(experiment, observed)
    _close_experiment(experiment_id, {**dict(observed), "recorded_by": actor, "decision_reason": why}, decision)
    # The ledger is shared by the tenant, so it gets the outcome and not the experiment's own words.
    signal = append_learning_signal(
        tenant_id=experiment.tenant_id,
        observation=f"A growth experiment concluded {decision} ({why}).",
        evidence_refs=(str(observed["evidence_ref"]),) if why == "MEASURED" else (),
        target_heuristic="estimation_hints",
        fixed_wording=True,
    )
    with transaction(write=True) as db:
        db.execute(f"UPDATE {table('growth_experiments')} SET learning_signal_id = ? WHERE experiment_id = ?", (signal["signal_id"], experiment_id))
        row = db.execute(f"SELECT * FROM {table('growth_experiments')} WHERE experiment_id = ?", (experiment_id,)).fetchone()
    return _experiment(row)


# --------------------------------------------------------------------------
# Learning (persisted LearningLedger + governed promotion)
# --------------------------------------------------------------------------


def _ledger_rows(db: Any, tenant_id: str) -> list[dict]:
    rows = db.execute(f"SELECT * FROM {table('learning_signals')} WHERE tenant_id = ? ORDER BY seq", (tenant_id,)).fetchall()
    return [normalize_record(row) for row in rows]


def load_ledger(tenant_id: str) -> LearningLedger:
    with transaction() as db:
        rows = _ledger_rows(db, tenant_id)
    return LearningLedger.replay(LearningSignal.model_validate(_dict(row["payload"])) for row in rows)


def append_learning_signal(
    *,
    tenant_id: str,
    observation: str,
    evidence_refs: Iterable[str],
    target_heuristic: str,
    run_refs: Iterable[str] = (),
    confidence: Optional[float] = None,
    signal_id: Optional[str] = None,
    fixed_wording: bool = False,
) -> dict[str, Any]:
    """Quarantine one signal. A caller that may repeat itself passes ``signal_id``; the first entry is kept.

    ``fixed_wording`` is for text this code composes itself, which holds nothing a person typed."""
    evidence_refs, run_refs = tuple(evidence_refs), tuple(run_refs)
    if not fixed_wording:
        assert_shareable(tenant_id, observation)
    assert_plain_refs((*evidence_refs, *run_refs, target_heuristic))
    with transaction(write=True) as db:
        _ensure_tenant(db, tenant_id)
        if is_postgres():
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-learning|{tenant_id}",))
        rows = _ledger_rows(db, tenant_id)
        ledger = LearningLedger.replay(LearningSignal.model_validate(_dict(row["payload"])) for row in rows)
        kept = next((entry for entry in ledger.entries(tenant_id) if entry.id == signal_id), None)
        if kept is not None:
            return _signal_summary(kept)
        signal = ledger.append(LearningSignal(
            id=signal_id or f"sig-{uuid4().hex[:20]}", tenant_scope=tenant_id, run_refs=run_refs, observation=observation,
            evidence_refs=evidence_refs, target_heuristic=target_heuristic, confidence=confidence, created_at=_now(),
        ))
        db.execute(
            f"INSERT INTO {table('learning_signals')} (signal_id, tenant_id, seq, status, payload, prev_hash, hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (signal.id, tenant_id, len(rows) + 1, signal.status.value, json_param(signal.model_dump(mode="json")), signal.prev_hash, signal.hash, _now()),
        )
    return _signal_summary(signal)


def _signal_summary(signal: LearningSignal) -> dict[str, Any]:
    return {"signal_id": signal.id, "status": signal.status.value, "hash": signal.hash,
            "governance_proposal": signal.target_heuristic in PROTECTED_TARGETS}


def list_learning_signals(tenant_id: str) -> dict[str, Any]:
    ledger = load_ledger(tenant_id)
    entries = ledger.entries(tenant_id)
    return {
        "chain_valid": ledger.verify_chain(),
        "signals": [entry.model_dump(mode="json") for entry in entries],
        "allowed_heuristics": sorted(ALLOWED_HEURISTICS),
        "protected_targets": sorted(PROTECTED_TARGETS),
    }


def _promotion(row: Any) -> dict:
    record = normalize_record(row)
    record["evidence"] = _dict(record.get("evidence"))
    return record


def start_promotion(*, tenant_id: str, signal_id: str, actor: str) -> dict:
    ledger = load_ledger(tenant_id)
    signal = next((entry for entry in ledger.entries(tenant_id) if entry.id == signal_id), None)
    if signal is None:
        raise ProjectNotFoundError("learning signal not found for tenant")
    if signal.target_heuristic in PROTECTED_TARGETS:
        raise ProjectConflictError("protected targets are never promoted by the learning flow; they stay governance proposals")
    if signal.status.value != "QUARANTINED":
        raise ProjectConflictError(f"only QUARANTINED signals can enter promotion (signal is {signal.status.value})")
    if len(holding_evidence(tenant_id, signal.evidence_refs)) != len(set(signal.evidence_refs)):
        raise ProjectConflictError("a signal can enter promotion only while all its evidence is confirmed and not synthetic")
    promotion_id = f"promo-{uuid4().hex[:16]}"
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('learning_promotions')} (promotion_id, tenant_id, signal_id, stage, status, evidence, approved_by, created_at, updated_at) VALUES (?, ?, ?, 'QUARANTINE', 'IN_PROGRESS', ?, NULL, ?, ?)",
            (promotion_id, tenant_id, signal_id, json_param({"QUARANTINE": {"signal_hash": signal.hash, "recorded_by": actor}}), _now(), _now()),
        )
        row = db.execute(f"SELECT * FROM {table('learning_promotions')} WHERE promotion_id = ?", (promotion_id,)).fetchone()
    return _promotion(row)


_TEST_STAGES = frozenset({"SHADOW_TEST", "DIGITAL_TWIN", "REGRESSION_COMPARISON"})
_APPROVER_STAGES = frozenset({"HUMAN_APPROVAL", "VERSIONED_PROMOTION", "ROLLBACK"})
_STAGE_STATUS = {"GOVERNANCE_PROPOSAL": "AWAITING_HUMAN_APPROVAL", "VERSIONED_PROMOTION": "PROMOTED", "MONITOR": "PROMOTED", "ROLLBACK": "ROLLED_BACK"}
MIN_HELD_OUT_CASES = 2


def get_promotion(*, tenant_id: str, promotion_id: str) -> dict:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('learning_promotions')} WHERE promotion_id = ?", (promotion_id,)).fetchone()
    if row is None or normalize_record(row)["tenant_id"] != tenant_id:
        raise ProjectNotFoundError("promotion not found")
    return _promotion(row)


def promotion_contributors(promotion: Mapping[str, Any]) -> list[Optional[str]]:
    """Everyone who started or tested it. ``None`` is a stage recorded before names were kept."""
    return [stage.get("recorded_by") for stage in promotion["evidence"].values()]


def _next_stage(stage: str, evidence: Mapping[str, Any]) -> str:
    if stage == "MONITOR" and evidence.get("rollback"):
        return "ROLLBACK"
    stages = list(LEARNING_PROMOTION_STAGES)
    return stages[min(stages.index(stage) + 1, stages.index("MONITOR"))]


def _verdict(target: str, evidence: Mapping[str, Any]) -> Optional[bool]:
    """The stated outcome of a stage that has one. A missing or unclear outcome is not a pass."""
    key = "passed" if target in _TEST_STAGES else "approved" if target == "HUMAN_APPROVAL" else None
    if key is None:
        return None
    if not isinstance(evidence.get(key), bool):
        raise ValueError(f"{target} needs an explicit {key}: true or false")
    return evidence[key]


def _require_held_out(current: Mapping[str, Any], evidence: Mapping[str, Any], can_open: Callable[[str], bool]) -> None:
    """A pattern seen once is not a rule: the comparison uses cases the signal was not drawn from, one of them in another project."""
    refs = evidence.get("held_out_refs")
    refs = [str(ref) for ref in refs] if isinstance(refs, list) else []
    signal = next(entry for entry in load_ledger(current["tenant_id"]).entries(current["tenant_id"]) if entry.id == current["signal_id"])
    held = {ref: project for ref, project in holding_evidence(current["tenant_id"], refs).items() if can_open(project)}
    if len(set(refs)) < MIN_HELD_OUT_CASES or set(refs) != set(held) or set(refs) & set(signal.evidence_refs):
        raise ValueError(f"REGRESSION_COMPARISON needs held_out_refs: at least {MIN_HELD_OUT_CASES} confirmed, non-synthetic cases the signal does not cite")
    if not set(held.values()) - set(holding_evidence(current["tenant_id"], signal.evidence_refs).values()):
        raise ValueError("one project is not proof: at least one held-out case must come from another project")


def _stage_entry(previous: Optional[Mapping[str, Any]], evidence: Mapping[str, Any], actor: str) -> dict:
    """What was recorded and by whom. Only MONITOR repeats; its earlier observations stay readable."""
    entry = {**dict(evidence), "recorded_by": actor}
    if previous is None:
        return entry
    last = {key: value for key, value in previous.items() if key != "earlier"}
    return {**entry, "earlier": [*previous.get("earlier", []), last]}


def advance_promotion(*, tenant_id: str, promotion_id: str, evidence: Mapping[str, Any], actor: str, actor_is_approver: bool,
                      can_open: Callable[[str], bool]) -> dict:
    """Move one stage forward. Every stage needs evidence, a test needs an explicit pass on held-out
    cases, and approving, promoting and revoking need an approver. A failed test ends the promotion."""
    current = get_promotion(tenant_id=tenant_id, promotion_id=promotion_id)
    if current["status"] not in {"IN_PROGRESS", "AWAITING_HUMAN_APPROVAL"} and current["stage"] not in {"VERSIONED_PROMOTION", "MONITOR"}:
        raise ProjectConflictError(f"promotion is {current['status']}")
    if not evidence:
        raise ValueError("each promotion stage needs evidence")
    target = _next_stage(current["stage"], evidence)
    if target in _APPROVER_STAGES and not actor_is_approver:
        raise PermissionError(f"{target} requires an approver role")
    verdict = _verdict(target, evidence)
    if target == "REGRESSION_COMPARISON" and verdict:
        _require_held_out(current, evidence, can_open)
    status = "REJECTED" if verdict is False else _STAGE_STATUS.get(target, "IN_PROGRESS")
    approved_by = actor if target == "HUMAN_APPROVAL" and verdict else current.get("approved_by")
    merged = {**current["evidence"], target: _stage_entry(current["evidence"].get(target), evidence, actor)}
    with transaction(write=True) as db:
        cursor = db.execute(
            f"UPDATE {table('learning_promotions')} SET stage = ?, status = ?, evidence = ?, approved_by = ?, updated_at = ? WHERE promotion_id = ? AND stage = ? AND status = ?",
            (target, status, json_param(merged), approved_by, _now(), promotion_id, current["stage"], current["status"]),
        )
        if cursor.rowcount != 1:
            raise ProjectConflictError("the promotion changed while this was being recorded; read it again")
    return get_promotion(tenant_id=tenant_id, promotion_id=promotion_id)


def collect_project_learning(project_id: str) -> dict[str, Any]:
    """AutomatedPostMortem: measured operational facts for a project, each with
    the event or row ids it was computed from. Nothing is inferred."""
    with transaction() as db:
        events = db.execute(f"SELECT event_type, COUNT(*) AS n FROM {table('project_events')} WHERE project_id = ? GROUP BY event_type", (project_id,)).fetchall()
        revisions = db.execute(
            f"SELECT artifact_id, COUNT(*) AS n FROM {table('artifact_versions')} WHERE project_id = ? AND change_kind <> 'create' GROUP BY artifact_id",
            (project_id,),
        ).fetchall()
        attempts = db.execute(f"SELECT state, mode, COUNT(*) AS n FROM {table('publication_attempts')} WHERE project_id = ? GROUP BY state, mode", (project_id,)).fetchall()
        jobs = db.execute(f"SELECT status, COUNT(*) AS n FROM {table('scheduled_jobs')} WHERE project_id = ? GROUP BY status", (project_id,)).fetchall()
    event_counts = {normalize_record(r)["event_type"]: int(normalize_record(r)["n"]) for r in events}
    revision_counts = {normalize_record(r)["artifact_id"]: int(normalize_record(r)["n"]) for r in revisions}
    approvals = event_counts.get("APPROVED", 0)
    rejections = event_counts.get("REJECTED", 0)
    return {
        "project_id": project_id,
        "events": event_counts,
        "revisions_per_artifact": revision_counts,
        "mean_revisions": round(sum(revision_counts.values()) / len(revision_counts), 3) if revision_counts else 0.0,
        "approval_rate": round(approvals / (approvals + rejections), 3) if approvals + rejections else None,
        "qa_blocks": event_counts.get("QA_BLOCKED", 0),
        "publication_attempts": [normalize_record(r) for r in attempts],
        "jobs": {normalize_record(r)["status"]: int(normalize_record(r)["n"]) for r in jobs},
        "campaign_performance": "UNKNOWN_NO_OBSERVED_METRICS",
    }
