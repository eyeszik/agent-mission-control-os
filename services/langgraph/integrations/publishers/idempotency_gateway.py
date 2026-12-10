"""Idempotency gateway over the canonical store (no parallel store).

``dispatch_publication`` depends on this narrow protocol so the live path can be
unit-tested against the real reservation lifecycle. The only production
implementation delegates straight to ``persistence.idempotency`` — this adds no
new table, store or migration.
"""

from __future__ import annotations

from typing import Protocol

from services.langgraph.persistence.idempotency import (
    complete_idempotency,
    fail_idempotency,
    reserve_idempotency,
)


class IdempotencyGateway(Protocol):
    def reserve(self, scope: str, key: str, request_hash: str) -> dict: ...

    def complete(self, scope: str, key: str, result: dict) -> bool: ...

    def fail(self, scope: str, key: str, error: str) -> bool: ...


class PersistentIdempotencyGateway:
    """Delegates to the canonical idempotency store."""

    def reserve(self, scope: str, key: str, request_hash: str) -> dict:
        return reserve_idempotency(scope, key, request_hash)

    def complete(self, scope: str, key: str, result: dict) -> bool:
        return complete_idempotency(scope, key, result)

    def fail(self, scope: str, key: str, error: str) -> bool:
        return fail_idempotency(scope, key, error)
