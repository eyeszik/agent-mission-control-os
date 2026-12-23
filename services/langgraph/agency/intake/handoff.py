"""What a brief asks for when another part of the agency produces it (UALO A01).

Websites, campaigns and brand strategy have their own producers, so intake does
not run them. It recognises them, normalizes the brief and names the owner.
Everything here is deterministic and pure; project state is read and written by
``agency_os.briefs``.

Media families are matched anywhere in a brief, so "build a website with our
logo" used to start a logo. A handoff family is therefore recognised only when
it is what the brief asks for: the last named thing in a phrase that is not
introduced by a preposition ("for", "with", "about", ...). A phrase that asks
("create", "need", ...) outranks one that only states a fact: "Our campaign
starts on Friday. Create a poster" asks for a poster.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple, Optional, Union
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .contracts import Deliverable, HandoffFamily

# Order matters: the first family whose pattern matches wins, and the more
# specific families come first (an "SVG logo" is a vector mark, not an image).
DELIVERABLE_PATTERNS: tuple[tuple[Deliverable, re.Pattern[str]], ...] = (
    (Deliverable.VECTOR_MARK, re.compile(r"\b(svg|vector|logo|logomark|wordmark|monogram|brand mark|mark)\b", re.I)),
    (Deliverable.DESIGN_TOKENS, re.compile(r"\b(design tokens?|dtcg|token set|colour tokens?|color tokens?)\b", re.I)),
    (Deliverable.GENERATED_VIDEO, re.compile(r"\b(video|reel|animation|clip)\b", re.I)),
    (Deliverable.RASTER_IMAGE, re.compile(r"\b(image|photo|photograph|illustration|picture|render(?:ing)?|poster)\b", re.I)),
)

HANDOFF_PATTERNS: tuple[tuple[HandoffFamily, re.Pattern[str]], ...] = (
    (HandoffFamily.WEBSITE, re.compile(r"\b(web ?sites?|microsites?|landing pages?|home ?pages?|web ?pages?|application page)\b", re.I)),
    (HandoffFamily.CAMPAIGN, re.compile(r"\b(campaigns?)\b", re.I)),
    (HandoffFamily.BRAND_STRATEGY, re.compile(
        r"\b(brand strategy|brand platform|positioning|messaging (?:framework|architecture|platform))\b", re.I)),
)

Family = Union[Deliverable, HandoffFamily]


class Requested(NamedTuple):
    family: Family
    span: tuple[int, int]


_BREAK = re.compile(r"\b(?P<prep>for|about|with|using|on|in|from|of|(?<!['’]d )(?<!would )like|by|at)\b|(?P<stop>[.;:!?\n]|\bthen\b)"
                    r"|(?P<join>,|\band\b|\bplus\b|\bor\b)|(?P<keep>\b(?:to|that|which|so)\b)", re.I)
# After "for our spring season," a new request starts with one of these; otherwise the list goes on.
_NEW_REQUEST = re.compile(r"(?:please|i|we|you|let|an?|create|build|make|design|redesign|refresh|write|plan|draft|"
                          r"develop|produce|draw|launch|need)\b", re.I)
_ASK = re.compile(r"\b(?:create|build|make|design|redesign|refresh|update|write|plan|draft|develop|produce|draw|launch|"
                  r"needs?|want|like)\b", re.I)


class _Phrase(NamedTuple):
    start: int
    end: int
    asks: bool


def _phrases(text: str) -> list[_Phrase]:
    """The phrases that are not modifiers, in order. "a website and a logo" asks for both."""
    out: list[_Phrase] = []
    start, modifier, asks, joined = 0, False, False, False
    for match in [*_BREAK.finditer(text), None]:
        end = match.start() if match else len(text)
        if joined and _NEW_REQUEST.match(text[start:end].lstrip()):
            modifier = False
        asks = asks or bool(_ASK.search(text, start, end))
        if not modifier:
            out.append(_Phrase(start, end, asks))
        if match is None:
            break
        start, joined = match.end(), bool(match["join"])
        if match["prep"]:
            modifier = True
        elif match["stop"]:
            modifier = asks = False
    return out


def _named(text: str, phrase: _Phrase) -> list[Requested]:
    return [Requested(family, m.span()) for family, pattern in (*DELIVERABLE_PATTERNS, *HANDOFF_PATTERNS)
            for m in pattern.finditer(text, phrase.start, phrase.end)]


def requested_families(text: str) -> tuple[Requested, ...]:
    """Each family the brief asks for, once, in the order it is asked for."""
    found: dict[Family, Requested] = {}
    phrases = _phrases(text)
    asking = [p for p in phrases if p.asks and _named(text, p)]
    for phrase in asking or phrases:
        named = _named(text, phrase)
        if named:
            head = max(named, key=lambda r: r.span[1])
            found.setdefault(head.family, head)
    return tuple(found.values())


def requested_handoff(text: str) -> Optional[Requested]:
    first = next(iter(requested_families(text)), None)
    return first if first and isinstance(first.family, HandoffFamily) else None


def also_requested(text: str, chosen: Optional[Family]) -> list[str]:
    """What else the brief asks for, so that nothing is dropped silently.

    A media mission reports only handoff families: "SVG illustration" is one
    vector request, although it also names an image.
    """
    if chosen is None:
        return []
    others = [r.family for r in requested_families(text) if r.family is not chosen]
    return [f.value for f in others if isinstance(chosen, HandoffFamily) or isinstance(f, HandoffFamily)]


# --------------------------------------------------------------------------- the normalized brief


class BriefDetails(BaseModel):
    """Facts the person states beside the brief. Nothing here is guessed from the text."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    business_name: Optional[str] = Field(default=None, max_length=200)
    url: Optional[str] = Field(default=None, max_length=500)
    description: Optional[str] = Field(default=None, max_length=2000)
    objectives: list[str] = Field(default_factory=list, max_length=10)
    constraints: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("url")
    @classmethod
    def _plain_web_address(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or "@" in parts.netloc or re.search(r"\s", value):
            raise ValueError("url must be a plain http(s) address without a user name or password")
        return value

    @field_validator("objectives", "constraints")
    @classmethod
    def _short_lines(cls, value: list[str]) -> list[str]:
        lines = [line.strip() for line in value if line.strip()]
        if any(len(line) > 500 for line in lines):
            raise ValueError("each line may have at most 500 characters")
        return lines


def normalize(details: BriefDetails) -> dict[str, Any]:
    stated = {k: v or None if not isinstance(v, list) else v for k, v in details.model_dump().items()}
    return {**stated, "not_stated": [k for k, v in stated.items() if not v]}


# --------------------------------------------------------------------------- who produces it


class HandoffSpec(NamedTuple):
    title: str
    section: Optional[str]        # section of /agency, or None when the owner has its own page
    href: Optional[str]
    owner_label: str
    next_step: str
    needs_approved_brand: bool
    output_types: tuple[str, ...]  # artifact types or subtype prefixes the owner stores
    modules: dict[str, tuple[str, str]]  # framework module -> (proposed applicability, reason)


_R, _C = "REQUIRED", "CONDITIONAL"

HANDOFFS: dict[HandoffFamily, HandoffSpec] = {
    HandoffFamily.WEBSITE: HandoffSpec(
        "Website", "websites", None, "Website Production",
        "Compile the site from the approved brand, or from a site brief you supply.", True, ("ucpo.brief",),
        {"AGM-10": (_R, "The brief asks for a website."),
         "AGM-03": (_C, "Applies if the site's audience is not already researched."),
         "AGM-07": (_C, "Applies if the site needs new wording beyond the approved brand."),
         "AGM-08": (_C, "Applies if the brand has no approved visual identity yet."),
         "AGM-11": (_C, "Applies if the site should be found through search."),
         "AGM-24": (_C, "Applies to public sites: accessibility, privacy and security.")}),
    HandoffFamily.CAMPAIGN: HandoffSpec(
        "Campaign", None, "/mission-control", "Mission Control: VNEXUS Studio",
        "Plan the campaign from the approved brand, with its audience segments and proof points.", True, ("vnexus_campaign",),
        {"AGM-20": (_R, "The brief asks for a campaign."),
         "AGM-03": (_C, "Applies if the campaign's audience is not already researched."),
         "AGM-07": (_C, "Applies if the campaign needs new messaging."),
         "AGM-12": (_C, "Applies if the campaign includes editorial content."),
         "AGM-13": (_C, "Applies if the campaign runs on social channels."),
         "AGM-14": (_C, "Applies if the campaign includes paid media. Spending stays disabled here."),
         "AGM-18": (_C, "Applies if results will be measured.")}),
    HandoffFamily.BRAND_STRATEGY: HandoffSpec(
        "Brand strategy", "projects", None, "Projects: Strategy and identity inputs",
        "Write the positioning and brand platform; answer the research questions first where you can.", False,
        ("positioning_statement", "brand_platform"),
        {"AGM-06": (_R, "The brief asks for brand strategy."),
         "AGM-01": (_C, "Applies if the business has not been audited yet."),
         "AGM-03": (_C, "Applies if the audience is not already researched."),
         "AGM-04": (_C, "Applies if competitors are not already mapped."),
         "AGM-05": (_C, "Applies if the offer itself is still open."),
         "AGM-07": (_C, "Applies if the strategy must include messaging.")}),
}


__all__ = ["BriefDetails", "DELIVERABLE_PATTERNS", "HANDOFFS", "HandoffSpec", "Requested", "also_requested", "normalize",
           "requested_families", "requested_handoff"]
