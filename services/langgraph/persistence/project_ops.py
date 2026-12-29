"""Project operations: conversations, content, calendar, scheduler, publishing.

One scheduler. Publish, refresh and CRM-lifecycle work are all
``scheduled_jobs`` rows driven by :func:`run_scheduler_tick`. A tick never
calls a provider: a job that clears the due gate becomes a trust-kernel outbox
message, and only the outbox handler reaches a publication adapter. Job claims
are compare-and-set updates, so two overlapping ticks cannot deliver the same
job twice. A claim is a lease (``scheduled_claims``): the tick also takes over
jobs whose worker died, and decides from the stored publication attempt whether
to start again or only to read back what may already have been sent.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.langgraph.agency.execution.models import DispatchPermit, ExecutionReceipt, ObservationReceipt
from services.langgraph.agency.project_os.calendar import (
    ContentTransitionError,
    GateInput,
    adaptive_reschedule,
    assert_content_transition,
    due_gate,
    parse_ts,
    plan_horizon,
    requires_rights,
)
from services.langgraph.agency.project_os.content import atom_hash, derive_variant
from services.langgraph.agency.project_os.distribution import LiveProfile, content_problems
from services.langgraph.agency.project_os.models import (
    Calendar,
    Claim,
    ContentAtom,
    ContentItem,
    ConversationMessage,
    ConversationThread,
    MessageArtifactRef,
    PublicationAttempt,
    PublicationReceipt,
    ScheduleCadence,
    ScheduledJob,
    ScheduleSlot,
    SemanticRefs,
)
from services.langgraph.agency.project_os.semantic_refs import ItemLink, claim_seed_artifacts, compile_semantic_refs
from services.langgraph.agency.project_os.publishing import (
    DryRunProvider,
    PublicationProvider,
    PublicationRequest,
    ProviderUncertain,
    live_profile,
    publication_mode,
    publication_unavailable_reason,
    resolve_provider,
)
from services.langgraph.agency.project_os.storage import StorageAdapter
from services.langgraph.agency.project_os.vocabulary import (
    CONTENT_KIND_ARTIFACT,
    ActivityType,
    ProviderMode,
    PublicationState,
)
from services.langgraph.agency.project_os.workspace import canonical_json, sha256_bytes
from services.langgraph.persistence import client_schedule
from services.langgraph.persistence import scheduled_claims as claims
from services.langgraph.persistence.agency_kernel import StaleArtifactVersionError, get_artifact
from services.langgraph.persistence.database import decode_json, is_postgres, json_param, normalize_record, rls_mode, table, transaction
from services.langgraph.persistence.publication_sandbox import SandboxLedger
from services.langgraph.persistence.projects import (
    ProjectConflictError,
    ProjectNotFoundError,
    _append_event,
    _scoped_artifact,
    create_project_artifact,
    list_asset_rights,
    require_project_workspace,
    revise_project_artifact,
    rights_status,
)
from services.langgraph.persistence.tenancy import assert_client_active

if TYPE_CHECKING:
    from services.langgraph.agency.reliability.outbox import OutboxDeliveryResult

logger = logging.getLogger(__name__)

PUBLICATION_TOPIC = "project.publication"
AVAILABLE_SLOT_STATES = ("open", "released")
CONTENT_REVIEW_STATES = {"REVIEW", "APPROVED", "READY", "SCHEDULED", "DUE"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_iso(value: str | datetime) -> str:
    """One stored form for every instant. SQLite compares these as text, so an offset would sort wrongly."""
    return parse_ts(value).astimezone(timezone.utc).isoformat()


def _list(value: Any) -> list:
    return list(decode_json(value, []) or [])


def _dict(value: Any) -> dict:
    return dict(decode_json(value, {}) or {})


def _ts(value: Any) -> Optional[str]:
    return str(value) if value not in (None, "") else None


# --------------------------------------------------------------------------
# Conversations
# --------------------------------------------------------------------------


def _thread(row: Any) -> ConversationThread:
    r = normalize_record(row)
    return ConversationThread(
        thread_id=r["thread_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], campaign_id=r.get("campaign_id"),
        title=r["title"], status=r["status"], created_by=r["created_by"], created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def _message(row: Any) -> ConversationMessage:
    r = normalize_record(row)
    return ConversationMessage(
        message_id=r["message_id"], thread_id=r["thread_id"], tenant_id=r["tenant_id"], project_id=r["project_id"],
        author=r["author"], role=r["role"], activity_type=r["activity_type"], body=r["body"],
        artifact_refs=tuple(MessageArtifactRef(**ref) for ref in _list(r.get("artifact_refs"))),
        created_at=str(r["created_at"]),
    )


def create_thread(*, tenant_id: str, project_id: str, actor: str, title: str, campaign_id: Optional[str] = None) -> ConversationThread:
    require_project_workspace(project_id)
    thread_id = f"thr-{uuid4().hex}"
    now = _now()
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('conversation_threads')} (thread_id, tenant_id, project_id, campaign_id, title, status, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?)",
            (thread_id, tenant_id, project_id, campaign_id, title, actor, now, now),
        )
        _append_event(db, tenant_id=tenant_id, project_id=project_id, event_type=ActivityType.MESSAGE, actor=actor,
                      thread_id=thread_id, subject_ref=f"thread:{thread_id}", payload={"thread_created": title})
        row = db.execute(f"SELECT * FROM {table('conversation_threads')} WHERE thread_id = ?", (thread_id,)).fetchone()
    return _thread(row)


def get_thread(thread_id: str) -> Optional[ConversationThread]:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('conversation_threads')} WHERE thread_id = ?", (thread_id,)).fetchone()
    return _thread(row) if row else None


def list_threads(project_id: str) -> list[ConversationThread]:
    with transaction() as db:
        rows = db.execute(
            f"SELECT * FROM {table('conversation_threads')} WHERE project_id = ? ORDER BY updated_at DESC, thread_id",
            (project_id,),
        ).fetchall()
    return [_thread(row) for row in rows]


def _validate_artifact_ref(project_id: str, ref: Mapping[str, Any]) -> MessageArtifactRef:
    artifact = get_artifact(str(ref.get("artifact_id") or ""))
    if artifact is None or artifact["project_id"] != project_id:
        raise ProjectNotFoundError("referenced artifact is not part of this project")
    version_ref = str(ref.get("version_ref") or f"{artifact['artifact_id']}:v{artifact['version']}")
    prefix, _, version = version_ref.rpartition(":v")
    if prefix != artifact["artifact_id"] or not version.isdigit() or not 1 <= int(version) <= int(artifact["version"]):
        raise ProjectConflictError(f"version_ref {version_ref!r} does not exist for this artifact")
    return MessageArtifactRef(artifact_id=artifact["artifact_id"], version_ref=version_ref, relation=ref.get("relation") or "referenced")


def post_message(
    *,
    thread_id: str,
    project_id: str,
    author: str,
    body: str,
    role: str = "user",
    activity_type: ActivityType | str = ActivityType.MESSAGE,
    artifact_refs: Iterable[Mapping[str, Any]] = (),
) -> ConversationMessage:
    """Append a message *and* a project event, so chat never holds state the
    project activity stream (and so the artifact graph) cannot see."""
    thread = get_thread(thread_id)
    if thread is None or thread.project_id != project_id:
        raise ProjectNotFoundError("thread not found in project")
    refs = [_validate_artifact_ref(project_id, ref) for ref in artifact_refs]
    message_id = f"msg-{uuid4().hex}"
    now = _now()
    with transaction(write=True) as db:
        event = _append_event(
            db, tenant_id=thread.tenant_id, project_id=project_id, event_type=activity_type, actor=author,
            thread_id=thread_id, subject_ref=refs[0].version_ref if refs else f"message:{message_id}",
            payload={"message_id": message_id, "artifact_refs": [ref.model_dump(mode="json") for ref in refs]},
        )
        db.execute(
            f"""
            INSERT INTO {table('conversation_messages')}
            (message_id, thread_id, tenant_id, project_id, author, role, activity_type, body, artifact_refs, event_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (message_id, thread_id, thread.tenant_id, project_id, author, role, ActivityType(activity_type).value, body,
             json_param([ref.model_dump(mode="json") for ref in refs]), event.event_id, now),
        )
        db.execute(f"UPDATE {table('conversation_threads')} SET updated_at = ? WHERE thread_id = ?", (now, thread_id))
        row = db.execute(f"SELECT * FROM {table('conversation_messages')} WHERE message_id = ?", (message_id,)).fetchone()
    return _message(row)


def list_messages(thread_id: str, *, limit: int = 500) -> list[ConversationMessage]:
    with transaction() as db:
        rows = db.execute(
            f"SELECT * FROM {table('conversation_messages')} WHERE thread_id = ? ORDER BY created_at, message_id LIMIT ?",
            (thread_id, max(1, min(limit, 2000))),
        ).fetchall()
    return [_message(row) for row in rows]


def add_artifact_comment(*, project_id: str, artifact_id: str, version_ref: str, author: str, body: str) -> dict:
    ref = _validate_artifact_ref(project_id, {"artifact_id": artifact_id, "version_ref": version_ref})
    artifact = get_artifact(artifact_id)
    comment_id = f"cmt-{uuid4().hex}"
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('artifact_comments')} (comment_id, tenant_id, project_id, artifact_id, version_ref, author, body, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (comment_id, artifact["tenant_id"], project_id, artifact_id, ref.version_ref, author, body, _now()),
        )
        _append_event(db, tenant_id=artifact["tenant_id"], project_id=project_id, event_type=ActivityType.COMMENT, actor=author,
                      subject_ref=ref.version_ref, payload={"comment_id": comment_id})
        row = db.execute(f"SELECT * FROM {table('artifact_comments')} WHERE comment_id = ?", (comment_id,)).fetchone()
    return normalize_record(row)


