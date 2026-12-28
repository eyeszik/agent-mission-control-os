"""Which exact file versions a person says were handed to somebody outside the project.

Like a brief link, a handover is a fact in the project's append-only event log, and so is taking the record back. There
is no second store. Recording one sends nothing: the person handed the file over themselves.
"""

from __future__ import annotations

from typing import Any

from services.langgraph.agency.project_os.vocabulary import ActivityType
from services.langgraph.persistence.database import decode_json, normalize_record, table, transaction
from services.langgraph.persistence.projects import append_project_event

HANDED_OVER, TAKEN_BACK = "delivery.handed_over", "delivery.handover_taken_back"


def current_handovers(tenant_id: str, project_id: str) -> dict[str, list[dict[str, Any]]]:
    """Artifact id -> its handover records that still stand, newest first."""
    with transaction() as db:
        rows = [normalize_record(r) for r in db.execute(
            f"SELECT event_id, payload, actor, created_at FROM {table('project_events')} "
            "WHERE tenant_id = ? AND project_id = ? AND event_type = 'COMMENT' ORDER BY sequence", (tenant_id, project_id)).fetchall()]
    standing: dict[str, dict[str, Any]] = {}
    for row in rows:
        fact = decode_json(row["payload"], {})
        if fact.get("kind") == HANDED_OVER:
            standing[row["event_id"]] = {**fact, "handover_id": row["event_id"], "actor": row["actor"], "at": str(row["created_at"])}
        elif fact.get("kind") == TAKEN_BACK:
            standing.pop(fact["handover_id"], None)
    found: dict[str, list[dict[str, Any]]] = {}
    for record in reversed(list(standing.values())):
        found.setdefault(record["artifact_id"], []).append(record)
    return found


def record_handover(*, tenant_id: str, project_id: str, actor: str, facts: dict[str, Any]) -> str:
    event = append_project_event(tenant_id=tenant_id, project_id=project_id, event_type=ActivityType.COMMENT, actor=actor,
                                 subject_ref=facts["artifact_id"], payload={**facts, "kind": HANDED_OVER})
    return event.event_id


def record_taken_back(*, tenant_id: str, project_id: str, actor: str, record: dict[str, Any]) -> None:
    append_project_event(tenant_id=tenant_id, project_id=project_id, event_type=ActivityType.COMMENT, actor=actor, subject_ref=record["artifact_id"],
                         payload={"kind": TAKEN_BACK, "handover_id": record["handover_id"], "artifact_id": record["artifact_id"],
                                  "version": record["version"], "recipient": record["recipient"]})


__all__ = ["HANDED_OVER", "TAKEN_BACK", "current_handovers", "record_handover", "record_taken_back"]
