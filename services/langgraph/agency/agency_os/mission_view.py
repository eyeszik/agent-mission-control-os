"""One view of a project's whole mission: what was asked for, allowed, done and checked, side by side (U03, U11).

Read-only. Every fact belongs to an existing owner (files, Operating Framework, governed actions, calendar, Mission
Council, saved briefs, approvals) and is read from it on each request, so this view can't disagree with them for longer
than one refresh. It stores nothing, decides nothing and starts nothing. A fact no owner recorded is NOT_RECORDED,
never assumed; "checked" is only ever a check an owner ran on that exact version.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Literal, Optional

from pydantic import BaseModel, ConfigDict

from services.langgraph.agency.actions import broker
from services.langgraph.agency.actions.vocabulary import STATUS_LABELS
from services.langgraph.persistence.actions import CLIENT_STATUS_CHANGED
from services.langgraph.persistence.brief_links import LINKED, UNLINKED
from services.langgraph.persistence.figure_withdrawal import FIGURE_WITHDRAWN
from services.langgraph.persistence.handovers import HANDED_OVER, TAKEN_BACK
from services.langgraph.security.auth import Principal

CellState = Literal["YES", "NO", "WAITING", "PROBLEM", "NOT_NEEDED", "NOT_RECORDED"]
Decision = Literal["none", "pending", "approved", "rejected"]
Need = Literal["CHECK_OUTCOME", "DECIDE", "FIX", "CONTINUE"]
Kind = Literal["BRIEF", "TASK", "FILE", "ACTION", "POST", "COUNCIL", "LAUNCH", "DECISION"]
Section = Literal["missions", "framework", "deliverables", "approvals", "council", "projects", "clients", "studio", "integrations", "overview", "workspace"]
NEED_ORDER: tuple[Need, ...] = ("CHECK_OUTCOME", "DECIDE", "FIX", "CONTINUE")
MAX_ITEMS, MAX_HISTORY, _READ = 100, 60, 500
_INTAKE_READ = 1000  # list_missions reads this many project events


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Cell(_View):
    state: CellState
    detail: str


class WorkItem(_View):
    kind: Kind
    ref: str
    title: str
    asked: Cell
    allowed: Cell
    done: Cell
    checked: Cell
    needs: Optional[Need]
    next: Optional[str]
    section: Section
    at: str


class NextStep(_View):
    text: str
    subject: Optional[str]
    section: Section


class HistoryEntry(_View):
    at: str
    source: Literal["PROJECT", "ACTION", "APPROVAL"]
    text: str
    subject: Optional[str]
    actor: Optional[str]


class MissionView(_View):
    project_id: str
    display_name: str
    lifecycle_state: str
    next_step: Optional[NextStep]
    counts: dict[Need, int]
    items: list[WorkItem]
    items_total: int
    items_complete: bool
    history: list[HistoryEntry]
    history_complete: bool
    computed_at: str


def _yes(detail: str) -> Cell:
    return Cell(state="YES", detail=detail)


def _no(detail: str) -> Cell:
    return Cell(state="NO", detail=detail)


def _cell(state: CellState, detail: str) -> Cell:
    return Cell(state=state, detail=detail)


def _name(artifact_key: str) -> str:
    """Launched work is stored under a long generated key; the kind of file and a short id are what a person can use."""
    run, _, work = artifact_key.partition("/work:")
    if work:
        return f"{work.replace('_', ' ')} {run.rpartition('-')[2][:6]}"
    return artifact_key.removeprefix("foundry-")


# --------------------------------------------------------------------------- reading the owners once


@dataclass
class _State:
    principal: Principal
    project_id: str
    files: list[Any] = field(default_factory=list)
    file_times: dict[str, str] = field(default_factory=dict)
    approvals: list[dict] = field(default_factory=list)
    checks: dict[str, dict] = field(default_factory=dict)  # version_ref -> the newest verification event
    tasks: list[dict] = field(default_factory=list)
    task_titles: dict[str, str] = field(default_factory=dict)
    used_by: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))  # version_ref -> tasks resting on it
    briefs: list[dict] = field(default_factory=list)
    handed: dict[str, list[dict]] = field(default_factory=dict)  # artifact id -> handover records, newest first

    cut: bool = False  # an owner held more than was read, so the list can't be called complete
    shown: set[Optional[str]] = field(default_factory=set)  # approvals that already have a line

    def decision(self, approval_id: Optional[str]) -> Decision:
        """What was decided, read from the approval itself. Owners apply a decision in a later step, so their own state lags it."""
        from services.langgraph.persistence.approvals import get_approval

        if not approval_id:
            return "none"
        row = next((a for a in self.approvals if a["approval_id"] == approval_id), None) or get_approval(approval_id)
        if row is None or row["status"] not in {"pending", "resolved"}:
            return "none"  # a stale request no longer stands for anything
        return "pending" if row["status"] == "pending" else "approved" if row["decision"] == "approve" else "rejected"


def _load(principal: Principal, project_id: str) -> _State:
    from services.langgraph.persistence import mission_view as reads
    from services.langgraph.persistence.handovers import current_handovers
    from services.langgraph.persistence.workspace_projection import described_files

    from .briefs import list_briefs

    state = _State(principal, project_id)
    for head, item in described_files(project_id):
        state.files.append(item)
        state.file_times[item.artifact_id] = str(head["updated_at"])
    state.approvals = reads.recent_approvals(principal.tenant_id, project_id, _READ)
    for event in reads.verification_events(principal.tenant_id, project_id, _READ):
        state.checks.setdefault(str(event["subject_ref"]), event)
    state.briefs = list_briefs(principal, project_id)
    state.handed = current_handovers(principal.tenant_id, project_id)
    _load_tasks(state)
    return state


def _load_tasks(state: _State) -> None:
    from services.langgraph.agency.operating_framework.catalog import load_catalog
    from services.langgraph.agency.operating_framework.contracts import parse_artifact_ref
    from services.langgraph.agency.operating_framework.service import plans_for
    from services.langgraph.persistence.operating_framework import list_tasks

    catalog = load_catalog()
    plan = next((p for p in plans_for(state.principal, state.project_id) if p["catalog_version"] == catalog.catalog_version), None)
    if plan is None:
        return
    state.task_titles = {t.task_id: t.title for t in catalog.tasks}
    state.tasks = [t for t in list_tasks(plan["plan_id"]) if t["applicability"] == "REQUIRED"]
    for task in state.tasks:
        for ref in task["artifact_refs"]:
            artifact_id, version = parse_artifact_ref(ref)
            state.used_by[f"{artifact_id}:v{version}"].append(task)


# --------------------------------------------------------------------------- one line per piece of work


_APPROVAL_CELLS: dict[str, Cell] = {
    "none": _no("Nobody has been asked to approve this version"),
    "pending": _cell("WAITING", "Waiting for an approver"),
    "approved": _yes("Approved at exactly this version"),
    "rejected": _cell("PROBLEM", "A reviewer rejected this version"),
}


def _file_checked(state: _State, item: Any) -> Cell:
    event = state.checks.get(item.version_ref)
    if event is not None:
        passed = event["event_type"] == "VERIFIED"
        return _yes("The stored file passed its check") if passed else _cell("PROBLEM", "The stored file did not pass its check")
    task = next((t for t in state.used_by.get(item.version_ref, []) if t["state"] in {"VERIFIED", "APPROVED"}), None)
    if task is not None:
        return _yes(f"Checked as part of {task['task_id']}")
    if any(ref.rpartition(":v")[0] == item.artifact_id for ref in state.checks):
        return _no("Another version was checked, not this one")
    return _cell("NOT_RECORDED", "No check of this version is recorded")


def _file_asked(state: _State, item: Any) -> Cell:
    for brief in state.briefs:
        if any(w["artifact_id"] == item.artifact_id and w["version"] == item.version for w in brief["work"]):
            return _yes(f"Linked to the brief: {str(brief['request'] or 'a saved brief')[:120]}")
    tasks = state.used_by.get(item.version_ref)
    if tasks:
        return _yes(f"Used by {tasks[0]['task_id']}")
    if item.version_ref in state.checks:
        return _yes("Made for a brief")
    return _cell("NOT_RECORDED", "No request is linked to this file")


_CHANGED = {"INVALIDATED", "REVIEW_REQUIRED"}


def _file_need(item: Any, checked: Cell) -> tuple[Optional[Need], Optional[str], Section]:
    if _CHANGED & set(item.blocked_by):
        return "FIX", "Something it was made from has changed. Review it, then make a new version", "workspace"
    if item.approval == "pending":
        return "DECIDE", "Approve or reject this version", "approvals"
    if item.approval == "rejected":
        return "FIX", "Make a new version that answers the reviewer", "workspace"
    if checked.state == "PROBLEM":
        return "FIX", "Make a new version that passes its check", "workspace"
    if item.approval == "approved" and "RIGHTS_MISSING" in item.blocked_by:
        return "CONTINUE", "Record its usage rights so it can be delivered", "workspace"
    return None, None, "deliverables"


def _file_done(item: Any, handed: Optional[dict]) -> Cell:
    """What is stored now, and what the receiver holds according to the newest handover record."""
    held = f". {handed['recipient']} received version {handed['version']}" if handed else ""
    if _CHANGED & set(item.blocked_by):
        return _cell("PROBLEM", f"Version {item.version} is out of date{held}")
    if handed and handed["version"] == item.version:
        return _yes(f"Version {item.version} was handed over to {handed['recipient']}")
    return _yes(f"Version {item.version} is stored{held}")


def _file_item(state: _State, item: Any) -> WorkItem:
    checked = _file_checked(state, item)
    state.shown.add(item.approval_id)
    needs, step, section = _file_need(item, checked)
    handed = next(iter(state.handed.get(item.artifact_id, [])), None)
    if needs is None and item.deliverable and handed and handed["version"] != item.version:
        needs, step = "CONTINUE", f"Hand over version {item.version}. {handed['recipient']} still has version {handed['version']}"
    return WorkItem(kind="FILE", ref=item.artifact_id, title=_name(item.artifact_key), asked=_file_asked(state, item),
                    allowed=_APPROVAL_CELLS[item.approval], done=_file_done(item, handed), checked=checked, needs=needs, next=step, section=section,
                    at=state.file_times[item.artifact_id])


def _task_allowed(state: _State, task: dict) -> Cell:
    if task["state"] == "APPROVED":
        return _yes("Approved")
    return {"pending": _cell("WAITING", "Waiting for an approver"), "approved": _yes("Approved. The task has not been updated yet"),
            "rejected": _cell("PROBLEM", "A reviewer rejected it"), "none": _no("Not approved yet")}[state.decision(task.get("approval_ref"))]


def _outdated_file(state: _State, task: dict) -> Optional[str]:
    """A file this task rests on that has since been replaced or marked out of date. The task's own row can't know yet."""
    from services.langgraph.agency.operating_framework.contracts import parse_artifact_ref

    current = {f.artifact_id: f for f in state.files}
    for ref in task["artifact_refs"]:
        artifact_id, version = parse_artifact_ref(ref)
        item = current.get(artifact_id)
        if item is None or item.version != version or _CHANGED & set(item.blocked_by):
            return _name(item.artifact_key) if item else artifact_id
    return None


_TASK_STEPS: dict[str, tuple[Need, str]] = {
    "BLOCKED": ("FIX", "Clear what is blocking this task"),
    "INVALIDATED": ("FIX", "Something it relies on changed. Do this task again"),
    "IN_REVIEW": ("CONTINUE", "Run the check on this task"),
    "VERIFIED": ("CONTINUE", "Ask for approval"),
}
_TASK_DONE = {"IN_REVIEW", "VERIFIED", "APPROVED"}


def _task_done(task: dict) -> Cell:
    status, reason = task["state"], task.get("status_reason")
    if status in _TASK_DONE:
        return _yes("Work handed in")
    if status in {"BLOCKED", "INVALIDATED"}:
        return _cell("PROBLEM", str(reason or STATUS_LABELS.get(status, "Out of date"))[:300])
    return _cell("WAITING", "In progress") if status == "ACTIVE" else _no("Not started")


def _task_item(state: _State, task: dict) -> WorkItem:
    state.shown.add(task.get("approval_ref"))
    allowed, outdated = _task_allowed(state, task), _outdated_file(state, task) if task["state"] in {"VERIFIED", "APPROVED"} else None
    checked = _yes("Its evidence was checked") if task["state"] in {"VERIFIED", "APPROVED"} else _no("Not checked yet")
    needs, step = _TASK_STEPS.get(task["state"], ("CONTINUE", "Do this task"))
    if task["state"] == "APPROVED":
        needs, step = None, None
    section: Section = "framework"
    if task["state"] == "VERIFIED" and allowed.state == "YES":
        needs, step = "CONTINUE", "Apply the decision to finish this task"
    if task["state"] == "VERIFIED" and allowed.state == "PROBLEM":
        needs, step = "FIX", "Apply the decision, then do the task again"
    if allowed.state == "WAITING":
        needs, step, section = "DECIDE", "Approve or reject this task", "approvals"
    if outdated is not None:
        checked = _cell("PROBLEM", f"It was checked against an older version of {outdated}")
        needs, step, section = "FIX", "Check this task again against the current files", "framework"
    return WorkItem(kind="TASK", ref=task["task_id"], title=f"{task['task_id']} {state.task_titles.get(task['task_id'], '')}".strip(),
                    asked=_yes("Marked as required in the plan"), allowed=allowed, done=_task_done(task), checked=checked,
                    needs=needs, next=step, section=section, at=str(task["updated_at"]))


_ACTION_ALLOWED: dict[str, Cell] = {
    "AWAITING_APPROVAL": _cell("WAITING", "Waiting for an approver"), "REJECTED": _cell("PROBLEM", "A reviewer rejected it"),
    "BLOCKED": _cell("PROBLEM", "The safety rules do not allow it"), "EXPIRED": _no("The permission ran out"),
    "CANCELLED": _no("Cancelled"), "PROPOSED": _no("Not allowed yet"), "VALIDATED": _no("Not allowed yet"), "PREPARED": _no("Not allowed yet"),
}
_ACTION_DONE: dict[str, Cell] = {
    "COMPLETED": _yes("Done"), "VERIFIED": _yes("Done"), "FAILED": _cell("PROBLEM", "It failed"),
    "UNKNOWN": _cell("PROBLEM", "Nobody knows yet whether it happened"), "NEEDS_HUMAN": _cell("PROBLEM", "Nobody knows yet whether it happened"),
    "RECONCILING": _cell("WAITING", "Finding out whether it happened"), "DISPATCHING": _cell("WAITING", "Running"),
    "OBSERVING": _cell("WAITING", "Reading back the result"),
}
_ACTION_STEPS: dict[str, tuple[Need, str, Section]] = {
    "UNKNOWN": ("CHECK_OUTCOME", "Read back what happened. It is never sent again to find out", "missions"),
    "NEEDS_HUMAN": ("CHECK_OUTCOME", "Read back what happened. It is never sent again to find out", "missions"),
    "AWAITING_APPROVAL": ("DECIDE", "Approve or reject this action", "approvals"),
    "FAILED": ("FIX", "Open it to see why it failed and whether it can be tried again", "missions"),
    "AUTHORIZED": ("CONTINUE", "It is allowed. Run it in the sandbox", "missions"),
    "RESERVED": ("CONTINUE", "It is allowed. Run it in the sandbox", "missions"),
}


_NOT_STARTED = {"PROPOSED", "VALIDATED", "PREPARED", "AWAITING_APPROVAL", "AUTHORIZED", "RESERVED"}


def _action_status(state: _State, row: dict, now: datetime) -> str:
    """The state this action is really in. A lapse or a decision reaches its stored state only when somebody next opens or runs it."""
    if row["state"] not in _NOT_STARTED:
        return row["state"]
    if _moment(row["expires_at"]) <= now:
        return "EXPIRED"
    if row["state"] != "AWAITING_APPROVAL":
        return row["state"]
    decisions = {state.decision(a) for a in (row.get("approval_id"), row.get("financial_approval_id")) if a}
    if "rejected" in decisions:
        return "REJECTED"
    return "AUTHORIZED" if decisions == {"approved"} else "AWAITING_APPROVAL"


def _action_items(state: _State, now: datetime) -> list[WorkItem]:
    from services.langgraph.persistence.actions import list_requests

    scope = {"project_ids": [state.project_id], "limit": _READ}
    unfinished = list_requests(state.principal.tenant_id, states=_ACTION_STEPS, **scope)  # read apart: age must never hide one
    recent = list_requests(state.principal.tenant_id, **scope)
    state.cut |= _READ in {len(unfinished), len(recent)}
    found = []
    for row in {r["action_id"]: r for r in [*unfinished, *recent]}.values():
        status = _action_status(state, row, now)
        state.shown |= {row.get("approval_id"), row.get("financial_approval_id")}
        needs, step, section = _ACTION_STEPS.get(status, (None, None, "missions"))
        checked = _yes("The result was read back and matched") if status in {"COMPLETED", "VERIFIED"} else _no("No result has been read back")
        found.append(WorkItem(kind="ACTION", ref=row["action_id"], title=row["capability_id"], asked=_yes(f"Requested by {row['actor_ref']}"),
                              allowed=_ACTION_ALLOWED.get(status, _yes("Allowed for exactly this request")),
                              done=_ACTION_DONE.get(status, _no("Not run")), checked=checked, needs=needs, next=step, section=section,
                              at=str(row["updated_at"])))
    return found


_POST_DONE: dict[str, Cell] = {
    "VERIFIED": _yes("Posted in the sandbox"), "RECONCILED": _yes("Posted in the sandbox"), "WITHDRAWN": _no("Taken down"),
    "UNCERTAIN": _cell("PROBLEM", "Nobody knows yet whether it was posted"),
    "WITHDRAWAL_UNCERTAIN": _cell("PROBLEM", "Nobody knows yet whether it was taken down"),
    "FAILED": _cell("PROBLEM", "It failed"), "BLOCKED": _cell("PROBLEM", "It was stopped before posting"),
}


_JOB_DONE: dict[str, Cell] = {"FAILED": _cell("PROBLEM", "It failed"), "BLOCKED": _cell("PROBLEM", "It was stopped"), "CANCELLED": _no("Cancelled"),
                              "DELIVERED": _yes("The scheduler finished it")}


def _when(value: str) -> str:
    return _moment(value).astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")


def _reminder_item(entry: Any) -> WorkItem:
    """Scheduled work that posts nothing, such as a content refresh. It needs no approval and has nothing to read back."""
    needs, step = _post_need(entry, "")
    return WorkItem(kind="POST", ref=entry.job_id, title=entry.title or entry.job_kind.value.lower(), asked=_yes(f"Scheduled for {_when(entry.due_at)}"),
                    allowed=_cell("NOT_NEEDED", "It posts nothing"), done=_JOB_DONE.get(entry.status.value, _cell("WAITING", f"Due {_when(entry.due_at)}")),
                    checked=_cell("NOT_NEEDED", "It posts nothing"), needs=needs, next=step, section="workspace", at=entry.due_at)


def _post_need(entry: Any, publication: str) -> tuple[Optional[Need], Optional[str]]:
    if publication in {"UNCERTAIN", "WITHDRAWAL_UNCERTAIN"}:
        return "CHECK_OUTCOME", "Find out what happened before doing anything else"
    if entry.status.value == "FAILED" or publication in {"FAILED", "BLOCKED"} or entry.readiness == "BLOCKED":
        reasons = ", ".join(r.lower().replace("_", " ") for r in entry.readiness_reasons)
        return "FIX", f"Fix what stops it: {reasons}" if reasons else "Open the calendar to see what stopped it"
    return None, None


def _post_item(entry: Any, dry_run: bool) -> WorkItem:
    if entry.job_kind.value != "PUBLISH":
        return _reminder_item(entry)
    publication = entry.publication_state.value if entry.publication_state else ""
    needs, step = _post_need(entry, publication)
    current = entry.approved_version is not None and entry.approved_version == entry.scheduled_version
    done = _POST_DONE.get(publication) or _JOB_DONE.get(entry.status.value) or _cell("WAITING", f"Due {_when(entry.due_at)}")
    checked = _yes("The result was read back and matched") if publication == "VERIFIED" else _no("No result has been read back")
    if dry_run and publication in {"VERIFIED", "RECONCILED"}:
        done, checked = _no("Dry run only. Nothing was posted"), _cell("NOT_NEEDED", "There is no post to read back")
    return WorkItem(kind="POST", ref=entry.job_id, title=entry.title or entry.job_kind.value.lower(), asked=_yes(f"Scheduled for {_when(entry.due_at)}"),
                    allowed=_yes("The scheduled version is approved") if current else _no("The scheduled version is not approved"),
                    done=done, checked=checked, needs=needs, next=step, section="workspace", at=entry.due_at)


def _post_items(state: _State, now: datetime) -> list[WorkItem]:
    from services.langgraph.persistence.mission_view import dry_run_jobs
    from services.langgraph.persistence.project_calendar import calendar_entries

    waiting, more_waiting = calendar_entries(state.project_id, limit=_READ, now=now)
    every, more = calendar_entries(state.project_id, include_closed=True, limit=_READ, now=now)
    state.cut |= more_waiting or more
    dry = dry_run_jobs(state.principal.tenant_id, state.project_id)
    return [_post_item(entry, entry.job_id in dry) for entry in {e.job_id: e for e in [*waiting, *every]}.values()]


_COUNCIL_DONE: dict[str, Cell] = {"completed": _yes("The council finished"), "failed": _cell("PROBLEM", "It failed"),
                                  "rejected": _no("Stopped by the reviewer"), "cancelled": _no("Cancelled")}


_COUNCIL_ALLOWED: dict[Decision, Cell] = {
    "none": _no("No decision has been given"), "pending": _cell("WAITING", "Waiting for an approver"),
    "approved": _yes("A person allowed it to continue"), "rejected": _cell("PROBLEM", "A reviewer rejected its plan"),
}
_COUNCIL_STEPS = {"DECIDE": "Approve or reject the council's plan", "CONTINUE": "It is approved. Resume it", "FIX": "Open it to see why it failed"}
_COUNCIL_READ = 100


def _council_items(state: _State) -> list[WorkItem]:
    from services.langgraph.persistence.council import list_missions
    from services.langgraph.persistence.mission_view import council_ideas

    ideas, found = council_ideas(state.principal.tenant_id, state.project_id), []
    rows = list_missions(state.principal.tenant_id, [state.project_id], limit=_COUNCIL_READ)
    state.cut |= len(rows) == _COUNCIL_READ
    for row in rows:
        status, decision = row["status"], state.decision(row.get("approval_id"))
        paused = status == "needs_approval"
        waiting = paused and decision == "pending"
        state.shown.add(row.get("approval_id"))
        needs: Optional[Need] = "DECIDE" if waiting else "CONTINUE" if paused and decision == "approved" else "FIX" if status == "failed" else None
        found.append(WorkItem(kind="COUNCIL", ref=row["mission_id"], title=ideas.get(row["idea_id"], "Mission Council run"),
                              asked=_yes("Started from an idea"), allowed=_COUNCIL_ALLOWED[decision],
                              done=_COUNCIL_DONE.get(status, _cell("WAITING", f"At the {row['phase'].lower()} step")),
                              checked=_cell("NOT_RECORDED", "The council does not run a separate check"), needs=needs, next=_COUNCIL_STEPS.get(needs or ""),
                              section="approvals" if waiting else "council", at=str(row["updated_at"])))
    return found


_LINK_CHANGED: dict[str, tuple[CellState, Need, str]] = {  # the most serious first
    "MISSING": ("PROBLEM", "FIX", "is no longer in the project"), "OUT_OF_DATE": ("PROBLEM", "FIX", "is out of date"),
    "NEWER_VERSION": ("WAITING", "CONTINUE", "has a newer version than the one that was linked"),
    "BRIEF_CHANGED": ("WAITING", "CONTINUE", "was linked before the brief was changed"),
}
_LINK_STEPS: dict[Need, str] = {"FIX": "Make a current version of the linked work, then link it",
                                "CONTINUE": "Check that the linked work still answers this brief, then link it again"}


def _brief_done(work: list[dict]) -> tuple[Cell, Optional[Need]]:
    """What answers the brief. Only a person links work, so an unlinked brief is unknown, not unfinished."""
    for link_state, (cell, need, why) in _LINK_CHANGED.items():
        found = next((w for w in work if w["state"] == link_state), None)
        if found:
            return _cell(cell, f"{found['label']} {why}"), need
    if not work:
        return _cell("NOT_RECORDED", "No finished work is linked to this brief"), None
    names = ", ".join(f"{w['label']} version {w['version']}" + (f", handed over to {w['handed_over_to']}" if w["handed_over_to"] else "")
                      for w in work)
    return _yes(f"Linked work: {names}"[:300]), None


def _brief_items(state: _State) -> list[WorkItem]:
    found = []
    for brief in state.briefs:
        readable = brief["handoff"] is not None
        done, need = _brief_done(brief["work"])
        needs: Optional[Need] = need if readable else "FIX"
        step = (_LINK_STEPS[needs] if readable else "Save the brief again") if needs else None
        found.append(WorkItem(
            kind="BRIEF", ref=brief["artifact_id"], title=f"Brief: {brief['request'][:120]}" if readable else "A saved brief",
            asked=_yes("Saved to the project") if readable else _cell("PROBLEM", "The stored brief is missing or changed"),
            allowed=_cell("NOT_NEEDED", "Saving a brief needs no approval"),
            done=done, checked=_cell("NOT_NEEDED", "A brief is a request, not a result"),
            needs=needs, next=step, section="missions",
            at=state.file_times.get(brief["artifact_id"], "")))
    return found


def _launch_items(state: _State) -> list[WorkItem]:
    """Launched work that stopped before it made a file. Work that did make one is that file's line."""
    from services.langgraph.persistence.mission_view import recent_events

    from .missions import list_missions

    newest = recent_events(state.principal.tenant_id, state.project_id, 1)
    state.cut |= bool(newest) and newest[0]["sequence"] > _INTAKE_READ
    found = []
    for mission in list_missions(state.principal, state.project_id):
        if mission["status"] not in {"FAILED", "BLOCKED", "PROVIDER_GAP", "BLOCKED_DEPENDENCY"} or mission.get("verified_ref"):
            continue
        why = ", ".join(str(r) for r in mission.get("reasons", []))[:300] or mission["status_label"]
        found.append(WorkItem(kind="LAUNCH", ref=mission["mission_id"], title=str(mission["deliverable"] or "Launched work").replace("_", " ").lower(),
                              asked=_yes("Launched from a brief"), allowed=_cell("NOT_NEEDED", "Local work needs no approval to start"),
                              done=_cell("PROBLEM", why), checked=_no("There is nothing to check"), needs="FIX",
                              next="Clear what stopped it, then launch it again", section="missions", at=str(mission["started_at"])))
    return found