def request_artifact_edit(*, project_id: str, artifact_id: str, base_version_ref: str, instruction: str, actor: str) -> dict:
    artifact = get_artifact(artifact_id)
    if artifact is None or artifact["project_id"] != project_id:
        raise ProjectNotFoundError("artifact not found in project")
    head = f"{artifact_id}:v{artifact['version']}"
    if base_version_ref != head:
        raise StaleArtifactVersionError(f"edit requested against {base_version_ref}, head is {head}")
    request_id = f"edit-{uuid4().hex}"
    with transaction(write=True) as db:
        db.execute(
            f"""
            INSERT INTO {table('artifact_edit_requests')}
            (request_id, tenant_id, project_id, artifact_id, base_version_ref, instruction, status, requested_by, created_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, NULL)
            """,
            (request_id, artifact["tenant_id"], project_id, artifact_id, head, instruction, actor, _now()),
        )
        _append_event(db, tenant_id=artifact["tenant_id"], project_id=project_id, event_type=ActivityType.EDIT_REQUESTED,
                      actor=actor, subject_ref=head, payload={"request_id": request_id})
        row = db.execute(f"SELECT * FROM {table('artifact_edit_requests')} WHERE request_id = ?", (request_id,)).fetchone()
    return normalize_record(row)


# --------------------------------------------------------------------------
# Content atoms + items
# --------------------------------------------------------------------------


