"""What each channel allows, where that is published, and what nobody has verified (UALO A11 follow-up).

One registry for the advice shown to writers and for the check before dispatch. A limit is only entered with the
official page it came from and the day it was read. A channel or content kind without such a source is ``UNKNOWN``:
that is reported, and it blocks live publishing. It is never read as "no limit".

``PLATFORM`` limits block. ``GUIDELINE`` limits are house advice and only warn.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Literal, Mapping, Optional

import regex

from .vocabulary import ContentKind as K

Status = Literal["LIMITED", "NO_TEXT_LIMIT", "UNKNOWN"]
CHECKED = "2026-12-22"

# --------------------------------------------------------------------------
# Counting
# --------------------------------------------------------------------------

_EMOJI = regex.compile(
    r"\p{Regional_Indicator}{2}"
    r"|[0-9#*]\uFE0F?\u20E3"
    r"|\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})?[\U000E0020-\U000E007F]*"
    r"(?:\u200D\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})?)*"
)
# A link ends where X ends it: before closing punctuation, and before any script X does not allow in a path.
_URL = regex.compile(
    r"(?:(?P<scheme>https?://)|(?<![@\p{L}\p{N}_-]))(?P<host>[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)*\.\p{L}{2,})(?::\d+)?"
    r"(?:[/?#](?:[\p{Latin}\p{Cyrillic}\p{N}!-~]*[\p{Latin}\p{Cyrillic}\p{N}/=_#+&-])?)?",
    regex.IGNORECASE,
)
_X_LINK, _X_EMOJI = 23, 2


def _x_narrow(char: str) -> bool:
    code = ord(char)
    return code <= 4351 or 8192 <= code <= 8205 or 8208 <= code <= 8223 or 8242 <= code <= 8247


def _valid_host(host: str) -> bool:
    """A label over 63 characters once encoded is not a domain, so X counts such a link as plain text."""
    return all(len(label if label.isascii() else "xn--" + label.encode("punycode").decode("ascii")) <= 63 for label in host.split("."))


def x_weighted(text: str) -> int:
    """X's published counting rules (twitter-text config v3): a link is 23, an emoji 2, a wide character 2.

    Without X's list of domain endings, a bare ``name.word`` counts as a link or as its own length, whichever is more.
    """
    links = 0

    def link(match: Any) -> str:
        nonlocal links
        if not _valid_host(match["host"]):
            return match[0]
        links += _X_LINK if match["scheme"] else max(_X_LINK, len(match[0]))
        return ""

    rest, emoji = _EMOJI.subn("", _URL.sub(link, unicodedata.normalize("NFC", text)))
    return links + _X_EMOJI * emoji + sum(1 if _x_narrow(char) else 2 for char in rest)


def utf16_units(text: str) -> int:
    """Also used where a platform says only "characters": it never counts lower than the other readings of that word."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def graphemes(text: str) -> int:
    return len(regex.findall(r"\X", text))


def utf8_bytes(text: str) -> int:
    return len(text.encode("utf-8", "surrogatepass"))


def emoji_as_bytes(text: str) -> int:
    """Threads: a character counts as one, an emoji as its UTF-8 bytes."""
    emoji = "".join(_EMOJI.findall(text))
    return len(text) - len(emoji) + utf8_bytes(emoji)


def hashtags(text: str) -> int:
    return len(regex.findall(r"(?<![\p{L}\p{N}_&])#[\p{L}\p{N}_]+", text))


def mentions(text: str) -> int:
    return len(regex.findall(r"(?<![\p{L}\p{N}_])@[\p{L}\p{N}_.]+", text))


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class TextLimit:
    """``field`` is a draft field; ``post`` is the whole text, and each post of a thread on its own."""

    field: str
    maximum: int
    unit: str
    count: Callable[[str], int]
    source: str
    basis: Literal["PLATFORM", "GUIDELINE"] = "PLATFORM"
    checked: str = CHECKED


@dataclass(frozen=True)
class ChannelRule:
    status: Status
    reason: str
    limits: tuple[TextLimit, ...] = ()


