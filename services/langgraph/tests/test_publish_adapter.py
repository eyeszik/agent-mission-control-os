"""Inert publishing adapter layer: dispatch, idempotency and Meta builders.

Everything here runs in ``dry_run``/mock or against the canonical idempotency
store (sqlite in the harness). No test performs a real external publish.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.integrations.publishers import (
    MockPublicationAdapter,
    PersistentIdempotencyGateway,
    PublicationRequest,
    PublisherNotConfigured,
    clear_registry,
    dispatch_publication,
    get_adapter,
    register_adapter,
)
from services.langgraph.integrations.publishers.meta import (
    GRAPH_HOST,
    MetaPublicationAdapter,
    build_facebook_page_request,
)


def _request(message: str = "hello world", key: str | None = None) -> PublicationRequest:
    return PublicationRequest(
        provider="mock",
        tenant_id="tenant-1",
        project_id="proj-1",
        idempotency_key=key or uuid4().hex,
        payload={"message": message},
    )


@pytest.fixture
def gateway() -> PersistentIdempotencyGateway:
    return PersistentIdempotencyGateway()


def test_dry_run_validates_without_publishing(gateway):
    adapter = MockPublicationAdapter()
    outcome = dispatch_publication(adapter, _request(), gateway, mode="dry_run")
    assert outcome.status == "validated_dry_run"
    assert adapter.publish_calls == []


def test_invalid_payload_is_blocked(gateway):
    adapter = MockPublicationAdapter()
    bad = PublicationRequest("mock", "t", "p", uuid4().hex, payload={})
    outcome = dispatch_publication(adapter, bad, gateway, mode="dry_run")
    assert outcome.status == "blocked"
    assert "message is required" in (outcome.reason or "")
    assert adapter.publish_calls == []


def test_live_publish_delivers_and_verifies(gateway):
    adapter = MockPublicationAdapter()
    outcome = dispatch_publication(adapter, _request(), gateway, mode="live")
    assert outcome.status == "delivered"
    assert outcome.receipt is not None and outcome.receipt.remote_id == "mock-1"
    assert len(adapter.publish_calls) == 1


def test_idempotent_replay_does_not_double_publish(gateway):
    adapter = MockPublicationAdapter()
    request = _request(key=uuid4().hex)
    first = dispatch_publication(adapter, request, gateway, mode="live")
    second = dispatch_publication(adapter, request, gateway, mode="live")
    assert first.status == "delivered"
    assert second.status == "replayed"
    assert second.receipt is not None and second.receipt.remote_id == "mock-1"
    assert len(adapter.publish_calls) == 1  # the retry did NOT publish again


def test_publish_failure_is_contained_and_retryable(gateway):
    adapter = MockPublicationAdapter(fail_next=True)
    request = _request(key=uuid4().hex)
    failed = dispatch_publication(adapter, request, gateway, mode="live")
    assert failed.status == "failed"
    assert len(adapter.publish_calls) == 1
    adapter.fail_next = False
    retry = dispatch_publication(adapter, request, gateway, mode="live")
    assert retry.status == "delivered"
    assert len(adapter.publish_calls) == 2  # a failed reservation may be retried


def test_verification_failure_reports_failed(gateway):
    adapter = MockPublicationAdapter(verify_ok=False)
    outcome = dispatch_publication(adapter, _request(key=uuid4().hex), gateway, mode="live")
    assert outcome.status == "failed"
    assert "read-back" in (outcome.reason or "")


def test_reused_key_with_different_payload_conflicts(gateway):
    adapter = MockPublicationAdapter()
    key = uuid4().hex
    dispatch_publication(adapter, _request("first", key=key), gateway, mode="live")
    conflict = dispatch_publication(adapter, _request("second", key=key), gateway, mode="live")
    assert conflict.status == "conflict"
    assert len(adapter.publish_calls) == 1


def test_registry_register_get_and_reject_duplicate():
    clear_registry()
    try:
        adapter = MockPublicationAdapter(provider="demo")
        register_adapter(adapter)
        assert get_adapter("demo") is adapter
        with pytest.raises(ValueError):
            register_adapter(MockPublicationAdapter(provider="demo"))
    finally:
        clear_registry()


def test_meta_facebook_request_builder_redacts_token():
    prepared = build_facebook_page_request("12345", "launch day", "SECRET_TOKEN", link="https://x.test")
    assert prepared.method == "POST"
    assert prepared.url.endswith("/12345/feed")
    assert GRAPH_HOST in prepared.url
    assert prepared.params["access_token"] == "SECRET_TOKEN"
    assert prepared.params["link"] == "https://x.test"
    assert "access_token" not in prepared.redacted_params  # never logged/persisted


def test_meta_validation_facebook_and_instagram():
    meta = MetaPublicationAdapter()
    assert meta.validate({"surface": "facebook_page", "page_id": "1", "message": "hi"}).ok
    assert not meta.validate({"surface": "facebook_page"}).ok
    assert meta.validate(
        {"surface": "instagram", "ig_user_id": "1", "image_url": "https://cdn.test/a.jpg"}
    ).ok
    assert not meta.validate({"surface": "instagram", "ig_user_id": "1", "image_url": "http://insecure"}).ok
    assert not meta.validate({"surface": "tiktok"}).ok


def test_meta_publish_is_fail_closed_without_transport():
    meta = MetaPublicationAdapter()
    request = PublicationRequest(
        "meta", "t", "p", uuid4().hex,
        payload={"surface": "facebook_page", "page_id": "1", "message": "hi"},
    )
    with pytest.raises(PublisherNotConfigured):
        meta.publish(request)


def test_meta_facebook_live_path_with_injected_fake_transport():
    """Exercises the live FB mapping with a FAKE in-memory transport (no network)."""
    captured: dict = {}

    def fake_transport(prepared) -> dict:
        captured["url"] = prepared.url
        captured["redacted"] = prepared.redacted_params
        return {"id": "998877"}

    meta = MetaPublicationAdapter(token_provider=lambda: "TOKEN", transport=fake_transport)
    request = PublicationRequest(
        "meta", "t", "p", uuid4().hex,
        payload={"surface": "facebook_page", "page_id": "42", "message": "hi"},
    )
    receipt = meta.publish(request)
    assert receipt.remote_id == "998877"
    assert receipt.permalink == "https://www.facebook.com/998877"
    assert captured["url"].endswith("/42/feed")
    assert "access_token" not in captured["redacted"]
    assert meta.verify(receipt).verified