def _atom(row: Any) -> ContentAtom:
    r = normalize_record(row)
    return ContentAtom(
        atom_id=r["atom_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], campaign_id=r.get("campaign_id"),
        title=r["title"], claims=tuple(Claim(**claim) for claim in _list(r.get("claims"))),
        source_refs=tuple(_list(r.get("source_refs"))), version=int(r["version"]), content_hash=r["content_hash"],
        created_at=str(r["created_at"]),
    )


def save_content_atom(
    *,
    tenant_id: str,
    project_id: str,
    actor: str,
    title: str,
    claims: Iterable[Mapping[str, Any]],
    source_refs: Iterable[str] = (),
    atom_id: Optional[str] = None,
    campaign_id: Optional[str] = None,
) -> dict[str, Any]:
    require_project_workspace(project_id)
    parsed = tuple(Claim(**dict(claim)) for claim in claims)
    if not parsed:
        raise ValueError("a content atom needs at least one claim")
    if len({claim.claim_id for claim in parsed}) != len(parsed):
        raise ValueError("claim ids must be unique within an atom")
    refs = tuple(sorted(set(source_refs)))
    digest = atom_hash(title, parsed, refs)
    atom_id = atom_id or f"atom-{uuid4().hex[:16]}"
    with transaction(write=True) as db:
        latest = db.execute(
            f"SELECT * FROM {table('content_atoms')} WHERE atom_id = ? ORDER BY version DESC LIMIT 1", (atom_id,)
        ).fetchone()
        if latest is not None:
            current = _atom(latest)
            if current.project_id != project_id:
                raise ProjectConflictError("atom belongs to a different project")
            if current.content_hash == digest:
                return {"atom": current, "created": False}
            version = current.version + 1
        else:
            version = 1
        db.execute(
            f"""
            INSERT INTO {table('content_atoms')} (atom_id, version, tenant_id, project_id, campaign_id, title, claims, source_refs, content_hash, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (atom_id, version, tenant_id, project_id, campaign_id, title,
             json_param([claim.model_dump(mode="json") for claim in parsed]), json_param(list(refs)), digest, actor, _now()),
        )
        row = db.execute(f"SELECT * FROM {table('content_atoms')} WHERE atom_id = ? AND version = ?", (atom_id, version)).fetchone()
    return {"atom": _atom(row), "created": True}


def get_content_atom(atom_id: str, version: Optional[int] = None) -> Optional[ContentAtom]:
    with transaction() as db:
        if version is None:
            row = db.execute(f"SELECT * FROM {table('content_atoms')} WHERE atom_id = ? ORDER BY version DESC LIMIT 1", (atom_id,)).fetchone()
        else:
            row = db.execute(f"SELECT * FROM {table('content_atoms')} WHERE atom_id = ? AND version = ?", (atom_id, version)).fetchone()
    return _atom(row) if row else None


def list_content_atoms(project_id: str) -> list[ContentAtom]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('content_atoms')} WHERE project_id = ? ORDER BY atom_id, version", (project_id,)).fetchall()
    latest: dict[str, ContentAtom] = {}
    for row in rows:
        atom = _atom(row)
        latest[atom.atom_id] = atom
    return list(latest.values())


def _item(row: Any) -> ContentItem:
    r = normalize_record(row)
    return ContentItem(
        content_item_id=r["content_item_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], campaign_id=r.get("campaign_id"),
        atom_id=r.get("atom_id"), artifact_id=r.get("artifact_id"), kind=r["kind"], channel=r["channel"], title=r["title"],
        state=r["state"], version=int(r["version"]), claim_refs=tuple(_list(r.get("claim_refs"))), rights_ref=r.get("rights_ref"),
        approved_version=r.get("approved_version"), approval_ref=r.get("approval_ref"),
        evidence_fresh_until=_ts(r.get("evidence_fresh_until")), created_by=r["created_by"],
        created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def _item_body(item_id: str) -> dict:
    with transaction() as db:
        row = db.execute(f"SELECT body FROM {table('content_items')} WHERE content_item_id = ?", (item_id,)).fetchone()
    return _dict(normalize_record(row)["body"]) if row else {}


def get_content_item(item_id: str) -> Optional[ContentItem]:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('content_items')} WHERE content_item_id = ?", (item_id,)).fetchone()
    return _item(row) if row else None


def _scoped_item(item_id: str, project_id: str) -> ContentItem:
    item = get_content_item(item_id)
    if item is None or item.project_id != project_id:
        raise ProjectNotFoundError("content item not found in project")
    return item


def list_content_items(project_id: str, *, state: Optional[str] = None) -> list[ContentItem]:
    query = f"SELECT * FROM {table('content_items')} WHERE project_id = ?"
    params: list[Any] = [project_id]
    if state:
        query += " AND state = ?"
        params.append(state)
    query += " ORDER BY updated_at DESC, content_item_id"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_item(row) for row in rows]


def _item_links(project_id: str, *, artifact_id: Optional[str] = None) -> list[ItemLink]:
    query = f"SELECT * FROM {table('content_items')} WHERE project_id = ?"
    params: list[Any] = [project_id]
    if artifact_id is not None:
        query += " AND artifact_id = ?"
        params.append(artifact_id)
    with transaction() as db:
        rows = db.execute(query + " ORDER BY content_item_id", params).fetchall()
    links = []
    for row in rows:
        version = normalize_record(row).get("atom_version")
        links.append(ItemLink(item=_item(row), atom_version=int(version) if version is not None else None))
    return links


def _atoms_for(links: list[ItemLink]) -> tuple[dict[tuple[str, int], ContentAtom], dict[str, int]]:
    atoms: dict[tuple[str, int], ContentAtom] = {}
    heads: dict[str, int] = {}
    for link in links:
        atom_id = link.item.atom_id
        if not atom_id or atom_id in heads:
            continue
        head = get_content_atom(atom_id)
        if head is None:
            continue
        heads[atom_id] = head.version
        atoms[(atom_id, head.version)] = head
        pinned = link.atom_version
        if pinned and pinned != head.version:
            older = get_content_atom(atom_id, pinned)
            if older is not None:
                atoms[(atom_id, pinned)] = older
    return atoms, heads


def semantic_refs_for_artifact(*, project_id: str, artifact_id: str) -> SemanticRefs:
    """C01: the claims, rights and sources this artifact's head expresses (read-only)."""
    artifact = _scoped_artifact(artifact_id, project_id)
    links = _item_links(project_id, artifact_id=artifact_id)
    atoms, heads = _atoms_for(links)
    return compile_semantic_refs(
        artifact=artifact, links=links, atoms=atoms, atom_heads=heads, rights=list_asset_rights(project_id),
    )


def artifacts_expressing_claim(*, project_id: str, claim_id: str, atom_id: Optional[str] = None) -> tuple[str, ...]:
    """C02 preview seeds: artifacts joined to ``claim_id`` through a content item in this project."""
    require_project_workspace(project_id)
    return claim_seed_artifacts(_item_links(project_id), claim_id=claim_id, atom_id=atom_id)


def create_content_item_from_atom(
    *,
    project_id: str,
    actor: str,
    atom_id: str,
    kind: str,
    channel: str,
    adapter: StorageAdapter,
    campaign_id: Optional[str] = None,
    evidence_fresh_until: Optional[str] = None,
    depends_on: Iterable[str] = (),
) -> ContentItem:
    """Derive a channel-native variant and register it in the N4 registry.

    ``depends_on`` names the project artifacts it was built from (a brand book, tokens, an image). Invalidating
    one of them reaches this content through the ordinary artifact graph and blocks its calendar entry.
    """
    upstream = [_scoped_artifact(ref, project_id)["artifact_id"] for ref in dict.fromkeys(depends_on)]
    atom = get_content_atom(atom_id)
    if atom is None or atom.project_id != project_id:
        raise ProjectNotFoundError("content atom not found in project")
    variant = derive_variant(atom, kind, channel)
    artifact_type, _ = CONTENT_KIND_ARTIFACT[variant.kind.value]
    item_id = f"cnt-{uuid4().hex[:16]}"
    evidence = sorted({ref for claim in atom.claims if claim.claim_id in variant.claim_refs for ref in claim.evidence_refs})
    artifact = create_project_artifact(
        tenant_id=atom.tenant_id,
        project_id=project_id,
        actor=actor,
        artifact_key=f"content-{item_id}",
        artifact_type=artifact_type,
        adapter=adapter,
        content_text=json.dumps(variant.model_dump(mode="json"), indent=2, sort_keys=True),
        subtype=variant.kind.value,
        v2={"channel": channel, "campaign_id": campaign_id or atom.campaign_id, "evidence_refs": evidence,
            "source_refs": list(atom.source_refs), "mime_type": "application/json"},
        depends_on=upstream,
    )
    now = _now()
    body = {"variant": variant.model_dump(mode="json"), "release_blockers": list(variant.release_blockers)}
    with transaction(write=True) as db:
        db.execute(
            f"""
            INSERT INTO {table('content_items')}
            (content_item_id, tenant_id, project_id, campaign_id, atom_id, atom_version, artifact_id, kind, channel, title, state, version,
             body, claim_refs, rights_ref, approved_version, approval_ref, evidence_fresh_until, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLANNED', 1, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?)
            """,
            (item_id, atom.tenant_id, project_id, campaign_id or atom.campaign_id, atom.atom_id, atom.version, artifact.artifact_id,
             variant.kind.value, channel, variant.title, json_param(body), json_param(list(variant.claim_refs)),
             evidence_fresh_until, actor, now, now),
        )
        _append_event(db, tenant_id=atom.tenant_id, project_id=project_id, event_type=ActivityType.VARIANT_READY, actor=actor,
                      subject_ref=artifact.version_ref, payload={"content_item_id": item_id, "kind": variant.kind.value, "channel": channel,
                                                                  "release_blockers": list(variant.release_blockers)})
    return get_content_item(item_id)


def transition_content_item(
    *,
    project_id: str,
    item_id: str,
    target: str,
    actor: str,
    expected_version: Optional[int] = None,
) -> ContentItem:
    """Move a content item through its lifecycle.

    Entering APPROVED is an approval decision: callers must already have run
    the separation-of-duties check (``approval_authority.assert_may_decide``).
    """
    item = _scoped_item(item_id, project_id)
    if expected_version is not None and expected_version != item.version:
        raise StaleArtifactVersionError(f"content item is at v{item.version}, request was for v{expected_version}")
    body = _item_body(item_id)
    assert_content_transition(
        item.state, target, version=item.version, approved_version=item.approved_version,
        release_blockers=body.get("release_blockers") or (),
    )
    approved_version = item.approved_version
    approval_ref = item.approval_ref
    event_type = ActivityType.MESSAGE
    if target == "APPROVED":
        approved_version = item.version
        approval_ref = f"content-approval:{item_id}:v{item.version}:{actor}"
        event_type = ActivityType.APPROVED
    elif target == "IN_PRODUCTION" and item.state in {"REVIEW", "APPROVED", "READY"}:
        approved_version, approval_ref = None, None
        event_type = ActivityType.REJECTED if item.state == "REVIEW" else ActivityType.MESSAGE
    elif target == "REVIEW":
        event_type = ActivityType.APPROVAL_REQUIRED
    with transaction(write=True) as db:
        cursor = db.execute(
            f"""
            UPDATE {table('content_items')} SET state = ?, approved_version = ?, approval_ref = ?, updated_at = ?
            WHERE content_item_id = ? AND state = ? AND version = ?
            """,
            (target, approved_version, approval_ref, _now(), item_id, item.state.value, item.version),
        )
        if cursor.rowcount != 1:
            raise ProjectConflictError("content item changed concurrently")
        if target in {"IN_PRODUCTION", "ARCHIVED", "READY"} and item.state.value in {"SCHEDULED", "DUE", "READY", "APPROVED"}:
            _cancel_item_jobs(db, item_id, "ITEM_LEFT_SCHEDULE")
        _append_event(db, tenant_id=item.tenant_id, project_id=project_id, event_type=event_type, actor=actor,
                      subject_ref=f"content:{item_id}:v{item.version}", payload={"from": item.state.value, "to": target})
    return get_content_item(item_id)


def revise_content_item(*, project_id: str, item_id: str, actor: str, expected_version: int, body_patch: Mapping[str, Any], adapter: StorageAdapter) -> ContentItem:
    """Edit content. Any edit invalidates the approval (it was bound to the old
    version) and cancels pending publication of the old version."""
    item = _scoped_item(item_id, project_id)
    if expected_version != item.version:
        raise StaleArtifactVersionError(f"content item is at v{item.version}, edit was based on v{expected_version}")
    if item.state.value in {"PUBLISHING", "PUBLISHED", "ARCHIVED"}:
        raise ContentTransitionError(f"content in {item.state.value} cannot be edited in place")
    body = _item_body(item_id)
    body["draft"] = {**dict(body.get("draft") or {}), **dict(body_patch)}
    new_state = "IN_PRODUCTION" if item.state.value in CONTENT_REVIEW_STATES else item.state.value
    if item.artifact_id:
        artifact = get_artifact(item.artifact_id)
        revise_project_artifact(
            project_id=project_id, artifact_id=item.artifact_id, actor=actor, adapter=adapter,
            expected_version=int(artifact["version"]), content_text=json.dumps(body, indent=2, sort_keys=True),
        )
    with transaction(write=True) as db:
        cursor = db.execute(
            f"""
            UPDATE {table('content_items')} SET version = ?, body = ?, state = ?, updated_at = ?
            WHERE content_item_id = ? AND version = ?
            """,
            (item.version + 1, json_param(body), new_state, _now(), item_id, item.version),
        )
        if cursor.rowcount != 1:
            raise StaleArtifactVersionError("content item changed concurrently")
        _cancel_item_jobs(db, item_id, "CONTENT_REVISED")
        _append_event(db, tenant_id=item.tenant_id, project_id=project_id, event_type=ActivityType.ARTIFACT_UPDATED, actor=actor,
                      subject_ref=f"content:{item_id}:v{item.version + 1}", payload={"approval_invalidated": item.approved_version is not None})
    return get_content_item(item_id)


def _cancel_item_jobs(db: Any, item_id: str, reason: str) -> None:
    db.execute(
        f"""
        UPDATE {table('scheduled_jobs')} SET status = 'CANCELLED', block_reasons = ?, updated_at = ?
        WHERE content_item_id = ? AND status IN ('PENDING','BLOCKED') AND job_kind <> 'WITHDRAW'
        """,
        (json_param([reason]), _now(), item_id),
    )
    db.execute(
        f"UPDATE {table('schedule_slots')} SET state = 'released', content_item_id = NULL WHERE content_item_id = ? AND state = 'filled'",
        (item_id,),
    )


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------


def _calendar(row: Any) -> Calendar:
    r = normalize_record(row)
    return Calendar(calendar_id=r["calendar_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], name=r["name"],
                    timezone=r["timezone"], created_at=str(r["created_at"]))


def _slot(row: Any) -> ScheduleSlot:
    r = normalize_record(row)
    return ScheduleSlot(slot_id=r["slot_id"], calendar_id=r["calendar_id"], tenant_id=r["tenant_id"], project_id=r["project_id"],
                        content_item_id=r.get("content_item_id"), channel=r["channel"], scheduled_for=str(r["scheduled_for"]),
                        state=r["state"], created_at=str(r["created_at"]))


def _job(row: Any) -> ScheduledJob:
    r = normalize_record(row)
    return ScheduledJob(
        job_id=r["job_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], slot_id=r.get("slot_id"),
        content_item_id=r.get("content_item_id"), job_kind=r["job_kind"], due_at=str(r["due_at"]), status=r["status"],
        idempotency_key=r["idempotency_key"], outbox_message_id=r.get("outbox_message_id"),
        block_reasons=tuple(_list(r.get("block_reasons"))), payload=_dict(r.get("payload")), attempts=int(r["attempts"]),
        created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def _require_timezone(name: str) -> None:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"unknown IANA timezone: {name!r}") from exc


def create_calendar(*, tenant_id: str, project_id: str, name: str, timezone_name: str = "UTC") -> Calendar:
    require_project_workspace(project_id)
    _require_timezone(timezone_name)
    calendar_id = f"cal-{uuid4().hex[:16]}"
    with transaction(write=True) as db:
        db.execute(
            f"INSERT INTO {table('calendars')} (calendar_id, tenant_id, project_id, name, timezone, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (calendar_id, tenant_id, project_id, name, timezone_name, _now()),
        )
        row = db.execute(f"SELECT * FROM {table('calendars')} WHERE calendar_id = ?", (calendar_id,)).fetchone()
    return _calendar(row)


def list_calendars(project_id: str) -> list[Calendar]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('calendars')} WHERE project_id = ? ORDER BY created_at", (project_id,)).fetchall()
    return [_calendar(row) for row in rows]


def _scoped_calendar(calendar_id: str, project_id: str) -> Calendar:
    with transaction() as db:
        row = db.execute(f"SELECT * FROM {table('calendars')} WHERE calendar_id = ?", (calendar_id,)).fetchone()
    if row is None or _calendar(row).project_id != project_id:
        raise ProjectNotFoundError("calendar not found in project")
    return _calendar(row)


def plan_calendar(*, project_id: str, calendar_id: str, horizon_days: int, cadences: Iterable[ScheduleCadence], start: datetime) -> list[ScheduleSlot]:
    """Materialize open slots months ahead. Re-planning is idempotent: a slot
    for the same calendar, channel and time is never duplicated."""
    calendar = _scoped_calendar(calendar_id, project_id)
    planned = plan_horizon(start=parse_ts(start).astimezone(timezone.utc), horizon_days=horizon_days, cadences=list(cadences))
    created: list[ScheduleSlot] = []
    with transaction(write=True) as db:
        for slot in planned:
            exists = db.execute(
                f"SELECT slot_id FROM {table('schedule_slots')} WHERE calendar_id = ? AND channel = ? AND scheduled_for = ? AND state <> 'cancelled'",
                (calendar_id, slot["channel"], slot["scheduled_for"]),
            ).fetchone()
            if exists:
                continue
            slot_id = f"slot-{uuid4().hex[:16]}"
            db.execute(
                f"INSERT INTO {table('schedule_slots')} (slot_id, calendar_id, tenant_id, project_id, content_item_id, channel, scheduled_for, state, created_at) VALUES (?, ?, ?, ?, NULL, ?, ?, 'open', ?)",
                (slot_id, calendar_id, calendar.tenant_id, project_id, slot["channel"], slot["scheduled_for"], _now()),
            )
            created.append(_slot(db.execute(f"SELECT * FROM {table('schedule_slots')} WHERE slot_id = ?", (slot_id,)).fetchone()))
    return created


def list_slots(project_id: str, *, calendar_id: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None) -> list[ScheduleSlot]:
    query = f"SELECT * FROM {table('schedule_slots')} WHERE project_id = ?"
    params: list[Any] = [project_id]
    if calendar_id:
        query += " AND calendar_id = ?"
        params.append(calendar_id)
    if start:
        query += " AND scheduled_for >= ?"
        params.append(utc_iso(start))
    if end:
        query += " AND scheduled_for < ?"
        params.append(utc_iso(end))
    query += " ORDER BY scheduled_for, slot_id"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_slot(row) for row in rows]


def list_jobs(project_id: str, *, status: Optional[str] = None) -> list[ScheduledJob]:
    query = f"SELECT * FROM {table('scheduled_jobs')} WHERE project_id = ?"
    params: list[Any] = [project_id]
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY due_at, job_id"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_job(row) for row in rows]


def _insert_job(db: Any, *, tenant_id: str, project_id: str, kind: str, due_at: str, idempotency_key: str,
                content_item_id: Optional[str], slot_id: Optional[str], payload: Mapping[str, Any]) -> str:
    existing = db.execute(f"SELECT job_id FROM {table('scheduled_jobs')} WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
    if existing is not None:
        return normalize_record(existing)["job_id"]
    job_id = f"job-{uuid4().hex[:20]}"
    now = _now()
    db.execute(
        f"""
        INSERT INTO {table('scheduled_jobs')}
        (job_id, tenant_id, project_id, slot_id, content_item_id, job_kind, due_at, status, idempotency_key, outbox_message_id, block_reasons, payload, attempts, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, NULL, ?, ?, 0, ?, ?)
        """,
        (job_id, tenant_id, project_id, slot_id, content_item_id, kind, due_at, idempotency_key, json_param([]), json_param(dict(payload)), now, now),
    )
    return job_id


def available_slot(db: Any, *, slot_id: str, project_id: str, channel: str) -> ScheduleSlot:
    row = db.execute(f"SELECT * FROM {table('schedule_slots')} WHERE slot_id = ?", (slot_id,)).fetchone()
    slot = _slot(row) if row is not None else None
    if slot is None or slot.project_id != project_id:
        raise ProjectNotFoundError("slot not found in project")
    if slot.state not in AVAILABLE_SLOT_STATES:
        raise ProjectConflictError("slot is not open")
    if slot.channel != channel:
        raise ProjectConflictError(f"slot is for {slot.channel}, content is for {channel}")
    return slot


def fill_slot(db: Any, slot_id: str, item_id: Optional[str]) -> None:
    """Compare-and-set: two jobs can never hold the same slot."""
    filled = db.execute(
        f"UPDATE {table('schedule_slots')} SET state = 'filled', content_item_id = ? WHERE slot_id = ? AND state IN ('open','released')",
        (item_id, slot_id),
    )
    if filled.rowcount != 1:
        raise ProjectConflictError("slot was taken concurrently")


def release_slot(db: Any, slot_id: Optional[str]) -> None:
    if slot_id:
        db.execute(f"UPDATE {table('schedule_slots')} SET state = 'released', content_item_id = NULL WHERE slot_id = ? AND state = 'filled'", (slot_id,))


def _place_publish_job(db: Any, *, item: ContentItem, due_at: str, slot_id: Optional[str]) -> str:
    """The one job for this item version at this time.

    A CANCELLED row was never enqueued (only PENDING/BLOCKED jobs can be cancelled), so it is revived. A row that
    already ran is refused: handing it back would report scheduled work that will never execute.
    """
    key = f"publish:{item.content_item_id}:v{item.version}:{due_at}"
    payload = {"version": item.version, "channel": item.channel}
    row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE idempotency_key = ?", (key,)).fetchone()
    if row is None:
        return _insert_job(db, tenant_id=item.tenant_id, project_id=item.project_id, kind="PUBLISH", due_at=due_at,
                           idempotency_key=key, content_item_id=item.content_item_id, slot_id=slot_id, payload=payload)
    job = _job(row)
    revived = db.execute(
        f"UPDATE {table('scheduled_jobs')} SET status = 'PENDING', due_at = ?, slot_id = ?, block_reasons = ?, payload = ?, updated_at = ? "
        f"WHERE job_id = ? AND status = 'CANCELLED'",
        (due_at, slot_id, json_param([]), json_param(payload), _now(), job.job_id),
    )
    if revived.rowcount != 1:
        raise ProjectConflictError(f"this version already has a {job.status.value} job for that time; choose another time")
    return job.job_id


def schedule_content_item(*, project_id: str, item_id: str, actor: str, scheduled_for: Optional[str] = None, slot_id: Optional[str] = None) -> ScheduledJob:
    item = _scoped_item(item_id, project_id)
    if slot_id:
        with transaction() as db:
            scheduled_for = available_slot(db, slot_id=slot_id, project_id=project_id, channel=item.channel).scheduled_for
    if not scheduled_for:
        raise ValueError("scheduled_for or slot_id is required")
    if version_withdrawn(item):
        raise ProjectConflictError("this version was withdrawn; revise it and have the new version approved")
    body = _item_body(item_id)
    assert_content_transition(item.state, "SCHEDULED", version=item.version, approved_version=item.approved_version,
                              release_blockers=body.get("release_blockers") or ())
    due_at = utc_iso(scheduled_for)
    with transaction(write=True) as db:
        cursor = db.execute(
            f"UPDATE {table('content_items')} SET state = 'SCHEDULED', updated_at = ? WHERE content_item_id = ? AND state = ? AND version = ?",
            (_now(), item_id, item.state.value, item.version),
        )
        if cursor.rowcount != 1:
            raise ProjectConflictError("content item changed concurrently")
        if slot_id:
            fill_slot(db, slot_id, item_id)
        job_id = _place_publish_job(db, item=item, due_at=due_at, slot_id=slot_id)
        _append_event(db, tenant_id=item.tenant_id, project_id=project_id, event_type=ActivityType.SCHEDULED, actor=actor,
                      subject_ref=f"content:{item_id}:v{item.version}", payload={"job_id": job_id, "scheduled_for": due_at})
        assert_client_active(db, project_id)  # after the history, the order an offboarding locks them in
        row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
    return _job(row)


def schedule_refresh(*, project_id: str, item_id: str, due_at: str) -> ScheduledJob:
    """EvergreenRefreshEngine: one refresh job per item version."""
    item = _scoped_item(item_id, project_id)
    with transaction(write=True) as db:
        assert_client_active(db, project_id)
        job_id = _insert_job(db, tenant_id=item.tenant_id, project_id=project_id, kind="REFRESH", due_at=utc_iso(due_at),
                             idempotency_key=f"refresh:{item_id}:v{item.version}", content_item_id=item_id, slot_id=None,
                             payload={"version": item.version})
        row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
    return _job(row)


def schedule_journey(*, tenant_id: str, project_id: str, journey: str, start: datetime, steps: Iterable[Mapping[str, Any]]) -> list[ScheduledJob]:
    """CRM/lifecycle journeys reuse the scheduler: each step is a LIFECYCLE job
    that delivers an approved content item through the same publication path."""
    require_project_workspace(project_id)
    jobs: list[ScheduledJob] = []
    with transaction(write=True) as db:
        assert_client_active(db, project_id)
        for index, step in enumerate(steps):
            item_id = str(step["content_item_id"])
            item_row = db.execute(f"SELECT * FROM {table('content_items')} WHERE content_item_id = ?", (item_id,)).fetchone()
            if item_row is None or _item(item_row).project_id != project_id:
                raise ProjectNotFoundError(f"journey step {index} references an unknown content item")
            due = utc_iso(start + timedelta(days=float(step.get("delay_days", 0))))
            job_id = _insert_job(
                db, tenant_id=tenant_id, project_id=project_id, kind="LIFECYCLE", due_at=due,
                idempotency_key=f"journey:{journey}:{index}:{item_id}:{due}", content_item_id=item_id, slot_id=None,
                payload={"journey": journey, "step": index, "trigger": step.get("trigger") or "time", "channel": step.get("channel") or _item(item_row).channel},
            )
            jobs.append(_job(db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()))
    return jobs


# --------------------------------------------------------------------------
# Scheduler tick
# --------------------------------------------------------------------------


def upstream_artifacts(artifact_id: str) -> list[dict[str, Any]]:
    """The artifacts this one was directly built from, with their current version and status."""
    with transaction() as db:
        rows = db.execute(
            f"SELECT a.artifact_id AS artifact_id, a.version AS version, a.status AS status, d.relationship AS relationship "
            f"FROM {table('artifact_dependencies')} d JOIN {table('agency_artifacts')} a ON a.artifact_id = d.depends_on_artifact_id "
            f"WHERE d.artifact_id = ? ORDER BY a.artifact_id",
            (artifact_id,),
        ).fetchall()
    return [normalize_record(row) for row in rows]


def _gate_for(item: ContentItem, *, now: datetime) -> list[str]:
    body = _item_body(item.content_item_id)
    dependency_statuses = {} if not item.artifact_id else {d["artifact_id"]: d["status"] for d in upstream_artifacts(item.artifact_id)}
    rights = None
    media_rights = False
    if item.artifact_id:
        artifact = get_artifact(item.artifact_id)
        if artifact is not None:
            if artifact["status"] in {"invalidated", "review_required", "archived"}:
                dependency_statuses[artifact["artifact_id"]] = artifact["status"]
            v2 = (artifact.get("metadata") or {}).get("v2") or {}
            media_rights = v2.get("media_type") in {"image", "video", "audio"}
            if media_rights or v2.get("rights_ref") or item.rights_ref:
                rights = rights_status(item.artifact_id, at=now.isoformat())
    return due_gate(
        GateInput(
            state=item.state.value,
            version=item.version,
            approved_version=item.approved_version,
            approval_ref=item.approval_ref,
            release_blockers=tuple(body.get("release_blockers") or ()),
            evidence_fresh_until=item.evidence_fresh_until,
            dependency_statuses=dependency_statuses,
            rights_required=media_rights or (requires_rights(item.kind) and rights is not None),
            rights=rights,
        ),
        now=now,
    )


def _is_stale_delivery(job: ScheduledJob, item: Optional[ContentItem]) -> bool:
    if item is None:
        return True
    if job.job_kind.value == "LIFECYCLE":
        return False
    return item.version != job.payload.get("version") or item.state.value not in {"SCHEDULED", "DUE"}


def version_withdrawn(item: ContentItem) -> bool:
    """A version that was taken down, or is being taken down, may not go out again; a new version may."""
    with transaction() as db:
        rows = db.execute(
            f"SELECT j.payload AS payload FROM {table('publication_attempts')} a JOIN {table('scheduled_jobs')} j ON j.job_id = a.job_id "
            f"WHERE a.content_item_id = ? AND a.state IN ('WITHDRAWING','WITHDRAWN','WITHDRAWAL_UNCERTAIN')",
            (item.content_item_id,),
        ).fetchall()
    return any(_dict(normalize_record(row).get("payload")).get("version") == item.version for row in rows)


def _delivery_reasons(job: ScheduledJob, item: ContentItem, *, now: datetime) -> list[str]:
    """Every reason this job may not run at ``now``. The tick and the calendar view share it, so they cannot disagree."""
    held = client_schedule.hold_reasons(job)
    reasons = [*held, *_gate_for(item, now=now)]
    if reasons:
        return reasons
    if version_withdrawn(item):
        return ["VERSION_WITHDRAWN"]
    channel, live = str(job.payload.get("channel") or item.channel), publication_mode() is ProviderMode.LIVE
    reasons = [f"DISPATCH_FROZEN:{reason}" for reason in _freeze_reasons(item)]
    reasons += content_problems(channel, item.kind.value, _item_body(item.content_item_id), live=live)
    unavailable = publication_unavailable_reason(channel)
    if unavailable:
        return [*reasons, f"PUBLICATION_UNAVAILABLE:{unavailable}"]
    return [*reasons, *_rate_limit_reasons(channel, now=now)] if live else reasons


def _freeze_reasons(item: ContentItem) -> list[str]:
    """An incident freeze covers every dispatch, not only the action gateway's. Reading back sent work is not gated."""
    from services.langgraph.agency.actions.governance import freeze_reasons

    return freeze_reasons(item.tenant_id, item.project_id)


def _rate_limit_reasons(channel: str, *, now: datetime) -> list[str]:
    """An early answer for the calendar and the tick. ``_reserve_place`` is what enforces the limit."""
    provider, profile = resolve_provider(channel), live_profile(channel)
    with transaction() as db:
        return _account_window_reasons(db, provider.name, profile, now=now)


def _account_window_reasons(db: Any, provider_name: str, profile: Optional[LiveProfile], *, now: datetime) -> list[str]:
    """The account is shared, so everything that may have reached it in the last day counts, whichever tenant sent it."""
    if is_postgres() and rls_mode() == "scoped":
        return ["RATE_LIMIT_UNVERIFIABLE:row security hides what other tenants sent"]
    limit = profile.max_per_day if profile else 0
    row = db.execute(
        f"SELECT COUNT(*) AS n FROM {table('publication_attempts')} WHERE provider = ? AND destination_ref = ? AND sent_at > ?",
        (provider_name, profile.destination_ref if profile else "", utc_iso(now - timedelta(days=1))),
    ).fetchone()
    return [f"RATE_LIMIT_REACHED:{limit}/day"] if row["n"] >= limit else []


def _set_job(db: Any, job_id: str, *, status: str, from_statuses: tuple[str, ...], reasons: Iterable[str] = (), outbox_message_id: Optional[str] = None, attempt_delta: int = 0, due_at: Optional[str] = None, token: Optional[int] = None) -> bool:
    """Compare-and-set. ``due_at`` also pins the time the caller read, so a job moved meanwhile is not claimed;
    ``token`` pins the claim, so a worker that was replaced changes nothing."""
    placeholders = ",".join("?" for _ in from_statuses)
    cursor = db.execute(
        f"""
        UPDATE {table('scheduled_jobs')}
        SET status = ?, block_reasons = ?, outbox_message_id = COALESCE(?, outbox_message_id),
            attempts = attempts + ?, updated_at = ?
        WHERE job_id = ? AND status IN ({placeholders}){' AND due_at = ?' if due_at else ''}{' AND attempts = ?' if token is not None else ''}
        """,
        (status, json_param(list(reasons)), outbox_message_id, attempt_delta, _now(), job_id, *from_statuses,
         *([due_at] if due_at else []), *([token] if token is not None else [])),
    )
    return cursor.rowcount == 1


def _move_item(db: Any, item: ContentItem, target: str, *, from_states: tuple[str, ...] = ()) -> bool:
    states = f" AND state IN ({','.join('?' for _ in from_states)})" if from_states else ""
    cursor = db.execute(
        f"UPDATE {table('content_items')} SET state = ?, updated_at = ? WHERE content_item_id = ? AND version = ?{states}",
        (target, _now(), item.content_item_id, item.version, *from_states),
    )
    return cursor.rowcount == 1


def reschedule_blocked_job(*, project_id: str, job_id: str, actor: str, now: Optional[datetime] = None) -> dict[str, Any]:
    """Operator action: move one BLOCKED delivery job to the next open calendar slot for its channel.

    This is deliberately operator-triggered, not automatic. The scheduler never reschedules on its own:
    with publication fail-closed, every delivery job ends up BLOCKED (PUBLICATION_UNAVAILABLE), so
    auto-sliding would churn the whole calendar. An operator reschedules one named job; the next open slot
    after both now and the job's current time is chosen by ``adaptive_reschedule``. No external effect:
    the job returns to PENDING at the new time for the ordinary tick, and no provider is called.
    """
    now = now or datetime.now(timezone.utc)
    with transaction(write=True) as db:
        row = db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone()
        job = _job(row) if row is not None else None
        if job is None or job.project_id != project_id:
            raise ProjectNotFoundError("scheduled job not found in project")
        if job.status.value != "BLOCKED":
            raise ProjectConflictError(f"only a BLOCKED job can be rescheduled (status={job.status.value})")
        if job.job_kind.value == "REFRESH":
            raise ProjectConflictError("refresh jobs have no calendar slot to move")
        channel = str(job.payload.get("channel") or "")
        candidates = [
            _slot(r) for r in db.execute(
                f"SELECT * FROM {table('schedule_slots')} WHERE project_id = ? AND channel = ? "
                f"AND state IN ('open','released') AND scheduled_for > ? ORDER BY scheduled_for, slot_id",
                (project_id, channel, now.isoformat()),
            ).fetchall()
        ]
        target = adaptive_reschedule(job.due_at, [s.scheduled_for for s in candidates], now=now)
        if target is None:
            return {"job": job, "rescheduled": False, "previous_due_at": job.due_at, "new_due_at": None,
                    "reason": "NO_OPEN_SLOT: no open slot for this channel after now"}
        new_slot = next(s for s in candidates if s.scheduled_for == target)
        fill_slot(db, new_slot.slot_id, job.content_item_id)
        release_slot(db, job.slot_id)
        moved = db.execute(
            f"UPDATE {table('scheduled_jobs')} SET due_at = ?, slot_id = ?, status = 'PENDING', block_reasons = ?, updated_at = ? "
            f"WHERE job_id = ? AND status = 'BLOCKED'",
            (target, new_slot.slot_id, json_param([]), _now(), job_id),
        )
        if moved.rowcount != 1:
            raise ProjectConflictError("scheduled job changed concurrently")
        _append_event(db, tenant_id=job.tenant_id, project_id=project_id, event_type=ActivityType.SCHEDULED, actor=actor,
                      subject_ref=f"job:{job_id}", payload={"rescheduled_from": job.due_at, "rescheduled_to": target, "job_id": job_id})
        updated = _job(db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (job_id,)).fetchone())
    return {"job": updated, "rescheduled": True, "previous_due_at": job.due_at, "new_due_at": target, "reason": None}


def _due_jobs(now: datetime, project_id: Optional[str], limit: int) -> list[ScheduledJob]:
    """New work first, then blocked work least recently looked at, so a pile of blocked jobs starves neither."""
    query = f"SELECT * FROM {table('scheduled_jobs')} WHERE status IN ('PENDING','BLOCKED') AND due_at <= ?"
    params: list[Any] = [now.isoformat()]
    if project_id:
        query += " AND project_id = ?"
        params.append(project_id)
    query += (" ORDER BY CASE WHEN status = 'PENDING' THEN 0 ELSE 1 END,"
              " CASE WHEN status = 'PENDING' THEN due_at ELSE updated_at END, job_id LIMIT ?")
    with transaction() as db:
        return [_job(row) for row in db.execute(query, [*params, limit]).fetchall()]


def _abandoned_jobs(project_id: Optional[str], limit: int) -> list[ScheduledJob]:
    """Claimed jobs whose worker stopped, and released ones whose backoff has passed."""
    query = f"SELECT * FROM {table('scheduled_jobs')} WHERE status = 'ENQUEUED'"
    params: list[Any] = []
    if project_id:
        query += " AND project_id = ?"
        params.append(project_id)
    with transaction() as db:
        claimed = [_job(row) for row in db.execute(query + " ORDER BY updated_at, job_id", params).fetchall()]
    abandoned = (job for job in claimed if claims.is_abandoned(
        updated_at=job.updated_at, attempts=job.attempts, released=bool(job.block_reasons)))
    return list(abandoned)[:limit]


def _run_job(run: Callable[[], dict[str, Any]], job: ScheduledJob) -> dict[str, Any]:
    """One job's fault is recorded and contained; the job keeps its row, so a later tick retries it."""
    try:
        return run()
    except Exception as exc:  # noqa: BLE001 - containment boundary: the type is reported, the text may be private
        logger.warning("scheduled job %s failed in the tick: %s", job.job_id, type(exc).__name__)
        return {"job_id": job.job_id, "status": "ERROR", "error": type(exc).__name__}


def run_scheduler_tick(*, now: datetime, worker_id: str, project_id: Optional[str] = None, limit: int = 50) -> dict[str, Any]:
    """Recover abandoned jobs, then process due ones. Safe to run concurrently and repeatedly.

    ``now`` decides what is due. Leases are measured on the real clock, whatever ``now`` says.
    """
    limit = max(1, min(limit, 500))
    abandoned = _abandoned_jobs(project_id, limit)
    results = [_run_job(lambda job=job: _recover(job, now=now, worker_id=worker_id), job) for job in abandoned]
    for job in _due_jobs(now, project_id, limit):
        if job.job_kind.value == "REFRESH":
            results.append(_run_job(lambda job=job: _run_refresh(job), job))
        elif job.job_kind.value == "WITHDRAW":
            results.append(_run_job(lambda job=job: _withdrawal().run_withdrawal(job, worker_id=worker_id), job))
        else:
            results.append(_run_job(lambda job=job: _run_delivery(job, now=now, worker_id=worker_id), job))
    return {"processed": len(results), "results": results, "tick_at": now.isoformat()}


def _withdrawal() -> Any:
    from services.langgraph.persistence import publication_withdrawal  # it builds on this module

    return publication_withdrawal


def _recover(job: ScheduledJob, *, now: datetime, worker_id: str) -> dict[str, Any]:
    if job.job_kind.value == "WITHDRAW":
        return _withdrawal().recover_withdrawal(job, worker_id=worker_id)
    return _recover_delivery(job, now=now, worker_id=worker_id)


def _run_refresh(job: ScheduledJob) -> dict[str, Any]:
    item, held = get_content_item(job.content_item_id or ""), client_schedule.hold_reasons(job)
    with transaction(write=True) as db:
        if item is None or item.version != job.payload.get("version") or item.state.value not in {"VERIFIED", "MEASURED"}:
            _set_job(db, job.job_id, status="CANCELLED", from_statuses=("PENDING", "BLOCKED"), reasons=["ITEM_NOT_REFRESHABLE"])
            return {"job_id": job.job_id, "status": "CANCELLED"}
        if held:
            _set_job(db, job.job_id, status="BLOCKED", from_statuses=("PENDING", "BLOCKED"), reasons=held)
            return {"job_id": job.job_id, "status": "BLOCKED", "reasons": held}
        if not _set_job(db, job.job_id, status="DELIVERED", from_statuses=("PENDING", "BLOCKED"), attempt_delta=1):
            return {"job_id": job.job_id, "status": "ALREADY_CLAIMED"}
        _move_item(db, item, "REFRESH_DUE")
        _append_event(db, tenant_id=item.tenant_id, project_id=item.project_id, event_type=ActivityType.WORK_STARTED, actor="system:scheduler",
                      subject_ref=f"content:{item.content_item_id}:v{item.version}", payload={"refresh_due": True, "job_id": job.job_id})
    return {"job_id": job.job_id, "status": "DELIVERED"}


def _refuse(job: ScheduledJob, item: Optional[ContentItem], *, now: datetime) -> Optional[dict[str, Any]]:
    """Cancel a stale job or block one that fails a gate; None when it may run. Only for work that was never sent."""
    held = job.status.value == "ENQUEUED"
    pin: dict[str, Any] = {"from_statuses": ("ENQUEUED",), "token": job.attempts} if held else {"from_statuses": ("PENDING", "BLOCKED")}
    if item is None or _is_stale_delivery(job, item):
        with transaction(write=True) as db:
            _set_job(db, job.job_id, status="CANCELLED", reasons=["ITEM_CHANGED_SINCE_SCHEDULING"], **pin)
        return {"job_id": job.job_id, "status": "CANCELLED"}
    reasons = _delivery_reasons(job, item, now=now)
    if not reasons:
        return None
    with transaction(write=True) as db:
        _set_job(db, job.job_id, status="BLOCKED", reasons=reasons, **pin)
        if list(reasons) != list(job.block_reasons):
            _append_event(db, tenant_id=item.tenant_id, project_id=item.project_id, event_type=ActivityType.QA_BLOCKED, actor="system:scheduler",
                          subject_ref=f"content:{item.content_item_id}:v{item.version}", payload={"job_id": job.job_id, "reasons": reasons})
    return {"job_id": job.job_id, "status": "BLOCKED", "reasons": reasons}


def _run_delivery(job: ScheduledJob, *, now: datetime, worker_id: str) -> dict[str, Any]:
    item = get_content_item(job.content_item_id or "")
    refused = _refuse(job, item, now=now)
    if refused is not None:
        return refused
    live = publication_mode() is ProviderMode.LIVE
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status="ENQUEUED", from_statuses=("PENDING", "BLOCKED"), outbox_message_id=f"outbox-{job.job_id}",
                        attempt_delta=1, due_at=job.due_at, token=job.attempts):
            # Another tick claimed it first, or an operator moved it: duplicate or early delivery prevented.
            return {"job_id": job.job_id, "status": "ALREADY_CLAIMED"}
        if live and job.job_kind.value != "LIFECYCLE":
            _move_item(db, item, "DUE", from_states=("SCHEDULED",))
    return _dispatch(job, item, claims.Claim(job.job_id, job.attempts + 1), worker_id=worker_id)


def _recover_delivery(job: ScheduledJob, *, now: datetime, worker_id: str) -> dict[str, Any]:
    """Take over a job whose worker stopped. Persisted state decides: unsent work passes the gates again and
    starts over; work that may have been sent is only read back."""
    claim = claims.reclaim(job.job_id, attempts=job.attempts, updated_at=job.updated_at)
    if claim is None:
        return {"job_id": job.job_id, "status": "ALREADY_CLAIMED"}
    exhausted = job.attempts >= claims.MAX_CLAIMS
    job = job.model_copy(update={"attempts": claim.token, "block_reasons": ()})
    item, phase = get_content_item(job.content_item_id or ""), _phase_of(job)
    if phase in {claims.VERIFIED, claims.FAILED}:
        result = _close_known(job, item, claim, phase)
    elif exhausted:
        result = _give_up(job, item, claim)
    else:
        refused = _refuse(job, item, now=now) if phase in claims.UNSENT else None
        result = refused or _dispatch(job, item, claim, worker_id=worker_id)
    return {**result, "recovered_from": phase}


def _close_known(job: ScheduledJob, item: ContentItem, claim: claims.Claim, phase: str) -> dict[str, Any]:
    """The attempt already has its final outcome; only the outbox message and the job were left open."""
    from services.langgraph.agency.reliability.outbox import OutboxDeliveryResult
    from services.langgraph.app.runtime_support import trust_kernel

    attempt, message_id = _attempt_for(job), f"outbox-{job.job_id}"
    error = (attempt.error if attempt else None) or "PUBLICATION_FAILED"
    if phase == claims.VERIFIED:
        trust_kernel().mark_outbox_delivered(message_id=message_id)
        delivery = OutboxDeliveryResult(message_id=message_id, status="DELIVERED", result_ref=attempt.attempt_id if attempt else None)
    else:
        trust_kernel().mark_outbox_failed(message_id=message_id, error=error)
        delivery = OutboxDeliveryResult(message_id=message_id, status="FAILED", error=error)
    return _settle(job, item, claim, delivery)


def _dispatch(job: ScheduledJob, item: ContentItem, claim: claims.Claim, *, worker_id: str) -> dict[str, Any]:
    return _settle(job, item, claim, _send_through_outbox(
        job, item, claim, topic=PUBLICATION_TOPIC, worker_id=worker_id, handler=lambda: execute_publication(claim=claim, worker_id=worker_id)))


def _send_through_outbox(job: ScheduledJob, item: ContentItem, claim: claims.Claim, *, topic: str, worker_id: str,
                         handler: Callable[[], str]) -> OutboxDeliveryResult:
    """One outbox message per job, sent while the job's lease is kept alive."""
    from services.langgraph.agency.reliability.outbox import OutboxDispatcher
    from services.langgraph.app.runtime_support import trust_kernel

    message_id, channel = f"outbox-{job.job_id}", str(job.payload.get("channel") or item.channel)
    kernel = trust_kernel()
    with claims.heartbeat(claim):
        kernel.bind_project(tenant_id=item.tenant_id, project_id=item.project_id)
        kernel.enqueue_outbox(
            tenant_id=item.tenant_id, project_id=item.project_id, message_id=message_id, topic=topic,
            payload={"job_id": job.job_id, "content_item_id": item.content_item_id, "version": item.version, "channel": channel},
            payload_ref=f"scheduled_job:{job.job_id}", idempotency_key=job.idempotency_key,
        )
        dispatcher = OutboxDispatcher(
            kernel,
            authorize_delivery=lambda message: message.topic == topic and message.project_id == item.project_id and message.tenant_id == item.tenant_id,
        )
        dispatcher.register(topic, lambda message: handler())
        return dispatcher.dispatch_one(message_id=message_id, worker_id=worker_id)


def _settle(job: ScheduledJob, item: ContentItem, claim: claims.Claim, delivery: OutboxDeliveryResult) -> dict[str, Any]:
    """Close the job, or release it for a retry when the attempt has no final outcome yet."""
    if delivery.status == "DEFERRED":
        return _put_back(job, item, claim, delivery.error or delivery.status)
    phase = _phase_of(job)
    status, error = delivery.status, delivery.error or delivery.status
    if status in {"DELIVERED", "ALREADY_DELIVERED"}:
        target, reasons = "DELIVERED", []
    elif status != "FAILED" or phase == claims.FAILED:
        target, reasons = "FAILED", [error]
    elif claim.token >= claims.MAX_CLAIMS:
        return _give_up(job, item, claim)
    else:
        status, target, reasons = "RETRY_PENDING", "ENQUEUED", [f"RETRY_PENDING:{phase}"]
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status=target, from_statuses=("ENQUEUED",), reasons=reasons, token=claim.token):
            return {"job_id": job.job_id, "status": "CLAIM_LOST"}
    return {"job_id": job.job_id, "status": status, "attempt_id": delivery.result_ref, **({"error": error} if reasons else {})}


