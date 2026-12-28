"""Which finished work a person linked to which saved brief.

A link is two facts in the project's append-only event log: linked, then perhaps unlinked. There is no second store, and
who linked what, and when, is never overwritten. A link names exact versions; it grants no approval and no release.
"""

from __future__ import annotations

from typing import Any

from services.langgraph.agency.project_os.vocabulary import ActivityType
from services.langgraph.persistence.database import decode_json, normalize_record, table, transaction
from services.langgraph.persistence.projects import append_project_event

LINKED, UNLINKED = "brief.work_linked", "brief.work_unlinked"


def current_links(tenant_id: str, project_id: str) -> dict[str, dict[str, dict[str, Any]]]:
    """Brief artifact id -> work artifact id -> the newest link between them that was not taken back."""
    with transaction() as db:
        rows = [normalize_record(r) for r in db.execute(
            f"SELECT e.subject_ref AS brief_ref, e.payload AS payload, e.actor AS actor, e.created_at AS created_at FROM {table('project_events')} e "
            f"JOIN {table('agency_artifacts')} a ON a.artifact_id = e.subject_ref WHERE e.tenant_id = ? AND e.project_id = ? AND a.project_id = ? "
            "AND a.subtype = 'intake_brief' AND e.event_type = 'COMMENT' ORDER BY e.sequence", (tenant_id, project_id, project_id)).fetchall()]
    links: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        fact = decode_json(row["payload"], {})
        work = links.setdefault(row["brief_ref"], {})
        if fact.get("kind") == LINKED:
            work[fact["artifact_id"]] = {**fact, "actor": row["actor"], "at": str(row["created_at"])}
        elif fact.get("kind") == UNLINKED:
            work.pop(fact["artifact_id"], None)
    return links


def record_link(*, tenant_id: str, project_id: str, brief_ref: str, actor: str, artifact_id: str, version: int, brief_version: int, linked: bool) -> None:
    append_project_event(tenant_id=tenant_id, project_id=project_id, event_type=ActivityType.COMMENT, actor=actor, subject_ref=brief_ref,
                         payload={"kind": LINKED if linked else UNLINKED, "artifact_id": artifact_id, "version": version, "brief_version": brief_version})


__all__ = ["LINKED", "UNLINKED", "current_links", "record_link"]
