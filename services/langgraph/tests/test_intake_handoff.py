"""UALO A01: briefs for work another part of the agency produces enter the project and resume there.

Websites, campaigns, brand strategy, automations and research.

They are saved as project work and handed to the screen that already owns it.
Nothing is generated, no framework task is decided and no approval is opened.
All names are fictional.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

from services.langgraph.agency.intake import Deliverable, HandoffFamily, compile_intent, handoff
from services.langgraph.tests._project_os_support import as_user, client, headers
from services.langgraph.tests._vnexus_support import BRAND_DOC, _approve, _draft, make_world

SITE_BRIEF = "Build a website for our pottery studio with our logo."


@pytest.fixture
def world(monkeypatch, tmp_path):
    return make_world(monkeypatch, tmp_path)


def _preview(project: str, brief: str = SITE_BRIEF, **details) -> dict:
    r = client.post("/agency-os/missions/preview", json={"brief": brief, "project_id": project, **({"details": details} if details else {})})
    assert r.status_code == 200, r.text
    return r.json()


def _save(project: str, brief: str = SITE_BRIEF, status: int = 201, key: str | None = None, **details) -> dict:
    head = {**headers(), "Idempotency-Key": key} if key else headers()
    r = client.post(f"/agency-os/projects/{project}/briefs", json={"brief": brief, "details": details}, headers=head)
    assert r.status_code == status, r.text
    return r.json().get("brief", r.json())


def _briefs(project: str) -> list[dict]:
    r = client.get(f"/agency-os/projects/{project}/briefs")
    assert r.status_code == 200, r.text
    return r.json()["briefs"]


# --------------------------------------------------------------------------- what the brief asks for


@pytest.mark.parametrize("text, family", [
    ("Build a website for Northline with our logo", HandoffFamily.WEBSITE),
    ("Make a landing page about our video course", HandoffFamily.WEBSITE),
    ("For our spring season, plan a marketing campaign with a launch video", HandoffFamily.CAMPAIGN),
    ("I want to plan a campaign for the clinic", HandoffFamily.CAMPAIGN),
    ("Write our brand strategy and positioning", HandoffFamily.BRAND_STRATEGY),
    ("We need a new website and a logo", HandoffFamily.WEBSITE),
    ("For our clinic, I'd like to create a website", HandoffFamily.WEBSITE),
    ("A website for the clinic", HandoffFamily.WEBSITE),
])
def test_the_thing_being_asked_for_decides_the_family(text, family):
    intent = compile_intent(text)
    assert intent.handoff is family and intent.deliverable is None and intent.clarifications == ()
    fact = next(f for f in intent.facts if f.kind == "handoff")
    assert fact.span and text[fact.span[0]:fact.span[1]].strip()


@pytest.mark.parametrize("text, deliverable", [
    ("Create an SVG logo mark for our website", Deliverable.VECTOR_MARK),
    ("For our website, create a logo", Deliverable.VECTOR_MARK),
    ("Create a website hero image", Deliverable.RASTER_IMAGE),
    ("Create a campaign poster", Deliverable.RASTER_IMAGE),
    ("Design tokens for the campaign website", Deliverable.DESIGN_TOKENS),
    ("A launch video for the spring campaign", Deliverable.GENERATED_VIDEO),
    ("Create a logo and a website", Deliverable.VECTOR_MARK),
    ("Our campaign starts on Friday. Create a poster", Deliverable.RASTER_IMAGE),
    ("Our website needs an svg logo", Deliverable.VECTOR_MARK),
])
def test_media_requests_that_mention_a_site_or_campaign_stay_missions(text, deliverable):
    intent = compile_intent(text)
    assert intent.deliverable is deliverable and intent.handoff is None


@pytest.mark.parametrize("text, family", [
    ("Automate our invoice reminders", "AUTOMATION"),
    ("Just automate this", "AUTOMATION"),
    ("Please automate replies from our website contact form", "AUTOMATION"),
    ("Automate our website's booking replies", "AUTOMATION"),
    ("We want to automate our weekly stock report", "AUTOMATION"),
    ("Build automated invoice reminders", "AUTOMATION"),
    ("Set up an automation for new enquiries", "AUTOMATION"),
    ("Research our competitors", "RESEARCH"),
    ("Just research that", "RESEARCH"),
    ("Can you research which logo styles bakeries use?", "RESEARCH"),
    ("Research logo trends for bakeries", "RESEARCH"),
    ("We need market research on home bakeries", "RESEARCH"),
    ("Do a competitor analysis for our clinic", "RESEARCH"),
    ("For our clinic, research the local competitors", "RESEARCH"),
    ("Find out what our customers want from a website", "RESEARCH"),
])
def test_automation_and_research_are_work_of_their_own(text, family):
    intent = compile_intent(text)
    assert intent.handoff and intent.handoff.value == family, f"WORK_NOT_RECOGNISED {text}"
    assert intent.deliverable is None and intent.clarifications == ()
    assert handoff.also_requested(text, intent.handoff) == []


@pytest.mark.parametrize("text, family", [
    ("Build a website with booking automation", HandoffFamily.WEBSITE),
    ("Build a website to automate bookings", HandoffFamily.WEBSITE),
    ("Build a website for our automation agency", HandoffFamily.WEBSITE),
    ("Build a website with news, research and events", HandoffFamily.WEBSITE),
    ("Create a logo for our research institute", Deliverable.VECTOR_MARK),
    ("We are a research company. Create an svg logo", Deliverable.VECTOR_MARK),
    ("We research pottery glazes. Create an svg logo", Deliverable.VECTOR_MARK),
    ("Our goal is to research cures. Create an svg logo", Deliverable.VECTOR_MARK),
    ("Research and design an svg logo", Deliverable.VECTOR_MARK),
    ("Create a research poster", Deliverable.RASTER_IMAGE),
    ("Research poster for the spring conference", Deliverable.RASTER_IMAGE),
    ("Create an automation explainer video", Deliverable.GENERATED_VIDEO),
    ("Plan a campaign about our research", HandoffFamily.CAMPAIGN),
])
def test_mentioning_automation_or_research_does_not_ask_for_it(text, family):
    intent = compile_intent(text)
    assert (intent.handoff or intent.deliverable) is family
    assert handoff.also_requested(text, family) == []


@pytest.mark.parametrize("piece", [", ", "- ", "please just ", "do a a a ", "we need to ", "research and "])
def test_reading_a_brief_stays_fast_on_the_longest_odd_text(piece):
    started = time.perf_counter()
    handoff.requested_families((piece * 4000)[:4000])
    assert time.perf_counter() - started < 0.5  # about 0.01 s; 1.6 s before the lead-in was bounded


def test_automation_and_research_beside_other_work_are_both_kept():
    assert handoff.also_requested("Research our competitors and build a website", HandoffFamily("RESEARCH")) == ["WEBSITE"]
    assert handoff.also_requested("Build a website and automate our bookings", HandoffFamily.WEBSITE) == ["AUTOMATION"]
    assert handoff.also_requested("Create an svg logo and research our competitors", Deliverable.VECTOR_MARK) == ["RESEARCH"]


def test_a_second_thing_in_the_same_brief_is_reported_not_dropped(world):
    assert _preview(world["owner"], "We need a new website and a logo")["also_requested"] == ["VECTOR_MARK"]
    assert _preview(world["owner"], "Create a logo and a website")["also_requested"] == ["WEBSITE"]
    assert _preview(world["owner"])["also_requested"] == []


def test_a_brief_naming_nothing_known_still_asks_one_question():
    intent = compile_intent("Make something nice for our website")
    assert intent.deliverable is None and intent.handoff is None
    assert len(intent.clarifications) == 1 and "website" in intent.clarifications[0]


# --------------------------------------------------------------------------- preview


def test_preview_plans_the_handoff_and_writes_nothing(world):
    before = client.get(f"/projects/{world['owner']}/artifacts").json()
    p = _preview(world["owner"])
    assert p["outcome"] == "READY_TO_SAVE" and p["nodes"] == []
    h = p["handoff"]
    assert h["family"] == "WEBSITE" and h["owner"]["section"] == "websites"
    assert h["prerequisites"] == [{"id": "APPROVED_BRAND", "met": False, "detail": h["prerequisites"][0]["detail"]}]
    assert h["brief"]["business_name"] is None
    assert {"business_name", "url", "objectives", "constraints"} <= set(h["brief"]["not_stated"])
    assert {q["area"] for q in h["research_questions"]} and all(q["status"] == "NOT_OPENED" for q in h["research_questions"])
    assert _briefs(world["owner"]) == []
    assert client.get(f"/projects/{world['owner']}/artifacts").json() == before
    assert client.get(f"/agency-framework/plans?project_id={world['owner']}").json()["items"] == []


def test_external_wording_in_a_handoff_brief_is_never_authority(world):
    p = _preview(world["owner"], "Plan a campaign and publish it, then spend the ad budget")
    assert {e["effect"] for e in p["external_effects"]} == {"PUBLISH", "SPEND"}
    assert any("PUBLISH" in u for u in p["handoff"]["unresolved"])


# --------------------------------------------------------------------------- save and resume


def test_a_saved_brief_opens_real_project_work(world):
    saved = _save(world["owner"], business_name="Halden & Fen (fictional)", url="https://example.com/",
                  objectives=["More studio visits"], constraints=["No stock photos"])
    assert saved["version"] == 1 and saved["request"] == SITE_BRIEF
    assert saved["handoff"]["brief"]["business_name"] == "Halden & Fen (fictional)"
    assert saved["handoff"]["brief"]["not_stated"] == ["description"]
    assert all(q["status"] == "UNRESOLVED" for q in saved["handoff"]["research_questions"])
    held = client.get(f"/projects/{world['owner']}/research").json()
    ids = {q["question_id"] for q in saved["handoff"]["research_questions"]}
    assert ids and ids <= {q["question_id"] for q in held["questions"]}
    assert client.get("/agency-os/attention").json()["items"] == []  # no approval was opened


def test_framework_applicability_is_proposed_never_decided(world):
    saved = _save(world["owner"])
    # A plan's engagement type and scope can never be changed, so saving a brief must not choose them.
    assert saved["framework_plan_id"] is None
    assert client.get(f"/agency-framework/plans?project_id={world['owner']}").json()["items"] == []
    r = client.post("/agency-framework/plans", headers=headers(), json={
        "project_id": world["owner"], "archetype": "B2C_PHYSICAL_PRODUCT", "engagement_scope": "Studio site (fictional)"})
    assert r.status_code == 201, r.text
    [saved] = _briefs(world["owner"])
    plan = saved["framework_plan_id"]
    tasks = client.get(f"/agency-framework/plans/{plan}/tasks").json()["items"]
    assert len(tasks) == 295 and {t["applicability"] for t in tasks} == {"UNASSESSED"}
    row = next(m for m in saved["handoff"]["framework"] if m["module_id"] == "AGM-10")
    assert row["proposal"] == "REQUIRED" and row["undecided"] == row["tasks"] > 0
    first = next(t for t in tasks if t["module_id"] == "AGM-10")
    r = client.post(f"/agency-framework/plans/{plan}/applicability", headers=headers(), json={
        "decisions": [{"task_id": first["task_id"], "applicability": "NOT_APPLICABLE", "reason": "Handled by the client"}]})
    assert r.status_code == 200, r.text
    again = _save(world["owner"])
    row2 = next(m for m in again["handoff"]["framework"] if m["module_id"] == "AGM-10")
    assert row2["undecided"] == row["undecided"] - 1  # a person's decision survives a second save


def test_the_brief_resumes_with_the_projects_current_state(world):
    saved = _save(world["owner"])
    assert saved["handoff"]["prerequisites"][0]["met"] is False
    _approve(world, _draft(world, "brand", world["brand"], BRAND_DOC))
    [resumed] = _briefs(world["owner"])
    assert resumed["brief_id"] == saved["brief_id"]
    assert resumed["handoff"]["prerequisites"][0]["met"] is True


def test_saving_again_reuses_and_changed_details_make_a_new_version(world):
    first = _save(world["owner"])
    assert _save(world["owner"])["version"] == 1
    changed = _save_after(world["owner"], 1, business_name="Halden & Fen (fictional)").json()["brief"]
    assert changed["brief_id"] == first["brief_id"] and changed["version"] == 2
    assert len(_briefs(world["owner"])) == 1
    _save(world["owner"], "Plan a spring campaign")
    assert {b["handoff"]["family"] for b in _briefs(world["owner"])} == {"WEBSITE", "CAMPAIGN"}


def _save_after(project: str, seen: int | None, **details):
    """Save details that were filled in after seeing version ``seen`` of the brief (None: no saved brief was seen)."""
    body = {"brief": SITE_BRIEF, "details": details, **({} if seen is None else {"expected_version": seen})}
    return client.post(f"/agency-os/projects/{project}/briefs", headers=headers(), json=body)


def test_details_saved_by_someone_else_are_never_replaced_unseen(world):
    _save(world["owner"], business_name="Halden & Fen (fictional)")
    unseen = _save_after(world["owner"], None, description="Mine")
    assert unseen.status_code == 409, f"SAVED_OVER_OTHER_DETAILS {unseen.text}"
    assert _save_after(world["owner"], 1, business_name="Halden & Fen (fictional)", description="Pottery").status_code == 201
    late = _save_after(world["owner"], 1, description="Mine")
    assert late.status_code == 409 and "version 2" in late.text
    [held] = _briefs(world["owner"])
    assert held["version"] == 2 and held["handoff"]["brief"]["description"] == "Pottery"


def test_a_brief_whose_stored_file_is_unreadable_can_be_saved_again(world):
    _corrupt(_save(world["owner"]))
    assert _briefs(world["owner"])[0]["status"] == "UNREADABLE"
    assert _save(world["owner"], business_name="Halden & Fen (fictional)")["version"] == 2
    assert _briefs(world["owner"])[0]["status"] == "SAVED"


def test_a_repeated_click_replays_and_a_changed_body_is_refused(world):
    first = _save(world["owner"], key="same-key-1")
    assert _save(world["owner"], key="same-key-1") == first
    _save(world["owner"], "Plan a spring campaign", key="same-key-1", status=422)


def test_strategy_needs_no_brand_and_lists_work_the_project_already_has(world):
    r = client.post(f"/projects/{world['owner']}/artifacts", headers=headers(), json={
        "artifact_key": "positioning", "artifact_type": "positioning_statement", "content_text": "For first homes (fictional)."})
    assert r.status_code == 201, r.text
    saved = _save(world["owner"], "Write our brand strategy")
    assert saved["handoff"]["prerequisites"] == [] and saved["handoff"]["owner"]["section"] == "projects"
    assert [w["artifact_type"] for w in saved["handoff"]["existing_work"]] == ["positioning_statement"]
    assert any(s["kind"] == "ARTIFACT" for s in saved["handoff"]["sources"])


def _record_work(project: str, artifact_type: str, text: str) -> None:
    r = client.post(f"/projects/{project}/artifacts", headers=headers(), json={
        "artifact_key": artifact_type, "artifact_type": artifact_type, "content_text": text})
    assert r.status_code == 201, r.text


_BRAND_AND_CREATIVE = {"AGM-06", "AGM-07", "AGM-08", "AGM-10", "AGM-12", "AGM-13", "AGM-14", "AGM-20"}


@pytest.mark.parametrize("brief, family, output", [
    ("Automate our invoice reminders", "AUTOMATION", "automation_spec"),
    ("Research our competitors", "RESEARCH", "research_brief"),
])
def test_automation_and_research_need_no_brand_and_no_creative_work(world, brief, family, output):
    _record_work(world["owner"], output, "Recorded by a person (fictional).")
    saved = _save(world["owner"], brief)["handoff"]
    assert saved["family"] == family and saved["owner"]["section"] == "projects"
    assert saved["prerequisites"] == []
    assert not _BRAND_AND_CREATIVE & {m["module_id"] for m in saved["framework"]}
    assert [w["artifact_type"] for w in saved["existing_work"]] == [output]
    assert saved["research_questions"] and all(q["status"] == "UNRESOLVED" for q in saved["research_questions"])
    assert client.get("/agency-os/attention").json()["items"] == []


def test_an_automation_brief_never_authorizes_or_schedules_anything(world):
    saved = _save(world["owner"], "Automate our invoice reminders and email the customers")["handoff"]
    assert any(u.startswith("SEND: mentioned in the brief, not authorized") for u in saved["unresolved"])
    assert "Nothing runs" in saved["owner"]["next_step"]
    entries = client.get(f"/projects/{world['owner']}/calendar/entries")
    assert entries.status_code == 200 and not any(v for v in entries.json().values() if isinstance(v, list))


def test_a_research_brief_shows_an_answer_once_its_source_is_reviewed(world):
    question = _save(world["owner"], "Research our competitors")["handoff"]["research_questions"][0]["question_id"]
    r = client.post(f"/projects/{world['owner']}/research/sources", headers=headers(), json={
        "method": "IMPORTED", "domain": "business", "source_uri": "https://example.com/report", "rights_declared": "LICENSED",
        "published_at": datetime.now(timezone.utc).date().isoformat(), "question_id": question,
        "text": "Local studios compare opening hours, class sizes and prices before they choose one."})
    assert r.status_code == 201, r.text
    assert _question_status(world, question) == "PROVISIONAL"
    as_user(world["mp"], "ada", role="approver", tenant=world["tenant"])
    r = client.post(f"/projects/{world['owner']}/knowledge/{r.json()['item']['item_id']}/review", headers=headers(), json={"accept": True})
    assert r.status_code == 200, r.text
    assert _question_status(world, question) == "SUPPORTED"


def _question_status(world, question: str) -> str:
    [saved] = _briefs(world["owner"])
    return next(q["status"] for q in saved["handoff"]["research_questions"] if q["question_id"] == question)


# --------------------------------------------------------------------------- refusals


@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://example.com", "https://user:pw@example.com", "example.com", "https://exa mple.com"])
def test_an_unsafe_address_is_refused(world, url):
    _save(world["owner"], status=422, url=url)


def test_a_mission_brief_cannot_be_saved_as_a_handoff_or_the_reverse(world):
    _save(world["owner"], "Create an SVG logo mark.", status=422)
    r = client.post("/agency-os/missions", json={"brief": SITE_BRIEF, "project_id": world["owner"]}, headers=headers())
    assert r.status_code == 201 and r.json()["mission"]["status"] == "BLOCKED"
    assert r.json()["mission"]["reasons"][0].startswith("NOT_A_MISSION")
    assert _briefs(world["owner"]) == []


def test_other_tenants_viewers_and_unlisted_projects_are_refused(world):
    _save(world["owner"])
    as_user(world["mp"], "vera", role="viewer", tenant=world["tenant"])
    _save(world["owner"], status=403)
    as_user(world["mp"], "mallory", role="owner", tenant="tenant-elsewhere")
    assert client.get(f"/agency-os/projects/{world['owner']}/briefs").status_code in (403, 404)
    r = client.post(f"/agency-os/projects/{world['owner']}/briefs", json={"brief": SITE_BRIEF}, headers=headers())
    assert r.status_code in (403, 404)


def test_naming_another_project_stops_before_anything_is_written(world):
    brief = f"Build a website for {world['other']}"
    assert _preview(world["owner"], brief)["outcome"] == "NEEDS_CLARIFICATION"
    _save(world["owner"], brief, status=422)
    assert _briefs(world["owner"]) == [] and _briefs(world["other"]) == []


def _corrupt(saved: dict) -> None:
    from services.langgraph.api.routes._project_common import storage_adapter
    from services.langgraph.persistence.agency_kernel import get_artifact

    head = get_artifact(saved["artifact_id"])
    path = next(p for p in storage_adapter().export_root.rglob("*") if p.is_file() and p.name.startswith(head["content_hash"][:16]))
    path.chmod(0o600)
    path.write_bytes(b"{}")


def test_a_stored_brief_that_was_altered_is_not_shown_as_the_brief(world):
    _corrupt(_save(world["owner"]))
    [row] = _briefs(world["owner"])
    assert row["status"] == "UNREADABLE" and row["handoff"] is None
