"""Recording that an approved file was handed to the client (UALO A07).

A person hands the file over themselves; this keeps which exact version it was, who received it, who recorded it and
when. Nothing is sent. Only a file that may be delivered right now can be recorded: approved at exactly this version,
its rights in order, up to date, and its stored bytes still what was approved. A client that is leaving still receives
its files, so offboarding does not stop a record: it starts no work.
"""

from __future__ import annotations

from typing import Any, Optional

from services.langgraph.agency.actions import broker
from services.langgraph.security.auth import Principal


def handover_row(record: dict[str, Any]) -> dict[str, Any]:
    return {"handover_id": record["handover_id"], "version": record["version"], "recipient": record["recipient"], "note": record["note"],
            "recorded_by": record["actor"], "recorded_at": record["at"]}


def vault_facts(item: Optional[Any], released: bool, records: list[dict[str, Any]]) -> dict[str, Any]:
    """Whether this version can be recorded as handed over, what stops it, and what was handed over before."""
    blocked = list(item.blocked_by) if item else ["NOT_IN_PROJECT_STORAGE"]
    return {"ready": released and not blocked, "blocked_by": blocked, "records": [handover_row(r) for r in records]}


def record(principal: Principal, project_id: str, artifact_id: str, *, version: int, recipient: str, note: str) -> dict[str, Any]:
    """Record one handover. Saying the same thing twice keeps one record."""
    from services.langgraph.agency.actions.safety import assert_no_secrets
    from services.langgraph.persistence.handovers import current_handovers, record_handover

    broker.authorize_scope(principal, project_id, write=True)
    recipient, note = " ".join(recipient.split()), note.strip()
    if not recipient:
        raise ValueError("say who received the file")
    assert_no_secrets([recipient, note])
    item = _require_deliverable(principal, project_id, artifact_id, version)
    scope = {"tenant_id": principal.tenant_id, "project_id": project_id}
    if _standing(current_handovers(**scope), artifact_id, version, recipient) is None:
        record_handover(**scope, actor=principal.user_id, facts={
            "artifact_id": artifact_id, "version": version, "content_hash": item.content_hash, "approval_id": item.approval_id,
            "recipient": recipient, "note": note})
    return handover_row(_standing(current_handovers(**scope), artifact_id, version, recipient))


def take_back(principal: Principal, project_id: str, handover_id: str) -> dict[str, Any]:
    """The record was a mistake. Both steps stay in the project's history."""
    from services.langgraph.persistence.handovers import current_handovers, record_taken_back

    broker.authorize_scope(principal, project_id, write=True)
    scope = {"tenant_id": principal.tenant_id, "project_id": project_id}
    found = next((r for rows in current_handovers(**scope).values() for r in rows if r["handover_id"] == handover_id), None)
    if found is None:
        raise LookupError("no handover record with this id in this project")
    record_taken_back(**scope, actor=principal.user_id, record=found)
    return handover_row(found)


def _standing(found: dict[str, list[dict[str, Any]]], artifact_id: str, version: int, recipient: str) -> Optional[dict[str, Any]]:
    return next((r for r in found.get(artifact_id, []) if (r["version"], r["recipient"].casefold()) == (version, recipient.casefold())), None)


def _require_deliverable(principal: Principal, project_id: str, artifact_id: str, version: int) -> Any:
    from services.langgraph.agency.intake.release import artifact_release_verdict
    from services.langgraph.api.routes._project_common import storage_adapter
    from services.langgraph.persistence.actions import ActionConflict
    from services.langgraph.persistence.workspace_projection import delivery_check

    item, reasons = delivery_check(project_id, artifact_id, storage_adapter())
    if item is None:
        raise LookupError("no file with this id in this project")
    if item.version != version:
        raise ActionConflict(f"this file is now at version {item.version}; reload the page and look again")
    verdict = artifact_release_verdict(simulated=False, verification_passed=not reasons, artifact_id=artifact_id, verified_version=version,
                                       verified_hash=item.content_hash, approval_id=item.approval_id, tenant_id=principal.tenant_id,
                                       project_id=project_id)
    if reasons or not verdict.allowed:
        raise ActionConflict("this version can't be delivered yet: " + ", ".join(reasons or verdict.reasons))
    return item


__all__ = ["handover_row", "record", "take_back", "vault_facts"]
