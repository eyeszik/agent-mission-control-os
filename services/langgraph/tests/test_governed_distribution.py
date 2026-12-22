"""A11: scheduled distribution runs under native authority controls, in a sandbox with an independent read-back.

No real provider exists. The sandbox is a database table no provider reads; live behaviour uses the
reviewed-provider stand-in from the calendar tests.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401
from services.langgraph.agency.project_os import distribution, publishing
from services.langgraph.agency.project_os.vocabulary import ProviderMode
from services.langgraph.persistence.publication_sandbox import SandboxLedger
from services.langgraph.persistence.project_ops import run_scheduler_tick
from services.langgraph.tests.test_project_content_calendar import (
    LIVE_PROFILE,
    _approve,
    _atom,
    _FakeLive,
    _item,
    _live,
    _scheduled,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _env(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "writer-1")
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "dry_run")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _past() -> datetime:
    return _now() - timedelta(minutes=1)


def _tick(pid: str) -> list[dict]:
    return run_scheduler_tick(now=_now(), worker_id="w", project_id=pid)["results"]


def _publications(pid: str) -> dict:
    return client.get(f"/projects/{pid}/publications").json()


def _entry(pid: str) -> dict:
    return client.get(f"/projects/{pid}/calendar/entries").json()["entries"][0]


def _schedule_draft(monkeypatch, pid: str, *, kind: str, channel: str, draft: dict) -> dict:
    item = _item(pid, _atom(pid)["atom_id"], kind=kind, channel=channel)
    ref = f"/projects/{pid}/content/items/{item['content_item_id']}"
    assert client.post(f"{ref}/revise", json={"expected_version": 1, "body_patch": draft}).status_code == 200
    _approve(monkeypatch, pid, item["content_item_id"])
    return client.post(f"{ref}/schedule", json={"scheduled_for": _past().isoformat()}).json()


# -- incident freeze ---------------------------------------------------------


def _freeze(monkeypatch, scope: str, pid: str) -> str:
    as_user(monkeypatch, "owner-1", role="owner")
    made = client.post("/actions/freezes", json={"scope_kind": scope, "scope_ref": pid if scope == "PROJECT" else None, "reason": "incident"})
    assert made.status_code == 201, made.text
    as_user(monkeypatch, "writer-1")
    return made.json()["freeze"]["freeze_id"]


@pytest.mark.parametrize("scope", ["PROJECT", "TENANT"])
def test_a_freeze_stops_scheduled_publication_until_it_is_lifted(monkeypatch, scope):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    freeze_id = _freeze(monkeypatch, scope, pid)
    try:
        assert _entry(pid)["readiness_reasons"] == [f"DISPATCH_FROZEN:{scope}_FROZEN:{freeze_id}"]
        assert _tick(pid)[0]["status"] == "BLOCKED"
        assert _publications(pid)["attempts"] == []
    finally:
        as_user(monkeypatch, "owner-2", role="owner")
        lifted = client.post(f"/actions/freezes/{freeze_id}/lift", json={"reason": "resolved"})
    assert lifted.status_code == 200, lifted.text
    as_user(monkeypatch, "writer-1")
    assert _tick(pid)[0]["status"] == "DELIVERED"


def test_the_system_freeze_stops_scheduled_publication(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    monkeypatch.setenv("AMC_ACTIONS_FREEZE", "1")
    assert _tick(pid)[0]["status"] == "BLOCKED"


def _sent_but_unread(monkeypatch, pid: str) -> _FakeLive:
    """A live call whose outcome nobody could read yet; its lease then runs out."""
    _scheduled(monkeypatch, pid, when=_past())
    provider = _FakeLive(uncertain=True)
    _live(monkeypatch, provider)
    readable, provider.verify = provider.verify, lambda **_: (_ for _ in ()).throw(ConnectionError("down"))
    assert _tick(pid)[0]["status"] == "RETRY_PENDING"
    provider.verify = readable
    monkeypatch.setattr("services.langgraph.persistence.scheduled_claims.is_abandoned", lambda *a, **k: True)
    return provider


def test_a_freeze_does_not_stop_reading_back_what_was_already_sent(monkeypatch):
    pid = new_project()["project_id"]
    provider = _sent_but_unread(monkeypatch, pid)
    monkeypatch.setenv("AMC_ACTIONS_FREEZE", "1")
    assert _tick(pid)[0]["status"] == "DELIVERED"
    assert provider.publish_calls == 1


def test_losing_eligibility_does_not_hide_what_was_already_sent(monkeypatch):
    pid = new_project()["project_id"]
    provider = _sent_but_unread(monkeypatch, pid)
    monkeypatch.delitem(publishing._LIVE_PROFILES, "linkedin")
    assert _tick(pid)[0]["status"] == "DELIVERED"
    assert provider.publish_calls == 1


# -- channel limits ----------------------------------------------------------


@pytest.mark.parametrize("kind, channel, draft, reason", [
    ("social_post", "x", {"hook": "a" * 200, "cta": "b" * 80}, "CHANNEL_LIMIT:x:post:281>280"),
    ("thread", "x", {"hook_post": "a" * 280, "closing_post": "b" * 281}, "CHANNEL_LIMIT:x:post 2:281>280"),
    ("social_post", "linkedin", {"hook": "a" * 3001}, "CHANNEL_LIMIT:linkedin:post:3001>3000"),
    ("reel", "instagram", {"caption": "a" * 2201}, "CHANNEL_LIMIT:instagram:caption:2201>2200"),
    ("short_video", "youtube", {"title": "a" * 101}, "CHANNEL_LIMIT:youtube:title:101>100"),
    ("email", "email", {"subject": "a" * 61}, "CHANNEL_LIMIT:email:subject:61>60"),
])
def test_text_over_a_channel_limit_is_reported(kind, channel, draft, reason):
    assert distribution.content_problems(channel, kind, {"draft": draft}, live=False) == [reason]


@pytest.mark.parametrize("kind, channel, draft", [
    ("social_post", "x", {"hook": "a" * 279}),
    ("thread", "x", {"hook_post": "a" * 280, "closing_post": "b" * 280}),
    ("article", "linkedin", {"lede": "a" * 9000}),
    ("reel", "instagram", {"cold_open": "a" * 9000, "caption": "short"}),
    ("social_post", "x", {"hook": "https://example.com/" + "p" * 400}),
])
def test_text_inside_a_channel_limit_passes(kind, channel, draft):
    assert distribution.content_problems(channel, kind, {"draft": draft}, live=False) == []


def test_x_counts_wide_characters_twice():
    assert distribution.content_problems("x", "social_post", {"draft": {"hook": "字" * 141}}, live=False) == ["CHANNEL_LIMIT:x:post:282>280"]


def test_an_oversized_post_is_blocked_on_the_calendar_and_by_the_tick(monkeypatch):
    pid = new_project()["project_id"]
    _schedule_draft(monkeypatch, pid, kind="social_post", channel="x", draft={"hook": "a" * 281})
    assert _entry(pid)["readiness_reasons"] == ["CHANNEL_LIMIT:x:post:281>280"]
    assert _tick(pid)[0]["status"] == "BLOCKED"


# -- sandbox distribution ----------------------------------------------------


def test_the_sandbox_is_read_back_by_another_process(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    assert _tick(pid)[0]["status"] == "DELIVERED"
    attempt = _publications(pid)["attempts"][0]
    code = ("import sys; from services.langgraph.persistence.publication_sandbox import SandboxLedger; "
            "print(SandboxLedger(sys.argv[1])[sys.argv[2]].observed['request_hash'])")
    seen = subprocess.run([sys.executable, "-c", code, attempt["tenant_id"], attempt["idempotency_key"]],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert seen.stdout.strip() == attempt["request_hash"], seen.stderr


def test_the_sandbox_is_private_to_a_tenant(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    _tick(pid)
    attempt = _publications(pid)["attempts"][0]
    assert attempt["idempotency_key"] in SandboxLedger(attempt["tenant_id"])
    assert attempt["idempotency_key"] not in SandboxLedger("another-tenant")


def _request(tenant: str = "t", key: str = "k") -> publishing.PublicationRequest:
    return publishing.PublicationRequest(tenant_id=tenant, project_id="p", content_item_id="c", version=1, channel="linkedin",
                                         body={"text": "probe"}, idempotency_key=key)


def test_withdrawing_from_the_dry_run_really_removes_it():
    provider = publishing.DryRunProvider()
    sent = provider.publish(provider.prepare(_request()), idempotency_key="k")
    assert provider.remove(sent.external_ref) is True
    assert provider.verify(idempotency_key="k") is None
    assert provider.remove(sent.external_ref) is False


def test_the_durable_sandbox_passes_provider_qualification():
    tenant = new_project()["tenant_id"]
    key = f"probe-{_now().timestamp()}"
    result = distribution.qualify_provider(publishing.DryRunProvider(ledger=SandboxLedger(tenant)), _request(tenant, key))
    assert result.failed == ()


# -- provider qualification --------------------------------------------------


class _Duplicates(publishing.DryRunProvider):
    def publish(self, prepared, *, idempotency_key):
        self.count = getattr(self, "count", 0) + 1
        self.ledger[idempotency_key] = publishing.ProviderResult(f"post-{self.count}", {"request_hash": prepared["request_hash"]})
        return self.ledger[idempotency_key]


class _Echoes(publishing.DryRunProvider):
    """Claims every key was published, so an uncertain call would always look delivered."""

    def verify(self, *, idempotency_key):
        return self.ledger.get(idempotency_key) or publishing.ProviderResult("x", {})


class _CannotRemove(publishing.DryRunProvider):
    def remove(self, external_ref):
        return True


class _Breaks(publishing.DryRunProvider):
    def publish(self, prepared, *, idempotency_key):
        raise ConnectionError("down")


@pytest.mark.parametrize("provider, failed", [
    (_Duplicates(), "IDEMPOTENT"), (_Echoes(), "UNKNOWN_KEY_IS_ABSENT"), (_CannotRemove(), "WITHDRAWAL"), (_Breaks(), "EXTERNAL_ID"),
])
def test_a_provider_that_breaks_the_contract_does_not_qualify(provider, failed):
    assert failed in distribution.qualify_provider(provider, _request()).failed


def test_qualification_never_runs_against_a_live_provider():
    provider = _FakeLive()
    with pytest.raises(ValueError):
        distribution.qualify_provider(provider, _request())
    assert provider.publish_calls == 0


# -- live eligibility --------------------------------------------------------


def _unmet(pid: str) -> set[str]:
    (channel,) = _publications(pid)["live_eligibility"]
    assert channel["eligible"] is not bool([r for r in channel["requirements"] if not r["met"]])
    return {r["requirement"] for r in channel["requirements"] if not r["met"]}


def test_live_eligibility_is_reported_apart_from_the_dry_run(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    assert _entry(pid)["readiness"] == "READY"
    assert {"MODE", "PROVIDER", "QUALIFICATION", "DESTINATION", "SCOPES", "RATE_LIMIT", "MONITORING", "RECOVERY", "REVIEW"} <= _unmet(pid)


def test_a_registered_provider_alone_cannot_publish(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    provider = _FakeLive()
    _live(monkeypatch, provider, profile=None)
    result = _tick(pid)[0]
    assert result["status"] == "BLOCKED" and "QUALIFICATION" in result["reasons"][0]
    assert provider.publish_calls == 0


@pytest.mark.parametrize("change, requirement", [
    ({"destination_ref": ""}, "DESTINATION"),
    ({"granted_scopes": ()}, "SCOPES"),
    ({"required_scopes": ()}, "SCOPES"),
    ({"max_per_day": 0}, "RATE_LIMIT"),
    ({"monitoring_ref": ""}, "MONITORING"),
    ({"recovery_ref": ""}, "RECOVERY"),
    ({"reviewed_by": ""}, "REVIEW"),
    ({"qualification": None}, "QUALIFICATION"),
    ({"qualification": distribution.Qualification(provider="fake-live", checks={"IDEMPOTENT": False})}, "QUALIFICATION"),
    ({"qualification": dataclasses.replace(LIVE_PROFILE.qualification, provider="another")}, "QUALIFICATION"),
])
def test_each_missing_requirement_keeps_live_blocked(monkeypatch, change, requirement):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    provider = _FakeLive()
    _live(monkeypatch, provider, profile=dataclasses.replace(LIVE_PROFILE, **change))
    assert _unmet(pid) == {requirement}
    assert _tick(pid)[0]["status"] == "BLOCKED" and provider.publish_calls == 0


def test_email_cannot_go_live_without_consent_records(monkeypatch):
    provider = _FakeLive()
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "live")
    monkeypatch.setitem(publishing._LIVE_PROVIDERS, "email", provider)
    monkeypatch.setitem(publishing._LIVE_PROFILES, "email", LIVE_PROFILE)
    assert "CONSENT" in (publishing.publication_unavailable_reason("email") or "")


def test_the_live_registries_ship_empty():
    assert publishing._LIVE_PROVIDERS == {} and publishing._LIVE_PROFILES == {}


def test_live_refuses_an_unwritten_draft_and_paid_placements():
    assert distribution.content_problems("linkedin", "social_post", {"variant": {"sections": ["hook"]}}, live=True) == ["CONTENT_NOT_AUTHORED"]
    assert distribution.content_problems("linkedin", "paid_creative", {"draft": {"headline": "x"}}, live=True) == ["PAID_PLACEMENT_NOT_AUTHORIZED"]


def test_live_respects_the_reviewed_daily_limit(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    provider = _FakeLive()
    provider.name = f"fake-{pid}"
    profile = dataclasses.replace(LIVE_PROFILE, max_per_day=1,
                                  qualification=dataclasses.replace(LIVE_PROFILE.qualification, provider=provider.name))
    _live(monkeypatch, provider, profile=profile)
    assert _tick(pid)[0]["status"] == "DELIVERED"
    _scheduled(monkeypatch, pid, when=_past())
    second = [r for r in _tick(pid) if r["status"] != "DELIVERED"]
    assert second[0]["reasons"] == ["RATE_LIMIT_REACHED:1/day"] and provider.publish_calls == 1


def test_the_permit_names_the_live_destination(monkeypatch):
    pid = new_project()["project_id"]
    _scheduled(monkeypatch, pid, when=_past())
    _live(monkeypatch, _FakeLive())
    _tick(pid)
    receipts = _publications(pid)["attempts"][0]["receipts"]
    permit = next(r for r in receipts if r["kind"] == "dispatch_permit")["payload"]
    assert f"destination:{LIVE_PROFILE.destination_ref}" in permit["tool_contract_refs"]


def test_work_already_sent_is_read_back_even_if_eligibility_is_withdrawn(monkeypatch):
    provider = _FakeLive()
    monkeypatch.setenv("AMC_PUBLICATION_MODE", "live")
    monkeypatch.setitem(publishing._LIVE_PROVIDERS, "linkedin", provider)
    with pytest.raises(publishing.PublicationBlocked):
        publishing.resolve_provider("linkedin")
    assert publishing.resolve_provider("linkedin", read_only=True) is provider
    assert provider.mode is ProviderMode.LIVE