def _put_back(job: ScheduledJob, item: ContentItem, claim: claims.Claim, reason: str) -> dict[str, Any]:
    """Refused before anything was sent, so this is not a failure: the claim is handed back and a later tick tries again.

    Handing the token back is safe because this worker, its only holder, is finished with it.
    """
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status="BLOCKED", from_statuses=("ENQUEUED",), reasons=[reason], token=claim.token, attempt_delta=-1):
            return {"job_id": job.job_id, "status": "CLAIM_LOST"}
        _move_item(db, item, "SCHEDULED", from_states=("DUE",))
        _append_event(db, tenant_id=item.tenant_id, project_id=item.project_id, event_type=ActivityType.QA_BLOCKED, actor="system:scheduler",
                      subject_ref=f"content:{item.content_item_id}:v{item.version}", payload={"job_id": job.job_id, "reasons": [reason]})
    return {"job_id": job.job_id, "status": "BLOCKED", "reasons": [reason]}


def _give_up(job: ScheduledJob, item: Optional[ContentItem], claim: claims.Claim) -> dict[str, Any]:
    """No retries left. An outcome nobody could read back stays unknown and opens a recovery case for a person."""
    from services.langgraph.app.runtime_support import trust_kernel

    phase = _phase_of(job)
    reason = f"RETRIES_EXHAUSTED:{phase}"
    if phase in claims.MAYBE_SENT:
        kernel = trust_kernel()
        kernel.bind_project(tenant_id=job.tenant_id, project_id=job.project_id)
        kernel.open_recovery_case(tenant_id=job.tenant_id, project_id=job.project_id, operation_id=job.job_id,
                                  reason="AMBIGUOUS_EXTERNAL_RESULT", idempotency_key=job.idempotency_key)
    with transaction(write=True) as db:
        if not _set_job(db, job.job_id, status="FAILED", from_statuses=("ENQUEUED",), reasons=[reason], token=claim.token):
            return {"job_id": job.job_id, "status": "CLAIM_LOST"}
        if item is not None and phase in claims.UNSENT:
            _move_item(db, item, "SCHEDULED", from_states=("DUE",))
        _append_event(db, tenant_id=job.tenant_id, project_id=job.project_id, event_type=ActivityType.FAILED, actor="system:scheduler",
                      subject_ref=f"job:{job.job_id}", payload={"job_id": job.job_id, "reason": reason})
    return {"job_id": job.job_id, "status": "FAILED", "error": reason}


