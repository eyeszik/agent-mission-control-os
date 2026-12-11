"""Public-URL object storage resolver (capability #6) — inert/fail-closed tests.

No network and no boto3 are exercised: the R2 resolver takes its existence
backend and presigner by injection. The real artifact store is used only for
local, on-disk existence checks.
"""

from __future__ import annotations

import pytest

from services.langgraph.app import config
from services.langgraph.integrations.storage import (
    LocalFilesystemResolver,
    MockPublicUrlResolver,
    PublicUrlError,
    PublicUrlRequest,
    R2PublicUrlResolver,
    StorageNotConfigured,
    get_public_url_resolver,
    resolve_public_url,
)

TENANT = "11111111-1111-1111-1111-111111111111"
PROJECT = "22222222-2222-2222-2222-222222222222"
OBJ = "a" * 64  # a plausible sha256 object id


def _r2(**overrides):
    kwargs = dict(
        account_id="acct",
        access_key_id="ak",
        secret_access_key="sk",
        bucket="bkt",
    )
    kwargs.update(overrides)
    return R2PublicUrlResolver(**kwargs)


class _FakeBackend:
    def __init__(self, known: set[tuple[str, str]]) -> None:
        self._known = known

    def exists(self, tenant_id: str, object_id: str) -> bool:
        return (tenant_id, object_id) in self._known


# --- local backend: fail closed -------------------------------------------
def test_local_resolver_is_unavailable_and_refuses():
    resolver = LocalFilesystemResolver()
    availability = resolver.availability()
    assert availability.ok is False
    assert availability.reasons  # a human-readable reason is given
    with pytest.raises(StorageNotConfigured):
        resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ))


def test_factory_defaults_to_local(monkeypatch):
    monkeypatch.delenv("AMC_OBJECT_STORAGE_BACKEND", raising=False)
    resolver = get_public_url_resolver()
    assert isinstance(resolver, LocalFilesystemResolver)
    assert resolver.availability().ok is False


# --- r2 availability --------------------------------------------------------
def test_r2_missing_credentials_lists_them():
    resolver = R2PublicUrlResolver(
        account_id="",
        access_key_id="",
        secret_access_key="",
        bucket="",
        public_base_url="https://cdn.example.com",
        existence_backend=_FakeBackend(set()),
    )
    availability = resolver.availability()
    assert availability.ok is False
    joined = "; ".join(availability.reasons)
    for var in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"):
        assert var in joined


def test_r2_creds_but_no_base_and_no_presigner_is_unavailable():
    resolver = _r2(existence_backend=_FakeBackend(set()))
    availability = resolver.availability()
    assert availability.ok is False
    assert any("presigner" in r for r in availability.reasons)


def test_r2_without_existence_backend_is_unavailable():
    resolver = _r2(public_base_url="https://cdn.example.com")
    assert resolver.availability().ok is False


# --- r2 public-base mode ----------------------------------------------------
def test_r2_public_base_builds_stable_url_when_object_exists():
    resolver = _r2(
        public_base_url="https://cdn.example.com/",  # trailing slash normalized
        existence_backend=_FakeBackend({(TENANT, OBJ)}),
    )
    assert resolver.availability().ok is True
    grant = resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ, purpose="instagram_container"))
    assert grant.url == f"https://cdn.example.com/{TENANT}/{OBJ}"
    assert grant.expires_at is None
    assert grant.backend == "r2"
    assert grant.purpose == "instagram_container"


def test_r2_public_base_refuses_missing_object():
    resolver = _r2(
        public_base_url="https://cdn.example.com",
        existence_backend=_FakeBackend(set()),
    )
    with pytest.raises(PublicUrlError):
        resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ))


def test_r2_public_url_does_not_leak_secret():
    resolver = _r2(
        public_base_url="https://cdn.example.com",
        existence_backend=_FakeBackend({(TENANT, OBJ)}),
    )
    grant = resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ))
    assert "sk" not in grant.url.replace(OBJ, "")  # secret_access_key value absent


# --- r2 presign mode --------------------------------------------------------
def test_r2_presign_mode_sets_expiry_and_calls_presigner():
    calls: list[tuple[str, int, str]] = []

    def fake_presigner(key: str, ttl: int, content_type: str) -> str:
        calls.append((key, ttl, content_type))
        return f"https://signed.example.com/{key}?X-Expires={ttl}"

    resolver = _r2(
        existence_backend=_FakeBackend({(TENANT, OBJ)}),
        presigner=fake_presigner,
    )
    assert resolver.availability().ok is True
    grant = resolve_public_url(
        resolver,
        PublicUrlRequest(TENANT, OBJ, content_type="image/png", ttl_seconds=600),
    )
    assert calls == [(f"{TENANT}/{OBJ}", 600, "image/png")]
    assert grant.expires_at is not None
    assert grant.url.startswith("https://signed.example.com/")


# --- mock resolver ----------------------------------------------------------
def test_mock_resolver_roundtrip_records_call():
    resolver = MockPublicUrlResolver()
    resolver.add_object(TENANT, OBJ)
    grant = resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ))
    assert grant.url.endswith(f"/{TENANT}/{OBJ}")
    assert resolver.url_calls and resolver.url_calls[0].object_id == OBJ


def test_mock_resolver_unknown_object_raises():
    resolver = MockPublicUrlResolver()
    with pytest.raises(PublicUrlError):
        resolve_public_url(resolver, PublicUrlRequest(TENANT, OBJ))


# --- integration with the real (local) artifact store -----------------------
def test_r2_resolver_sees_real_stored_object(tmp_path, monkeypatch):
    """Reuse the canonical store for existence; no parallel store is introduced."""
    monkeypatch.setenv("AMC_DATABASE_BACKEND", "sqlite")
    monkeypatch.setenv("AMC_ARTIFACT_BACKEND", "local")
    monkeypatch.setenv("AMC_ARTIFACT_ROOT", str(tmp_path / "artifacts"))

    from services.langgraph.persistence.artifacts import artifact_storage_backend, store_artifact

    stored = store_artifact(TENANT, PROJECT, kind="media_asset", content=b"\x89PNG fake bytes", content_type="image/png")
    object_id = stored["object_id"]

    resolver = _r2(
        public_base_url="https://cdn.example.com",
        existence_backend=artifact_storage_backend(),
    )
    grant = resolve_public_url(resolver, PublicUrlRequest(TENANT, object_id, content_type="image/png"))
    assert grant.url == f"https://cdn.example.com/{TENANT}/{object_id}"

    # a never-stored object id is refused
    with pytest.raises(PublicUrlError):
        resolve_public_url(resolver, PublicUrlRequest(TENANT, "f" * 64))


# --- the adapter's existence must NOT auto-enable production ----------------
def test_r2_object_storage_still_fails_production_readiness(monkeypatch):
    monkeypatch.setenv("AMC_ENV", "production")
    monkeypatch.setenv("AMC_OBJECT_STORAGE_BACKEND", "r2")
    errors = config.production_config_errors()
    assert any("AMC_OBJECT_STORAGE_BACKEND" in e for e in errors), errors
