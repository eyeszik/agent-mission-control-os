"""What must be true before content leaves the system (UALO A11). Pure policy: no I/O, nothing here publishes.

Three separate questions:

* :func:`content_problems` asks whether this content fits its channel. The scheduler and the calendar share it.
* :func:`qualify_provider` asks whether an adapter keeps the provider contract, by driving it in a sandbox.
* :func:`live_requirements` asks whether a channel may publish for real, and names everything still missing.

A :class:`LiveProfile` is written by reviewed code next to the provider it describes. None ships, and no setting,
request or environment variable can create one.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Optional

from .models import ChannelEligibility, LiveRequirement
from .vocabulary import ProviderMode

if TYPE_CHECKING:
    from .publishing import PublicationProvider, PublicationRequest

# --------------------------------------------------------------------------
# Content against its channel
# --------------------------------------------------------------------------

# Named fields with their own limit, by channel or by content kind.
_FIELD_LIMITS: dict[str, dict[str, int]] = {
    "instagram": {"caption": 2200},
    "tiktok": {"caption": 2200},
    "youtube": {"title": 100},
    "email": {"subject": 60, "preheader": 100},
    "newsletter": {"subject": 60},
}
# The whole post, for channels whose post is its text. Long-form kinds are not posts.
_POST_LIMITS = {"x": 280, "linkedin": 3000}
_LONG_FORM = {"article", "newsletter"}
_URL = re.compile(r"https?://\S+")
_X_URL_LENGTH = 23


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _x_length(text: str) -> int:
    """X counts a link as 23 and a wide character or emoji as 2. Joined emoji count high here, never low."""
    rest, links = _URL.subn("", text)
    rest = unicodedata.normalize("NFC", rest)
    narrow = sum(1 for ch in rest if ord(ch) <= 0x10FF or 0x2000 <= ord(ch) <= 0x200D or 0x2010 <= ord(ch) <= 0x201F or 0x2032 <= ord(ch) <= 0x2037)
    return links * _X_URL_LENGTH + narrow + 2 * (len(rest) - narrow)


def _over(channel: str, label: str, text: str, limit: int) -> list[str]:
    size = _x_length(text) if channel == "x" else len(text)
    return [f"CHANNEL_LIMIT:{channel}:{label}:{size}>{limit}"] if size > limit else []


def _limit_problems(channel: str, kind: str, draft: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    for name, limit in {**_FIELD_LIMITS.get(kind, {}), **_FIELD_LIMITS.get(channel, {})}.items():
        if isinstance(draft.get(name), str):
            found += _over(channel, name, draft[name], limit)
    post_limit = None if kind in _LONG_FORM else _POST_LIMITS.get(channel)
    if post_limit is None:
        return found
    if kind == "thread":
        for index, text in enumerate(_strings(draft), start=1):
            found += _over(channel, f"post {index}", text, post_limit)
        return found
    return found + _over(channel, "post", "\n".join(_strings(draft)), post_limit)


def content_problems(channel: str, kind: str, body: Mapping[str, Any], *, live: bool) -> list[str]:
    """Why this content cannot go to ``channel``. A live run also needs written text and no paid placement."""
    draft = body.get("draft") or {}
    if live and kind == "paid_creative":
        return ["PAID_PLACEMENT_NOT_AUTHORIZED"]
    if live and not any(_strings(draft)):
        return ["CONTENT_NOT_AUTHORED"]
    return _limit_problems(channel.strip().lower(), kind, draft)


# --------------------------------------------------------------------------
# Provider qualification
# --------------------------------------------------------------------------

CHECKS = ("UNKNOWN_KEY_IS_ABSENT", "ACCEPTS_VALID", "REFUSES_INVALID", "EXTERNAL_ID", "READ_BACK", "IDEMPOTENT", "WITHDRAWAL")


@dataclass(frozen=True)
class Qualification:
    provider: str
    checks: Mapping[str, bool] = field(default_factory=dict)

    @property
    def failed(self) -> tuple[str, ...]:
        """A check that never ran counts as failed."""
        return tuple(name for name in CHECKS if self.checks.get(name) is not True)


def _holds(check: Callable[[], Any]) -> bool:
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 - a provider fault during qualification is the finding: the check fails
        return False


def qualify_provider(provider: "PublicationProvider", request: "PublicationRequest") -> Qualification:
    """Drive the whole contract once, against the provider's sandbox. ``request`` needs a key never used before."""
    if provider.mode is ProviderMode.LIVE:
        raise ValueError("qualification publishes and withdraws a probe; run it against the provider's sandbox")
    key, prepared = request.idempotency_key, provider.prepare(request)

    def read() -> Any:
        return provider.verify(idempotency_key=key)

    def send() -> str:
        return provider.publish(prepared, idempotency_key=key).external_ref

    checks = {
        "UNKNOWN_KEY_IS_ABSENT": _holds(lambda: read() is None),
        "ACCEPTS_VALID": _holds(lambda: not provider.validate(prepared)),
        "REFUSES_INVALID": _holds(lambda: provider.validate({**prepared, "channel": ""})),
        "EXTERNAL_ID": _holds(send),
        "READ_BACK": _holds(lambda: read().observed.get("request_hash") == request.request_hash()),
        "IDEMPOTENT": _holds(lambda: read().external_ref == send() == read().external_ref),
        "WITHDRAWAL": _holds(lambda: provider.remove(read().external_ref) and read() is None),
    }
    return Qualification(provider=provider.name, checks=checks)


