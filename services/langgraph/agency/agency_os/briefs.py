"""Briefs for work another part of the agency produces: saved to the project, then resumed there.

``save`` stores the normalized brief as one Project OS artifact and opens its
research questions.
``list_briefs`` reads the stored bytes back and shows them beside the
project's current state, so a brief resumes from native state, not from a
stored status.

It never generates the work, opens an approval or visits a web address. It
also takes no framework decision: a plan's engagement type and scope are fixed
once it exists, so a person starts the plan, and a person confirms the proposed
applicability through ``/agency-framework/plans/{id}/applicability``.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from services.langgraph.agency.actions import broker
from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.intake.contracts import CompiledIntent, HandoffFamily
from services.langgraph.agency.intake.handoff import HANDOFFS, BriefDetails, HandoffSpec, also_requested, normalize
from services.langgraph.agency.intake.research import intake_research_questions, open_research_questions
from services.langgraph.security.auth import Principal

from .brief_work import is_output, linked_work, work_name

SCHEMA = "amc-intake-brief/v1"
ARTIFACT_TYPE, SUBTYPE = "knowledge_capsule", "intake_brief"
_SOURCE_TYPES = frozenset({"brand_core", "brand_platform", "positioning_statement", "identity_guidelines", "brand_guidelines_doc"})
_MAX_REFS = 20
_CONFLICT = ("this brief was saved with other details ({at}), so yours were not saved. "
             "Choose Edit details under Saved briefs to start from the saved ones")
_FIELD_NAMES = {"business_name": "business name", "url": "current web address", "description": "what the business does"}


def preview(principal: Principal, project_id: str, intent: CompiledIntent, details: BriefDetails) -> dict[str, Any]:
    """The handoff this brief would open. Reads only."""
    return _view(_document(intent, details), _ProjectState(principal, project_id))


def save(principal: Principal, project_id: str, *, brief: str, details: BriefDetails, expected_version: int = 0) -> dict[str, Any]:
    """Store the brief. ``expected_version`` is the saved version the details were based on (0: none was seen)."""
    from services.langgraph.persistence.runs import request_work

    broker.authorize_scope(principal, project_id, write=True)
    with request_work(tenant_id=principal.tenant_id, project_id=project_id, actor=principal.user_id, kind="agency_brief"):
        return _save(principal, project_id, brief=brief, details=details, expected_version=expected_version)


def _save(principal: Principal, project_id: str, *, brief: str, details: BriefDetails, expected_version: int) -> dict[str, Any]:
    from services.langgraph.agency.foundry.studio import store
    from services.langgraph.agency.intake.intent import compile_intent
    from services.langgraph.persistence.actions import ActionConflict
    from services.langgraph.persistence.agency_kernel import StaleArtifactVersionError
    from services.langgraph.api.routes._project_common import storage_adapter

    intent = compile_intent(brief)
    _require_handoff(principal, project_id, intent)
    document = _document(intent, details)
    data = json.dumps(document, indent=2, sort_keys=True).encode()
    name = f"intake-{_brief_id(document)}.json"
    seen_hash = _require_seen(project_id, name, data, expected_version)
    open_research_questions(tenant_id=principal.tenant_id, project_id=project_id, actor=principal.user_id, intent=intent)
    try:
        head = store(principal, project_id, name, data, mime="application/json", artifact_type=ARTIFACT_TYPE, subtype=SUBTYPE,
                     adapter=storage_adapter(), expect_head_hash=seen_hash, v2={"provenance_ref": f"intake:{intent.request_hash}"})
    except StaleArtifactVersionError as exc:  # someone saved between the check and the write
        raise ActionConflict(_CONFLICT.format(at="just now")) from exc
    return _record(document, head["artifact_id"], head["version"], _ProjectState(principal, project_id))


def list_briefs(principal: Principal, project_id: str) -> list[dict[str, Any]]:
    broker.authorize_scope(principal, project_id, write=False)
    state = _ProjectState(principal, project_id)
    return [_read(meta, state) for meta in state.artifacts if meta.subtype == SUBTYPE]


def _require_seen(project_id: str, name: str, data: bytes, expected_version: int) -> Optional[str]:
    """Refuse to replace details the person never saw. Returns the head's hash, so the write can check it again."""
    from services.langgraph.persistence.actions import ActionConflict
    from services.langgraph.persistence.agency_kernel import get_artifact
    from services.langgraph.persistence.projects import project_artifact_id

    head = get_artifact(project_artifact_id(project_id, f"foundry-{name}"))
    if head is None:
        return None
    version, content_hash = int(head["version"]), head["content_hash"]
    unchanged = content_hash == hashlib.sha256(data).hexdigest()
    # Unreadable details can't be shown to anyone, so saving again is the only way forward.
    if version != expected_version and not unchanged and _stored(head["artifact_id"]) is not None:
        raise ActionConflict(_CONFLICT.format(at=f"version {version}"))
    return content_hash


