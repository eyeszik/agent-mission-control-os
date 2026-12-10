"""Network-free mock adapter for tests and dry-run wiring checks."""

from __future__ import annotations

from dataclasses import dataclass, field

from .base import (
    PublicationReceipt,
    PublicationRequest,
    PublisherError,
    ValidationResult,
    VerificationResult,
)


@dataclass
class MockPublicationAdapter:
    """Records publish calls; never touches the network.

    ``publish_calls`` lets a test assert exactly-once publishing on replay.
    """

    provider: str = "mock"
    fail_next: bool = False
    verify_ok: bool = True
    publish_calls: list[PublicationRequest] = field(default_factory=list)
    _published: dict[str, str] = field(default_factory=dict)

    def validate(self, payload: dict) -> ValidationResult:
        if not payload.get("message"):
            return ValidationResult(False, ("message is required",))
        return ValidationResult(True)

    def publish(self, request: PublicationRequest) -> PublicationReceipt:
        self.publish_calls.append(request)
        if self.fail_next:
            raise PublisherError("simulated provider failure")
        remote_id = f"mock-{len(self.publish_calls)}"
        self._published[remote_id] = str(request.payload.get("message", ""))
        return PublicationReceipt(self.provider, remote_id, f"https://mock.local/{remote_id}", {"ok": True})

    def verify(self, receipt: PublicationReceipt) -> VerificationResult:
        if self.verify_ok and receipt.remote_id in self._published:
            return VerificationResult(True)
        return VerificationResult(False, "post not found on read-back")