def _decision_items(state: _State) -> list[WorkItem]:
    """Waiting decisions no other line covers (a brand version, a plan gate, a pipeline run), so none can go unseen."""
    return [WorkItem(kind="DECISION", ref=row["approval_id"], title=str(row["reason"])[:200], asked=_yes("Someone asked for a decision"),
                     allowed=_APPROVAL_CELLS["pending"], done=_cell("NOT_NEEDED", "This line is only the decision"),
                     checked=_cell("NOT_NEEDED", "This line is only the decision"), needs="DECIDE", next="Approve or reject it", section="approvals",
                     at=str(row["created_at"]))
            for row in state.approvals if row["status"] == "pending" and row["approval_id"] not in state.shown]


# --------------------------------------------------------------------------- what to do next


_STAGE_STEPS: dict[str, tuple[str, Section]] = {
    "INTAKE": ("Link this project to a client", "clients"),
    "DISCOVERY": ("Add research for this project", "missions"),
    "STRATEGY": ("Write the positioning and the brand platform", "projects"),
    "IDENTITY": ("Set the brand's core", "projects"),
    "PRODUCTION": ("Make the first deliverable", "missions"),
    "REVIEW": ("Ask for approval of a finished file", "workspace"),
    "DELIVERY": ("Export the approved files", "deliverables"),
}


