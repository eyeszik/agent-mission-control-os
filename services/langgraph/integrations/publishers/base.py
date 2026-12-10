"""Adapter contract, registry and idempotent dispatch orchestration.

The dispatch flow mirrors the build plan: ``validate -> (dry_run stop) ->
reserve -> publish -> complete/fail -> verify``. Idempotency uses the canonical
store through an injected :class:`IdempotencyGateway`, so a replay of the same
key returns the stored receipt instead of publishing again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from services.langgraph.persistence.idempotency import hash_payload

from .idempotency_gateway import IdempotencyGateway

PublicationMode = Literal["dry_run", "live"]
DispatchStatus = Literal[
    "validated_dry_run",
    "delivered",
    "failed",
    "blocked",
    "replayed",
    "in_progress",
    "conflict",
]

SCOPE_PREFIX = "publication"


class PublisherError(RuntimeError):
    """A contained provider-side failure (recorded, never silently swallowed)."""


class PublisherNotConfigured(PublisherError):
    """Raised when a live publish is attempted with no transport/credentials."""


@dataclass(frozen=True, slots=True)
class PublicationRequest:
    provider: str
    tenant_id: str
    project_id: str
    idempotency_key: str
    payload: dict
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class PublicationReceipt:
    provider: str
    remote_id: str
    permalink: str | None = None
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    ok: bool
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VerificationResult:
    verified: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    status: DispatchStatus
    receipt: PublicationReceipt | None = None
    reason: str | None = None


class PublicationAdapter(Protocol):
    """A provider adapter. ``publish`` is the only method with external effect."""

    provider: str

    def validate(self, payload: dict) -> ValidationResult: ...

    def publish(self, request: PublicationRequest) -> PublicationReceipt: ...

    def verify(self, receipt: PublicationReceipt) -> VerificationResult: ...


_REGISTRY: dict[str, PublicationAdapter] = {}


def register_adapter(adapter: PublicationAdapter) -> None:
    if not getattr(adapter, "provider", ""):
        raise ValueError("adapter.provider is required")
    if adapter.provider in _REGISTRY:
        raise ValueError(f"adapter already registered for provider {adapter.provider!r}")
    _REGISTRY[adapter.provider] = adapter


def get_adapter(provider: str) -> PublicationAdapter | None:
    return _REGISTRY.get(provider)


def clear_registry() -> None:
    """Test-only: reset registered adapters between cases."""
    _REGISTRY.clear()


def _scope(provider: str) -> str:
    return f"{SCOPE_PREFIX}:{provider}"


def _receipt_to_dict(receipt: PublicationReceipt) -> dict:
    return {
        "provider": receipt.provider,
        "remote_id": receipt.remote_id,
        "permalink": receipt.permalink,
        "raw": receipt.raw,
    }


def _receipt_from_dict(data: dict) -> PublicationReceipt:
    return PublicationReceipt(
        provider=data["provider"],
        remote_id=data["remote_id"],
        permalink=data.get("permalink"),
        raw=data.get("raw") or {},
    )


def _reserved_outcome(state: str, record: dict) -> DispatchOutcome | None:
    """Map a non-``new`` reservation state to a terminal outcome (no publish)."""
    if state == "replay":
        return DispatchOutcome("replayed", receipt=_receipt_from_dict(record["result"]))
    if state == "in_progress":
        return DispatchOutcome("in_progress", reason="reservation already in progress")
    if state == "conflict":
        return DispatchOutcome("conflict", reason="idempotency key reused with a different payload")
    return None


def dispatch_publication(
    adapter: PublicationAdapter,
    request: PublicationRequest,
    gateway: IdempotencyGateway,
    *,
    mode: PublicationMode,
) -> DispatchOutcome:
    """Validate, then (dry-run) stop or (live) publish exactly once via the gateway."""
    validation = adapter.validate(request.payload)
    if not validation.ok:
        return DispatchOutcome("blocked", reason="; ".join(validation.errors))
    if mode == "dry_run":
        return DispatchOutcome("validated_dry_run")
    return _dispatch_live(adapter, request, gateway)


def _dispatch_live(
    adapter: PublicationAdapter, request: PublicationRequest, gateway: IdempotencyGateway
) -> DispatchOutcome:
    scope = _scope(request.provider)
    reservation = gateway.reserve(scope, request.idempotency_key, hash_payload(request.payload))
    early = _reserved_outcome(reservation["state"], reservation.get("record") or {})
    if early is not None:
        return early
    return _publish_and_verify(adapter, request, gateway, scope)


def _publish_and_verify(
    adapter: PublicationAdapter, request: PublicationRequest, gateway: IdempotencyGateway, scope: str
) -> DispatchOutcome:
    try:
        receipt = adapter.publish(request)
    except PublisherError as exc:
        gateway.fail(scope, request.idempotency_key, type(exc).__name__)
        return DispatchOutcome("failed", reason=str(exc))
    gateway.complete(scope, request.idempotency_key, _receipt_to_dict(receipt))
    verification = adapter.verify(receipt)
    if verification.verified:
        return DispatchOutcome("delivered", receipt=receipt)
    return DispatchOutcome("failed", receipt=receipt, reason=verification.detail)