# --------------------------------------------------------------------------
# Publication pipeline
# --------------------------------------------------------------------------


def _attempt(row: Any) -> PublicationAttempt:
    r = normalize_record(row)
    return PublicationAttempt(
        attempt_id=r["attempt_id"], tenant_id=r["tenant_id"], project_id=r["project_id"], job_id=r.get("job_id"),
        content_item_id=r["content_item_id"], provider=r["provider"], mode=r["mode"], state=r["state"], request_hash=r["request_hash"],
        idempotency_key=r["idempotency_key"], external_ref=r.get("external_ref"), readback=_dict(r.get("readback")), error=r.get("error"),
        created_at=str(r["created_at"]), updated_at=str(r["updated_at"]),
    )


def _write_attempt(db: Any, attempt_id: str, state: PublicationState, **fields: Any) -> None:
    columns = ["state = ?", "updated_at = ?"]
    params: list[Any] = [state.value, _now()]
    for key, value in fields.items():
        columns.append(f"{key} = ?")
        params.append(json_param(value) if key == "readback" else value)
    db.execute(f"UPDATE {table('publication_attempts')} SET {', '.join(columns)} WHERE attempt_id = ?", [*params, attempt_id])


def _write_receipt(db: Any, attempt: PublicationAttempt, kind: str, payload: Mapping[str, Any]) -> None:
    data = json.loads(json.dumps(payload, default=str))
    db.execute(
        f"INSERT INTO {table('publication_receipts')} (receipt_id, attempt_id, tenant_id, project_id, kind, payload, receipt_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (f"rcpt-{uuid4().hex}", attempt.attempt_id, attempt.tenant_id, attempt.project_id, kind, json_param(data), sha256_bytes(canonical_json(data)), _now()),
    )