def _stored(artifact_id: str) -> Optional[tuple[dict[str, Any], int]]:
    """The stored brief and its version, or None when its bytes are missing or are not the ones recorded."""
    from services.langgraph.agency.foundry.studio import observe
    from services.langgraph.agency.project_os.storage import StorageIntegrityError
    from services.langgraph.api.routes._project_common import storage_adapter

    try:
        data, head = observe(artifact_id, storage_adapter())
    except (StorageIntegrityError, FileNotFoundError):
        return None
    return json.loads(data), int(head["version"])


def _require_handoff(principal: Principal, project_id: str, intent: CompiledIntent) -> None:
    from services.langgraph.agency.intake.resolver import resolve_project

    if intent.handoff is None:
        raise ValueError("this brief does not ask for a website, a campaign, a brand strategy, an automation or research; preview it as a mission")
    resolution = resolve_project(principal, intent, active_project_id=project_id)
    if resolution.status != "BOUND" or resolution.project_id != project_id:
        raise ValueError(f"PROJECT_{resolution.status}: the brief names another project")


# --------------------------------------------------------------------------- the stored document


def _document(intent: CompiledIntent, details: BriefDetails) -> dict[str, Any]:
    assert intent.handoff is not None  # callers check; a document without a family has no owner
    spec = HANDOFFS[intent.handoff]
    return {
        "schema": SCHEMA, "family": intent.handoff.value, "request": intent.raw_request, "request_hash": intent.request_hash,
        "brief": normalize(details), "also_requested": also_requested(intent.raw_request, intent.handoff),
        "external_effects_mentioned": [e.value for e in intent.side_effects],
        "research_questions": [{"question_id": q.question_id, "area": q.area.value, "text": q.text}
                               for q in intake_research_questions(intent)],
        "framework_proposal": {mid: {"proposal": p, "reason": r} for mid, (p, r) in spec.modules.items()},
    }


def _brief_id(document: dict[str, Any]) -> str:
    """One id per request text, so changed details become a new version of the same brief."""
    return "brief-" + canonical_hash({"request_hash": document["request_hash"]})[:24]


def _read(meta: Any, state: "_ProjectState") -> dict[str, Any]:
    stored = _stored(meta.artifact_id)
    if stored is None:
        return {"brief_id": None, "artifact_id": meta.artifact_id, "version": meta.version, "status": "UNREADABLE",
                "request": None, "also_requested": [], "framework_plan_id": state.plan_id, "handoff": None, "work": state.work_for(meta.artifact_id, meta.version)}
    document, version = stored
    return _record(document, meta.artifact_id, version, state)


def _record(document: dict[str, Any], artifact_id: str, version: int, state: "_ProjectState") -> dict[str, Any]:
    return {"brief_id": _brief_id(document), "artifact_id": artifact_id, "version": version, "status": "SAVED",
            "request": document["request"], "also_requested": document["also_requested"],
            "framework_plan_id": state.plan_id, "handoff": _view(document, state),
            "work": state.work_for(artifact_id, version)}


# --------------------------------------------------------------------------- the project's current state


class _ProjectState:
    """What the project holds now, read once per request."""

    def __init__(self, principal: Principal, project_id: str) -> None:
        from services.langgraph.agency.operating_framework.catalog import load_catalog
        from services.langgraph.agency.operating_framework.service import plans_for
        from services.langgraph.agency.vnexus import service as vnexus
        from services.langgraph.persistence.brief_links import current_links
        from services.langgraph.persistence.handovers import current_handovers
        from services.langgraph.persistence.operating_framework import list_tasks
        from services.langgraph.persistence.project_knowledge import list_knowledge
        from services.langgraph.persistence.project_research import research_status
        from services.langgraph.persistence.projects import list_project_artifacts
        from services.langgraph.persistence.workspace_projection import described_files

        scope = {"tenant_id": principal.tenant_id, "project_id": project_id}
        self.artifacts = list_project_artifacts(project_id, limit=1000)
        self.knowledge = list_knowledge(**scope)
        self.brands = [b for b in vnexus.list_brands(principal) if b["owner_project_id"] == project_id]
        self.questions = {q["question_id"]: q["status"] for q in research_status(**scope)["questions"]}
        self.catalog = load_catalog()
        self.plan_id = _current_plan(plans_for(principal, project_id), self.catalog.catalog_version)
        self.tasks = list_tasks(self.plan_id) if self.plan_id else []
        self.links = current_links(**scope)
        linked = any(self.links.values())
        self.files = {item.artifact_id: item for _, item in described_files(project_id)} if linked else {}
        self.handed = current_handovers(**scope) if linked else {}

    def work_for(self, brief_ref: str, brief_version: int) -> list[dict[str, Any]]:
        return linked_work(self.links.get(brief_ref, {}), self.files, brief_version, self.handed)


