"""Research execution over native owners: questions, acquisition, lineage.

Acquisition reuses the restricted broker (``agency/obscura_egress.retrieve``:
HTTPS 443 only, public IPs only, pinned connection per hop, robots.txt, byte,
redirect and time limits, killable subprocess) and the existing KnowledgeOps
ingest. Public fetching is OFF unless ``AMC_OBSCURA_PUBLIC_ENABLED=1``, the
same switch the execution-fabric Obscura adapter honours; off means
``PROVIDER_GAP``, never simulated output. Questions, receipts and decisions are
memory records (see ``agency/project_os/research.py``); no new table.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Optional

from services.langgraph.agency.project_os.knowledge import SourceDocument
from services.langgraph.agency.project_os.models import KnowledgeCapsuleMeta
from services.langgraph.agency.project_os.improvement import CANDIDATE_SUBJECT_PREFIX, REVIEW_SUBJECT_PREFIX
from services.langgraph.agency.project_os.research import (
    ACQUISITION_SUBJECT_PREFIX,
    DECISION_SUBJECT_PREFIX,
    EVIDENCE_REF_PREFIX,
    QUESTION_SUBJECT_PREFIX,
    AcquisitionMethod,
    ResearchQuestion,
    classify_evidence,
    decision_blockers,
    html_to_text,
    page_document_text,
    parse_evidence_ref,
    question_status,
    sufficiency,
)
from services.langgraph.persistence.database import decode_json, normalize_record, table, transaction
from services.langgraph.persistence.project_knowledge import (
    _knowledge,
    acquisition_method,
    ingest_knowledge,
    list_memory,
    resolve_evidence_refs,
    write_memory,
)
from services.langgraph.persistence.projects import ProjectConflictError, ProjectNotFoundError

Fetcher = Callable[[str], Mapping[str, Any]]
BROKER_ERRORS = frozenset({"ROBOTS_DENIED", "REQUEST_LIMIT", "URL_REJECTED", "EGRESS_DENIED", "PROXY_REJECTED", "INVALID_REDIRECT",
                           "REDIRECT_LIMIT", "RESPONSE_REJECTED", "OUTPUT_LIMIT", "BROKER_DEADLINE", "BROKER_FETCH_FAILED"})


class AcquisitionUnavailable(RuntimeError):
    """Public acquisition is not enabled here: a provider gap, not a failure."""


class AcquisitionFailed(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def public_fetch_enabled() -> bool:
    return os.environ.get("AMC_OBSCURA_PUBLIC_ENABLED") == "1"


def _broker_fetch(url: str) -> Mapping[str, Any]:
    from services.langgraph.agency.obscura_egress import retrieve

    return retrieve(url)


# ---------------------------------------------------------------- questions


def _active_questions(tenant_id: str, project_id: str) -> dict[str, Any]:
    records = list_memory(tenant_id=tenant_id, project_id=project_id, scope="M2_PROJECT", status="ACTIVE")
    return {r.subject_key[len(QUESTION_SUBJECT_PREFIX):]: r for r in records if r.subject_key.startswith(QUESTION_SUBJECT_PREFIX)}


def define_question(*, tenant_id: str, project_id: str, actor: str, question: ResearchQuestion) -> dict[str, Any]:
    existing = _active_questions(tenant_id, project_id).get(question.question_id)
    refs = tuple(existing.body.get("evidence_refs") or ()) if existing else ()
    merged = ResearchQuestion(**{**question.__dict__, "evidence_refs": tuple(question.evidence_refs) + refs})
    return _write_question(tenant_id=tenant_id, project_id=project_id, actor=actor, question=merged)


def _write_question(*, tenant_id: str, project_id: str, actor: str, question: ResearchQuestion) -> dict[str, Any]:
    result = write_memory(tenant_id=tenant_id, actor=actor, scope="M2_PROJECT", authority="WORKING_CONTEXT",
                          subject_key=question.subject_key, body=question.body(), project_id=project_id,
                          source_refs=question.body()["evidence_refs"])
    return {"status": result["status"], "question": question.body(), "memory_id": result["memory"].memory_id}


def link_evidence(*, tenant_id: str, project_id: str, actor: str, question_id: str, item_id: str) -> dict[str, Any]:
    record = _active_questions(tenant_id, project_id).get(question_id)
    if record is None:
        raise ProjectNotFoundError("research question not found in this project")
    ref = f"knowledge:{item_id}"
    if parse_evidence_ref(ref) is None or resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=[ref])[ref].value == "MISSING":
        raise ProjectNotFoundError("knowledge item not found in this project")
    question = ResearchQuestion.from_body(record.body)
    question = ResearchQuestion(**{**question.__dict__, "evidence_refs": (*question.evidence_refs, ref)})
    return _write_question(tenant_id=tenant_id, project_id=project_id, actor=actor, question=question)


# -------------------------------------------------------------- acquisition


def _record_receipt(*, tenant_id: str, project_id: str, actor: str, item: KnowledgeCapsuleMeta, receipt: Mapping[str, Any]) -> None:
    write_memory(tenant_id=tenant_id, actor=actor, scope="M4_EVIDENCE", authority="WORKING_CONTEXT",
                 subject_key=f"{ACQUISITION_SUBJECT_PREFIX}{item.item_id}", body=dict(receipt), project_id=project_id,
                 source_refs=(item.source_uri, f"knowledge:{item.item_id}"))


def _finish(*, tenant_id: str, project_id: str, actor: str, item: KnowledgeCapsuleMeta, receipt: Mapping[str, Any],
            question_id: Optional[str]) -> dict[str, Any]:
    _record_receipt(tenant_id=tenant_id, project_id=project_id, actor=actor, item=item, receipt=receipt)
    linked = None
    if question_id and item.status.value != "REJECTED":
        linked = link_evidence(tenant_id=tenant_id, project_id=project_id, actor=actor, question_id=question_id, item_id=item.item_id)
    return {"item": item.model_dump(mode="json"), "receipt": dict(receipt), "linked_question": linked}


def acquire_public_source(*, tenant_id: str, project_id: str, actor: str, url: str, domain: str,
                          question_id: Optional[str] = None, fetcher: Optional[Fetcher] = None) -> dict[str, Any]:
    if question_id and question_id not in _active_questions(tenant_id, project_id):
        raise ProjectNotFoundError("research question not found in this project")
    if not public_fetch_enabled():
        raise AcquisitionUnavailable("public acquisition is disabled (AMC_OBSCURA_PUBLIC_ENABLED is not 1)")
    page = _fetch(fetcher or _broker_fetch, url)
    extracted = html_to_text(str(page["html"]))
    document = SourceDocument(domain=domain, source_uri=str(page["final_url"]), text=page_document_text(extracted),
                              fetched_at=str(page["retrieved_at"]))
    item = ingest_knowledge(tenant_id=tenant_id, document=document, project_id=project_id)
    receipt = {"method": AcquisitionMethod.PUBLIC_FETCH.value, "requested_url": url, "final_url": page["final_url"],
               "retrieved_at": page["retrieved_at"], "source_sha256": page["source_sha256"],
               "http_requests": page.get("http_requests"), "robots_checked": bool(page.get("robots_checked")),
               "extractor": "stdlib-html.parser/v1", "title": extracted.title, "truncated": extracted.truncated,
               "untrusted_content": True, "body_stored": False}
    return _finish(tenant_id=tenant_id, project_id=project_id, actor=actor, item=item, receipt=receipt, question_id=question_id)


def _fetch(fetcher: Fetcher, url: str) -> Mapping[str, Any]:
    try:
        page = fetcher(url)
    except (ValueError, RuntimeError) as exc:
        code = str(exc) if str(exc) in BROKER_ERRORS else "BROKER_FETCH_FAILED"
        raise AcquisitionFailed(code) from exc
    html = str(page.get("html") or "")
    if not html or hashlib.sha256(html.encode()).hexdigest() != page.get("source_sha256"):
        raise AcquisitionFailed("RESPONSE_REJECTED")  # read-back: bytes must match the broker's digest
    return page


def add_source(*, tenant_id: str, project_id: str, actor: str, document: SourceDocument) -> KnowledgeCapsuleMeta:
    """Text a person brought without saying how they got it. The receipt says who, so they cannot accept it themselves."""
    item = ingest_knowledge(tenant_id=tenant_id, document=document, project_id=project_id)
    _record_receipt(tenant_id=tenant_id, project_id=project_id, actor=actor, item=item,
                    receipt={"source_uri": document.source_uri, "supplied_by": actor, "body_stored": False})
    return item


def import_source(*, tenant_id: str, project_id: str, actor: str, document: SourceDocument, method: AcquisitionMethod,
                  question_id: Optional[str] = None) -> dict[str, Any]:
    if method is AcquisitionMethod.PUBLIC_FETCH:
        raise ValueError("PUBLIC_FETCH is recorded only by the broker; use IMPORTED or FIXTURE")
    if question_id and question_id not in _active_questions(tenant_id, project_id):
        raise ProjectNotFoundError("research question not found in this project")
    item = ingest_knowledge(tenant_id=tenant_id, document=document, project_id=project_id,
                            now=datetime.now(timezone.utc))
    receipt = {"method": method.value, "source_uri": document.source_uri, "supplied_by": actor,
               "user_reported": method is AcquisitionMethod.IMPORTED, "synthetic": method is AcquisitionMethod.FIXTURE,
               "body_stored": False}
    return _finish(tenant_id=tenant_id, project_id=project_id, actor=actor, item=item, receipt=receipt, question_id=question_id)


# ------------------------------------------------------- status and lineage


def research_status(*, tenant_id: str, project_id: str) -> dict[str, Any]:
    rows = []
    for record in _active_questions(tenant_id, project_id).values():
        question = ResearchQuestion.from_body(record.body)
        statuses = resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=question.evidence_refs)
        status = question_status(question, statuses.values())
        rows.append((question, status, statuses))
    rows.sort(key=lambda row: row[0].question_id)
    return {"project_id": project_id, "public_fetch_enabled": public_fetch_enabled(),
            "sufficiency": sufficiency((q, s) for q, s, _ in rows),
            "questions": [{**q.body(), "status": s.value, "evidence": {ref: st.value for ref, st in refs.items()}} for q, s, refs in rows]}


def _capsule_lineage(tenant_id: str, project_id: str, ref: str) -> dict[str, Any]:
    item_id = parse_evidence_ref(ref)
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('knowledge_items')} WHERE item_id = ? AND tenant_id = ? AND project_id = ?",
                         (item_id or "", tenant_id, project_id)).fetchone()
        capsule = _knowledge(row) if row is not None else None
        method = acquisition_method(db, tenant_id=tenant_id, project_id=project_id, item_id=item_id) if capsule else None
        receipt_row = db.execute(
            f"SELECT body FROM {table('memory_records')} WHERE tenant_id = ? AND project_id = ? AND subject_key = ? AND status = 'ACTIVE'",
            (tenant_id, project_id, f"{ACQUISITION_SUBJECT_PREFIX}{item_id}")).fetchone()
    return {"ref": ref, "status": classify_evidence(capsule, method).value,
            "capsule": capsule.model_dump(mode="json") if capsule else None,
            "receipt": decode_json(normalize_record(receipt_row)["body"], {}) if receipt_row is not None else None}


def decision_lineage(*, tenant_id: str, project_id: str, decision_key: str) -> dict[str, Any]:
    """decision → evidence refs → capsule (claims, score, review) → acquisition
    receipt → source, plus the questions that cite the same evidence."""
    subject = f"{DECISION_SUBJECT_PREFIX}{decision_key}"
    records = [r for r in list_memory(tenant_id=tenant_id, project_id=project_id, scope="M2_PROJECT", status="ACTIVE") if r.subject_key == subject]
    if not records:
        raise ProjectNotFoundError("strategy decision not found in this project")
    decision = max(records, key=lambda r: r.created_at)
    refs = [str(ref) for ref in decision.body.get("evidence_refs") or []]
    evidence = [_capsule_lineage(tenant_id, project_id, ref) for ref in refs]
    statuses = resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=refs)
    questions = sorted(qid for qid, rec in _active_questions(tenant_id, project_id).items()
                       if set(refs) & set(rec.body.get("evidence_refs") or []))
    return {"decision": decision.model_dump(mode="json"), "evidence": evidence, "questions": questions,
            "approval_blockers": decision_blockers(refs, statuses),
            "approved": decision.authority.value == "APPROVED_PROJECT_DECISION"}


def assert_not_source_review(subject_key: str) -> None:
    """An accepted source's record holds what its review decided; only the source's score makes it verified."""
    if subject_key.startswith(EVIDENCE_REF_PREFIX):
        raise ProjectConflictError("knowledge:* memory is written only by source review, where the source's score decides whether it is verified")


def assert_not_reserved_subject(subject_key: str) -> None:
    """Receipts are written only by acquisition; the generic memory route may
    not forge one (e.g. relabel a FIXTURE as PUBLIC_FETCH)."""
    if subject_key.startswith(ACQUISITION_SUBJECT_PREFIX):
        raise ProjectConflictError("research.acquisition:* memory is written only by research acquisition")
    if subject_key.startswith((CANDIDATE_SUBJECT_PREFIX, REVIEW_SUBJECT_PREFIX)):
        raise ProjectConflictError("improvement.* memory is written only by the improvement routes")
    assert_not_source_review(subject_key)


# Written by promotion (promote_memory), not by the decision maker: excluded from a decision's substance so
# re-approving an identical statement is not a revision.
_PROMOTION_FIELDS = frozenset({"promoted_from", "promoted_by"})


def _active_decisions(tenant_id: str, project_id: str, key: str) -> list[Any]:
    subject = f"{DECISION_SUBJECT_PREFIX}{key}"
    return [r for r in list_memory(tenant_id=tenant_id, project_id=project_id, scope="M2_PROJECT", status="ACTIVE")
            if r.subject_key == subject]


def decision_substance_hash(body: Mapping[str, Any]) -> str:
    """Hash of what a decision says (statement, rationale, evidence refs, ...), without promotion bookkeeping."""
    from services.langgraph.agency.execution.canonical import canonical_hash

    return canonical_hash({k: v for k, v in body.items() if k not in _PROMOTION_FIELDS})


def _instant(value: Any) -> datetime:
    """An ISO-8601 timestamp (or a driver ``datetime``) as an aware instant. Memory rows use
    ``+00:00``, VNEXUS uses ``Z``: compare instants, never strings."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _approved_as_of(tenant_id: str, project_id: str, key: str, as_of: str) -> list[Any]:
    """The approved decision in force at ``as_of``: the latest approved row created by then.

    Decision memory is append-only, so later rows are later revisions. A decision row
    superseded or invalidated before ``as_of`` could not have backed an approval made then
    (approval requires the cited decision to resolve APPROVED), so creation order decides.
    """
    subject, cutoff = f"{DECISION_SUBJECT_PREFIX}{key}", _instant(as_of)
    rows = [r for r in list_memory(tenant_id=tenant_id, project_id=project_id, scope="M2_PROJECT")
            if r.subject_key == subject and r.authority.value == "APPROVED_PROJECT_DECISION"
            and _instant(r.created_at) <= cutoff]
    return sorted(rows, key=lambda r: _instant(r.created_at), reverse=True)[:1]