def _attempt_for(job: ScheduledJob) -> Optional[PublicationAttempt]:
    """The attempt that decides this job's outcome: a live one outranks a dry run made for the same key."""
    with transaction() as db:
        row = db.execute(
            f"SELECT * FROM {table('publication_attempts')} WHERE job_id = ? AND idempotency_key = ? "
            f"ORDER BY CASE WHEN mode = 'LIVE' THEN 0 ELSE 1 END, created_at DESC, attempt_id LIMIT 1",
            (job.job_id, job.idempotency_key),
        ).fetchone()
    return None if row is None else _attempt(row)


def _phase_of(job: ScheduledJob) -> str:
    attempt = _attempt_for(job)
    return claims.delivery_phase(attempt.state.value if attempt else None)


def list_publication_attempts(project_id: str, *, content_item_id: Optional[str] = None) -> list[PublicationAttempt]:
    query = f"SELECT * FROM {table('publication_attempts')} WHERE project_id = ?"
    params: list[Any] = [project_id]
    if content_item_id:
        query += " AND content_item_id = ?"
        params.append(content_item_id)
    query += " ORDER BY created_at, attempt_id"
    with transaction() as db:
        rows = db.execute(query, params).fetchall()
    return [_attempt(row) for row in rows]


def list_publication_receipts(attempt_id: str) -> list[PublicationReceipt]:
    with transaction() as db:
        rows = db.execute(f"SELECT * FROM {table('publication_receipts')} WHERE attempt_id = ? ORDER BY created_at, receipt_id", (attempt_id,)).fetchall()
    receipts = []
    for row in rows:
        r = normalize_record(row)
        receipts.append(PublicationReceipt(receipt_id=r["receipt_id"], attempt_id=r["attempt_id"], tenant_id=r["tenant_id"], project_id=r["project_id"],
                                           kind=r["kind"], payload=_dict(r.get("payload")), receipt_hash=r["receipt_hash"], created_at=str(r["created_at"])))
    return receipts


