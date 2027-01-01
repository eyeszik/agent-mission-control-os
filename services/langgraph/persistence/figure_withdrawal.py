"""Taking a saved performance figure out of use when nobody has a right number to replace it with yet.

The record stays, marked INVALIDATED, so nothing reads it any more. Who did it and why is a fact in the project's
append-only event log, written in the same step. There is no second store.
"""

from __future__ import annotations

from typing import Any

from services.langgraph.agency.project_os.memory import MemoryPolicyError
from services.langgraph.agency.project_os.models import MemoryRecord, WithdrawnFigure
from services.langgraph.agency.project_os.vocabulary import ActivityType
from services.langgraph.persistence.database import atomic_transaction, decode_json, normalize_record, table, transaction
from services.langgraph.persistence.project_knowledge import _lock_subject, get_memory
from services.langgraph.persistence.projects import ProjectConflictError, append_project_event

FIGURE_WITHDRAWN = "performance.figure_withdrawn"


def _describe(body: dict[str, Any]) -> str:
    """The numbers with their period and scope. Any other text in an older record is a claim, so it is not repeated."""
    numbers = [f"{key} {value}" for key, value in body.items() if isinstance(value, (int, float)) and not isinstance(value, bool)]
    return ", ".join([*numbers, *(str(body[key]) for key in ("window", "scope") if body.get(key))]) or "no measured figure"


def withdraw_figure(*, memory_id: str, project_id: str, actor: str, reason: str) -> MemoryRecord:
    record = get_memory(memory_id=memory_id, project_id=project_id)
    if (record.scope.value, record.authority.value) != ("M5_PERFORMANCE", "VERIFIED_EVIDENCE"):
        raise MemoryPolicyError("only a verified performance figure can be withdrawn")
    with atomic_transaction() as db:
        _lock_subject(db, record.tenant_id, project_id, record.subject_key)
        cursor = db.execute(f"UPDATE {table('memory_records')} SET status = 'INVALIDATED' WHERE memory_id = ? AND project_id = ? AND status = 'ACTIVE'",
                            (memory_id, project_id))
        if cursor.rowcount != 1:
            raise ProjectConflictError("this figure is no longer in use: it was already withdrawn or replaced")
        append_project_event(tenant_id=record.tenant_id, project_id=project_id, event_type=ActivityType.COMMENT, actor=actor, subject_ref=memory_id,
                             payload={"kind": FIGURE_WITHDRAWN, "memory_id": memory_id, "figure": _describe(record.body), "reason": reason})
        return get_memory(memory_id=memory_id, project_id=project_id)


def withdrawn_figures(tenant_id: str, project_id: str) -> list[WithdrawnFigure]:
    """Every figure taken out of use, the newest withdrawal first. Saving the number again does not remove it from here."""
    with transaction() as db:
        rows = [normalize_record(row) for row in db.execute(
            f"SELECT m.memory_id AS memory_id, m.body AS body, e.payload AS payload, e.actor AS actor, e.created_at AS created_at "
            f"FROM {table('project_events')} e JOIN {table('memory_records')} m ON m.memory_id = e.subject_ref AND m.project_id = e.project_id "
            "WHERE e.tenant_id = ? AND e.project_id = ? AND e.event_type = 'COMMENT' ORDER BY e.sequence DESC", (tenant_id, project_id)).fetchall()]
    facts = [(row, decode_json(row["payload"], {})) for row in rows]
    return [WithdrawnFigure(memory_id=row["memory_id"], body=decode_json(row["body"], {}), reason=fact["reason"], withdrawn_by=row["actor"],
                            withdrawn_at=str(row["created_at"])) for row, fact in facts if fact.get("kind") == FIGURE_WITHDRAWN]


__all__ = ["FIGURE_WITHDRAWN", "withdraw_figure", "withdrawn_figures"]
