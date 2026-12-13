"""In-memory resolver for tests — no network, deterministic URLs."""

from __future__ import annotations

from dataclasses import dataclass, field

from .base import AvailabilityResult, PublicUrlGrant, PublicUrlRequest


@dataclass
class MockPublicUrlResolver:
    backend: str = "mock"
    available: bool = True
    known_objects: set[tuple[str, str]] = field(default_factory=set)
    base_url: str = "https://mock.invalid/objects"
    url_calls: list[PublicUrlRequest] = field(default_factory=list)

    def add_object(self, tenant_id: str, object_id: str) -> None:
        self.known_objects.add((tenant_id, object_id))

    def availability(self) -> AvailabilityResult:
        if self.available:
            return AvailabilityResult(ok=True, backend=self.backend)
        return AvailabilityResult(ok=False, backend=self.backend, reasons=("mock resolver disabled",))

    def object_exists(self, tenant_id: str, object_id: str) -> bool:
        return (tenant_id, object_id) in self.known_objects

    def build_url(self, request: PublicUrlRequest) -> PublicUrlGrant:
        self.url_calls.append(request)
        return PublicUrlGrant(
            url=f"{self.base_url}/{request.tenant_id}/{request.object_id}",
            backend=self.backend,
            object_id=request.object_id,
            purpose=request.purpose,
            expires_at=None,
        )