@dataclass(frozen=True)
class _Delivery:
    """One claimed publication: everything a step needs, and the claim every write must still hold."""

    job: ScheduledJob
    item: ContentItem
    claim: claims.Claim
    provider: PublicationProvider
    request: PublicationRequest
    moves_item: bool

    def record(self, attempt: PublicationAttempt, state: PublicationState, *, move: Optional[tuple[str, tuple[str, ...]]] = None,
               receipt: Optional[tuple[str, Mapping[str, Any]]] = None, events: Iterable[tuple[ActivityType, dict]] = (),
               reserve: Optional[Callable[[Any], dict[str, Any]]] = None, **fields: Any) -> None:
        """Commit one step whole: fence, attempt state, receipt, item state and events. A crash leaves all or none.

        ``reserve`` runs after the fence in the same transaction: it returns more fields, or raises to undo the step."""
        with transaction(write=True) as db:
            claims.hold_claim(db, self.claim)
            _write_attempt(db, attempt.attempt_id, state, **fields, **(reserve(db) if reserve else {}))
            if receipt:
                _write_receipt(db, attempt, *receipt)
            if move and self.moves_item:
                _move_item(db, self.item, move[0], from_states=move[1])
            for event_type, payload in events:
                _append_event(db, tenant_id=self.item.tenant_id, project_id=self.item.project_id, event_type=event_type, actor="system:publisher",
                              subject_ref=f"content:{self.item.content_item_id}:v{self.item.version}", payload={"attempt_id": attempt.attempt_id, **payload})

    def fail(self, attempt: PublicationAttempt, error: str, **fields: Any) -> None:
        self.record(attempt, PublicationState.FAILED, error=error, move=("SCHEDULED", ("DUE", "PUBLISHING")),
                    events=[(ActivityType.FAILED, {})], **fields)


def _provider_for(channel: str, tenant_id: str, *, read_only: bool) -> PublicationProvider:
    """A dry run writes to the tenant's durable sandbox, so any process can read it back."""
    provider = resolve_provider(channel, read_only=read_only)
    return DryRunProvider(ledger=SandboxLedger(tenant_id)) if provider.mode is ProviderMode.DRY_RUN else provider


