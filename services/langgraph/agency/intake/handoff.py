"""What a brief asks for when another part of the agency produces it (UALO A01).

Websites, campaigns, brand strategy, automations and research have their own
owners, so intake does not run them. It recognises them, normalizes the brief and names the owner.
Everything here is deterministic and pure; project state is read and written by
``agency_os.briefs``.

Media families are matched anywhere in a brief, so "build a website with our
logo" used to start a logo. A handoff family is therefore recognised only when
it is what the brief asks for: the last named thing in a phrase that is not
introduced by a preposition ("for", "with", "about", ...). A phrase that asks
("create", "need", ...) outranks one that only states a fact: "Our campaign
starts on Friday. Create a poster" asks for a poster.

"Automate" and "research" are verbs that name the work themselves, so what
follows them is their object: "automate our website's replies" asks for an
automation, not for a website.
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

# "Our research institute" and "a research page" name something else.
_NOT_A_NAME = (r"(?!\s+(?:agency|company|firm|studio|start-?up|business|consultancy|platform|software|lab|laboratory|institute|"
               r"cent(?:er|re)|group|team|university|page|section|papers?|library|hub)\b)")

HANDOFF_PATTERNS: tuple[tuple[HandoffFamily, re.Pattern[str]], ...] = (
    (HandoffFamily.WEBSITE, re.compile(r"\b(web ?sites?|microsites?|landing pages?|home ?pages?|web ?pages?|application page)\b", re.I)),
    (HandoffFamily.CAMPAIGN, re.compile(r"\b(campaigns?)\b", re.I)),
    (HandoffFamily.BRAND_STRATEGY, re.compile(
        r"\b(brand strategy|brand platform|positioning|messaging (?:framework|architecture|platform))\b", re.I)),
    (HandoffFamily.AUTOMATION, re.compile(rf"\b(automat(?:ed|ions?))\b{_NOT_A_NAME}", re.I)),
    (HandoffFamily.RESEARCH, re.compile(
        rf"(?<!\bto )\b((?:competitor|competitive|market|audience|customer|category|industry) (?:analysis|audit|landscape|sizing)"
        rf"|research)\b{_NOT_A_NAME}", re.I)),
)

Family = Union[Deliverable, HandoffFamily]


class Requested(NamedTuple):
    family: Family
    span: tuple[int, int]


# After a comma or "and", "research" is a verb only before one of these; otherwise it is one more thing in a list.
_OBJECT = (r"(?:our|the|your|this|that|these|those|which|what|who|how|whether|why|where|competitors?|customers?|audiences?)\b")
_BREAK = re.compile(r"\b(?P<prep>for|about|with|using|on|in|from|of|(?<!['’]d )(?<!would )like|by|at)\b|(?P<stop>[.;:!?\n]|\bthen\b)"
                    r"|(?P<join>,|\band\b|\bplus\b|\bor\b)|(?P<keep>\b(?:to|that|which|so)\b)", re.I)
# After "for our spring season," a new request starts with one of these; otherwise the list goes on.
_NEW_REQUEST = re.compile(r"(?:please|i|we|you|let|an?|create|build|make|design|redesign|refresh|write|plan|draft|"
                          r"develop|produce|draw|launch|need|set up|automate|investigate|analy[sz]e|"
                          rf"research(?=\s+{_OBJECT}))\b", re.I)
_ASK = re.compile(r"\b(?:create|build|make|design|redesign|refresh|update|write|plan|draft|develop|produce|draw|launch|"
                  r"set up|needs?|want|like)\b", re.I)

# A verb that is itself the work. It needs an object: "research and design a logo" asks for the logo.
_LEAD = (r"\W{0,5}(?:(?:please|just|only|also|first|then|now|let['’]?s|help (?:us|me)|(?:can|could|would|will) you|"
         r"(?:we|i) (?:need|want|must|should|have))\W{1,5}){0,5}")
_COMMANDS: tuple[tuple[HandoffFamily, re.Pattern[str]], ...] = (
    (HandoffFamily.AUTOMATION, re.compile(rf"{_LEAD}(?P<verb>automate)\s+(?!(?:and|or|plus)\b)\w", re.I)),
    (HandoffFamily.RESEARCH, re.compile(
        rf"{_LEAD}(?P<verb>research|investigate|analy[sz]e|benchmark|look into|find out|"
        r"(?:do|conduct|run|carry out)\s+(?:\w+\s+){0,3}?(?:research|analysis))\s+(?!(?:and|or|plus)\b)\w", re.I)),
)


class _Phrase(NamedTuple):
    start: int
    end: int
    asks: bool
    command: Optional[Requested] = None


def _command(text: str, start: int, end: int, *, listed: bool) -> Optional[Requested]:
    """The work a phrase orders with its own verb. ``listed``: the phrase follows a comma or "and"."""
    for family, pattern in _COMMANDS:
        match = pattern.match(text, start)
        if match is None or match.end("verb") > end:
            continue
        rest = text[match.end("verb"):end].strip()
        if match["verb"].lower() == "research" and (
                (listed and not re.match(_OBJECT, text[match.end("verb"):].lstrip(), re.I))
                or any(p.fullmatch(rest) for _, p in (*DELIVERABLE_PATTERNS, *HANDOFF_PATTERNS))):
            continue  # "news, research and events" is a list; "research poster" is a poster
        return Requested(family, match.span("verb"))
    return None


class _Sentence:
    """What the sentence read so far means for its next phrase."""

    def __init__(self) -> None:
        self.modifier = self.asks = self.named = self.commanded = False

    def read(self, text: str, start: int, end: int, opened: str) -> Optional[_Phrase]:
        """The phrase, or None when it only describes something already named."""
        if opened == "join" and _NEW_REQUEST.match(text[start:end].lstrip()):
            self.modifier = self.commanded = False
        command = None
        if not self.modifier and not self.commanded and self._may_command(opened):
            command = _command(text, start, end, listed=opened == "join")
        self.asks = self.asks or command is not None or bool(_ASK.search(text, start, end))
        if self.modifier or self.commanded:
            return None
        phrase = _Phrase(start, end, self.asks, command)
        self.commanded = command is not None
        self.named = self.named or bool(_named(text, phrase))
        return phrase

    def _may_command(self, opened: str) -> bool:
        # "We want to automate bookings" asks for it; "a website to automate bookings" and "our goal is to research" do not.
        return opened in {"stop", "join"} or (opened == "to" and self.asks and not self.named)


def _phrases(text: str) -> list[_Phrase]:
    """The phrases that are not modifiers, in order. "a website and a logo" asks for both."""
    out: list[_Phrase] = []
    sentence, start, opened = _Sentence(), 0, "stop"
    for match in [*_BREAK.finditer(text), None]:
        phrase = sentence.read(text, start, match.start() if match else len(text), opened)
        if phrase:
            out.append(phrase)
        if match is None:
            break
        start, opened = match.end(), "to" if match[0].lower() == "to" else str(match.lastgroup)
        if match["stop"]:
            sentence = _Sentence()
        elif match["prep"]:
            sentence.modifier = True
    return out


def _named(text: str, phrase: _Phrase) -> list[Requested]:
    if phrase.command:
        return [phrase.command]  # whatever else the phrase names is what the work is about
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
        "Compile the site from the approved brand, or from a site brief you supply.", True, ("ucpo.source",),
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
    HandoffFamily.AUTOMATION: HandoffSpec(
        "Automation", "projects", None, "Projects: Automation plan",
        "Write down what starts it, its steps and who approves them. Nothing runs or is sent from the plan.", False, ("automation_spec",),
        {"AGM-22": (_R, "The brief asks for an automation: its risks, limits and approvals must be set."),
         "AGM-15": (_C, "Applies if it contacts customers. Sending stays disabled here."),
         "AGM-18": (_C, "Applies if results will be measured."),
         "AGM-24": (_C, "Applies if it handles personal data or must keep running.")}),
    HandoffFamily.RESEARCH: HandoffSpec(
        "Research", "projects", None, "Projects: Research",
        "Add a source to each question, have it reviewed, then write the findings. Nothing is looked up for you.", False,
        ("research_brief", "market_analysis"),
        {"AGM-01": (_C, "Applies if the research is about the business itself."),
         "AGM-02": (_C, "Applies if the research is about the market or its size."),
         "AGM-03": (_C, "Applies if the research is about customers or the audience."),
         "AGM-04": (_C, "Applies if the research is about competitors.")}),
}


__all__ = ["BriefDetails", "DELIVERABLE_PATTERNS", "HANDOFFS", "HandoffSpec", "Requested", "also_requested", "normalize",
           "requested_families", "requested_handoff"]
