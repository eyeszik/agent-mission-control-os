"""Qualified local execution of a framework task (UALO A04).

A task can be executed when its module's binding is ``LOCAL_AVAILABLE`` and the
task itself has a qualified local method: an execution-fabric skill registered in
the canonical dispatcher, with its own validators, whose check answers that task.
Nothing else runs here:

* a task without a qualified method is refused (``NO_QUALIFIED_METHOD``), even
  when its module's binding says local tooling exists; registration is not
  qualification, and a module's other tasks are not answered by the same check;
* the N3 role bound to the module must hold the skill's capability, checked by
  ``dispatch_skill`` before the handler runs;
* inputs are stored artifacts of this project, pinned to their current version
  and read back byte for byte against the recorded hash;
* a failed handler or validator stores nothing and changes no task;
* the report is written through ``foundry.studio.store`` with ``depends_on`` its
  inputs, read back, and attached to the task as an artifact ref. The task stays
  ACTIVE: review, the second-person ``/verify`` and approval are unchanged.

A report whose own verdict is ``passed: false`` is still a real execution and is
attached; the verdict is evidence for the verifier, not a pass or a fail of the
task. No external effect is possible: every method is a pure local check.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from services.langgraph.security.auth import Principal

from .bindings import binding
from .contracts import EvidenceOrigin, ExecuteRequest, FrameworkError, TaskState, parse_artifact_ref
from .refs import read_artifact_bytes, resolve_ref

MAX_INPUT_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
_WRITE_ROLES_DENIED = frozenset({"viewer"})
ROBOTS_TXT = "robots.txt"


@dataclass(frozen=True)
class LocalMethod:
    skill_id: str
    single_input: bool
    scope: str
    reads_robots_txt: bool = False

    def payload(self, pages: dict[str, str]) -> dict[str, Any]:
        if self.single_input:
            return {"inputs": {"html": next(iter(pages.values()))}}
        if not self.reads_robots_txt:
            return {"inputs": {"pages": pages}}
        robots = {p: t for p, t in pages.items() if p.rsplit("/", 1)[-1].lower() == ROBOTS_TXT}
        if len(robots) > 1:
            raise FrameworkError("ONE_ROBOTS_TXT", "at most one robots.txt input is read", 422, {"inputs": sorted(robots)})
        html = {p: t for p, t in pages.items() if p not in robots}
        return {"inputs": {"pages": html, **({"robots_txt": next(iter(robots.values()))} if robots else {})}}


# Task -> qualified local method, only where the check answers the task itself.
# A module-wide mapping would run an accessibility audit for a jurisdiction task.
LOCAL_METHODS: dict[str, LocalMethod] = {
    "AGM-11-001": LocalMethod(
        "seo_indexability_audit", single_input=False, reads_robots_txt=True,
        scope="robots meta noindex/nofollow, a supplied robots.txt (an input whose artifact key is robots.txt), "
              "canonicals pointing away and pages no other supplied page links to; not HTTP status, X-Robots-Tag "
              "headers, the live robots.txt or actual index coverage (NOT_MEASURED)"),
    "AGM-11-002": LocalMethod(
        "seo_canonical_inventory", single_input=False,
        scope="each page's canonical, missing or conflicting canonicals, and titles, descriptions, h1s or visible text "
              "duplicated across the supplied pages; not HTTP redirects, URL variants, hreflang or canonical hosts"),
    "AGM-11-004": LocalMethod(
        "seo_audit", single_input=False,
        scope="titles, meta descriptions, a single h1, canonical, lang, viewport, image alt and internal links "
              "within the supplied pages; not content quality, rankings or search demand"),
    "AGM-11-005": LocalMethod(
        "uiux_dom_audit", single_input=True,
        scope="static-DOM mobile usability: responsive viewport, target size and fixed-width reflow, with contrast, "
              "lang and alt; not Core Web Vitals, field data, HTTPS, interstitials or a rendered layout"),
    "AGM-11-006": LocalMethod(
        "structured_data_audit", single_input=False,
        scope="JSON-LD that does not parse, lacks @type or a schema.org context, and checked values (name, headline, "
              "description, price, rating, telephone, address) absent from the visible page text; not microdata/RDFa, "
              "per-type required properties or rich-result eligibility"),
    "AGM-11-010": LocalMethod(
        "uiux_dom_audit", single_input=True,
        scope="static-DOM accessibility: image alt text, lang, contrast, viewport, target size and reflow; "
              "not video discoverability and not assistive-technology testing"),
}


def _method_for(module_id: str, task_id: str) -> LocalMethod:
    bound = binding(module_id)
    if bound.capability != "LOCAL_AVAILABLE":
        raise FrameworkError("NOT_LOCALLY_EXECUTABLE", f"{module_id} is {bound.capability}; nothing runs it here", 422,
                             {"module_id": module_id, "capability": bound.capability})
    method = LOCAL_METHODS.get(task_id)
    if method is None:
        raise FrameworkError("NO_QUALIFIED_METHOD", f"{task_id} has no qualified local method", 422,
                             {"task_id": task_id, "qualified_tasks": sorted(LOCAL_METHODS)})
    return method


def _read_input(ref: str, plan: dict, adapter: Any) -> tuple[str, str, str]:
    """(path, html, origin) of one pinned, read-back input artifact."""
    from services.langgraph.persistence.agency_kernel import get_artifact

    check = resolve_ref(ref, tenant_id=plan["tenant_id"], project_id=plan["project_id"], adapter=adapter)
    if not check["ok"]:
        raise FrameworkError("INPUT_REJECTED", f"{ref} is not a current, readable artifact here", 422, {"checks": [check]})
    record = get_artifact(parse_artifact_ref(ref)[0])
    data = read_artifact_bytes(record, adapter) if record is not None else None
    if data is None or hashlib.sha256(data).hexdigest() != check["content_hash"]:
        raise FrameworkError("INPUT_REJECTED", f"{ref} changed while it was read", 409, {"ref": ref})
    if len(data) > MAX_INPUT_BYTES:
        raise FrameworkError("INPUT_TOO_LARGE", f"{ref} exceeds {MAX_INPUT_BYTES} bytes", 413, {"ref": ref})
    try:
        html = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FrameworkError("INPUT_NOT_TEXT", f"{ref} is not UTF-8 text", 422, {"ref": ref}) from exc
    key = (record.get("metadata") or {}).get("artifact_key") or record["artifact_id"]
    return "/" + str(key), html, check["origin"]


def _read_inputs(refs: list[str], plan: dict, adapter: Any, method: LocalMethod) -> tuple[dict[str, str], bool]:
    if method.single_input and len(refs) != 1:
        raise FrameworkError("ONE_INPUT_REQUIRED", f"{method.skill_id} audits exactly one page", 422, {"inputs": len(refs)})
    pages: dict[str, str] = {}
    synthetic = False
    for ref in refs:
        path, html, origin = _read_input(ref, plan, adapter)
        pages[path] = html
        synthetic = synthetic or origin == EvidenceOrigin.SYNTHETIC.value
    if sum(len(h.encode("utf-8")) for h in pages.values()) > MAX_TOTAL_BYTES:
        raise FrameworkError("INPUT_TOO_LARGE", f"inputs exceed {MAX_TOTAL_BYTES} bytes together", 413)
    return pages, synthetic


def _run(role_id: str, method: LocalMethod, pages: dict[str, str]) -> tuple[dict, list[dict]]:
    """Dispatch the skill under the module's N3 role and run its validators; raise on any failure."""
    from services.langgraph.agency.execution_fabric.skills import FABRIC_SKILLS, VALIDATORS
    from services.langgraph.agency.skills.dispatcher import SkillDispatchError, dispatch_skill

    payload = method.payload(pages)
    try:
        outcome = dispatch_skill(role_id, method.skill_id, payload)
    except SkillDispatchError as exc:
        raise FrameworkError("ROLE_LACKS_CAPABILITY", str(exc), 403, {"role": role_id, "skill": method.skill_id}) from exc
    if not outcome.succeeded or not isinstance(outcome.result, dict):
        raise FrameworkError("EXECUTION_FAILED", f"{method.skill_id} did not complete", 422,
                             {"skill": method.skill_id, "error_class": outcome.error_class})
    spec = FABRIC_SKILLS[method.skill_id]
    verdicts = [VALIDATORS[v](outcome.result, payload) for v in spec.skill.validator_ids]
    checks = [{"validator": v.validator_id, "passed": v.passed, "detail": v.detail} for v in verdicts]
    if not all(v.passed for v in verdicts):
        raise FrameworkError("VALIDATION_FAILED", f"{method.skill_id} output failed its validators", 422, {"validators": checks})
    return outcome.result, checks