def _current_plan(plans: list[dict], catalog_version: str) -> Optional[str]:
    return next((p["plan_id"] for p in plans if p["catalog_version"] == catalog_version), None)


def _view(document: dict[str, Any], state: _ProjectState) -> dict[str, Any]:
    spec = HANDOFFS[HandoffFamily(document["family"])]
    return {
        "family": document["family"], "title": spec.title,
        "owner": {"section": spec.section, "href": spec.href, "label": spec.owner_label, "next_step": spec.next_step},
        "brief": document["brief"],
        "prerequisites": [_approved_brand(state)] if spec.needs_approved_brand else [],
        "research_questions": [{**q, "status": state.questions.get(q["question_id"], "NOT_OPENED")}
                               for q in document["research_questions"]],
        "framework": _framework_rows(document["framework_proposal"], state),
        "sources": _sources(state), "existing_work": _existing_work(spec, state), "unresolved": _unresolved(document),
    }


def _approved_brand(state: _ProjectState) -> dict[str, Any]:
    from services.langgraph.agency.vnexus.genome import Scope
    from services.langgraph.persistence.vnexus import approved_version

    approved = [b["display_name"] for b in state.brands if approved_version(b["brand_id"], Scope.BRAND.value, b["brand_id"])]
    if approved:
        detail = f"Approved brand: {', '.join(approved)}"
    elif state.brands:
        detail = "This project has a brand, but no version of it is approved yet."
    else:
        detail = "This project has no brand yet. Create and approve one in VNEXUS Studio."
    return {"id": "APPROVED_BRAND", "met": bool(approved), "detail": detail}


def _framework_rows(proposal: dict[str, dict[str, str]], state: _ProjectState) -> list[dict[str, Any]]:
    names = {m.module_id: m.title for m in state.catalog.modules}
    rows = []
    for module_id, proposed in sorted(proposal.items(), key=lambda kv: (kv[1]["proposal"] != "REQUIRED", kv[0])):
        total = sum(1 for t in state.catalog.tasks if t.module_id == module_id)
        undecided = sum(1 for t in state.tasks if t["module_id"] == module_id and t["applicability"] == "UNASSESSED")
        rows.append({"module_id": module_id, "title": names[module_id], **proposed, "tasks": total,
                     "undecided": undecided if state.plan_id else total})
    return rows


def _sources(state: _ProjectState) -> list[dict[str, str]]:
    """What the project already holds that this work can draw on. An inventory, not a judgement of quality."""
    brands = [{"kind": "BRAND", "ref": b["brand_id"], "label": b["display_name"]} for b in state.brands]
    artifacts = [{"kind": "ARTIFACT", "ref": a.artifact_id, "label": f"{a.artifact_key} v{a.version}"} for a in state.artifacts
                 if a.artifact_type in _SOURCE_TYPES or (a.subtype or "").startswith("upload")]
    knowledge = [{"kind": "KNOWLEDGE", "ref": k.item_id, "label": k.source_uri} for k in state.knowledge]
    return [*brands, *artifacts[:_MAX_REFS], *knowledge[:_MAX_REFS]]


def _existing_work(spec: HandoffSpec, state: _ProjectState) -> list[dict[str, Any]]:
    """The owner's outputs already in the project. They may predate this brief."""
    return [{"artifact_id": a.artifact_id, "artifact_type": a.artifact_type, "label": work_name(a.artifact_key), "version": a.version,
             "status": a.status} for a in state.artifacts
            if is_output(spec.output_types, a)][:_MAX_REFS]


def _unresolved(document: dict[str, Any]) -> list[str]:
    missing = [f"Not stated: {_FIELD_NAMES.get(name, name)}" for name in document["brief"]["not_stated"]]
    other = [f"Also asked for: {name.replace('_', ' ').lower()}. It needs its own brief." for name in document["also_requested"]]
    effects = [f"{name}: mentioned in the brief, not authorized by it. It needs its own approval."
               for name in document["external_effects_mentioned"]]
    return [*missing, *other, *effects]


__all__ = ["SCHEMA", "SUBTYPE", "list_briefs", "preview", "save"]