# --------------------------------------------------------------------------
# Live eligibility
# --------------------------------------------------------------------------

# Channels that reach a person directly. Nothing here records who agreed to be contacted, so they stay blocked.
DIRECT_CHANNELS = frozenset({"email", "sms", "whatsapp", "push"})


@dataclass(frozen=True)
class LiveProfile:
    """What a reviewer established about one provider on one channel. References only, never credentials."""

    destination_ref: str
    required_scopes: tuple[str, ...]
    granted_scopes: tuple[str, ...]
    max_per_day: int
    monitoring_ref: str
    recovery_ref: str
    reviewed_by: str
    qualification: Optional[Qualification] = None


def _qualification(provider: Optional["PublicationProvider"], profile: Optional[LiveProfile]) -> tuple[bool, str]:
    result = profile.qualification if profile else None
    if result is None:
        return False, "no qualification result"
    if provider is None or result.provider != provider.name:
        return False, f"qualification is for {result.provider!r}"
    return not result.failed, "failed: " + ", ".join(result.failed) if result.failed else "every contract check passed"


def _scopes(profile: Optional[LiveProfile]) -> tuple[bool, str]:
    if profile is None or not profile.required_scopes:
        return False, "required scopes are not declared"
    missing = sorted(set(profile.required_scopes) - set(profile.granted_scopes))
    return not missing, f"missing: {', '.join(missing)}" if missing else "granted"


def live_requirements(channel: str, provider: Optional["PublicationProvider"], profile: Optional[LiveProfile]) -> tuple[LiveRequirement, ...]:
    """Every condition on the provider side. Approval, dependencies and rights belong to the content and are gated per job."""
    direct = channel.strip().lower() in DIRECT_CHANNELS
    installed = provider is not None and provider.mode is ProviderMode.LIVE

    def stated(name: str) -> tuple[bool, str]:
        value = str(getattr(profile, name, "") or "")
        return bool(value.strip()), value or "not established"

    limit = profile.max_per_day if profile else 0
    facts: dict[str, tuple[bool, str]] = {
        "PROVIDER": (installed, provider.name if provider is not None and installed else "no reviewed live provider installed"),
        "QUALIFICATION": _qualification(provider, profile),
        "DESTINATION": stated("destination_ref"),
        "SCOPES": _scopes(profile),
        "RATE_LIMIT": (limit > 0, f"{limit}/day" if limit > 0 else "not established"),
        "CONSENT": (not direct, "no consent records exist for direct messages" if direct else "public channel"),
        "MONITORING": stated("monitoring_ref"),
        "RECOVERY": stated("recovery_ref"),
        "REVIEW": stated("reviewed_by"),
    }
    return tuple(LiveRequirement(requirement=name, met=met, detail=detail) for name, (met, detail) in facts.items())


def channel_eligibility(channel: str, provider: Optional["PublicationProvider"], profile: Optional[LiveProfile], *, mode: ProviderMode) -> ChannelEligibility:
    live = mode is ProviderMode.LIVE
    switch = LiveRequirement(requirement="MODE", met=live, detail=f"publication mode is {mode.value}")
    requirements = (switch, *live_requirements(channel, provider, profile))
    return ChannelEligibility(channel=channel, eligible=all(r.met for r in requirements), requirements=requirements)
