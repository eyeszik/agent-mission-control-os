"""Research questions an intake mission opens on its project (UALO A01).

A bound, real mission records the research its deliverable family depends on
as Project OS research questions, through ``persistence.project_research.
define_question``. Nothing new is stored: each question is M2_PROJECT
WORKING_CONTEXT memory, subject ``research.question:<id>``.

What it will not do:

* answer anything. A question is opened with no evidence; it stays UNRESOLVED until a
  person links verified evidence through the research routes;
* invent a source, a statistic or a finding. The question texts are fixed,
  per deliverable family, and say what is unknown, not what is true;
* write in SIMULATION, for an unbound project or an unnamed deliverable;
* overwrite a question the project already holds. Question ids are stable per
  family and area, and an active question with the same id is left as it is,
  so a person's later edits (text, ``consequential``, a NOT_APPLICABLE
  disposition, linked evidence) survive a replayed mission.
"""

from __future__ import annotations

from typing import Optional

from services.langgraph.agency.project_os.research import ResearchArea, ResearchQuestion
from services.langgraph.persistence.project_knowledge import list_memory
from services.langgraph.persistence.project_research import define_question

from .contracts import CompiledIntent, Deliverable, ExecutionMode

_AUDIENCE = (ResearchArea.AUDIENCE, "Which audience must this deliverable reach, and where will they first see it?")

_QUESTIONS: dict[Deliverable, tuple[tuple[ResearchArea, str], ...]] = {
    Deliverable.VECTOR_MARK: (
        (ResearchArea.COMPETITORS, "Which marks do the brand's direct competitors use, so a new mark stays distinct?"),
        _AUDIENCE,
    ),
    Deliverable.DESIGN_TOKENS: (
        (ResearchArea.DIGITAL, "Which digital surfaces and platforms will consume these design tokens?"),
        (ResearchArea.AUDIENCE, "Which accessibility needs of the audience must the tokens meet?"),
    ),
    Deliverable.RASTER_IMAGE: (
        (ResearchArea.CREATIVE, "Which imagery conventions does the category use, and which should the brand avoid?"),
        _AUDIENCE,
    ),
    Deliverable.GENERATED_VIDEO: (
        (ResearchArea.COMMUNICATIONS, "Which channels will carry this video, and which formats and lengths do they require?"),
        _AUDIENCE,
    ),
}


def question_id(deliverable: Deliverable, area: ResearchArea) -> str:
    return f"intake-{deliverable.value.lower().replace('_', '-')}-{area.value}"


def intake_research_questions(intent: CompiledIntent) -> tuple[ResearchQuestion, ...]:
    """The questions a compiled intent opens; empty when nothing may be written."""
    if intent.mode is not ExecutionMode.REAL_EXECUTION or intent.deliverable is None:
        return ()
    return tuple(ResearchQuestion(question_id=question_id(intent.deliverable, area), area=area, text=text)
                 for area, text in _QUESTIONS[intent.deliverable])


def open_research_questions(*, tenant_id: str, project_id: Optional[str], actor: str,
                            intent: CompiledIntent) -> tuple[str, ...]:
    """Write the intent's questions to a bound project; returns their ids, sorted."""
    if project_id is None:
        return ()
    questions = intake_research_questions(intent)
    held = _active_subjects(tenant_id, project_id) if questions else frozenset()
    for question in questions:
        if question.subject_key not in held:
            define_question(tenant_id=tenant_id, project_id=project_id, actor=actor, question=question)
    return tuple(sorted(q.question_id for q in questions))


def _active_subjects(tenant_id: str, project_id: str) -> frozenset[str]:
    records = list_memory(tenant_id=tenant_id, project_id=project_id, scope="M2_PROJECT", status="ACTIVE")
    return frozenset(r.subject_key for r in records)


__all__ = ["intake_research_questions", "open_research_questions", "question_id"]
