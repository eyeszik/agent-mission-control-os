"""What must be true before content leaves the system (UALO A11). Pure policy: no I/O, nothing here publishes.

Three separate questions:

* :func:`content_problems` asks whether this content fits its channel (rules: ``channel_rules``). The scheduler and
  the calendar share it.
* :func:`qualify_provider` asks whether an adapter keeps the provider contract, by driving it in a sandbox.
* :func:`live_requirements` asks whether a channel may publish for real, and names everything still missing.

A :class:`LiveProfile` is written by reviewed code next to the provider it describes. None ships, and no setting,
request or environment variable can create one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional

from .channel_rules import channel_verified, check_draft, strings
from .models import ChannelEligibility, LiveRequirement
from .vocabulary import ProviderMode

if TYPE_CHECKING:
    from .publishing import PublicationProvider, PublicationRequest

# --------------------------------------------------------------------------
# Content against its channel
# --------------------------------------------------------------------------


def content_problems(channel: str, kind: str, body: Mapping[str, Any], *, live: bool) -> list[str]:
    """Why this content cannot go to ``channel``. Live also needs written text, known rules and no paid placement."""
    draft = body.get("draft") or {}
    if live and kind == "paid_creative":
        return ["PAID_PLACEMENT_NOT_AUTHORIZED"]
    if live and not any(strings(draft)):
        return ["CONTENT_NOT_AUTHORED"]
    found = check_draft(channel, kind, draft)
    return [*found.over, *(found.unchecked if live else ())]


def content_warnings(channel: str, kind: str, body: Mapping[str, Any], *, live: bool) -> list[str]:
    """What a person should know although the work may run: house advice, and in a dry run anything unchecked."""
    found = check_draft(channel, kind, body.get("draft") or {})
    return [*(() if live else found.unchecked), *found.advice]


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
        "CHANNEL_RULES": channel_verified(channel),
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