_LEARN = "https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/ugc-post-api"
_META = "https://developers.facebook.com/docs"
_TIKTOK = "https://developers.tiktok.com/doc/content-posting-api-reference-"
_YOUTUBE = "https://youtube.googleapis.com/$discovery/rest?version=v3"
_PINTEREST = "https://raw.githubusercontent.com/pinterest/api-description/main/v5/openapi.yaml"
_BLUESKY = "https://registry.npmjs.org/@atproto/api/-/api-0.34.3.tgz"
_X = "https://raw.githubusercontent.com/twitter/twitter-text/master/config/v3.json"
_HOUSE = "house style"

_TEXT_KINDS = frozenset({K.SOCIAL_POST, K.THREAD})
_VIDEO_KINDS = frozenset({K.SHORT_VIDEO, K.REEL})
_POST_KINDS = frozenset({K.SOCIAL_POST, K.CAROUSEL}) | _VIDEO_KINDS
_ALL_KINDS = frozenset(K)


def _characters(field: str, maximum: int, source: str, **extra: Any) -> TextLimit:
    return TextLimit(field, maximum, "characters", utf16_units, source, **extra)


def _limited(*limits: TextLimit) -> ChannelRule:
    return ChannelRule("LIMITED", "published by the platform", limits)


_IG_MEDIA = f"{_META}/instagram-platform/instagram-graph-api/reference/ig-user/media"
_MAIL = ChannelRule("NO_TEXT_LIMIT", "email has no platform text limit; the lengths are advice", (
    _characters("subject", 60, _HOUSE, basis="GUIDELINE"), _characters("preheader", 100, _HOUSE, basis="GUIDELINE")))
_OWN_SITE = ChannelRule("NO_TEXT_LIMIT", "the organization's own site sets its own length")

# Each channel lists the content kinds a rule was verified for. Any other kind on that channel is UNKNOWN.
_REGISTRY: dict[str, tuple[tuple[frozenset[K], ChannelRule], ...]] = {
    "x": ((_POST_KINDS | {K.THREAD}, _limited(TextLimit("post", 280, "weighted characters", x_weighted, _X))),),
    "linkedin": ((_POST_KINDS, _limited(_characters("post", 3000, _LEARN))),),
    "instagram": ((_POST_KINDS, _limited(
        _characters("caption", 2200, _IG_MEDIA),
        TextLimit("caption", 30, "hashtags", hashtags, _IG_MEDIA), TextLimit("caption", 20, "mentions", mentions, _IG_MEDIA))),),
    "threads": ((_POST_KINDS | {K.THREAD}, _limited(
        TextLimit("post", 500, "characters, emoji as bytes", emoji_as_bytes, f"{_META}/threads/posts"))),),
    "tiktok": (
        (_VIDEO_KINDS, _limited(TextLimit("caption", 2200, "UTF-16 units", utf16_units, f"{_TIKTOK}direct-post"))),
        (frozenset({K.SOCIAL_POST, K.CAROUSEL}), _limited(
            TextLimit("title", 90, "UTF-16 units", utf16_units, f"{_TIKTOK}photo-post"),
            TextLimit("caption", 4000, "UTF-16 units", utf16_units, f"{_TIKTOK}photo-post"))),
    ),
    "youtube": ((_VIDEO_KINDS | {K.VIDEO_SCRIPT, K.PODCAST_EPISODE}, _limited(
        _characters("title", 100, _YOUTUBE), _characters("description", 5000, _YOUTUBE))),),
    "pinterest": ((_POST_KINDS, _limited(
        _characters("title", 100, _PINTEREST), _characters("description", 800, _PINTEREST), _characters("alt_text", 500, _PINTEREST))),),
    "bluesky": ((_POST_KINDS | {K.THREAD}, _limited(
        TextLimit("post", 300, "graphemes", graphemes, _BLUESKY), TextLimit("post", 3000, "bytes", utf8_bytes, _BLUESKY))),),
    "facebook": ((_ALL_KINDS, ChannelRule("UNKNOWN", f"no text limit is stated in {_META}/graph-api/reference/page/feed (read {CHECKED})")),),
    "sms": ((_ALL_KINDS, ChannelRule("UNKNOWN", "depends on the carrier and gateway; none is chosen")),),
    "whatsapp": ((_ALL_KINDS, ChannelRule("UNKNOWN", "not verified")),),
    "push": ((_ALL_KINDS, ChannelRule("UNKNOWN", "depends on the device platform; none is chosen")),),
    "email": ((_ALL_KINDS, _MAIL),),
    "newsletter": ((_ALL_KINDS, _MAIL),),
    "web": ((_ALL_KINDS, _OWN_SITE),),
    "blog": ((_ALL_KINDS, _OWN_SITE),),
}
_ALIASES = {"twitter": "x", "ig": "instagram", "fb": "facebook", "yt": "youtube", "website": "web"}


