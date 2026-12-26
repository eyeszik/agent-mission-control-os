"""Implementation recipes: a way of doing a framework task, kept with the run that proved it (section 15, AC32, AC33).

A recipe is saved only from a task whose stored report came from a real execution and was verified by a second
person. It is an ordinary project artifact that depends on that report, so a changed report marks it out of date and
a project package carries it like any other file. What the server knows (method, inputs, proof) is written by the
server; a person adds what it cannot know (the problem, when to use it, what went wrong).

A recipe is advice with evidence, never authority. It is checked again each time it is used: running with one goes
through the same ``execute`` as running without, and the new result needs its own second-person verification. A recipe
from a package is that project's statement; nothing here has proven it until a run here is verified and saved.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from pydantic import ValidationError

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.project_os.knowledge import DEFAULT_FRESHNESS_DAYS
from services.langgraph.agency.project_os.projection import IMPORTED, import_notes, suspected_secret
from services.langgraph.security.auth import Principal

from .contracts import (
    FrameworkError,
    RecipeDocument,
    RecipeInput,
    RecipeMethod,
    RecipeNotes,
    RecipeProof,
    RecipeTask,
    SaveRecipeRequest,
    TaskState,
    parse_artifact_ref,
)
from .refs import read_artifact_bytes

ARTIFACT_TYPE, SUBTYPE = "knowledge_capsule", "implementation_recipe"
IMPORTED_SUBTYPE = f"{IMPORTED}{SUBTYPE}"
_MIME = "application/json"
_PROVEN_STATES = frozenset({TaskState.VERIFIED.value, TaskState.APPROVED.value})
_OUT_OF_DATE = frozenset({"invalidated", "review_required", "archived"})
# Mirrored in apps/web/lib/framework/recipes.ts; a test keeps the two the same.
PROBLEMS: dict[str, str] = {
    "UNREADABLE": "the recipe file can't be read",
    "FILE_CHANGED": "the recipe file was changed after it was brought in",
    "OUT_OF_DATE": "the report it rests on has changed, or it was archived",
    "PROOF_CHANGED": "the run that proved it is no longer verified, or no longer says the same",
    "METHOD_CHANGED": "the check it uses works differently now",
    "TOO_OLD": f"its proof is more than {DEFAULT_FRESHNESS_DAYS} days old",
    "NOT_SHARED": "it may only be used in the project it came from",
    "SENDER_WARNING": "the project it came from had marked it rejected, archived or out of date",
}


# --------------------------------------------------------------------------- what the server knows


def _method(task_id: str) -> RecipeMethod:
    """The qualified method as it is today. Any change to its scope, validators or code is another method."""
    from services.langgraph.agency.execution_fabric.skills import FABRIC_SKILLS

    from . import execution, service

    definition = service._catalog().task(task_id)
    method = execution._method_for(definition.module_id, task_id)
    skill = FABRIC_SKILLS[method.skill_id].skill
    source = Path(inspect.getfile(inspect.unwrap(skill.handler))).read_bytes()
    facts = {"skill": method.skill_id, "role": execution.binding(definition.module_id).n3_role, "scope": method.scope,
             "single_input": method.single_input, "validators": sorted(skill.validator_ids)}
    return RecipeMethod(**facts, fingerprint=canonical_hash({**facts, "code": hashlib.sha256(source).hexdigest()}))


def _proving_run(plan: dict, task: dict) -> dict[str, Any]:
    """The receipt of the run whose report the task still carries."""
    from services.langgraph.persistence.operating_framework import framework_events

    for event in framework_events(plan["project_id"], plan["plan_id"], task_id=task["task_id"], limit=1000):  # newest first
        receipt = event["payload"]
        if receipt.get("kind") == "agency_framework.executed" and receipt.get("output_ref") in task["artifact_refs"]:
            return receipt
    raise FrameworkError("NOT_EXECUTED", "A recipe needs a report made by running the task's local check here", 409)


def input_facts(refs: list[str]) -> list[RecipeInput]:
    from services.langgraph.persistence.agency_kernel import get_artifact

    heads = [get_artifact(parse_artifact_ref(ref)[0]) or {} for ref in refs]
    return sorted((RecipeInput(artifact_type=str(h.get("artifact_type") or "unknown"),
                               mime_type=((h.get("metadata") or {}).get("v2") or {}).get("mime_type")) for h in heads),
                  key=lambda i: (i.artifact_type, i.mime_type or ""))


def _require_proven(plan: dict, task: dict) -> None:
    from . import service

    verification = task.get("verification") or {}
    if task["state"] not in _PROVEN_STATES or verification.get("result") != "PASSED":
        raise FrameworkError("NOT_VERIFIED", "Only work a second person has verified can become a recipe", 409)
    checks = service._checks(plan, task)
    if any(not c["ok"] for c in checks) or service.task_proof_hash(plan, task, checks) != verification.get("proof_hash"):
        raise FrameworkError("VERIFICATION_STALE", "The task's files changed since it was verified; verify it again first", 409)


def _document(plan: dict, task: dict, notes: RecipeNotes) -> RecipeDocument:
    """Built from the live task every time, so a stored recipe can be compared with what is true now."""
    from . import service

    _require_proven(plan, task)
    run, definition = _proving_run(plan, task), service._catalog().task(task["task_id"])
    return RecipeDocument(
        notes=notes, method=_method(task["task_id"]), inputs=input_facts(run["inputs"]), report_passed=run["report_passed"],
        task=RecipeTask(task_id=task["task_id"], module_id=definition.module_id, title=definition.title,
                        acceptance=definition.acceptance, catalog_version=plan["catalog_version"]),
        proof=RecipeProof(project_id=plan["project_id"], plan_id=plan["plan_id"], proof_hash=task["verification"]["proof_hash"],
                          report_ref=run["output_ref"], report_hash=run["content_hash"], verified_at=task["verification"]["at"]))


# --------------------------------------------------------------------------- saving


def _name(document: RecipeDocument) -> str:
    """One recipe per report: saving again after a new verified run is a new version of the same recipe."""
    parts = [document.proof.plan_id, document.task.task_id, document.method.skill, parse_artifact_ref(document.proof.report_ref)[0]]
    return f"recipe-{hashlib.sha256('|'.join(parts).encode()).hexdigest()[:24]}"


def save(principal: Principal, plan_id: str, task_id: str, req: SaveRecipeRequest) -> dict[str, Any]:
    from services.langgraph.agency.foundry.studio import store

    from . import service

    if principal.role.strip().lower() == "viewer":
        raise FrameworkError("EDITOR_ROLE_REQUIRED", "A viewer cannot save a recipe", 403)
    plan = service._plan_for(principal, plan_id)
    task = service._task_for(plan, task_id)
    if task["version"] != req.expected_version:
        raise FrameworkError("STALE_VERSION", f"{task_id} is at version {task['version']}, not {req.expected_version}", 409,
                             {"task_id": task_id, "expected": req.expected_version, "actual": task["version"]})
    document, adapter = _document(plan, task, req.notes), service._adapter()
    data = json.dumps(document.model_dump(mode="json", by_alias=True), indent=2, sort_keys=True, ensure_ascii=False).encode() + b"\n"
    if suspected_secret(data, _MIME):
        raise FrameworkError("SECRET_SUSPECTED", "This text looks like it contains a password or key; take it out first", 422)
    head = store(principal, plan["project_id"], _name(document), data, mime=_MIME, artifact_type=ARTIFACT_TYPE, subtype=SUBTYPE,
                 adapter=adapter, depends_on=(parse_artifact_ref(document.proof.report_ref)[0],), refresh_stale=True)
    return _view(plan["tenant_id"], plan["project_id"], head["artifact_id"], adapter)


# --------------------------------------------------------------------------- checking again


def _read(head: dict, adapter: Any) -> Optional[RecipeDocument]:
    data = read_artifact_bytes(head, adapter)
    if data is None or hashlib.sha256(data).hexdigest() != head["content_hash"]:
        return None
    try:
        return RecipeDocument.model_validate_json(data)
    except ValidationError:
        return None  # reported to the person as UNREADABLE


def _still_proven(document: RecipeDocument, tenant_id: str, project_id: str) -> bool:
    """A recipe made here must equal the one its task would give now; that also catches a hand-written file."""
    from services.langgraph.persistence import operating_framework as rows

    plan = rows.get_plan(document.proof.plan_id)
    task = rows.get_task(document.proof.plan_id, document.task.task_id) if plan else None
    if plan is None or task is None or (plan["tenant_id"], plan["project_id"]) != (tenant_id, project_id):
        return False
    try:
        now = _document(plan, task, document.notes)
    except FrameworkError:
        return False  # no longer verified, or its report moved on
    return now.model_copy(update={"method": document.method}) == document  # a changed method is reported by its own name


def _same_method(document: RecipeDocument) -> bool:
    try:
        return _method(document.task.task_id) == document.method
    except (FrameworkError, KeyError):
        return False  # the task or its method no longer exists here


def _too_old(document: RecipeDocument) -> bool:
    now = datetime.now(timezone.utc)
    return not timedelta(minutes=-5) <= now - document.proof.verified_at <= timedelta(days=DEFAULT_FRESHNESS_DAYS)


def _origin_problems(head: dict, document: RecipeDocument) -> list[str]:
    """A recipe from a package: is it the file that arrived, may it be used here, and what did its sender hold against it?"""
    from services.langgraph.persistence.projects import artifact_history

    first = artifact_history(head["project_id"], head["artifact_id"])[0].content_hash
    elsewhere = document.proof.project_id != head["project_id"]
    return [code for code, wrong in (
        ("FILE_CHANGED", head["content_hash"] != first),
        ("NOT_SHARED", elsewhere and document.notes.reuse != "ANY_PROJECT"),
        ("SENDER_WARNING", any(n.startswith(("SENDER_", "EARLIER_")) for n in import_notes(head)))) if wrong]


def _problems(head: dict, document: Optional[RecipeDocument]) -> list[str]:
    if document is None:
        return ["UNREADABLE"]
    found = ["OUT_OF_DATE"] if head["status"] in _OUT_OF_DATE else []
    if head["subtype"] == IMPORTED_SUBTYPE:
        found += _origin_problems(head, document)
    elif not found and not _still_proven(document, head["tenant_id"], head["project_id"]):
        found.append("PROOF_CHANGED")
    found += [] if _same_method(document) else ["METHOD_CHANGED"]
    return found + (["TOO_OLD"] if _too_old(document) else [])


def _describe(head: dict, adapter: Any) -> dict[str, Any]:
    document = _read(head, adapter)
    problems = _problems(head, document)
    return {"ref": f"artifact:{head['artifact_id']}@v{head['version']}", "artifact_id": head["artifact_id"], "version": int(head["version"]),
            "proven_here": head["subtype"] == SUBTYPE and not problems, "from_package": head["subtype"] == IMPORTED_SUBTYPE,
            "usable": not problems, "problems": problems, "recipe": document.model_dump(mode="json", by_alias=True) if document else None}


def _view(tenant_id: str, project_id: str, artifact_id: str, adapter: Any) -> dict[str, Any]:
    from services.langgraph.persistence.agency_kernel import get_artifact

    head = get_artifact(artifact_id)
    if head is None or (head["tenant_id"], head["project_id"]) != (tenant_id, project_id) \
            or head.get("subtype") not in (SUBTYPE, IMPORTED_SUBTYPE):
        raise FrameworkError("RECIPE_NOT_FOUND", "This recipe is not in this project", 404)
    return _describe(head, adapter)


def list_recipes(principal: Principal, project_id: str) -> list[dict[str, Any]]:
    from services.langgraph.persistence.workspace_projection import _heads

    from . import service

    if not principal.can_access_project(project_id):
        raise FrameworkError("PROJECT_NOT_FOUND", "Project not found", 404)
    adapter = service._adapter()
    return [_describe(h, adapter) for h in _heads(project_id)
            if h["tenant_id"] == principal.tenant_id and h.get("subtype") in (SUBTYPE, IMPORTED_SUBTYPE)]


# --------------------------------------------------------------------------- using


def require_usable(plan: dict, task_id: str, ref: str, adapter: Any) -> dict[str, Any]:
    """The recipe a run asked for, checked now. Anything that counts against it stops the run before it starts."""
    artifact_id, version = parse_artifact_ref(ref)
    found = _view(plan["tenant_id"], plan["project_id"], artifact_id, adapter)
    if found["version"] != version:
        raise FrameworkError("RECIPE_CHANGED", f"The recipe is at version {found['version']} now, not {version}", 409)
    if found["problems"]:
        why = "; ".join(PROBLEMS[code] for code in found["problems"])
        raise FrameworkError("RECIPE_NOT_USABLE", f"This recipe can't be used: {why}. Run the check without it", 409,
                             {"problems": found["problems"]})
    if found["recipe"]["task"]["task_id"] != task_id:
        raise FrameworkError("RECIPE_FOR_OTHER_TASK", f"This recipe is for {found['recipe']['task']['task_id']}, not {task_id}", 422)
    return found


def use_record(found: dict[str, Any], inputs: list[str], report_passed: bool) -> dict[str, Any]:
    """What the audit trail keeps: which recipe, whose, and what was different this time."""
    recipe = RecipeDocument.model_validate(found["recipe"])
    here = {"inputs": _summary(input_facts(inputs)), "report_passed": str(report_passed).lower()}
    before = {"inputs": _summary(recipe.inputs), "report_passed": str(recipe.report_passed).lower()}
    return {"ref": found["ref"], "title": recipe.notes.title, "source_project_id": recipe.proof.project_id, "proven_here": found["proven_here"],
            "differences": [{"what": k, "recipe": before[k], "here": here[k]} for k in here if before[k] != here[k]]}


def _summary(inputs: list[RecipeInput]) -> str:
    counted = Counter(i.artifact_type.replace("_", " ") + (f" ({i.mime_type})" if i.mime_type else "") for i in inputs)
    return ", ".join(f"{count} × {kind}" for kind, count in sorted(counted.items()))


__all__ = ["IMPORTED_SUBTYPE", "PROBLEMS", "SUBTYPE", "input_facts", "list_recipes", "require_usable", "save", "use_record"]