def _output_name(plan: dict, task_id: str, skill_id: str, refs: list[str]) -> str:
    """Stable per task, skill and input set, not per input version: a re-run over revised inputs revises the report."""
    ids = sorted(parse_artifact_ref(r)[0] for r in refs)
    digest = hashlib.sha256("|".join([plan["plan_id"], task_id, skill_id, *ids]).encode()).hexdigest()
    return f"afw-{digest[:24]}"


def _store(principal: Principal, plan: dict, task_id: str, method: LocalMethod, refs: list[str], result: dict,
           synthetic: bool, adapter: Any) -> dict:
    from services.langgraph.agency.execution_fabric.skills import FABRIC_SKILLS
    from services.langgraph.agency.foundry.studio import observe, store

    data = result["content"].encode("utf-8")
    meta = {"execution": {"skill": method.skill_id, "plan_id": plan["plan_id"], "task_id": task_id, "inputs": refs},
            **({"synthetic": True} if synthetic else {})}
    head = store(principal, plan["project_id"], _output_name(plan, task_id, method.skill_id, refs), data,
                 mime=result["mime_type"], artifact_type=FABRIC_SKILLS[method.skill_id].produces.value,
                 subtype=result["subtype"], adapter=adapter, depends_on=tuple(parse_artifact_ref(r)[0] for r in refs), v2=meta,
                 refresh_stale=True)  # the same findings over a revised input are a current report again
    stored, _ = observe(head["artifact_id"], adapter)
    if hashlib.sha256(stored).hexdigest() != head["content_hash"] or stored != data:
        raise FrameworkError("READBACK_MISMATCH", "the stored report does not read back as written", 500)
    return head