def _next_step(principal: Principal, project_id: str, items: list[WorkItem]) -> Optional[NextStep]:
    if items and items[0].needs and items[0].next:
        return NextStep(text=items[0].next, subject=items[0].title, section=items[0].section)
    from .service import lifecycle

    for stage in lifecycle(principal, project_id)["stages"]:
        if stage["status"] in {"NOT_STARTED", "IN_PROGRESS"} and stage["stage"] in _STAGE_STEPS:
            text, section = _STAGE_STEPS[stage["stage"]]
            return NextStep(text=text, subject=None, section=section)
    return None


def _moment(value: str) -> datetime:
    """Owners write UTC as either 'Z' or '+00:00', so times are compared as times, not as text."""
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _ordered(items: Iterable[WorkItem]) -> list[WorkItem]:
    """What needs a person first, the most urgent kind first, then the newest."""
    return sorted(items, key=lambda i: (NEED_ORDER.index(i.needs) if i.needs else len(NEED_ORDER), -_moment(i.at).timestamp()
                                        if i.at else 0.0, i.kind, i.ref))


# --------------------------------------------------------------------------- history


_EVENT_TEXT: dict[str, str] = {
    "PROJECT_CREATED": "Project created", "WORK_STARTED": "Work started", "ARTIFACT_CREATED": "File added", "ARTIFACT_UPDATED": "File changed",
    "PREVIEW_READY": "Preview ready", "VARIANT_READY": "Variant ready", "QA_BLOCKED": "Work stopped", "APPROVAL_REQUIRED": "Approval asked for",
    "APPROVED": "Approved", "REJECTED": "Rejected", "SCHEDULED": "Scheduled", "PUBLISHED": "Posted in the sandbox", "VERIFIED": "Checked",
    "WITHDRAWN": "Taken down", "FAILED": "Failed", "RECOVERING": "Recovering", "COMMENT": "Comment added", "EDIT_REQUESTED": "Change asked for",
}


