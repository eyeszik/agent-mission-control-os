"""PRESERVE: does a shorter prompt still say everything the brief says?

The expanded prompt is the existing prompt compiler's (``agency.prompt_compiler``); nothing here writes prompts in its
place. This module lists the brief's requirements, writes one compact line per requirement, and compares any candidate
prompt with that list. The comparison is deterministic and deliberately modest:

* it proves that a requirement is present and that its protected values (exact copy, numbers and units, identifiers,
  negations, exceptions, permissions) are unchanged;
* different wording with the same protected values is ``UNVERIFIABLE``: a person has to read it. It is never
  reported as preserved, and never as lost.

Evidence levels: E1 the requirement is referenced, E2 wording and protected values retained, E3 meaning retained (a
person's judgement, never set here), E4 the recipe conforms, E5 the rendered output conforms.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import Field

from services.langgraph.agency.execution.canonical import canonical_hash
from services.langgraph.agency.prompt_compiler import AssetRequirement, PromptCompilerRequest, compile_prompt_packages

from .contracts import BrandIR, Check, Hash, Result, Strict
from .recipe import ConstructionRecipe

COMPACT_FORMAT = "AMC-COMPACT/1"
POLICY_TEXT = "Approval is a person's decision; never publish, deploy, send or spend"


class Finding(str, Enum):
    PRESERVED = "PRESERVED"
    ALTERED = "ALTERED"
    OMITTED = "OMITTED"
    CONTRADICTED = "CONTRADICTED"
    UNVERIFIABLE = "UNVERIFIABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


LOSSES = frozenset({Finding.ALTERED, Finding.OMITTED, Finding.CONTRADICTED})
Priority = Literal["CRITICAL", "MUST", "SHOULD", "OPTIONAL"]
ConstraintClass = Literal["HARD_INVARIANT", "SOFT_PREFERENCE", "MUTABLE_AXIS", "EXPERIMENTAL_AXIS", "FORBIDDEN_CHANGE"]
EvidenceClass = Literal["VERIFIED", "USER_SUPPLIED", "DERIVED", "ASSUMED", "UNKNOWN", "CONFLICTED", "STALE"]
_MARK = {"CRITICAL": "!", "MUST": "*", "SHOULD": "~", "OPTIONAL": "?"}


class Requirement(Strict):
    requirement_id: str = Field(pattern=r"^R-[A-Z]{2,4}(-\d{1,3})?$")
    source_version: Hash
    source_span: str = Field(min_length=1, max_length=120)      # JSON pointer into the brief, or the policy that states it
    normalized_requirement: str = Field(min_length=1, max_length=2000)
    priority: Priority
    constraint_class: ConstraintClass
    evidence_class: EvidenceClass
    acceptance_method: str = Field(min_length=1, max_length=200)
    evaluation_checks: tuple[str, ...] = ()                     # evaluation check names that can lift this to E5

    @property
    def mandatory(self) -> bool:
        return self.priority in {"CRITICAL", "MUST"}


class RequirementFinding(Strict):
    requirement_id: str
    finding: Finding
    level: Literal["NONE", "E1", "E2"]
    detail: str = Field(max_length=400)
    line: Optional[int] = None            # 1-based line of the candidate prompt


# ------------------------------------------------------------------ requirements


def requirements_of(req: AssetRequirement) -> tuple[Requirement, ...]:
    """Every statement of the brief that a later prompt has to keep, in a fixed order."""
    version = canonical_hash(req.model_dump(mode="json"))
    out: list[Requirement] = []

    def add(rid: str, span: str, text: str, priority: Priority, cls: ConstraintClass, method: str,
            checks: tuple[str, ...] = (), evidence: EvidenceClass = "USER_SUPPLIED") -> None:
        out.append(Requirement(requirement_id=rid, source_version=version, source_span=span, normalized_requirement=_flat(text),
                               priority=priority, constraint_class=cls, evidence_class=evidence, acceptance_method=method,
                               evaluation_checks=checks))

    add("R-OBJ", "/objective", req.objective, "CRITICAL", "HARD_INVARIANT", "human review of the rendered output")
    for i, text in enumerate(req.exact_text):
        out.append(Requirement(requirement_id=f"R-TXT-{i}", source_version=version, source_span=f"/exact_text/{i}",
                               normalized_requirement=json.dumps(text, ensure_ascii=False), priority="CRITICAL",
                               constraint_class="HARD_INVARIANT", evidence_class="USER_SUPPLIED",
                               acceptance_method="text read back from the SVG", evaluation_checks=("exact_text.exact-copy",)))
    if req.production.width and req.production.height:
        add("R-DIM", "/production", f"Canvas {req.production.width} x {req.production.height} {req.production.unit}", "CRITICAL",
            "HARD_INVARIANT", "size read from the SVG and the PNG", ("dimensions", "render_dimensions"))
    for i, text in enumerate(req.content_requirements):
        add(f"R-CON-{i}", f"/content_requirements/{i}", text, "MUST", "HARD_INVARIANT", "recipe values and geometry measured from the SVG")
    for i, text in enumerate(req.quality_constraints):
        add(f"R-QUA-{i}", f"/quality_constraints/{i}", text, "MUST", "HARD_INVARIANT", "evaluation checks, or human review where none applies")
    for i, text in enumerate(req.negative_constraints):
        add(f"R-NEG-{i}", f"/negative_constraints/{i}", text, "MUST", "FORBIDDEN_CHANGE", "human review; accent and palette are checked")
    add("R-AUD", "/audience", f"Audience: {req.audience}", "SHOULD", "SOFT_PREFERENCE", "human review")
    add("R-CHA", "/channel", f"For {req.channel}, {req.destination}", "SHOULD", "SOFT_PREFERENCE", "human review")
    add("R-POL", "policy:AMCOS approval boundary", POLICY_TEXT, "CRITICAL", "FORBIDDEN_CHANGE", "no route performs an external effect",
        evidence="VERIFIED")
    return tuple(out)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ------------------------------------------------------------------ compact prompt


_QUOTED = re.compile(r"\"(?:[^\"\\]|\\.)*\"")
_ARTICLE = re.compile(r"\b(?:a|an|the)\s+", re.I)


def _shorten(text: str) -> str:
    """Drop articles outside quoted copy. Every other word stays, so nothing that carries meaning is touched."""
    parts, last = [], 0
    for m in _QUOTED.finditer(text):
        parts += [_ARTICLE.sub("", text[last:m.start()]), m.group()]
        last = m.end()
    return "".join([*parts, _ARTICLE.sub("", text[last:])])


def _header(requirements: tuple[Requirement, ...], asset_id: str) -> str:
    return f"{COMPACT_FORMAT} asset={asset_id} brief={requirements[0].source_version[:16]} lines={len(requirements)}"


def compact_prompt(requirements: tuple[Requirement, ...], asset_id: str) -> str:
    """One line per requirement: ``[id mark] text``. ``!`` critical, ``*`` must, ``~`` should."""
    return "\n".join([_header(requirements, asset_id),
                      *(f"[{r.requirement_id} {_MARK[r.priority]}] {_shorten(r.normalized_requirement)}" for r in requirements)]) + "\n"


# ------------------------------------------------------------------ loss detection


_NUMBER_WORDS = "one two three four five six seven eight nine ten eleven twelve once twice both single second".split()
_CLASSES: dict[str, re.Pattern[str]] = {
    "negation": re.compile(r"\b(?:not|no|never|none|nor|neither|without|cannot|avoid|forbidden|prohibited)\b|n't\b", re.I),
    "exact copy": _QUOTED,
    "number": re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?:\s?(?:px|%|mm|cm|in|pt|em|ms|s|rad|deg|cycles?|lines?|x|:\d+))?(?![\w.]*\d)|"
                         r"\b(?:" + "|".join(_NUMBER_WORDS) + r")\b", re.I),
    "exception": re.compile(r"\b(?:unless|except|only|until|excluding|other than|at least|at most|at or below|at or above|before|after)\b", re.I),
    "permission": re.compile(r"\b(?:must|may|can|should|shall|allowed|permitted|optional|required|approval|approved?|publish|deploy|send|spend)\b", re.I),
    "identifier": re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b|#[0-9a-fA-F]{6}\b|\bv\d+(?:\.\d+)*\b"),
}


def protected_values(text: str) -> dict[str, Counter]:
    """The words and values that may not change, by class. Units stay with their number."""
    found = {}
    for name, pattern in _CLASSES.items():
        keep_case = name in {"exact copy", "identifier"}
        found[name] = Counter(re.sub(r"\s", "", m) if keep_case is False else m for m in
                              (g if keep_case else g.lower() for g in pattern.findall(text)))
    return found


def _difference(source: str, candidate: str) -> Optional[tuple[Finding, str]]:
    want, got = protected_values(source), protected_values(candidate)
    for name in _CLASSES:
        lost, added = want[name] - got[name], got[name] - want[name]
        if lost or added:
            kind = Finding.CONTRADICTED if name in {"negation", "permission"} else Finding.ALTERED
            return kind, f"{name} changed: lost {sorted(lost.elements())}, added {sorted(added.elements())}"
    return None


def _same_wording(source: str, candidate: str) -> bool:
    def words(t: str) -> str:
        return re.sub(r"\s+", " ", _shorten(t)).strip().rstrip(".").casefold()
    return words(source) == words(candidate)


def _judge(r: Requirement, lines: list[tuple[int, str]]) -> RequirementFinding:
    def finding(kind: Finding, level: str, detail: str) -> RequirementFinding:
        return RequirementFinding(requirement_id=r.requirement_id, finding=kind, level=level, detail=detail[:400],  # type: ignore[arg-type]
                                  line=lines[0][0] if lines else None)
    if not lines:
        return finding(Finding.OMITTED, "NONE", "no line carries this requirement")
    if len(lines) > 1:
        return finding(Finding.CONTRADICTED, "E1", f"stated {len(lines)} times (lines {[n for n, _ in lines]})")
    changed = _difference(r.normalized_requirement, lines[0][1])
    if changed:
        return finding(changed[0], "E1", changed[1])
    if _same_wording(r.normalized_requirement, lines[0][1]):
        return finding(Finding.PRESERVED, "E2", "wording and protected values retained")
    return finding(Finding.UNVERIFIABLE, "E1", "reworded with the same protected values; a person must confirm the meaning")


_LINE = re.compile(r"^\[(R-[A-Z]{2,4}(?:-\d{1,3})?) ([!*~?])\] (.*)$")


def find_losses(requirements: tuple[Requirement, ...], asset_id: str, prompt: str) -> tuple[RequirementFinding, ...]:
    """Compare a compact prompt with the brief. A line that answers no requirement is reported too: it adds an instruction."""
    lines = prompt.splitlines()
    by_id: dict[str, list[tuple[int, str]]] = {}
    stray: list[RequirementFinding] = []
    marks = {r.requirement_id: _MARK[r.priority] for r in requirements}
    for n, line in enumerate(lines[1:], start=2):
        m = _LINE.match(line)
        if m and marks.get(m.group(1)) == m.group(2):
            by_id.setdefault(m.group(1), []).append((n, m.group(3)))
        elif line.strip():
            known = m is not None and m.group(1) in marks
            stray.append(RequirementFinding(requirement_id=m.group(1) if known and m else "ADDED", finding=Finding.CONTRADICTED, level="NONE",
                                            line=n, detail="priority mark changed" if known else "instruction that is not in the brief"))
    if not lines or lines[0] != _header(requirements, asset_id):
        stray.insert(0, RequirementFinding(requirement_id="VERSION", finding=Finding.ALTERED, level="NONE", line=1,
                                           detail="the header does not name this version of the brief"))
    return (*(_judge(r, by_id.get(r.requirement_id, [])) for r in requirements), *stray)


def summarize(requirements: tuple[Requirement, ...], findings: tuple[RequirementFinding, ...]) -> dict[str, Any]:
    """Coverage and the promotion gate. A zero denominator is ``NOT_APPLICABLE``, never 100%."""
    by_id = {f.requirement_id: f for f in findings}
    mandatory = [r.requirement_id for r in requirements if r.mandatory]
    mapped = [i for i in mandatory if by_id[i].finding != Finding.OMITTED]
    losses = [f.requirement_id for f in findings if f.finding in LOSSES]
    unverified = [f.requirement_id for f in findings if f.finding == Finding.UNVERIFIABLE]
    return {"mandatory": len(mandatory), "mapped_mandatory": len(mapped),
            "coverage": len(mapped) / len(mandatory) if mandatory else "NOT_APPLICABLE", "detected_losses": losses,
            "unverified_meanings": unverified,
            "gate": "FAIL" if losses else "REVIEW" if unverified else "PASS"}


# ------------------------------------------------------------------ the expanded prompt (existing compiler)


def _brand_core(brand: BrandIR) -> dict:
    """A prompting projection of the server's palette. It is not an approved BrandCore and is never stored as one."""
    pal, roles = brand.palette, brand.roles
    return {"brand_name": "Signal and Silence (working title)",
            "positioning_essence": "A study in periodic repetition and restraint.",
            "voice": {"tone_attributes": ["precise", "quiet"]},
            "color_story": [{"role": k, "description": f"{roles[k]} from {brand.source}", "reference_hex": pal[roles[k]]}
                            for k in ("ink", "ground", "accent")],
            "typography_direction": "Heavy geometric capitals drawn for this piece; small neutral sans for metadata.",
            "imagery_style": "Typography only. No imagery.",
            "motion": {"pace": "still", "emphasis_moments": ["none"], "reduced_motion_fallback": "The piece is a still image."},
            "logo_lockups": [{"lockup_id": "none", "lockup_type": "primary", "usage_context": "No logo appears in this piece.",
                              "minimum_size": "n/a", "clear_space_rule": "n/a", "placement_notes": "n/a", "generation_reference": "n/a"}]}


