"""Public-URL object storage resolvers (capability #6).

This package does NOT introduce a second artifact store. Bytes already live in
the canonical content-addressed store (``persistence/artifacts.py``:
``artifact_objects`` / ``amc_artifact_versions``). What was missing for
provider publishing — specifically Instagram's two-step ``/media`` →
``/media_publish`` flow, which requires a publicly fetchable ``image_url`` — is
a way to hand an *existing* stored object a reviewed, time-boxed, publicly
reachable URL.

Fail-closed by default: the ``local`` backend serves files from a filesystem
path that Meta's servers cannot reach, so its resolver reports itself
unavailable and :func:`resolve_public_url` refuses. A public URL only exists
once a remote object-storage adapter (Cloudflare R2, via a public bucket base
or a presigned GET) is configured with real credentials. Enabling that is a
deliberate, separate change: ``AMC_OBJECT_STORAGE_BACKEND=r2`` still fails
``verify_production_readiness`` today (the gate in ``app/config.py`` is left
untouched here), so this layer is inert in production until the operator wires
it on purpose.
"""

from __future__ import annotations

from .base import (
    AvailabilityResult,
    PublicUrlGrant,
    PublicUrlRequest,
    PublicUrlResolver,
    PublicUrlError,
    StorageNotConfigured,
    get_public_url_resolver,
    resolve_public_url,
)
from .local import LocalFilesystemResolver
from .mock import MockPublicUrlResolver
from .r2 import R2PublicUrlResolver

__all__ = [
    "AvailabilityResult",
    "PublicUrlGrant",
    "PublicUrlRequest",
    "PublicUrlResolver",
    "PublicUrlError",
    "StorageNotConfigured",
    "get_public_url_resolver",
    "resolve_public_url",
    "LocalFilesystemResolver",
    "MockPublicUrlResolver",
    "R2PublicUrlResolver",
]
