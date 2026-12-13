"""Local filesystem resolver — deliberately fail-closed for public URLs.

The local artifact backend stores bytes on a filesystem path that an external
provider (e.g. Meta fetching an Instagram ``image_url``) cannot reach. Rather
than fabricate a ``file://`` or loopback URL that would silently fail at the
provider, this resolver reports itself unavailable, so :func:`resolve_public_url`
refuses and the caller (Instagram publish) stays blocked by design.
"""

from __future__ import annotations

from .base import AvailabilityResult, PublicUrlGrant, PublicUrlRequest, StorageNotConfigured

_UNAVAILABLE_REASON = (
    "local filesystem artifacts are not publicly reachable; a reviewed remote "
    "object-storage adapter (AMC_OBJECT_STORAGE_BACKEND=r2 with credentials) is "
    "required before a provider-fetchable URL can be issued"
)


class LocalFilesystemResolver:
    backend = "local"

    def availability(self) -> AvailabilityResult:
        return AvailabilityResult(ok=False, backend=self.backend, reasons=(_UNAVAILABLE_REASON,))

    def object_exists(self, tenant_id: str, object_id: str) -> bool:
        # Existence is irrelevant while the backend cannot serve a public URL.
        return False

    def build_url(self, request: PublicUrlRequest) -> PublicUrlGrant:
        raise StorageNotConfigured(_UNAVAILABLE_REASON)