def _subject(state: _State, ref: Optional[str]) -> Optional[str]:
    if not ref:
        return None
    names = {f.artifact_id: _name(f.artifact_key) for f in state.files}
    artifact_id, _, version = ref.rpartition(":v")
    if artifact_id in names:
        return f"{names[artifact_id]}, version {version}"
    if ref.startswith("agency-task:"):
        return next((part for part in ref.split(":") if part.startswith("AGM-")), None)
    return names.get(ref)


_DECISIONS = {"APPROVAL_REQUIRED", "APPROVED", "REJECTED"}


def _repeats(event: dict, known: set[str]) -> bool:
    """The approval itself is listed with its decision, and the engine's own bookkeeping isn't something a person did."""
    if event["event_type"] in _DECISIONS and event["payload"].get("approval_id") in known:
        return True
    return str(event.get("subject_ref") or "").startswith("fabric-") and event["event_type"] in {"WORK_STARTED", "APPROVAL_REQUIRED"}


_LINK_TEXT = {LINKED: "Linked to a brief", UNLINKED: "No longer linked to a brief"}


_CLIENT_TEXT = {("ACTIVE", "OFFBOARDING"): "Client offboarding started", ("OFFBOARDING", "ARCHIVED"): "Client archived",
                ("OFFBOARDING", "ACTIVE"): "Client offboarding cancelled", ("ARCHIVED", "ACTIVE"): "Client restored"}