def decision_heads(*, tenant_id: str, project_id: str, refs: Iterable[str],
                   as_of: Optional[str] = None) -> dict[str, dict[str, str]]:
    """The approved decision behind each ``strategy.decision:`` ref: its memory id and substance hash.

    With ``as_of``, the decision that was in force at that moment (from decision history), so
    a genome is pinned to what its reviewer decided against, not to what holds when the pin is
    read. Refs with no approved decision (and ``knowledge:`` refs, which are already pinned by
    item id) are absent. A genome version pins these at approval (A13), so a later revision of
    the decision is detected even though the subject still resolves.
    """
    heads: dict[str, dict[str, str]] = {}
    for ref in dict.fromkeys(refs):
        if not ref.startswith(DECISION_SUBJECT_PREFIX):
            continue
        key = ref[len(DECISION_SUBJECT_PREFIX):]
        approved = (_approved_as_of(tenant_id, project_id, key, as_of) if as_of else
                    [r for r in _active_decisions(tenant_id, project_id, key) if r.authority.value == "APPROVED_PROJECT_DECISION"])
        if approved:
            heads[ref] = {"memory_id": approved[0].memory_id, "substance_hash": decision_substance_hash(approved[0].body)}
    return heads


def approved_statements(*, tenant_id: str, project_id: str, refs: Iterable[str], as_of: str) -> dict[str, str]:
    """What each cited ``strategy.decision:`` said when ``as_of`` it was relied on. Other refs are absent."""
    found = {}
    for ref in dict.fromkeys(refs):
        if ref.startswith(DECISION_SUBJECT_PREFIX):
            for decision in _approved_as_of(tenant_id, project_id, ref[len(DECISION_SUBJECT_PREFIX):], as_of):
                found[ref] = str(decision.body.get("statement") or "")
    return found


