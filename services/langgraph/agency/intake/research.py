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

from typing import Optional, Union

from services.langgraph.agency.project_os.research import ResearchArea, ResearchQuestion
from services.langgraph.persistence.project_knowledge import list_memory
from services.langgraph.persistence.project_research import define_question

from .contracts import CompiledIntent, Deliverable, ExecutionMode, HandoffFamily

_AUDIENCE = (ResearchArea.AUDIENCE, "Which audience must this deliverable reach, and where will they first see it?")

_QUESTIONS: dict[Union[Deliverable, HandoffFamily], tuple[tuple[ResearchArea, str], ...]] = {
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
    HandoffFamily.WEBSITE: (
        (ResearchArea.AUDIENCE, "Who will use this website, and what must each visitor be able to do there?"),
        (ResearchArea.COMPETITORS, "Which websites will visitors compare this one with, and what do those do well or badly?"),
        (ResearchArea.DIGITAL, "Which existing pages, accounts or systems must the website keep, replace or link to?"),
    ),
    HandoffFamily.CAMPAIGN: (
        (ResearchArea.AUDIENCE, "Which audience segments must this campaign reach, and what evidence describes them?"),
        (ResearchArea.COMMUNICATIONS, "Which channels does that audience use, and what does each channel allow?"),
        (ResearchArea.BUSINESS, "Which business result is the campaign for, and how is it measured today?"),
    ),
    HandoffFamily.BRAND_STRATEGY: (
        (ResearchArea.BUSINESS, "What does the business offer, and which facts about it can be proven?"),
        (ResearchArea.AUDIENCE, "Which customers matter most, and what do they need that is not met today?"),
        (ResearchArea.COMPETITORS, "How do direct competitors position themselves, and what is left unclaimed?"),
    ),
    HandoffFamily.AUTOMATION: (
        (ResearchArea.BUSINESS, "What starts this process today, which steps follow, and which of them need a person to decide?"),
        (ResearchArea.DIGITAL, "Which systems and accounts does the process use, and who may allow access to each?"),
        (ResearchArea.COMMUNICATIONS, "Who would receive messages from it, what have they agreed to, and how can they opt out?"),
    ),
    HandoffFamily.RESEARCH: (
        (ResearchArea.BUSINESS, "Which decision must this research support, and what would change that decision?"),
        (ResearchArea.MARKET, "Which facts asked for in the brief can a dated source support?"),
        (ResearchArea.SYNTHESIS, "Where do the sources agree, where do they disagree, and what stays unknown?"),
    ),
}


def question_id(family: Union[Deliverable, HandoffFamily], area: ResearchArea) -> str:
    return f"intake-{family.value.lower().replace('_', '-')}-{area.value}"


def intake_research_questions(intent: CompiledIntent) -> tuple[ResearchQuestion, ...]:
    """The questions a compiled intent opens; empty when nothing may be written."""
    family = intent.deliverable or intent.handoff
    if intent.mode is not ExecutionMode.REAL_EXECUTION or family is None:
        return ()
    return tuple(ResearchQuestion(question_id=question_id(family, area), area=area, text=text)
                 for area, text in _QUESTIONS[family])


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