def expanded_prompt(req: AssetRequirement, brand: BrandIR) -> dict[str, Any]:
    """The existing compiler's package for this brief, with where each requirement appears in it."""
    result = compile_prompt_packages(PromptCompilerRequest(project_name="SIGNAL_AND_SILENCE", brand_core=_brand_core(brand),  # type: ignore[arg-type]
                                                           asset_requirements=[req]))
    package = result.prompt_packages[0] if result.prompt_packages else None
    return {"compiler_version": result.compiler_version, "final_state": result.final_state.value,
            "prompt": package.generic_master_prompt if package else "", "prompt_hash": package.prompt_hash if package else None}


def _expanded_line(r: Requirement, req: AssetRequirement, lines: list[str]) -> Optional[int]:
    needles = {"R-DIM": f"{req.production.width}", "R-AUD": req.audience, "R-CHA": f"{req.channel} / {req.destination}"}
    needle = _flat(needles.get(r.requirement_id, r.normalized_requirement)).casefold()
    return next((n for n, line in enumerate(lines, 1) if needle in _flat(line).casefold()), None)


def preserve(req: AssetRequirement, brand: BrandIR) -> dict[str, Any]:
    """The whole PRESERVE record for one brief: requirements, both prompts, source mapping, findings and the gate."""
    requirements = requirements_of(req)
    expanded, compact = expanded_prompt(req, brand), compact_prompt(requirements, req.asset_id)
    findings = find_losses(requirements, req.asset_id, compact)
    by_id, lines = {f.requirement_id: f for f in findings}, expanded["prompt"].splitlines()
    rows = [{**r.model_dump(mode="json"), "expanded_line": _expanded_line(r, req, lines), "compact_line": by_id[r.requirement_id].line,
             "finding": by_id[r.requirement_id].finding.value, "level": by_id[r.requirement_id].level} for r in requirements]
    absent = [r["requirement_id"] for r in rows if r["expanded_line"] is None and r["requirement_id"] != "R-POL"]
    return {"format": COMPACT_FORMAT, "brief_version": requirements[0].source_version, "requirements": rows, "expanded": expanded,
            "compact_prompt": compact, "findings": [f.model_dump(mode="json") for f in findings], "missing_from_expanded": absent,
            "summary": summarize(requirements, findings),
            "sizes": {"expanded_characters": len(expanded["prompt"]), "compact_characters": len(compact),
                      "tokens": None, "tokens_reason": "no tokenizer is installed; characters are measured instead"}}


