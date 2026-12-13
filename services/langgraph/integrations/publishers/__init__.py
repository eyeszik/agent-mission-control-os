"""Provider-generic publishing adapter layer (inert).

This package is additive and does not modify the fail-closed seam in
``integrations/publication.py`` (which is integrity-manifest-tracked and still
hard-stops live publishing). Nothing here can produce an external effect:

* The real ``publication.py`` ``live`` branch is unchanged, so this layer is
  not yet reachable from a run.
* ``dispatch_publication`` only ever runs an adapter's ``publish`` in ``live``
  mode, and the only real adapter (:mod:`meta`) fails closed without an
  injected transport + token, neither of which exists until Meta app review,
  credentials and the production readiness gate are deliberately changed.

What it provides today: the adapter contract, a registry, idempotent dispatch
orchestration built on the canonical idempotency store (no parallel store), a
network-free mock adapter and Meta request-builders/validators — all unit
tested in ``dry_run``/mock only.
"""

from __future__ import annotations

from .base import (
    DispatchOutcome,
    PublicationAdapter,
    PublicationReceipt,
    PublicationRequest,
    PublisherError,
    PublisherNotConfigured,
    ValidationResult,
    VerificationResult,
    clear_registry,
    dispatch_publication,
    get_adapter,
    register_adapter,
)
from .idempotency_gateway import IdempotencyGateway, PersistentIdempotencyGateway
from .mock import MockPublicationAdapter

__all__ = [
    "DispatchOutcome",
    "PublicationAdapter",
    "PublicationReceipt",
    "PublicationRequest",
    "PublisherError",
    "PublisherNotConfigured",
    "ValidationResult",
    "VerificationResult",
    "clear_registry",
    "dispatch_publication",
    "get_adapter",
    "register_adapter",
    "IdempotencyGateway",
    "PersistentIdempotencyGateway",
    "MockPublicationAdapter",
]
