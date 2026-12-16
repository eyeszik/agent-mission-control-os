"""Research contracts: Python↔Zod vocabulary parity and a recorded fixture.

``packages/shared/tests/fixtures/research.json`` is recorded from the real API
flow (fixture broker, real persistence), with volatile ids and timestamps
normalised. Regenerate with:
``AMC_REGENERATE_FIXTURES=1 pytest services/langgraph/tests/test_project_research_contracts.py``.
"""

from __future__ import annotations

import json
import os
import re
from enum import Enum
from pathlib import Path

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os import research
from services.langgraph.persistence import project_research
from test_project_research import _page

ROOT = Path(__file__).resolve().parents[3]
TS = ROOT / "packages/shared/src/schemas/research.ts"
FIXTURE = ROOT / "packages/shared/tests/fixtures/research.json"
PAGE = ("<html><head><title>Lighting buyers</title></head><body><p>Museum curators require lighting that protects "
        "pigments from ultraviolet damage over many decades.</p></body></html>")


def _ts_values(name: str) -> tuple[str, ...]:
    block = re.search(rf"export const {name} = \[(.*?)\] as const;", TS.read_text(encoding="utf-8"), re.S)
    assert block, name
    return tuple(re.findall(r"'([^']+)'", block.group(1)))


@pytest.mark.parametrize("name, enum", [("RESEARCH_AREAS", research.ResearchArea), ("ACQUISITION_METHODS", research.AcquisitionMethod),
                                        ("EVIDENCE_REF_STATUSES", research.EvidenceRefStatus), ("QUESTION_STATUSES", research.QuestionStatus)])
def test_vocabularies_match_the_zod_twin(name: str, enum: type[Enum]):
    assert _ts_values(name) == tuple(member.value for member in enum)


def _normalise(value):
    text = json.dumps(value, sort_keys=True)
    for pattern, token in ((r"kn-[0-9a-f]{20}", "kn-00000000000000000000"), (r"mem-[0-9a-f]{32}", "mem-0"),
                           (r"prj-test-[0-9a-f]{12}", "prj-test-000000000000"),
                           (r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00", "2026-12-16T00:00:00+00:00")):
        text = re.sub(pattern, token, text)
    return json.loads(text)


def test_fixture_is_recorded_from_the_real_flow(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "researcher-1")
    monkeypatch.setenv("AMC_OBSCURA_PUBLIC_ENABLED", "1")
    monkeypatch.setattr(project_research, "_broker_fetch", lambda url: _page(PAGE, url))
    pid = new_project()["project_id"]
    client.post(f"/projects/{pid}/research/questions", json={"question_id": "audience-needs", "area": "audience",
                                                             "text": "What do museum lighting buyers require?"})
    item = client.post(f"/projects/{pid}/research/acquire", json={"url": "https://lumen.example/", "domain": "audience",
                                                                  "question_id": "audience-needs"}).json()["item"]
    client.post(f"/projects/{pid}/strategy/decisions", json={"decision_key": "positioning", "statement": "Conservation-grade studio",
                                                             "rationale": "Curators protect pigments", "evidence_refs": [f"knowledge:{item['item_id']}"]})
    lineage = client.get(f"/projects/{pid}/strategy/decisions/positioning/lineage").json()
    lineage["decision"]["content_hash"] = "0" * 64  # hashes the body, which cites a random knowledge id
    fixture = _normalise({"status": client.get(f"/projects/{pid}/research").json(), "lineage": lineage})
    generated = json.dumps(fixture, indent=2, sort_keys=True) + "\n"
    if os.environ.get("AMC_REGENERATE_FIXTURES"):
        FIXTURE.write_text(generated, encoding="utf-8")
    assert FIXTURE.read_text(encoding="utf-8") == generated, "regenerate packages/shared/tests/fixtures/research.json"
