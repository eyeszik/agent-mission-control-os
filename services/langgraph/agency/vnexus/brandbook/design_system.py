"""A06: the production brand book ships its design system, compiled from the same approved genome.

The book and the design tokens are two projections of one authority. Tokens are
authored by ``foundry.tokens.token_document`` from the genome the book was built
from (``bridge.creative_genome``, approved values only) and compiled by the
repository's one token compiler (``agency.design_tokens.compile_css``); there is
no second compiler and no editable token file.

Agreement is checked, not assumed: every approved colour role must come back from
the token document's sRGB components and from the compiled CSS, and the approved
display/body families must lead their font stacks. A palette that is incomplete
or not ``#rrggbb`` produces no tokens (the foundry would otherwise derive a
seeded palette, which would be a brand claim nobody approved). In production a
design system that was not produced, or that disagrees with the book, is a
blocking check, so the book cannot reach READY_FOR_APPROVAL without it.
"""

from __future__ import annotations

import json
import re
from typing import Any, NamedTuple, Optional

from services.langgraph.agency.design_tokens import TokenTypeError

PAGE_ID = "p23"  # the handoff page owns the design system's checks
ROLES = ("ink", "paper", "accent", "accent_2", "muted")
_HEX = re.compile(r"^#[0-9a-f]{6}$")


class DesignSystem(NamedTuple):
    status: str                     # PRODUCED | NOT_PRODUCED
    reason: Optional[str] = None    # fixed code when NOT_PRODUCED
    doc: Optional[dict] = None      # DTCG document
    css: Optional[str] = None
    source_hash: Optional[str] = None

    def tokens_bytes(self) -> bytes:
        return (json.dumps(self.doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()


def _palette(approved: dict[str, Any]) -> Optional[dict[str, str]]:
    found = {role: approved.get(f"visual.color.{role}") for role in ROLES}
    if all(isinstance(v, str) and _HEX.match(v.strip().lower()) for v in found.values()):
        return {role: str(v).strip().lower() for role, v in found.items()}
    return None


def compile_for(approved: dict[str, Any], *, brand_name: str, genome_ref: str, resolution_hash: str,
                project_id: str) -> DesignSystem:
    """Tokens for exactly these approved values, or NOT_PRODUCED with a fixed reason. Nothing is stored here."""
    from services.langgraph.agency.foundry.tokens import compile_tokens

    from ..bridge import GenomeProjection, creative_genome

    if _palette(approved) is None:
        return DesignSystem("NOT_PRODUCED", "PALETTE_INCOMPLETE")
    p = GenomeProjection.__new__(GenomeProjection)
    p.values, p.brand_name, p.genome_ref, p.resolution_hash, p.used, p.missing = (
        dict(approved), brand_name, genome_ref, resolution_hash, {}, [])
    try:
        doc, css, source_hash = compile_tokens(creative_genome(p, project_id=project_id, deliverables=("genome", "design_tokens")))
    except (TokenTypeError, ValueError):
        # compile_genome refuses an ink/paper pair below the text-contrast floor; the token compiler refuses bad values.
        return DesignSystem("NOT_PRODUCED", "TOKENS_REFUSED")
    return DesignSystem("PRODUCED", None, doc, css, source_hash)


def _srgb_hex(value: Any) -> Optional[str]:
    comps = value.get("components") if isinstance(value, dict) else None
    if not isinstance(comps, list) or len(comps) != 3:
        return None
    return "#" + "".join(f"{max(0, min(255, round(float(c) * 255))):02x}" for c in comps)


def _check(check: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"page_id": PAGE_ID, "check": check, "status": "PASSED" if ok else "FAILED", "detail": detail[:400], "severity": "ERROR"}


def _colour_mismatches(ds: DesignSystem, palette: dict[str, str]) -> list[str]:
    out = []
    for role, hex_ in palette.items():
        token = _srgb_hex(ds.doc.get("color", {}).get(role, {}).get("$value"))
        css_hex = re.search(rf"--amc-color-{re.escape(role).replace('_', '[-_]')}:\s*(#[0-9a-fA-F]{{6}})", ds.css or "")
        if token != hex_ or css_hex is None or css_hex.group(1).lower() != hex_:
            out.append(f"{role}: book {hex_}, tokens {token}, css {css_hex.group(1).lower() if css_hex else None}")
    return out


def _font_mismatches(ds: DesignSystem, approved: dict[str, Any]) -> list[str]:
    out = []
    for key, stack in (("visual.typography.display", "display"), ("visual.typography.body", "text")):
        family = approved.get(key)
        lead = (ds.doc.get("font", {}).get(stack, {}).get("$value") or [None])[0]
        if isinstance(family, str) and family and lead != family:
            out.append(f"{stack}: book {family!r}, tokens lead {lead!r}")
    return out


def agreement(ds: DesignSystem, approved: dict[str, Any]) -> list[dict[str, Any]]:
    """Checks for the build record. A design system that was not produced fails; nothing is reported as a pass."""
    if ds.status != "PRODUCED":
        return [_check("design_system_produced", False, f"no design tokens: {ds.reason}")]
    colours, fonts = _colour_mismatches(ds, _palette(approved) or {}), _font_mismatches(ds, approved)
    return [_check("design_system_produced", True, f"DTCG tokens compiled from genome; source {ds.source_hash[:16]}"),
            _check("design_system_colours", not colours, "; ".join(colours) or "every approved colour role is the token and CSS value"),
            _check("design_system_typography", not fonts, "; ".join(fonts) or "approved families lead their token font stacks")]


__all__ = ["DesignSystem", "PAGE_ID", "agreement", "compile_for"]
