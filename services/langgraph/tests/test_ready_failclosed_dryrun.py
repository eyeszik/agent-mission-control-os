"""Production readiness fail-closed dry-run for the publishing go-live path.

Complements ``test_runtime_config.py`` by pinning the publication/paid-media
gates that matter for #1, and proves the adapter's dry-run path produces no
external effect. No deployment, no live credentials, no external call.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from services.langgraph.app.config import production_config_errors
from services.langgraph.integrations.publishers import (
    MockPublicationAdapter,
    PersistentIdempotencyGateway,
    PublicationRequest,
    dispatch_publication,
)
from services.langgraph.integrations.publishers.meta import MetaPublicationAdapter

_BASE_PROD_ENV = {
    "AMC_ENV": "production",
    "AMC_AUTH_MODE": "supabase",
    "AMC_DATABASE_BACKEND": "postgres",
    "DATABASE_URL": "postgresql://user:pass@db.internal:5432/amc",
    "SUPABASE_URL": "https://project.supabase.co",
    "SUPABASE_PUBLISHABLE_KEY": "pk_test_123",
    "AMC_CORS_ALLOWED_ORIGINS": "https://app.example.com",
    "AMC_PUBLICATION_MODE": "disabled",
    "AMC_PAID_MEDIA_MODE": "disabled",
}


@pytest.fixture
def prod_env(monkeypatch):
    def apply(**overrides: str) -> None:
        values = {**_BASE_PROD_ENV, **overrides}
        for key, value in values.items():
            monkeypatch.setenv(key, value)
        # conftest enables these for local tests; they must be off in production.
        monkeypatch.delenv("AMC_ALLOW_SELF_APPROVAL", raising=False)
        monkeypatch.setenv("AMC_OBJECT_STORAGE_BACKEND", "local")
    return apply


def test_fully_configured_production_is_ready(prod_env):
    prod_env()
    assert production_config_errors() == []


def test_publication_dry_run_is_allowed_in_production(prod_env):
    prod_env(AMC_PUBLICATION_MODE="dry_run")
    assert production_config_errors() == []  # Phase A (dry-run in prod) is permitted


def test_publication_live_is_blocked_until_adapter(prod_env):
    prod_env(AMC_PUBLICATION_MODE="live")
    errors = production_config_errors()
    assert any("AMC_PUBLICATION_MODE cannot be live" in e for e in errors)


def test_paid_media_live_is_blocked(prod_env):
    prod_env(AMC_PAID_MEDIA_MODE="live")
    errors = production_config_errors()
    assert any("AMC_PAID_MEDIA_MODE must remain disabled" in e for e in errors)


def test_wrong_auth_mode_and_backend_fail_closed(prod_env):
    prod_env(AMC_AUTH_MODE="local", AMC_DATABASE_BACKEND="sqlite")
    errors = production_config_errors()
    assert any("AMC_AUTH_MODE must be supabase" in e for e in errors)
    assert any("AMC_DATABASE_BACKEND must be postgres" in e for e in errors)


def test_adapter_dry_run_has_no_external_effect(prod_env):
    prod_env(AMC_PUBLICATION_MODE="dry_run")
    adapter = MockPublicationAdapter()
    request = PublicationRequest("mock", "t", "p", uuid4().hex, payload={"message": "hi"})
    outcome = dispatch_publication(adapter, request, PersistentIdempotencyGateway(), mode="dry_run")
    assert outcome.status == "validated_dry_run"
    assert adapter.publish_calls == []


def test_meta_adapter_cannot_publish_live_without_credentials():
    meta = MetaPublicationAdapter()
    assert meta.transport is None and meta.token_provider is None