_HANDOVER_TEXT = {HANDED_OVER: "Handed over to {}", TAKEN_BACK: "Handover record taken back: {}"}


def _event_subject(event: dict) -> Optional[str]:
    """A link is about the work, not about the brief's stored file. A handover is about one exact version."""
    payload = event["payload"]
    return f"{payload['artifact_id']}:v{payload['version']}" if payload.get("kind") in {*_LINK_TEXT, *_HANDOVER_TEXT} else event.get("subject_ref")


def _event_text(event: dict) -> str:
    payload = event["payload"]
    kind = str(payload.get("kind") or "")
    if kind.startswith("agency_framework."):  # the framework records its steps as comments; say which step it was
        return f"Operating Framework: {kind.partition('.')[2].replace('_', ' ')}"
    if kind in _LINK_TEXT:
        return _LINK_TEXT[kind]
    if kind == CLIENT_STATUS_CHANGED:
        return _CLIENT_TEXT[(payload["from"], payload["to"])]
    if kind in _HANDOVER_TEXT:
        return _HANDOVER_TEXT[kind].format(payload["recipient"])
    if kind == FIGURE_WITHDRAWN:
        return f"Saved figure withdrawn ({payload['figure']}): {payload['reason']}"
    if event["event_type"] != "MESSAGE":
        return _EVENT_TEXT.get(event["event_type"], event["event_type"])
    return "Dry run finished. Nothing was posted" if payload.get("dry_run") else str(payload.get("body") or "Note added")[:200]


