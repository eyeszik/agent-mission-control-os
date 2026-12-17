"""Research evidence behind a genome version (pure).

A genome key may name its source in ``provenance[].source_ref``. Two prefixes
are research claims and must resolve inside the version's own project before
the version can be submitted or approved:

* ``knowledge:<item>``           a KnowledgeOps capsule; must be VERIFIED
                                  (promoted, score >= floor, uncontradicted,
                                  not synthetic);
* ``strategy.decision:<key>``    a project strategy decision; must be an
                                  APPROVED_PROJECT_DECISION whose cited
                                  evidence still resolves.

Other ``source_ref`` values (``user:...``, an imported file, a note) keep
their current meaning: provenance, not a research claim. Lineage:
source -> capsule -> decision -> genome property.
"""

from __future__ import annotations

from typing import Iterable, Mapping

from pydantic import Field

from services.langgraph.agency.project_os.research import DECISION_SUBJECT_PREFIX, EVIDENCE_REF_PREFIX

from .genome import GenomeDocument, _Strict

RESEARCH_PREFIXES = (EVIDENCE_REF_PREFIX, DECISION_SUBJECT_PREFIX)
OK_STATUSES = frozenset({"VERIFIED", "APPROVED"})


class EvidenceFinding(_Strict):
    key: str
    ref: str = Field(max_length=300)
    status: str
    detail: str = ""


def cited_research(document: GenomeDocument) -> list[tuple[str, str]]:
    """``(key, ref)`` for every provenance entry that is a research claim."""
    return sorted({(p.key, p.source_ref) for p in document.provenance if p.source_ref.startswith(RESEARCH_PREFIXES)})


def evidence_findings(cited: Iterable[tuple[str, str]], statuses: Mapping[str, str]) -> list[EvidenceFinding]:
    """Everything that is not VERIFIED/APPROVED blocks; an unresolved ref is MISSING."""
    out = []
    for key, ref in cited:
        status = statuses.get(ref, "MISSING")
        if status not in OK_STATUSES:
            out.append(EvidenceFinding(key=key, ref=ref, status=status,
                                       detail=f"{key} cites {ref}, which is {status} in this project"))
    return out
