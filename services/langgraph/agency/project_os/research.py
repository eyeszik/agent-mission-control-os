"""Research execution contract: questions, acquisition receipts, evidence lineage.

This is the missing link between the restricted fetch broker
(``agency/obscura_egress.py``), KnowledgeOps (``knowledge.py``) and the project
decision spine (M2 memory). It is pure: no network, no database, no LLM.

    QUESTION → ACQUIRE (public fetch | lawful import | labelled fixture)
    → EXTRACT (bounded, untrusted) → KnowledgeOps → REVIEW/PROMOTE
    → LINK to question → cite from a strategy decision

Native owners, no new store:

* research questions are M2_PROJECT WORKING_CONTEXT memory, subject
  ``research.question:<id>``; linking evidence writes a superseding version;
* acquisition receipts are M4_EVIDENCE WORKING_CONTEXT memory, subject
  ``research.acquisition:<knowledge item id>``;
* evidence references are ``knowledge:<item id>``;
* strategy decisions are M2 memory, subject ``strategy.decision:<key>``. A
  proposal is WORKING_CONTEXT; APPROVED_PROJECT_DECISION requires every cited
  reference to be VERIFIED (``decision_blockers``).

Fixture evidence is labelled SYNTHETIC and never supports a question or a
decision. Unknown is reported as unknown; nothing here invents a source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from html.parser import HTMLParser
from typing import Iterable, Mapping, Optional

from .knowledge import PROMOTION_SCORE_FLOOR
from .models import KnowledgeCapsuleMeta

EVIDENCE_REF_PREFIX = "knowledge:"
QUESTION_SUBJECT_PREFIX = "research.question:"
ACQUISITION_SUBJECT_PREFIX = "research.acquisition:"
DECISION_SUBJECT_PREFIX = "strategy.decision:"
MAX_EXTRACTED_CHARS = 200_000
QUESTION_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")
_SKIPPED_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "iframe", "object", "head"})
_BLOCK_TAGS = frozenset({"p", "div", "section", "article", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "header", "footer", "main"})


class ResearchArea(str, Enum):
    BUSINESS = "business"
    MARKET = "market"
    AUDIENCE = "audience"
    COMPETITORS = "competitors"
    CREATIVE = "creative"
    DIGITAL = "digital"
    COMMUNICATIONS = "communications"
    SYNTHESIS = "synthesis"


class AcquisitionMethod(str, Enum):
    PUBLIC_FETCH = "PUBLIC_FETCH"  # retrieved by the restricted broker
    IMPORTED = "IMPORTED"          # supplied by the client/user; user-reported
    FIXTURE = "FIXTURE"            # synthetic rehearsal data; never evidence


class EvidenceRefStatus(str, Enum):
    VERIFIED = "VERIFIED"
    BELOW_FLOOR = "BELOW_FLOOR"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    CONTRADICTED = "CONTRADICTED"
    REJECTED = "REJECTED"
    SYNTHETIC = "SYNTHETIC"
    MISSING = "MISSING"
    MALFORMED = "MALFORMED"


class QuestionStatus(str, Enum):
    SUPPORTED = "SUPPORTED"
    PROVISIONAL = "PROVISIONAL"
    UNRESOLVED = "UNRESOLVED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


@dataclass(frozen=True)
class ResearchQuestion:
    question_id: str
    area: ResearchArea
    text: str
    consequential: bool = True
    not_applicable_reason: Optional[str] = None
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not QUESTION_ID.match(self.question_id):
            raise ValueError("question_id must be a lowercase slug of at most 63 characters")
        if not 8 <= len(self.text.strip()) <= 500:
            raise ValueError("a research question is 8 to 500 characters")
        if self.not_applicable_reason is not None and not self.not_applicable_reason.strip():
            raise ValueError("a NOT_APPLICABLE question states its reason")

    @property
    def subject_key(self) -> str:
        return f"{QUESTION_SUBJECT_PREFIX}{self.question_id}"

    def body(self) -> dict:
        return {"question_id": self.question_id, "area": self.area.value, "text": self.text.strip(),
                "consequential": self.consequential, "not_applicable_reason": self.not_applicable_reason,
                "evidence_refs": sorted(set(self.evidence_refs))}

    @classmethod
    def from_body(cls, body: Mapping) -> "ResearchQuestion":
        return cls(question_id=body["question_id"], area=ResearchArea(body["area"]), text=body["text"],
                   consequential=bool(body.get("consequential", True)),
                   not_applicable_reason=body.get("not_applicable_reason"),
                   evidence_refs=tuple(body.get("evidence_refs") or ()))


@dataclass(frozen=True)
class ExtractedPage:
    title: str
    description: str
    text: str
    truncated: bool


class _TextExtractor(HTMLParser):
    """Visible-text extraction with the standard library: no scripts, no
    subresources, no execution. The result is untrusted data."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title: list[str] = []
        self.description = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            values = {k.lower(): (v or "") for k, v in attrs}
            if values.get("name", "").lower() == "description":
                self.description = " ".join(values.get("content", "").split())[:500]
        elif tag in _SKIPPED_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in _SKIPPED_TAGS and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title.append(data)
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> ExtractedPage:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    text = "\n".join(line for line in lines if line)
    title = " ".join("".join(parser.title).split())[:300]
    return ExtractedPage(title=title, description=parser.description, text=text[:MAX_EXTRACTED_CHARS],
                         truncated=len(text) > MAX_EXTRACTED_CHARS)


