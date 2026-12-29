"""Finished work linked to the brief that asked for it (UALO A01).

A person says which stored file answers a saved brief. Nothing is matched by guesswork: the project may hold older work of
the same kind. The link names the exact version of both, so a later change to either is shown and never assumed to
still answer the brief. Linking approves nothing, releases nothing and changes neither the brief nor the file.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from services.langgraph.agency.actions import broker
from services.langgraph.security.auth import Principal

LinkState = Literal["CURRENT", "NEWER_VERSION", "BRIEF_CHANGED", "OUT_OF_DATE", "MISSING"]
_STALE = {"INVALIDATED", "REVIEW_REQUIRED"}


def work_name(artifact_key: str) -> str:
    return artifact_key.removeprefix("foundry-")


def _state(link: dict[str, Any], item: Optional[Any], brief_version: int) -> LinkState:
    if item is None:
        return "MISSING"
    if _STALE & set(item.blocked_by):
        return "OUT_OF_DATE"
    if item.version != link["version"]:
        return "NEWER_VERSION"
    return "CURRENT" if link["brief_version"] == brief_version else "BRIEF_CHANGED"


def _handed_over_to(records: list[dict[str, Any]], version: int) -> Optional[str]:
    return next((r["recipient"] for r in records if r["version"] == version), None)


def linked_work(links: dict[str, dict[str, Any]], files: dict[str, Any], brief_version: int,
                handed: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Each linked file beside what it is now. ``approval`` and ``deliverable`` are about its current version."""
    rows = []
    for artifact_id, link in links.items():
        item = files.get(artifact_id)
        rows.append({
            "artifact_id": artifact_id, "label": work_name(item.artifact_key) if item else artifact_id, "version": link["version"],
            "current_version": item.version if item else None, "state": _state(link, item, brief_version),
            "approval": item.approval if item else "none", "deliverable": bool(item and item.deliverable),
            "handed_over_to": _handed_over_to(handed.get(artifact_id, []), link["version"]),
            "linked_by": link["actor"], "linked_at": link["at"]})
    return rows


def set_link(principal: Principal, project_id: str, brief_ref: str, *, artifact_id: str, version: int, brief_version: int, linked: bool) -> dict[str, Any]:
    """Link or unlink one file. The versions are the ones the person saw; a change since then is refused."""
    from services.langgraph.persistence.brief_links import current_links, record_link
    from services.langgraph.persistence.tenancy import require_active_client

    from .briefs import list_briefs

    broker.authorize_scope(principal, project_id, write=True)
    require_active_client(project_id)
    brief = _readable_brief(list_briefs(principal, project_id), brief_ref)
    link = current_links(principal.tenant_id, project_id).get(brief_ref, {}).get(artifact_id)
    if linked:
        _require_answer(brief, project_id, artifact_id, version, brief_version)
    same = link is not None and (link["version"], link["brief_version"]) == (version, brief_version)
    if (linked and not same) or (not linked and link is not None):
        record_link(tenant_id=principal.tenant_id, project_id=project_id, brief_ref=brief_ref, actor=principal.user_id, artifact_id=artifact_id,
                    version=version, brief_version=brief_version, linked=linked)
    return _readable_brief(list_briefs(principal, project_id), brief_ref)


def _readable_brief(briefs: list[dict[str, Any]], brief_ref: str) -> dict[str, Any]:
    brief = next((b for b in briefs if b["artifact_id"] == brief_ref), None)
    if brief is None:
        raise LookupError("no saved brief with this id in this project")
    if brief["handoff"] is None:
        raise ValueError("the stored brief is missing or changed; save it again first")
    return brief


def _require_answer(brief: dict[str, Any], project_id: str, artifact_id: str, version: int, brief_version: int) -> None:
    """The file is this project's, of the kind the brief asks for, up to date, and both are what the person saw."""
    from services.langgraph.agency.intake.contracts import HandoffFamily
    from services.langgraph.agency.intake.handoff import HANDOFFS
    from services.langgraph.persistence.actions import ActionConflict
    from services.langgraph.persistence.workspace_projection import described_files

    item = next((f for _, f in described_files(project_id) if f.artifact_id == artifact_id), None)
    if item is None:
        raise LookupError("no file with this id in this project")
    spec = HANDOFFS[HandoffFamily(brief["handoff"]["family"])]
    if not is_output(spec.output_types, item):
        raise ValueError(f"this file is not the kind of work a {spec.title.lower()} brief asks for")
    if (item.version, brief["version"]) != (version, brief_version):
        raise ActionConflict("the file or the brief changed since you opened this page; reload it and look again before linking")
    if _STALE & set(item.blocked_by):
        raise ActionConflict("something this file was made from has changed; make a current version before linking it")


def is_output(output_types: tuple[str, ...], item: Any) -> bool:
    return item.artifact_type in output_types or (item.subtype or "").startswith(output_types)


__all__ = ["LinkState", "is_output", "linked_work", "set_link", "work_name"]