def normalize_channel(channel: str) -> str:
    """The name the registry uses. Stored content keeps whatever was typed."""
    name = channel.strip().lower()
    return _ALIASES.get(name, name)


def registered_channels() -> tuple[str, ...]:
    return tuple(_REGISTRY)


def registered_rules() -> Iterator[tuple[str, frozenset[K], ChannelRule]]:
    for channel, groups in _REGISTRY.items():
        for kinds, rule in groups:
            yield channel, kinds, rule


def channel_rule(channel: str, kind: str) -> ChannelRule:
    groups = _REGISTRY.get(normalize_channel(channel))
    if groups is None:
        return ChannelRule("UNKNOWN", "the channel is not in the registry")
    return next((rule for kinds, rule in groups if K(kind) in kinds), ChannelRule("UNKNOWN", f"not verified for {K(kind).value}"))


def channel_verified(channel: str) -> tuple[bool, str]:
    """For the channel as a whole: is there any content kind whose rules are known?"""
    rules = [rule for _, rule in _REGISTRY.get(normalize_channel(channel), ())]
    known = [rule for rule in rules if rule.status != "UNKNOWN"]
    if known:
        return True, known[0].reason
    return False, rules[0].reason if rules else "the channel is not in the registry"


def _advice(groups: tuple[tuple[frozenset[K], ChannelRule], ...]) -> Optional[str]:
    limits = dict.fromkeys(f"{limit.field} <={limit.maximum} {limit.unit}" for _, rule in groups for limit in rule.limits)
    return "; ".join(limits) or None


CHANNEL_LIMITS: dict[str, str] = {channel: advice for channel, groups in _REGISTRY.items() if (advice := _advice(groups))}


# --------------------------------------------------------------------------
# Checking a draft
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Findings:
    """``over`` breaks a platform limit; ``unchecked`` could not be judged; ``advice`` is house style."""

    over: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()
    advice: tuple[str, ...] = ()


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


def _texts(field: str, kind: K, draft: Mapping[str, Any]) -> Optional[list[tuple[str, str]]]:
    """The labelled texts a limit applies to, or None when the draft does not say which text that is."""
    if field == "post" and kind is K.THREAD:
        return [(f"post {index}", text) for index, text in enumerate(strings(draft), start=1)]
    if field == "post" and kind in _TEXT_KINDS:
        return [("post", "\n".join(strings(draft)))]
    name = "caption" if field == "post" else field
    if isinstance(draft.get(name), str):
        return [(name, draft[name])]
    if name == "caption" and kind in _TEXT_KINDS:
        return [("caption", "\n".join(strings(draft)))]
    return None


def check_draft(channel: str, kind: str, draft: Mapping[str, Any]) -> Findings:
    name, content_kind = normalize_channel(channel), K(kind)
    rule = channel_rule(channel, kind)
    if rule.status == "UNKNOWN":
        return Findings(unchecked=(f"CHANNEL_RULES_UNKNOWN:{name}",))
    over: list[str] = []
    unchecked: list[str] = []
    advice: list[str] = []
    for limit in rule.limits if any(strings(draft)) else ():
        texts = _texts(limit.field, content_kind, draft)
        platform = limit.basis == "PLATFORM"
        if texts is None and platform:
            unchecked.append(f"CHANNEL_TEXT_NOT_CHECKED:{name}:{'caption' if limit.field == 'post' else limit.field}")
        for label, text in texts or ():
            size, unit = limit.count(text), f" {limit.unit}" if limit.unit in {"hashtags", "mentions", "bytes"} else ""
            if size > limit.maximum:
                (over if platform else advice).append(f"{'CHANNEL_LIMIT' if platform else 'CHANNEL_GUIDELINE'}:{name}:{label}:{size}>{limit.maximum}{unit}")
    return Findings(tuple(over), tuple(dict.fromkeys(unchecked)), tuple(advice))
