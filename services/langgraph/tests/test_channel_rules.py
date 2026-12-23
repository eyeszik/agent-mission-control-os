"""Channel limits come from published pages, and a channel nobody verified is never treated as checked."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os import channel_rules, publishing
from services.langgraph.agency.project_os.distribution import content_problems, content_warnings
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests.test_project_content_calendar import LIVE_PROFILE, _approve, _atom, _FakeLive, _item

ROOT = Path(__file__).resolve().parents[3]
X_CASES = json.loads((Path(__file__).parent / "fixtures/x_weighted_length.json").read_text(encoding="utf-8"))["cases"]
LIMITS = [(channel, sorted(kinds)[0].value, limit) for channel, kinds, rule in channel_rules.registered_rules() for limit in rule.limits]
ONE = {"hashtags": "#a ", "mentions": "@a "}


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")


@pytest.mark.parametrize("case", X_CASES, ids=lambda case: case["description"][:60])
def test_x_counts_as_its_published_cases_do(case):
    assert channel_rules.x_weighted(case["text"]) == case["weighted_length"]


@pytest.mark.parametrize("text, size", [
    ("https://example.com/a.", 24), ("(https://example.com/a)", 25), ("https://example.com/漢字", 27),
    ("me@example.com", 14), ("example.com", 23), ("https://example.com/" + "p" * 400, 23),
])
def test_a_link_ends_where_x_ends_it(text, size):
    assert channel_rules.x_weighted(text) == size


def test_other_platforms_count_their_own_way():
    family = "👨‍👩‍👧‍👦"
    assert channel_rules.graphemes(family) == 1
    assert channel_rules.utf16_units(family) == 11
    assert channel_rules.emoji_as_bytes("ab" + family) == 2 + len(family.encode())
    assert channel_rules.hashtags("#one two#three #四") == 2 and channel_rules.mentions("@a b@c.com @d.e") == 2


@pytest.mark.parametrize("channel, kind, limit", LIMITS, ids=lambda v: getattr(v, "field", v))
def test_each_limit_passes_at_the_limit_and_fails_one_over(channel, kind, limit):
    field = "caption" if limit.field == "post" and kind != "social_post" else limit.field
    unit = ONE.get(limit.unit, "a")

    def found(count: int) -> list[str]:
        report = channel_rules.check_draft(channel, kind, {field: unit * count})
        return [reason for reason in (*report.over, *report.advice) if f">{limit.maximum}" in reason]

    assert found(limit.maximum) == [] and len(found(limit.maximum + 1)) == 1


@pytest.mark.parametrize("channel, kind, limit", LIMITS, ids=lambda v: getattr(v, "field", v))
def test_every_platform_limit_names_its_source_and_when_it_was_read(channel, kind, limit):
    assert date.fromisoformat(limit.checked) <= datetime.now(timezone.utc).date()
    assert limit.source.startswith("https://") is (limit.basis == "PLATFORM")


@pytest.mark.parametrize("channel", ["linkedn", "facebook", "mastodon", ""])
def test_an_unknown_channel_blocks_live_and_warns_in_a_dry_run(channel):
    body, reason = {"draft": {"hook": "Hello"}}, [f"CHANNEL_RULES_UNKNOWN:{channel}"]
    assert content_problems(channel, "social_post", body, live=True) == reason
    assert content_problems(channel, "social_post", body, live=False) == []
    assert content_warnings(channel, "social_post", body, live=False) == reason


def test_a_known_channel_can_have_an_unknown_kind():
    assert channel_rules.channel_rule("linkedin", "social_post").status == "LIMITED"
    assert channel_rules.channel_rule("linkedin", "article").status == "UNKNOWN"


def test_text_the_draft_does_not_name_is_reported_not_passed():
    script = {"draft": {"cold_open": "a" * 9000}}
    assert content_warnings("instagram", "reel", script, live=False) == ["CHANNEL_TEXT_NOT_CHECKED:instagram:caption"]
    assert content_problems("instagram", "reel", script, live=True) == ["CHANNEL_TEXT_NOT_CHECKED:instagram:caption"]
    assert content_problems("instagram", "reel", {"draft": {"cold_open": "x", "caption": ""}}, live=True) == []


def test_house_advice_warns_and_never_blocks():
    body = {"draft": {"subject": "a" * 61}}
    assert content_problems("email", "email", body, live=True) == []
    assert content_warnings("email", "email", body, live=True) == ["CHANNEL_GUIDELINE:email:subject:61>60"]


@pytest.mark.parametrize("typed", [" Twitter ", "X", "twitter"])
def test_aliases_and_case_reach_the_same_rule(typed):
    assert content_problems(typed, "social_post", {"draft": {"hook": "a" * 281}}, live=False) == ["CHANNEL_LIMIT:x:post:281>280"]


def test_every_content_channel_named_in_the_repo_has_a_status():
    """A new channel literal in content code, its tests or its fixtures must be registered, even if only as UNKNOWN."""
    files = [*(ROOT / "services/langgraph/agency/project_os").glob("*.py"), *(ROOT / "services/langgraph/persistence").glob("project_*.py"),
             *(p for p in Path(__file__).parent.glob("test_project_*.py")), *(ROOT / "apps/web/tests").glob("*calendar*")]
    named = {match for path in files for match in re.findall(r"\bchannel[\"']?\s*[:=]\s*[\"']([a-z_]+)[\"']", path.read_text(encoding="utf-8"))}
    assert {"linkedin", "web"} <= named
    known = {*channel_rules.registered_channels(), *channel_rules._ALIASES}
    assert named - known - {"zzz"} == set()  # "zzz" is a deliberate nonsense value in the parity cases


def _schedule(monkeypatch, channel: str) -> tuple[str, dict]:
    pid = new_project()["project_id"]
    item = _item(pid, _atom(pid)["atom_id"], kind="social_post", channel=channel)
    ref = f"/projects/{pid}/content/items/{item['content_item_id']}"
    assert client.post(f"{ref}/revise", json={"expected_version": 1, "body_patch": {"hook": "Roasted this morning."}}).status_code == 200
    _approve(monkeypatch, pid, item["content_item_id"])
    due = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    assert client.post(f"{ref}/schedule", json={"scheduled_for": due}).status_code == 201
    return pid, client.get(f"/projects/{pid}/calendar/entries").json()["entries"][0]


def _tick(pid: str) -> dict:
    return run_scheduler_tick(now=datetime.now(timezone.utc), worker_id="w", project_id=pid)["results"][0]


def test_the_calendar_warns_and_the_dry_run_still_runs(monkeypatch):
    pid, entry = _schedule(monkeypatch, "facebook")
    assert entry["channel"] == "facebook" and entry["readiness"] == "READY" and entry["readiness_reasons"] == []
    assert entry["warnings"] == ["CHANNEL_RULES_UNKNOWN:facebook"]
    assert _tick(pid)["status"] == "DELIVERED"


def test_live_eligibility_and_the_tick_refuse_an_unknown_channel(monkeypatch):
    pid, _ = _schedule(monkeypatch, "facebook")
    provider = _FakeLive()
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "live")
    monkeypatch.setitem(publishing._LIVE_PROVIDERS, "facebook", provider)
    monkeypatch.setitem(publishing._LIVE_PROFILES, "facebook", LIVE_PROFILE)
    (channel,) = client.get(f"/projects/{pid}/publications").json()["live_eligibility"]
    assert [r["requirement"] for r in channel["requirements"] if not r["met"]] == ["CHANNEL_RULES"]
    result = _tick(pid)
    entry = client.get(f"/projects/{pid}/calendar/entries").json()["entries"][0]
    assert result["status"] == "BLOCKED" and result["reasons"] == entry["readiness_reasons"] and entry["warnings"] == []
    assert "CHANNEL_RULES_UNKNOWN:facebook" in result["reasons"] and provider.publish_calls == 0