def execute(principal: Principal, plan_id: str, task_id: str, req: ExecuteRequest) -> dict[str, Any]:
    from . import recipes, service

    if principal.role.strip().lower() in _WRITE_ROLES_DENIED:
        raise FrameworkError("EXECUTOR_ROLE_REQUIRED", "A viewer cannot execute work", 403)
    plan = service._plan_for(principal, plan_id)
    task = service._task_for(plan, task_id)
    if task["state"] != TaskState.ACTIVE.value:
        raise FrameworkError("TASK_NOT_ACTIVE", f"Only an ACTIVE task can be executed (it is {task['state']})", 409)
    if task["version"] != req.expected_version:
        raise FrameworkError("STALE_VERSION", f"{task_id} is at version {task['version']}, not {req.expected_version}", 409,
                             {"task_id": task_id, "expected": req.expected_version, "actual": task["version"]})
    module_id = service._catalog().task(task_id).module_id
    method = _method_for(module_id, task_id)
    adapter = service._adapter()
    recipe = recipes.require_usable(plan, task_id, req.recipe_ref, adapter) if req.recipe_ref else None
    pages, synthetic = _read_inputs(req.input_refs, plan, adapter, method)
    result, checks = _run(binding(module_id).n3_role, method, pages)
    head = _store(principal, plan, task_id, method, req.input_refs, result, synthetic, adapter)
    return _attach(principal, plan, task, req, method, head, result, checks, module_id, recipe)


def _attach(principal: Principal, plan: dict, task: dict, req: ExecuteRequest, method: LocalMethod, head: dict,
            result: dict, checks: list[dict], module_id: str, recipe: dict | None) -> dict[str, Any]:
    from services.langgraph.agency.project_os.vocabulary import ActivityType

    from . import recipes, service

    output_ref = f"artifact:{head['artifact_id']}@v{head['version']}"
    refs = [r for r in task["artifact_refs"] if parse_artifact_ref(r)[0] != head["artifact_id"]] + [output_ref]
    passed = bool(json.loads(result["content"]).get("passed"))
    receipt = {"kind": "agency_framework.executed", "module_id": module_id, "skill": method.skill_id,
               "role": binding(module_id).n3_role, "scope": method.scope, "inputs": req.input_refs, "output_ref": output_ref,
               "content_hash": head["content_hash"], "store_action": head["action"], "validators": checks,
               "report_passed": passed,
               "recipe": recipes.use_record(recipe, req.input_refs, passed) if recipe else None}
    updated = service._update(plan, task, expected_version=req.expected_version, actor=principal.user_id,
                              changes={"artifact_refs": refs}, event=ActivityType.COMMENT, payload=receipt)
    return {"task": updated, "execution": receipt}


def method_view(task_id: str) -> dict[str, Any] | None:
    """What the task's own local check covers, or None when nothing here answers this task."""
    method = LOCAL_METHODS.get(task_id)
    return None if method is None else {"skill": method.skill_id, "scope": method.scope, "single_input": method.single_input}


__all__ = ["LOCAL_METHODS", "LocalMethod", "execute", "method_view"]
