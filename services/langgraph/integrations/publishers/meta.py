"""Meta (Facebook Page + Instagram) publishing adapter — inert by default.

Pure request-builders and validators are unit-testable with no network. The
adapter's ``publish`` fails closed (:class:`PublisherNotConfigured`) unless a
transport callable and a token provider are injected — which happens only after
Meta business verification, app review, credentials and a deliberate change to
the production readiness gate.

Graph API version and permissions shift over time; ``GRAPH_API_VERSION`` is
pinned and must be re-verified against current Meta docs at build time.
Instagram publishing additionally requires the image to be hosted at a public
URL (capability #6, external storage) and is intentionally not enabled here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .base import (
    PublicationReceipt,
    PublicationRequest,
    PublisherError,
    PublisherNotConfigured,
    ValidationResult,
    VerificationResult,
)

GRAPH_HOST = "graph.facebook.com"
GRAPH_API_VERSION = "v21.0"
FB_MESSAGE_MAX = 63206
IG_CAPTION_MAX = 2200
SURFACE_FACEBOOK_PAGE = "facebook_page"
SURFACE_INSTAGRAM = "instagram"

Transport = Callable[["PreparedRequest"], dict]


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    method: str
    url: str
    params: dict  # includes access_token when a token is supplied
    redacted_params: dict  # safe to log/persist; never contains access_token


def _graph_url(path: str) -> str:
    return f"https://{GRAPH_HOST}/{GRAPH_API_VERSION}/{path}"


def _prepared(path: str, params: dict) -> PreparedRequest:
    redacted = {key: value for key, value in params.items() if key != "access_token"}
    return PreparedRequest("POST", _graph_url(path), params, redacted)


def build_facebook_page_request(
    page_id: str, message: str, token: str, link: str | None = None
) -> PreparedRequest:
    params: dict = {"message": message, "access_token": token}
    if link:
        params["link"] = link
    return _prepared(f"{page_id}/feed", params)


def build_instagram_container_request(
    ig_user_id: str, image_url: str, token: str, caption: str = ""
) -> PreparedRequest:
    params = {"image_url": image_url, "caption": caption, "access_token": token}
    return _prepared(f"{ig_user_id}/media", params)


def build_instagram_publish_request(ig_user_id: str, creation_id: str, token: str) -> PreparedRequest:
    return _prepared(f"{ig_user_id}/media_publish", {"creation_id": creation_id, "access_token": token})


def _fb_permalink(remote_id: str) -> str:
    return f"https://www.facebook.com/{remote_id}"


def _validate_facebook(payload: dict) -> ValidationResult:
    errors: list[str] = []
    if not payload.get("page_id"):
        errors.append("page_id is required")
    message = payload.get("message") or ""
    if not message and not payload.get("link"):
        errors.append("either message or link is required")
    if len(message) > FB_MESSAGE_MAX:
        errors.append(f"message exceeds {FB_MESSAGE_MAX} characters")
    return ValidationResult(not errors, tuple(errors))


def _validate_instagram(payload: dict) -> ValidationResult:
    errors: list[str] = []
    if not payload.get("ig_user_id"):
        errors.append("ig_user_id is required")
    if not str(payload.get("image_url") or "").startswith("https://"):
        errors.append("image_url must be a public https URL")
    if len(payload.get("caption") or "") > IG_CAPTION_MAX:
        errors.append(f"caption exceeds {IG_CAPTION_MAX} characters")
    return ValidationResult(not errors, tuple(errors))


@dataclass
class MetaPublicationAdapter:
    provider: str = "meta"
    token_provider: Callable[[], str] | None = None
    transport: Transport | None = None

    def validate(self, payload: dict) -> ValidationResult:
        surface = payload.get("surface")
        if surface == SURFACE_FACEBOOK_PAGE:
            return _validate_facebook(payload)
        if surface == SURFACE_INSTAGRAM:
            return _validate_instagram(payload)
        return ValidationResult(False, (f"unknown surface {surface!r}",))

    def publish(self, request: PublicationRequest) -> PublicationReceipt:
        if self.transport is None or self.token_provider is None:
            raise PublisherNotConfigured("meta adapter has no live transport/token; stays fail-closed")
        surface = request.payload.get("surface")
        if surface == SURFACE_FACEBOOK_PAGE:
            return self._publish_facebook(request, self.token_provider())
        raise PublisherNotConfigured(f"live publishing for surface {surface!r} is not enabled yet")

    def _publish_facebook(self, request: PublicationRequest, token: str) -> PublicationReceipt:
        payload = request.payload
        prepared = build_facebook_page_request(
            payload["page_id"], payload.get("message", ""), token, payload.get("link")
        )
        response = self._send(prepared)
        remote_id = response.get("id")
        if not remote_id:
            raise PublisherError(f"facebook response missing id: {response!r}")
        return PublicationReceipt(self.provider, str(remote_id), _fb_permalink(str(remote_id)), {"surface": SURFACE_FACEBOOK_PAGE})

    def _send(self, prepared: PreparedRequest) -> dict:
        assert self.transport is not None  # guarded by publish()
        try:
            return self.transport(prepared)
        except Exception as exc:  # noqa: BLE001 - contain any transport fault as a provider error
            raise PublisherError(f"meta transport failed: {type(exc).__name__}") from exc

    def verify(self, receipt: PublicationReceipt) -> VerificationResult:
        # Structural check until a live read-back transport is wired (needs the
        # same credentials as publish). A real verify GETs the post by id.
        if receipt.remote_id:
            return VerificationResult(True)
        return VerificationResult(False, "missing remote id")