# ------------------------------------------------------------------ E4: the recipe against the brief's numbers


_STATED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("amplitude", re.compile(r"amplitude (?:of )?(\d+(?:\.\d+)?) ?px", re.I)),
    ("phase", re.compile(r"phase (?:of )?(-?\d+(?:\.\d+)?)", re.I)),
    ("repeats", re.compile(r"(\d+) (?:carrier )?lines", re.I)),
    ("tolerance", re.compile(r"(?:error|tolerance)\D{0,40}?(\d+(?:\.\d+)?) ?px", re.I)),
)
_COUNTS = r"(?<![\w.])\d+(?:(?:\s*[,/–-]\s*(?:or\s+|and\s+)?|\s+(?:or|and|to)\s+)\d+)*(?![\w.])"
_CYCLES_AFTER = re.compile(rf"({_COUNTS})[\s-]+(?:(?:full|whole|complete|sine|wave)\s+)?cycles?\b", re.I)      # "6, 9 or 12 cycles"
_CYCLES_BEFORE = re.compile(rf"\bcycles?(?:\s+count)?\s*(?:[:=(]|\b(?:is|are|must\s+be)\b)\s*({_COUNTS})", re.I)  # "cycles: 6 or 9"
_CYCLE_TEXT = re.compile(r"cycles?\b", re.I)
_OTHER_COUNT = re.compile(r"\b(?:amplitude|phase)\s+(?:of\s+)?-?\d+(?:\.\d+)?|"                                    # "phase 0"
                          r"(?<![\w.])\d+(?:\.\d+)?[\s-]*(?:%|(?:px|pixels?|percent|degrees?|mm|cm|pt|points?|letters?|characters?|glyphs?|"
                          r"words?|(?:carrier\s+)?lines?|rows?|columns?|layers?|colou?rs?|versions?)\b)", re.I)     # "9 letters", "48 px"