def _decision_status(tenant_id: str, project_id: str, key: str) -> str:
    """APPROVED only for an active APPROVED_PROJECT_DECISION whose evidence still
    resolves; a proposal is PROPOSED; an approved decision whose evidence no
    longer verifies is STALE_EVIDENCE."""
    active = _active_decisions(tenant_id, project_id, key)
    approved = [r for r in active if r.authority.value == "APPROVED_PROJECT_DECISION"]
    if not approved:
        return "PROPOSED" if active else "MISSING"
    refs = [str(ref) for ref in approved[0].body.get("evidence_refs") or []]
    statuses = resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=refs)
    return "STALE_EVIDENCE" if decision_blockers(refs, statuses) else "APPROVED"


def resolve_research_refs(*, tenant_id: str, project_id: str, refs: Iterable[str]) -> dict[str, str]:
    """``knowledge:`` and ``strategy.decision:`` refs, resolved inside one project."""
    refs = list(dict.fromkeys(refs))
    knowledge = [r for r in refs if not r.startswith(DECISION_SUBJECT_PREFIX)]
    out = {ref: status.value for ref, status in resolve_evidence_refs(tenant_id=tenant_id, project_id=project_id, refs=knowledge).items()}
    for ref in refs:
        if ref.startswith(DECISION_SUBJECT_PREFIX):
            out[ref] = _decision_status(tenant_id, project_id, ref[len(DECISION_SUBJECT_PREFIX):])
    return out
