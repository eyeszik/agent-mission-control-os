"""Cloudflare R2 public-URL resolver (S3-compatible), injectable and inert by default.

Two ways to hand an external provider a fetchable URL for an object already in
the artifact store:

* **public-base** — the bucket is exposed on a public domain (an ``r2.dev``
  address or a custom domain). The URL is the stable
  ``{R2_PUBLIC_BASE_URL}/{tenant}/{object_id}`` and does not expire.
* **presigned GET** — no public domain; a short-lived signed URL is minted via
  ``boto3``'s ``generate_presigned_url``. It carries an expiry.

Both require real R2 credentials. The resolver takes an existence-check backend
and (for the presign path) a presigner by injection, so tests exercise it with
no network and no ``boto3``. :func:`build_default_r2_resolver` wires the real
dependencies from the environment, reusing the canonical artifact backend for
existence — it never opens a second store.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

from .base import (
    AvailabilityResult,
    PublicUrlGrant,
    PublicUrlRequest,
    StorageNotConfigured,
)

# (key, ttl_seconds, content_type) -> signed URL
Presigner = Callable[[str, int, str], str]

_R2_REQUIRED_ENV = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


class ExistenceBackend(Protocol):
    def exists(self, tenant_id: str, object_id: str) -> bool: ...


class R2PublicUrlResolver:
    backend = "r2"

    def __init__(
        self,
        *,
        account_id: str,
        access_key_id: str,
        secret_access_key: str,
        bucket: str,
        public_base_url: str | None = None,
        existence_backend: ExistenceBackend | None = None,
        presigner: Presigner | None = None,
    ) -> None:
        self._account_id = account_id
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._bucket = bucket
        self._public_base_url = (public_base_url or "").rstrip("/") or None
        self._existence_backend = existence_backend
        self._presigner = presigner

    # -- introspection -------------------------------------------------------
    def _missing_credentials(self) -> tuple[str, ...]:
        present = {
            "R2_ACCOUNT_ID": self._account_id,
            "R2_ACCESS_KEY_ID": self._access_key_id,
            "R2_SECRET_ACCESS_KEY": self._secret_access_key,
            "R2_BUCKET": self._bucket,
        }
        return tuple(name for name in _R2_REQUIRED_ENV if not present[name])

    def availability(self) -> AvailabilityResult:
        reasons: list[str] = []
        missing = self._missing_credentials()
        if missing:
            reasons.append(f"missing R2 credentials: {', '.join(missing)}")
        if self._public_base_url is None and self._presigner is None:
            reasons.append(
                "no R2_PUBLIC_BASE_URL and no presigner available "
                "(set a public bucket base URL, or install boto3 for presigned GET)"
            )
        if self._existence_backend is None:
            reasons.append("no artifact backend bound for object existence checks")
        return AvailabilityResult(ok=not reasons, backend=self.backend, reasons=tuple(reasons))

    # -- resolution ----------------------------------------------------------
    def object_exists(self, tenant_id: str, object_id: str) -> bool:
        if self._existence_backend is None:
            raise StorageNotConfigured("no artifact backend bound for object existence checks")
        return self._existence_backend.exists(tenant_id, object_id)

    def _key(self, request: PublicUrlRequest) -> str:
        return f"{request.tenant_id}/{request.object_id}"

    def build_url(self, request: PublicUrlRequest) -> PublicUrlGrant:
        key = self._key(request)
        if self._public_base_url is not None:
            return PublicUrlGrant(
                url=f"{self._public_base_url}/{key}",
                backend=self.backend,
                object_id=request.object_id,
                purpose=request.purpose,
                expires_at=None,
            )
        if self._presigner is not None:
            ttl = max(1, int(request.ttl_seconds))
            url = self._presigner(key, ttl, request.content_type)
            expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
            return PublicUrlGrant(
                url=url,
                backend=self.backend,
                object_id=request.object_id,
                purpose=request.purpose,
                expires_at=expires_at,
            )
        raise StorageNotConfigured("R2 resolver has neither a public base URL nor a presigner")


def _build_boto3_presigner(
    *, account_id: str, access_key_id: str, secret_access_key: str, bucket: str
) -> Presigner | None:
    """Return a presigner backed by boto3, or None when boto3 is absent.

    Returning None (rather than raising) lets ``availability()`` report the
    gap as a reason instead of exploding at import time — fail-closed, legible.
    """
    try:
        import boto3  # noqa: PLC0415  (lazy: optional dependency)
    except ImportError:
        return None

    client = boto3.client(
        "s3",
        endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
    )

    def presign(key: str, ttl_seconds: int, content_type: str) -> str:
        params = {"Bucket": bucket, "Key": key}
        if content_type:
            params["ResponseContentType"] = content_type
        return client.generate_presigned_url("get_object", Params=params, ExpiresIn=ttl_seconds)

    return presign


def build_default_r2_resolver() -> R2PublicUrlResolver:
    """Wire a real R2 resolver from the environment and the canonical store."""
    import os

    from services.langgraph.persistence.artifacts import artifact_storage_backend

    account_id = os.environ.get("R2_ACCOUNT_ID", "")
    access_key_id = os.environ.get("R2_ACCESS_KEY_ID", "")
    secret_access_key = os.environ.get("R2_SECRET_ACCESS_KEY", "")
    bucket = os.environ.get("R2_BUCKET", "")
    public_base_url = os.environ.get("R2_PUBLIC_BASE_URL") or None
    presigner = None
    if public_base_url is None and account_id and access_key_id and secret_access_key and bucket:
        presigner = _build_boto3_presigner(
            account_id=account_id,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            bucket=bucket,
        )
    return R2PublicUrlResolver(
        account_id=account_id,
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        bucket=bucket,
        public_base_url=public_base_url,
        existence_backend=artifact_storage_backend(),
        presigner=presigner,
    )