_NUMBER = re.compile(r"(?<![\w.])\d+(?!\w|\.\d)")


def _stated_cycles(text: str) -> set[float]:
    """The cycle counts a requirement states. A number that counts something else ("the 9 letters") is not one.

    A "cycles" whose number no pattern finds ("keep the cycles at 6") still limits them, to every number left that
    does not count something else. Reading it as no limit would accept a drawing the brief rules out."""
    # A "cycles" that already has its number is taken out first, so "6 cycles: 9 letters" does not count the letters.
    rest = _CYCLES_AFTER.sub(" ", text)
    found = _CYCLES_AFTER.findall(text) + _CYCLES_BEFORE.findall(rest)
    rest = _CYCLES_BEFORE.sub(" ", rest)
    if _CYCLE_TEXT.search(rest):
        found += _NUMBER.findall(_OTHER_COUNT.sub(" ", rest))
    return {float(n) for counts in found for n in re.findall(r"\d+", counts)}


def departures(req: AssetRequirement, recipe: ConstructionRecipe) -> tuple[str, ...]:
    """Parameters whose value is not what the brief states. A value the brief does not mention cannot depart from it."""
    p, out = recipe.parameters.model_dump(), []
    for text in req.content_requirements:
        for name, pattern in _STATED:
            m = pattern.search(text)
            if m and float(m.group(1)) != float(p[name]):
                out.append(f"{name} is {p[name]:g}, the brief says {float(m.group(1)):g}")
        cycles = _stated_cycles(text)
        if cycles and float(p["cycles"]) not in cycles:
            out.append(f"cycles is {p['cycles']}, the brief allows {sorted(int(c) for c in cycles)}")
    return tuple(out)


def brief_check(req: AssetRequirement, recipe: ConstructionRecipe) -> Check:
    found = departures(req, recipe)
    return Check(check="construction.brief_values", level="Q5", result=Result.FAIL if found else Result.PASS,
                 detail=("departs from the brief: " + "; ".join(found))[:600] if found else "recipe values match every number the brief states")


__all__ = ["COMPACT_FORMAT", "Finding", "LOSSES", "Requirement", "RequirementFinding", "brief_check", "compact_prompt", "departures",
           "expanded_prompt", "find_losses", "preserve", "protected_values", "requirements_of", "summarize"]