def page_document_text(page: ExtractedPage) -> str:
    """Title and description become sentences so KnowledgeOps can cite them."""
    lead = [f"{value.rstrip('.')}." for value in (page.title, page.description) if value]
    return "\n".join([*lead, page.text])


def parse_evidence_ref(ref: str) -> Optional[str]:
    if not isinstance(ref, str) or not ref.startswith(EVIDENCE_REF_PREFIX):
        return None
    item_id = ref[len(EVIDENCE_REF_PREFIX):]
    return item_id if re.fullmatch(r"kn-[0-9a-f]{20}", item_id) else None


def classify_evidence(capsule: Optional[KnowledgeCapsuleMeta], method: Optional[str]) -> EvidenceRefStatus:
    if capsule is None:
        return EvidenceRefStatus.MISSING
    if method == AcquisitionMethod.FIXTURE.value:
        return EvidenceRefStatus.SYNTHETIC
    if capsule.status.value == "REJECTED":
        return EvidenceRefStatus.REJECTED
    if capsule.status.value != "PROMOTED":
        return EvidenceRefStatus.AWAITING_REVIEW
    if any(claim.contradicted_by for claim in capsule.claims):
        return EvidenceRefStatus.CONTRADICTED
    if capsule.evidence_score < PROMOTION_SCORE_FLOOR:
        return EvidenceRefStatus.BELOW_FLOOR
    return EvidenceRefStatus.VERIFIED


_PROVISIONAL = frozenset({EvidenceRefStatus.AWAITING_REVIEW, EvidenceRefStatus.BELOW_FLOOR})


def question_status(question: ResearchQuestion, statuses: Iterable[EvidenceRefStatus]) -> QuestionStatus:
    if question.not_applicable_reason:
        return QuestionStatus.NOT_APPLICABLE
    found = set(statuses)
    if EvidenceRefStatus.VERIFIED in found:
        return QuestionStatus.SUPPORTED
    if found & _PROVISIONAL:
        return QuestionStatus.PROVISIONAL
    return QuestionStatus.UNRESOLVED


def sufficiency(questions: Iterable[tuple[ResearchQuestion, QuestionStatus]]) -> dict:
    """Release is blocked while a consequential question lacks verified support.
    An empty plan is itself a blocker: no questions means research never ran."""
    rows = list(questions)
    blocking = sorted(q.question_id for q, status in rows
                      if q.consequential and status in {QuestionStatus.UNRESOLVED, QuestionStatus.PROVISIONAL})
    counts = {status.value: sum(1 for _, s in rows if s is status) for status in QuestionStatus}
    reasons = ["NO_RESEARCH_QUESTIONS"] if not rows else []
    return {"questions": len(rows), "counts": counts, "blocking_questions": blocking,
            "release_blocked": bool(blocking or reasons), "reasons": reasons + [f"UNRESOLVED:{q}" for q in blocking]}


def decision_blockers(refs: Iterable[str], statuses: Mapping[str, EvidenceRefStatus]) -> list[str]:
    """Why a strategy decision may not become APPROVED_PROJECT_DECISION."""
    cited = list(refs)
    if not cited:
        return ["NO_EVIDENCE_CITED"]
    return [f"{ref}:{statuses.get(ref, EvidenceRefStatus.MALFORMED).value}" for ref in cited
            if statuses.get(ref) is not EvidenceRefStatus.VERIFIED]