def _event_entries(state: _State, events: list[dict]) -> list[HistoryEntry]:
    known = {a["approval_id"] for a in state.approvals}
    entries = []
    for event in events:
        if _repeats(event, known):
            continue
        entries.append(HistoryEntry(at=str(event["created_at"]), source="PROJECT", text=_event_text(event), subject=_subject(state, _event_subject(event)),
                                    actor=event["actor"]))
    return entries


def _approval_entries(state: _State) -> list[HistoryEntry]:
    entries = []
    for row in state.approvals:
        named = _subject(state, row.get("subject_ref"))
        version = f", version {row['subject_version_ref']}" if named and row.get("subject_version_ref") else ""
        subject = f"{named}{version}" if named else str(row["reason"])[:200]
        entries.append(HistoryEntry(at=str(row["created_at"]), source="APPROVAL", text="Approval asked for", subject=subject, actor=None))
        if row["status"] == "resolved" and row.get("decided_at"):
            text = "Approved" if row["decision"] == "approve" else "Rejected"
            entries.append(HistoryEntry(at=str(row["decided_at"]), source="APPROVAL", text=text, subject=subject, actor=row.get("reviewer")))
        elif row["status"] == "stale" and row.get("staled_at"):
            entries.append(HistoryEntry(at=str(row["staled_at"]), source="APPROVAL", text="Approval request withdrawn: the work changed",
                                        subject=subject, actor=None))
    return entries


