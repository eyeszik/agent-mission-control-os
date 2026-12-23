"""The colours one generated site or app may use: the house (PSEM) palette, or an approved brand's own (A08).

Templates name colour *slots* (``charcoal`` = ink, ``fog`` = muted, ``signal_red`` = accent, ...). For the house palette
those slots keep PSEM's fixed rules. For a brand palette the slots hold the brand's approved values, and every pairing is
computed with the WCAG function: a colour that is not legible in a place is replaced *there* by ink or paper, never
adjusted. A brand whose ink cannot be read on its paper is refused. The palette travels in ``WebsiteIR.token_refs``, so
the compiler, the browser checks and the release proof all judge the same values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Optional

from services.langgraph.agency.design_tokens import compile_css, hex_to_color
from services.langgraph.agency.foundry import psem
from services.langgraph.agency.foundry.contracts import CreativeGenome
from services.langgraph.agency.foundry.genome import compile_genome
from services.langgraph.agency.foundry.tokens import PREFIX, token_document
from services.langgraph.agency.ui_ux.tokens import wcag_contrast_ratio

Scheme = Literal["paper", "charcoal"]
Pairing = tuple[str, str, str, str]                       # (foreground slot, ground slot, use, role)
FLOOR = {"text": psem.TEXT_MIN, "large_text": psem.LARGE_TEXT_MIN, "graphic": psem.GRAPHIC_MIN}
CSS_VAR = {"charcoal": "ink", "paper": "paper", "signal_red": "accent", "amber": "accent-2", "fog": "muted", "graphite": "graphite"}
_REF = "palette."


@dataclass(frozen=True)
class Palette:
    colours: Mapping[str, str]                            # slot -> #rrggbb
    brand: bool                                           # False: the house palette and its fixed rules
    primary: str                                          # "signal_red" | "amber" (house) or "brand"

    def roles(self) -> dict[str, str]:
        return {role: self.colours[slot] for role, slot in psem.ROLES.items()}

    def refs(self) -> dict[str, str]:
        return {_REF + role: value for role, value in self.roles().items()} if self.brand else {}


HOUSE = Palette(dict(psem.PALETTE), False, "signal_red")


def ratio(p: Palette, fg: str, bg: str) -> float:
    return wcag_contrast_ratio(p.colours[fg], p.colours[bg])


def legal(p: Palette, fg: str, bg: str, use: str) -> bool:
    return ratio(p, fg, bg) >= FLOOR[use]


def brand_palette(roles: Mapping[str, Any]) -> Palette:
    """A brand's five approved colours. Refused when one is missing, malformed, or ink cannot be read on paper."""
    bad = sorted(r for r in psem.ROLES if not isinstance(roles.get(r), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", roles[r]))
    if bad:
        raise ValueError(f"UNSUPPORTED_BRAND_PALETTE: {', '.join(bad)} must be approved #rrggbb colours")
    colours = {slot: str(roles[role]).lower() for role, slot in psem.ROLES.items()}
    p = Palette({**colours, "graphite": colours["charcoal"]}, True, "brand")
    if not legal(p, "charcoal", "paper", "text"):
        raise ValueError(f"UNSUPPORTED_BRAND_PALETTE: ink on paper is {ratio(p, 'charcoal', 'paper'):.2f}:1, below 4.5:1")
    return p


def of_roles(roles: Mapping[str, Any]) -> Palette:
    """The house palette when these are exactly its colours (accents in either order), otherwise the brand's own."""
    grounds = all(str(roles.get(r)).lower() == psem.PALETTE[psem.ROLES[r]] for r in ("ink", "paper", "muted"))
    accents = [str(roles.get(r)).lower() for r in ("accent", "accent_2")]
    if grounds and set(accents) == {psem.PALETTE[a] for a in psem.ACCENTS}:
        return Palette(dict(psem.PALETTE), False, next(a for a in psem.ACCENTS if psem.PALETTE[a] == accents[0]))
    return brand_palette(roles)


def from_refs(token_refs: Mapping[str, str]) -> Palette:
    roles = {k[len(_REF):]: v for k, v in token_refs.items() if k.startswith(_REF)}
    return brand_palette(roles) if roles else HOUSE


def uses(p: Palette, scheme: Scheme) -> dict[str, str]:
    """What each part of a brand section is painted with on this ground: the first legible choice."""
    ground, on = ("paper", "charcoal") if scheme == "paper" else ("charcoal", "paper")

    def pick(use: str, *slots: str) -> str:
        return next((s for s in slots if legal(p, s, ground, use)), on)

    cta_bg = pick("graphic", "signal_red")
    cta_fg = next((s for s in ("paper", "charcoal") if s != cta_bg and legal(p, s, cta_bg, "text")), None)
    if cta_fg is None:                                    # an accent that carries no legible label is not a button
        cta_bg, cta_fg = on, ground
    return {"heading": on, "label": on if scheme == "paper" else pick("text", "fog"), "serial": pick("text", "signal_red"),
            "rule": pick("graphic", "signal_red", "fog"), "cta_bg": cta_bg, "cta_fg": cta_fg}


def section_plan(p: Palette, scheme: Scheme) -> tuple[Pairing, ...]:
    u = uses(p, scheme)
    return ((u["heading"], scheme, "text", "heading/body"), (u["label"], scheme, "text", "label"),
            (u["serial"], scheme, "text", "serial"), (u["rule"], scheme, "graphic", "rule"),
            (u["cta_fg"], u["cta_bg"], "text", "cta"))


def chrome_plan(p: Palette) -> tuple[Pairing, ...]:
    small = uses(p, "charcoal")["label"]
    return (("charcoal", "paper", "text", "header/nav"), (header_rule(p), "paper", "graphic", "header rule"),
            ("paper", "charcoal", "text", "footer"), (small, "charcoal", "text", "footer-small"))


def header_rule(p: Palette) -> str:
    return "fog" if legal(p, "fog", "paper", "graphic") else "charcoal"


def plan_errors(p: Palette, plan: tuple[Pairing, ...], where: str) -> list[str]:
    return [f"{where} {role}: {fg} on {bg} is {ratio(p, fg, bg):.2f}:1, below {FLOOR[use]}:1 for {use}"
            for fg, bg, use, role in plan if not legal(p, fg, bg, use)]


def _var(slot: str) -> str:
    return f"var(--amc-color-{CSS_VAR[slot]})"


def section_vars(p: Palette, scheme: Scheme) -> str:
    u = uses(p, scheme)
    return " ".join(f"--{name}: {_var(u[key])};" for name, key in (
        ("label", "label"), ("rule", "rule"), ("serial", "serial"), ("cta-bg", "cta_bg"), ("cta-fg", "cta_fg")))


def brand_css(p: Palette) -> str:
    """Overrides that apply only to a site in a brand's own palette; token variables only, no literal colours."""
    return ("\n/* The approved brand's palette: each part uses the first approved colour that is legible there. */\n"
            f".sec--paper {{ {section_vars(p, 'paper')} }}\n"
            f".sec--charcoal, .sec--charcoal[data-accent=\"signal_red\"] {{ {section_vars(p, 'charcoal')} }}\n"
            f".site-header {{ border-bottom-color: {_var(header_rule(p))}; }}\n"
            f".site-footer small {{ color: {_var(uses(p, 'charcoal')['label'])}; }}\n")


def app_css(p: Palette) -> str:
    """The application's primary button: the accent where a brand's own accent carries a legible label, otherwise ink."""
    u = uses(p, "paper") if p.brand else {"cta_bg": "charcoal", "cta_fg": "paper"}
    return f".app {{ --app-cta-bg: {_var(u['cta_bg'])}; --app-cta-fg: {_var(u['cta_fg'])}; }}\n"


def compile_brand_genome(brief: Any, p: Palette, *, project_id: str) -> CreativeGenome:
    """The house grammar and layout with this palette. ``brief`` is a compiled site's or app's brief."""
    base = psem.psem_brief(brief.organization, offering=brief.offering, target_audience=brief.audience, seed=brief.seed)
    if not p.brand:
        return psem.compile_psem_genome(base, project_id=project_id)
    return compile_genome(base.model_copy(update={"brand_constraints": {"palette": p.roles()}}), project_id=project_id)


def compile_tokens(genome: CreativeGenome, p: Palette) -> tuple[dict, str, str]:
    if not p.brand:
        return psem.compile_psem_tokens(genome)
    doc = token_document(genome)
    doc["color"]["graphite"] = {"$value": hex_to_color(p.colours["graphite"])}
    doc["$description"] = doc["$description"] + "; approved brand palette"
    graph, css = compile_css(doc, prefix=PREFIX, source_label=f"brand-genome:{genome.content_hash[:16]}")
    return doc, css, graph.source_hash


def plate(genome: CreativeGenome, p: Palette, *, title: str, motif_seed: int = 0) -> str:
    """The house plate motif in this palette; a role that would vanish on ink is painted in paper instead."""
    if not p.brand:
        return psem.plate(genome, title=title, motif_seed=motif_seed)
    from services.langgraph.agency.foundry.compose import to_svg

    def safe(role: Optional[str]) -> Optional[str]:
        if not role or role in ("none", "ink"):
            return role
        return role if legal(p, psem.ROLES[role], "charcoal", "graphic") else "paper"

    ir = psem.plate_ir(genome, title=title, motif_seed=motif_seed)
    prims = tuple(x.model_copy(update={"fill": safe(x.fill), "stroke": safe(x.stroke)}) for x in ir.primitives)
    return to_svg(ir.model_copy(update={"primitives": prims}), genome)


__all__ = ["HOUSE", "Palette", "app_css", "brand_css", "brand_palette", "chrome_plan", "compile_brand_genome", "compile_tokens", "from_refs",
           "legal", "of_roles", "plan_errors", "plate", "ratio", "section_plan", "section_vars", "uses"]
