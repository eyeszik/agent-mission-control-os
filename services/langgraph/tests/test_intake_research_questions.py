"""UALO A01: a governed intake mission opens its research questions on the bound project."""

from __future__ import annotations

import pytest

from services.langgraph.agency.intake import Deliverable, ExecutionMode, compile_intent, run_mission
from services.langgraph.agency.intake.research import intake_research_questions, question_id
from services.langgraph.agency.project_os.research import ResearchArea
from services.langgraph.persistence.project_knowledge import list_memory
from services.langgraph.persistence.project_research import research_status
from services.langgraph.persistence.projects import list_project_events
from services.langgraph.tests.test_intake_mission import NOW, _principal, _project, _tenant


@pytest.fixture
def export_root(tmp_path, monkeypatch):
    export = tmp_path / "exports"
    monkeypatch.setenv("AMC_EXPORT_ROOT", str(export))
    monkeypatch.setenv("AMC_OBJECT_STORAGE_BACKEND", "local")
    return export


def _questions(tenant, project):
    return [r for r in list_memory(tenant_id=tenant, project_id=project, status="ACTIVE")
            if r.subject_key.startswith("research.question:")]


def test_every_routable_family_opens_fixed_unanswered_questions():
    for family in Deliverable:
        intent = compile_intent({
            Deliverable.VECTOR_MARK: "an svg logo",
            Deliverable.DESIGN_TOKENS: "design tokens",
            Deliverable.RASTER_IMAGE: "a poster image",
            Deliverable.GENERATED_VIDEO: "a launch video",
        }[family])
        assert intent.deliverable is family
        questions = intake_research_questions(intent)
        assert questions and all(q.evidence_refs == () and q.consequential for q in questions)
        assert len({q.question_id for q in questions}) == len(questions)


def test_nothing_is_opened_without_a_deliverable_or_in_simulation():
    assert intake_research_questions(compile_intent("make something nice")) == ()
    simulated = compile_intent("an svg logo", requested_mode=ExecutionMode.SIMULATION)
    assert intake_research_questions(simulated) == ()


def test_a_real_mission_records_open_questions_on_its_project(export_root):
    tenant = _tenant()
    project = _project(tenant, "Research House", export_root=export_root)
    outcome = run_mission(_principal(tenant, project), f"svg logo for {project}", export_root=export_root, now=NOW)
    expected = tuple(sorted(question_id(Deliverable.VECTOR_MARK, area)
                            for area in (ResearchArea.COMPETITORS, ResearchArea.AUDIENCE)))
    assert outcome.research_questions == expected
    status = research_status(tenant_id=tenant, project_id=project)
    rows = {row["question_id"]: row for row in status["questions"]}
    assert tuple(sorted(rows)) == expected
    assert all(row["status"] == "UNRESOLVED" and row["evidence"] == {} for row in rows.values())
    assert status["sufficiency"]["release_blocked"] is True
    assert all(r.scope == "M2_PROJECT" and r.authority == "WORKING_CONTEXT" for r in _questions(tenant, project))
    started = next(e for e in list_project_events(project, limit=500) if e.event_type.value == "WORK_STARTED")
    assert started.payload["research_question_ids"] == list(expected)


def test_replaying_a_mission_does_not_duplicate_questions(export_root):
    tenant = _tenant()
    project = _project(tenant, "Replay Research", export_root=export_root)
    principal = _principal(tenant, project)
    for _ in range(2):
        run_mission(principal, f"svg logo for {project}", export_root=export_root, now=NOW)
    assert len(_questions(tenant, project)) == 2


def test_simulation_and_unbound_missions_write_no_questions(export_root):
    tenant = _tenant()
    project = _project(tenant, "Quiet House", export_root=export_root)
    principal = _principal(tenant, project)
    sim = run_mission(principal, f"svg logo for {project}", export_root=export_root, now=NOW,
                      requested_mode=ExecutionMode.SIMULATION)
    unknown = run_mission(principal, f"something nice for {project}", export_root=export_root, now=NOW)
    assert sim.research_questions == () and unknown.research_questions == ()
    assert _questions(tenant, project) == []


def test_replaying_a_mission_keeps_a_persons_disposition_and_edits(export_root):
    from services.langgraph.agency.project_os.research import ResearchQuestion
    from services.langgraph.persistence.project_research import define_question

    tenant = _tenant()
    project = _project(tenant, "Kept Research", export_root=export_root)
    principal = _principal(tenant, project)
    run_mission(principal, f"svg logo for {project}", export_root=export_root, now=NOW)
    audience = question_id(Deliverable.VECTOR_MARK, ResearchArea.AUDIENCE)
    competitors = question_id(Deliverable.VECTOR_MARK, ResearchArea.COMPETITORS)
    define_question(tenant_id=tenant, project_id=project, actor="reviewer", question=ResearchQuestion(
        question_id=audience, area=ResearchArea.AUDIENCE, text="Edited by a person.",
        not_applicable_reason="internal-only mark"))
    define_question(tenant_id=tenant, project_id=project, actor="reviewer", question=ResearchQuestion(
        question_id=competitors, area=ResearchArea.COMPETITORS, text="Edited too.", consequential=False))
    before = {r.subject_key: r.memory_id for r in _questions(tenant, project)}
    outcome = run_mission(principal, f"svg logo for {project}", export_root=export_root, now=NOW)
    assert outcome.research_questions == tuple(sorted((audience, competitors)))
    assert {r.subject_key: r.memory_id for r in _questions(tenant, project)} == before
    rows = {row["question_id"]: row for row in research_status(tenant_id=tenant, project_id=project)["questions"]}
    assert rows[audience]["status"] == "NOT_APPLICABLE" and rows[audience]["text"] == "Edited by a person."
    assert rows[competitors]["consequential"] is False and rows[competitors]["text"] == "Edited too."
