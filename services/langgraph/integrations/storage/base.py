"""Resolver contract and fail-closed orchestration for public object URLs.

Flow: ``availability -> object_exists -> build_url``. A resolver that is not
configured (no reviewed remote adapter, or missing credentials) reports
``availability().ok == False`` and :func:`resolve_public_url` raises
:class:`StorageNotConfigured` before any URL is produced. The object must
already exist in the canonical artifact store, so a public URL can never point
at bytes the store never accepted.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

OBJECT_STORAGE_ENV = "AMC_OBJECT_STORAGE_BACKEND"


class StorageNotConfigured(RuntimeError):
    """No reviewed, credentialed public-URL adapter is available (fail-closed)."""


class PublicUrlError(RuntimeError):
    """A contained resolution failure (missing object, provider fault)."""


@dataclass(frozen=True, slots=True)
class PublicUrlRequest:
    tenant_id: str
    object_id: str  # content-addressed sha256 key in the artifact store
    content_type: str = "application/octet-stream"
    purpose: str = "provider_fetch"
    ttl_seconds: int = 3600


@dataclass(frozen=True, slots=True)
class PublicUrlGrant:
    url: str
    backend: str
    object_id: str
    purpose: str
    expires_at: str | None = None  # ISO8601; None for a stable public-base URL


@dataclass(frozen=True, slots=True)
class AvailabilityResult:
    ok: bool
    backend: str
    reasons: tuple[str, ...] = field(default_factory=tuple)


@runtime_checkable
class PublicUrlResolver(Protocol):
    """Grants a publicly fetchable URL for an already-stored artifact object."""

    backend: str

    def availability(self) -> AvailabilityResult: ...

    def object_exists(self, tenant_id: str, object_id: str) -> bool: ...

    def build_url(self, request: PublicUrlRequest) -> PublicUrlGrant: ...


def resolve_public_url(resolver: PublicUrlResolver, request: PublicUrlRequest) -> PublicUrlGrant:
    """Fail-closed resolution: refuse unless configured and the object exists."""
    availability = resolver.availability()
    if not availability.ok:
        reason = "; ".join(availability.reasons) or f"{resolver.backend} public hosting is not configured"
        raise StorageNotConfigured(reason)
    if not resolver.object_exists(request.tenant_id, request.object_id):
        raise PublicUrlError(f"object {request.object_id!r} is not present in the artifact store")
    return resolver.build_url(request)


def get_public_url_resolver() -> PublicUrlResolver:
    """Resolve the configured resolver. Defaults to the fail-closed local one.

    ``AMC_OBJECT_STORAGE_BACKEND=r2`` selects the R2 resolver, reusing the
    canonical artifact backend for existence checks. That value still fails
    ``verify_production_readiness`` until the gate is deliberately relaxed, so
    this factory never silently enables public hosting in production.
    """
    backend = (os.environ.get(OBJECT_STORAGE_ENV) or "local").strip().lower()
    if backend == "r2":
        from .r2 import build_default_r2_resolver

        return build_default_r2_resolver()
    from .local import LocalFilesystemResolver

    return LocalFilesystemResolver()