def _open_delivery(job: ScheduledJob, claim: claims.Claim, *, read_only: bool) -> _Delivery:
    item = get_content_item(job.content_item_id or "")
    channel = str(job.payload.get("channel") or item.channel)
    provider = _provider_for(channel, item.tenant_id, read_only=read_only)
    body = _item_body(item.content_item_id)
    request = PublicationRequest(
        tenant_id=item.tenant_id, project_id=item.project_id, content_item_id=item.content_item_id, version=item.version,
        channel=channel, body={"variant": body.get("variant"), "draft": body.get("draft")}, idempotency_key=job.idempotency_key,
    )
    return _Delivery(job=job, item=item, claim=claim, provider=provider, request=request,
                     moves_item=provider.mode is ProviderMode.LIVE and job.job_kind.value != "LIFECYCLE")


def _own_attempt(d: _Delivery) -> PublicationAttempt:
    """The one attempt for this provider and key, created on first use."""
    with transaction(write=True) as db:
        claims.hold_claim(db, d.claim)
        find = f"SELECT * FROM {table('publication_attempts')} WHERE provider = ? AND idempotency_key = ?"
        existing = db.execute(find, (d.provider.name, d.job.idempotency_key)).fetchone()
        if existing is None:
            db.execute(
                f"""
                INSERT INTO {table('publication_attempts')}
                (attempt_id, tenant_id, project_id, job_id, content_item_id, provider, mode, state, request_hash, idempotency_key, external_ref, readback, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'SPEC', ?, ?, NULL, ?, NULL, ?, ?)
                """,
                (f"pub-{uuid4().hex[:20]}", d.item.tenant_id, d.item.project_id, d.job.job_id, d.item.content_item_id, d.provider.name,
                 d.provider.mode.value, d.request.request_hash(), d.job.idempotency_key, json_param({}), _now(), _now()),
            )
            existing = db.execute(find, (d.provider.name, d.job.idempotency_key)).fetchone()
    return _attempt(existing)


def execute_publication(*, claim: claims.Claim, worker_id: str) -> str:
    """The outbox handler: drive one attempt through the provider contract, or finish one that was interrupted."""
    with transaction() as db:
        job = _job(db.execute(f"SELECT * FROM {table('scheduled_jobs')} WHERE job_id = ?", (claim.job_id,)).fetchone())
    prior = _attempt_for(job)
    phase = claims.delivery_phase(prior.state.value if prior else None)
    if prior is not None and phase == claims.VERIFIED:
        return prior.attempt_id
    if phase == claims.FAILED:
        raise RuntimeError("PUBLICATION_ALREADY_FAILED")
    d = _open_delivery(job, claim, read_only=phase in claims.MAYBE_SENT)
    if prior is not None and phase in claims.MAYBE_SENT and prior.provider != d.provider.name:
        raise RuntimeError("PUBLICATION_PROVIDER_CHANGED")  # only the provider that was called can say what happened
    attempt = _own_attempt(d)
    prepared = d.provider.prepare(d.request)
    if phase in claims.UNSENT:
        _authorize(d, attempt, prepared, worker_id=worker_id)
    elif not _resend_is_harmless(d):
        return _reconcile(d, attempt)
    return _send(d, attempt, prepared)


def _resend_is_harmless(d: _Delivery) -> bool:
    """Only a dry run the sandbox never recorded may be repeated: it has no effect."""
    return d.provider.mode is ProviderMode.DRY_RUN and d.provider.verify(idempotency_key=d.job.idempotency_key) is None


def _authorize(d: _Delivery, attempt: PublicationAttempt, prepared: Mapping[str, Any], *, worker_id: str) -> None:
    problems = d.provider.validate(prepared)
    if problems:
        d.fail(attempt, ",".join(problems))
        raise RuntimeError("PUBLICATION_VALIDATION_FAILED")
    d.record(attempt, PublicationState.VALIDATED)
    d.record(attempt, PublicationState.AUTHORIZED, receipt=("dispatch_permit", _permit(d, attempt, worker_id=worker_id).model_dump(mode="json")))
    if d.item.approved_version != d.item.version or not d.item.approval_ref:
        d.record(attempt, PublicationState.BLOCKED, error="APPROVAL_NOT_BOUND_TO_CURRENT_VERSION")
        raise RuntimeError("PUBLICATION_APPROVAL_STALE")
    d.record(attempt, PublicationState.APPROVED)


def _destination_refs(d: _Delivery) -> tuple[str, ...]:
    profile = live_profile(d.request.channel) if d.provider.mode is ProviderMode.LIVE else None
    return (f"destination:{profile.destination_ref}",) if profile else ()


def _permit(d: _Delivery, attempt: PublicationAttempt, *, worker_id: str) -> DispatchPermit:
    item = d.item
    return DispatchPermit(
        permit_id=f"permit-{attempt.attempt_id}",
        work_order_id=d.job.job_id,
        project_snapshot_hash=sha256_bytes(canonical_json({"item": item.content_item_id, "version": item.version, "request": d.request.request_hash()})),
        causal_epoch=item.version,
        dependency_version_refs=((f"{item.artifact_id}:v{get_artifact(item.artifact_id)['version']}",) if item.artifact_id else ()),
        authority_refs=(f"scheduler:{worker_id}",),
        approval_refs=((item.approval_ref,) if item.approval_ref else ()),
        tool_contract_refs=(f"publication-provider:{d.provider.name}", *_destination_refs(d)),
        eligibility_policy_version="amc-project-os/v1",
    )


def _reserve_place(db: Any, d: _Delivery) -> dict[str, Any]:
    """Take one of the account's daily places, or defer. Workers queue on the account, so each counts the one before.
    A client that started leaving since the gates were read defers it too, in a dry run as well.

    Lock order: the job row (``hold_claim``), then the client, then the account. No project history is written
    here: that lock comes before the client's. The locks end with this transaction, before the provider is called.
    """
    from services.langgraph.agency.reliability.outbox import DeliveryDeferred

    client_schedule.defer_unless_active(db, d.item.project_id)
    if d.provider.mode is not ProviderMode.LIVE:
        return {}
    profile = live_profile(d.request.channel)
    destination = profile.destination_ref if profile else ""
    if is_postgres():
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"amc-publication-account|{d.provider.name}|{destination}",))
    now = datetime.now(timezone.utc)
    reasons = _account_window_reasons(db, d.provider.name, profile, now=now)
    if reasons:
        raise DeliveryDeferred(reasons[0])
    return {"destination_ref": destination, "sent_at": utc_iso(now)}


def _send(d: _Delivery, attempt: PublicationAttempt, prepared: Mapping[str, Any]) -> str:
    """The one call that can have an effect. EXECUTING is committed first, so a crash from here on is read back."""
    d.record(attempt, PublicationState.EXECUTING, move=("PUBLISHING", ("SCHEDULED", "DUE")), reserve=lambda db: _reserve_place(db, d))
    started = datetime.now(timezone.utc)
    try:
        result = d.provider.publish(prepared, idempotency_key=d.job.idempotency_key)
    except ProviderUncertain as exc:
        d.record(attempt, PublicationState.UNCERTAIN, error=f"UNCERTAIN:{type(exc).__name__}",
                 events=[(ActivityType.RECOVERING, {"reason": "provider outcome unknown"})])
        return _reconcile(d, attempt)
    except Exception as exc:
        d.fail(attempt, type(exc).__name__)
        raise
    receipt = ExecutionReceipt(
        operation_id=attempt.attempt_id, work_order_id=d.job.job_id, actor_role_id="publisher", tool=d.provider.name,
        tool_contract_ref=f"publication-provider:{d.provider.name}", args_hash=d.request.request_hash(), target=d.request.channel,
        idempotency_key=d.job.idempotency_key, attempt=min(max(d.claim.token, 1), 3), started_at=started,
        ended_at=datetime.now(timezone.utc), returned_state="PUBLISHED", result_ref=result.external_ref,
    )
    d.record(attempt, PublicationState.READBACK, external_ref=result.external_ref, move=("PUBLISHED", ("PUBLISHING",)),
             receipt=("execution", receipt.model_dump(mode="json")))
    return _reconcile(d, attempt)


def _reconcile(d: _Delivery, attempt: PublicationAttempt) -> str:
    """Read back by idempotency key. Never re-publishes to resolve doubt."""
    observed = d.provider.verify(idempotency_key=attempt.idempotency_key)
    if observed is None:
        d.fail(attempt, "READBACK_NOT_FOUND")
        raise RuntimeError("PUBLICATION_NOT_FOUND_ON_READBACK")
    seen = dict(observed.observed)
    matches = seen.get("request_hash") == attempt.request_hash
    receipt = ("observation", ObservationReceipt(
        operation_id=attempt.attempt_id, target=attempt.provider,
        expected_postcondition={"request_hash": attempt.request_hash},
        observed_postcondition=seen, observation_method="provider.verify(idempotency_key)",
        evidence_refs=(observed.external_ref,), matches=matches,
    ).model_dump(mode="json"))
    if not matches:
        d.fail(attempt, "READBACK_MISMATCH", readback=seen, receipt=receipt)
        raise RuntimeError("PUBLICATION_READBACK_MISMATCH")
    # A dry run proves the path; it does not publish, so the item's lifecycle state is left alone and the event says so.
    events = ([(ActivityType.PUBLISHED, {"external_ref": observed.external_ref}), (ActivityType.VERIFIED, {})] if d.moves_item
              else [(ActivityType.MESSAGE, {"dry_run": True, "attempt_state": "VERIFIED"})])
    d.record(attempt, PublicationState.VERIFIED, external_ref=observed.external_ref, readback=seen, receipt=receipt,
             move=("VERIFIED", ("PUBLISHING", "PUBLISHED")), events=events)
    return attempt.attempt_id