def _history(state: _State) -> tuple[list[HistoryEntry], bool]:
    from services.langgraph.persistence import mission_view as reads

    scope = (state.principal.tenant_id, state.project_id, MAX_HISTORY + 1)
    events, moves = reads.recent_events(*scope), reads.recent_transitions(*scope)
    actions = [HistoryEntry(at=str(m["created_at"]), source="ACTION", text=STATUS_LABELS.get(m["to_state"], m["to_state"]),
                            subject=m["capability_id"], actor=m["actor"]) for m in moves]
    entries = sorted([*_event_entries(state, events), *actions, *_approval_entries(state)], key=lambda e: _moment(e.at), reverse=True)
    whole = len(entries) <= MAX_HISTORY and max(len(events), len(moves)) <= MAX_HISTORY and len(state.approvals) < _READ
    return entries[:MAX_HISTORY], whole


# --------------------------------------------------------------------------- the view


def _all_items(state: _State, now: datetime) -> list[WorkItem]:
    from .briefs import SUBTYPE as BRIEF

    files = [_file_item(state, f) for f in state.files if f.subtype != BRIEF]  # a brief has its own line
    covered = [*files, *(_task_item(state, t) for t in state.tasks), *_action_items(state, now), *_post_items(state, now),
               *_council_items(state), *_brief_items(state), *_launch_items(state)]
    return _ordered([*covered, *_decision_items(state)])  # last: only then is it known which decisions have a line


def mission_view(principal: Principal, project_id: str, *, now: Optional[datetime] = None) -> MissionView:
    from services.langgraph.persistence.projects import require_project_workspace

    broker.authorize_scope(principal, project_id, write=False)
    moment = now or datetime.now(timezone.utc)
    workspace, state = require_project_workspace(project_id), _load(principal, project_id)
    items, (history, whole) = _all_items(state, moment), _history(state)
    return MissionView(
        project_id=project_id, display_name=workspace.display_name, lifecycle_state=workspace.lifecycle_state.value,
        next_step=_next_step(principal, project_id, items), counts={need: sum(1 for i in items if i.needs == need) for need in NEED_ORDER},
        items=items[:MAX_ITEMS], items_total=len(items), items_complete=not state.cut, history=history, history_complete=whole, computed_at=moment.isoformat())


__all__ = ["MissionView", "NEED_ORDER", "WorkItem", "mission_view"]
