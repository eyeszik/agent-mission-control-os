"""VNEXUS graphic design and identity production: deliverable specifications and deterministic validators.

Deliverables are composed from the bridged foundry genome (vector first) and
rendered through the media fabric's local providers, so a format is offered
only where a working encoder exists on this host (SVG always; PNG, WebP and
PDF through local Chromium, WebP also needs Pillow). Measuring needs neither.

Validators measure things a machine can measure on the produced bytes or the
composition IR: reproduction at small sizes, optical centring, stroke
consistency, palette conformance, text contrast, safe areas, crop behaviour,
transparency and dimensions. Whether a design is good stays a human call.
"""

from __future__ import annotations

import hashlib
import re
import statistics
from collections import Counter
from typing import Any, Optional
from xml.sax.saxutils import escape

from services.langgraph.agency.execution_fabric.verifiers import palette_conformance
from services.langgraph.agency.foundry import compose
from services.langgraph.agency.foundry.contracts import CompositionIR, CreativeGenome
from services.langgraph.agency.ui_ux.tokens import wcag_contrast_ratio

from .art_director import PLATFORM_PRESETS
from .genome import _Strict
from .master import MasterMark, knockout, on_canvas, paints, parse, placed, recoloured
from .media_fabric import Capability

IDENTITY_DELIVERABLES = ("logo_mark", "logo_lockup", "logo_variants", "monogram", "icon_family", "color_system", "typography_specimen", "poster",
                         "social_graphics", "presentation", "editorial_layout", "brand_guidelines")
MARK_DELIVERABLES = frozenset({"logo_mark", "logo_lockup", "logo_variants", "brand_guidelines"})   # these show the mark
PROVIDER_FOR = {Capability.VECTOR_SVG: "local.svg", Capability.RASTER_PNG: "local.chromium_raster",
                Capability.RASTER_WEBP: "local.pillow_webp", Capability.DOCUMENT_PDF: "local.chromium_pdf",
                Capability.MOTION_MP4: "local.svg_motion"}


class OutputSpec(_Strict):
    deliverable: str
    name: str
    capability: Capability
    width: int
    height: int
    source: dict[str, Any]          # {"svg": ...} or {"html": ...}
    safe_margin: float = 0.06
    transparent: bool = False


def transparent_svg(svg: str, ir: CompositionIR, genome: CreativeGenome) -> str:
    """Drop the full-bleed background rectangle so the mark sits on transparency."""
    bg = f'<rect width="{ir.width}" height="{ir.height}" fill="{genome.palette.roles()[ir.background]}"/>'
    if bg not in svg:
        raise ValueError("background rectangle not found")
    return svg.replace(bg, "", 1)


def composed_master(genome: CreativeGenome) -> MasterMark:
    """The genome's own mark as a master, for a brand that has not frozen a direction yet."""
    ir = compose.mark(genome, size=512)
    return parse(transparent_svg(compose.to_svg(ir, genome), ir, genome).encode(), artifact_id="composed:visual.logo.mark")


def mark_specs(genome: CreativeGenome, master: MasterMark) -> list[OutputSpec]:
    """The approved master itself, byte for byte, and the same geometry on transparency."""
    width, height = master.size()
    clear = on_canvas(knockout(master, genome.palette.roles()["paper"]), width=512, height=512, title=f"{genome.brand_name} mark")
    return [OutputSpec(deliverable="logo_mark", name="logo-mark.svg", capability=Capability.VECTOR_SVG, width=width, height=height,
                       source={"svg": master.svg}),
            OutputSpec(deliverable="logo_mark", name="logo-mark-transparent.png", capability=Capability.RASTER_PNG, width=512,
                       height=512, source={"svg": clear}, transparent=True)]


def lockup_svg(genome: CreativeGenome, mark: str, *, on: str = "paper") -> tuple[str, CompositionIR]:
    """The composed lockup with the given mark markup in the mark's box (40, 40, 280, 280 of 1200 x 360)."""
    ir = compose.lockup(genome, width=1200, height=360, on=on).model_copy(update={"primitives": ()})
    svg = compose.to_svg(ir, genome)
    cut = svg.index("<text")
    return svg[:cut] + placed(mark, x=40, y=40, width=280, height=280) + "\n" + svg[cut:], ir


def variant_specs(genome: CreativeGenome, master: MasterMark) -> tuple[list[OutputSpec], dict[str, CompositionIR]]:
    """Inverse, one-colour and wordmark versions derived from one master by swapping exact paints; geometry is untouched."""
    pal = genome.palette.roles()
    clear = master.model_copy(update={"svg": knockout(master, pal["paper"])})
    inverse = recoloured(clear, {pal["ink"]: pal["paper"], pal["paper"]: pal["ink"]})
    one = recoloured(clear, {c: pal["ink"] for c in paints(clear.svg) if c != pal["paper"].lower()})
    lockup, lockup_ir = lockup_svg(genome, inverse, on="ink")
    word_ir = compose.lockup(genome, width=1200, height=360).model_copy(update={"primitives": (), "title": f"{genome.brand_name} wordmark"})
    word_ir = word_ir.model_copy(update={"text": tuple(t.model_copy(update={"x": 40}) for t in word_ir.text)})
    name = genome.brand_name
    rows = (("mark-inverse.svg", on_canvas(inverse, width=512, height=512, title=f"{name} mark, inverse", ground=pal["ink"]), 512, 512),
            ("mark-one-colour.svg", on_canvas(one, width=512, height=512, title=f"{name} mark, one colour", ground=pal["paper"]), 512, 512),
            ("lockup-inverse.svg", lockup, 1200, 360), ("wordmark.svg", compose.to_svg(word_ir, genome), 1200, 360))
    out = [OutputSpec(deliverable="logo_variants", name=n, capability=Capability.VECTOR_SVG, width=w, height=h, source={"svg": s})
           for n, s, w, h in rows]
    return out, {"lockup-inverse.svg": lockup_ir, "wordmark.svg": word_ir}


def monogram_svg(genome: CreativeGenome, *, size: int = 512) -> str:
    pal = genome.palette.roles()
    letters = "".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", genome.brand_name)[:2]).upper() or "?"
    family = ", ".join(genome.typography_rules["stacks"]["display"])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" role="img" '
            f'aria-label="{escape(genome.brand_name)} monogram"><title>{escape(genome.brand_name)} monogram</title>'
            f'<circle cx="{size / 2}" cy="{size / 2}" r="{size * 0.46:.2f}" fill="{pal["ink"]}"/>'
            f'<text x="{size / 2}" y="{size * 0.6:.2f}" text-anchor="middle" font-family="{escape(family, {chr(34): "&quot;"})}" '
            f'font-size="{size * 0.34:.2f}" font-weight="700" fill="{pal["paper"]}">{escape(letters)}</text></svg>\n')


def color_system_svg(genome: CreativeGenome, *, width: int = 1200, height: int = 720) -> str:
    pal = genome.palette.roles()
    cells = []
    n = len(pal)
    w = width / n
    for i, (role, value) in enumerate(pal.items()):
        on_ink = wcag_contrast_ratio(value, pal["ink"])
        on_paper = wcag_contrast_ratio(value, pal["paper"])
        label_fill = pal["ink"] if on_ink < on_paper and wcag_contrast_ratio(pal["ink"], value) >= 4.5 else pal["paper"]
        if wcag_contrast_ratio(label_fill, value) < 4.5:
            label_fill = pal["ink"] if wcag_contrast_ratio(pal["ink"], value) >= wcag_contrast_ratio(pal["paper"], value) else pal["paper"]
        x = i * w
        cells.append(f'<rect x="{x:.2f}" y="0" width="{w:.2f}" height="{height * 0.7:.2f}" fill="{value}"/>'
                     f'<text x="{x + 24:.2f}" y="{height * 0.7 - 60:.2f}" font-family="sans-serif" font-size="28" font-weight="700" '
                     f'fill="{label_fill}">{escape(role)}</text>'
                     f'<text x="{x + 24:.2f}" y="{height * 0.7 - 24:.2f}" font-family="monospace" font-size="20" fill="{label_fill}">'
                     f'{value}</text>'
                     f'<text x="{x + 24:.2f}" y="{height * 0.78:.2f}" font-family="monospace" font-size="18" fill="{pal["ink"]}">'
                     f'on paper {on_paper}:1</text>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(genome.brand_name)} colour system"><title>{escape(genome.brand_name)} colour system</title>'
            f'<rect width="{width}" height="{height}" fill="{pal["paper"]}"/>{"".join(cells)}</svg>\n')


def typography_specimen_svg(genome: CreativeGenome, *, width: int = 1200, height: int = 800) -> str:
    pal = genome.palette.roles()
    display = ", ".join(genome.typography_rules["stacks"]["display"])
    text = ", ".join(genome.typography_rules["stacks"]["text"])
    ratio = float(genome.typography_rules.get("scale_ratio", 1.333))
    steps, y, rows = [16 * ratio ** k for k in range(5, -1, -1)], 120.0, []
    for size in steps:
        rows.append(f'<text x="64" y="{y:.2f}" font-family="{escape(display, {chr(34): "&quot;"})}" font-size="{size:.2f}" '
                    f'font-weight="{genome.typography_rules.get("display_weight", 700)}" fill="{pal["ink"]}">'
                    f'{escape(genome.brand_name)} {size:.0f}px</text>')
        y += size * 1.3
    rows.append(f'<text x="64" y="{height - 64}" font-family="{escape(text, {chr(34): "&quot;"})}" font-size="18" fill="{pal["ink"]}">'
                f'Body: {escape(genome.typography_rules["stacks"]["text"][0])}, minimum {genome.typography_rules.get("min_body_px", 16)}px; '
                f'scale ratio {ratio}</text>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(genome.brand_name)} typography specimen"><title>Typography specimen</title>'
            f'<rect width="{width}" height="{height}" fill="{pal["paper"]}"/>{"".join(rows)}</svg>\n')


def specs(genome: CreativeGenome, deliverables: tuple[str, ...], *, copy: dict[str, str], constraints: list[dict[str, Any]],
          genome_ref: str, guidelines: Optional[tuple[str, int, int]] = None,
          master: Optional[MasterMark] = None) -> tuple[list[OutputSpec], dict[str, CompositionIR]]:
    """Output specifications. ``guidelines`` is the brand book HTML and page size rendered from the approved
    projection by ``vnexus.brandbook`` (the guidelines are never a fixed template with invented rules).
    ``master`` is the approved identity master: when there is one, every output that shows the mark is drawn from it."""
    unknown = sorted(set(deliverables) - set(IDENTITY_DELIVERABLES))
    if unknown:
        raise ValueError(f"unknown identity deliverables: {unknown}")
    out: list[OutputSpec] = []
    irs: dict[str, CompositionIR] = {}
    S = OutputSpec
    want = set(deliverables)
    if "logo_mark" in want and master is not None:
        out += mark_specs(genome, master)
    elif "logo_mark" in want:
        ir = compose.mark(genome, size=512)
        irs["logo_mark"] = ir
        svg = compose.to_svg(ir, genome)
        out += [S(deliverable="logo_mark", name="logo-mark.svg", capability=Capability.VECTOR_SVG, width=512, height=512, source={"svg": svg}),
                S(deliverable="logo_mark", name="logo-mark-transparent.png", capability=Capability.RASTER_PNG, width=512, height=512,
                  source={"svg": transparent_svg(svg, ir, genome)}, transparent=True)]
    if "logo_lockup" in want:
        if master is not None:
            svg, ir = lockup_svg(genome, knockout(master, genome.palette.roles()["paper"]))
        else:
            ir = compose.lockup(genome, width=1200, height=360)
            svg = compose.to_svg(ir, genome)
        irs["logo_lockup"] = ir
        out += [S(deliverable="logo_lockup", name="logo-lockup.svg", capability=Capability.VECTOR_SVG, width=1200, height=360, source={"svg": svg}),
                S(deliverable="logo_lockup", name="logo-lockup.pdf", capability=Capability.DOCUMENT_PDF, width=1200, height=360, source={"svg": svg})]
    if "logo_variants" in want:
        made, made_irs = variant_specs(genome, master or composed_master(genome))
        out += made
        irs.update(made_irs)
    if "monogram" in want:
        out.append(S(deliverable="monogram", name="monogram.svg", capability=Capability.VECTOR_SVG, width=512, height=512,
                     source={"svg": monogram_svg(genome)}))
    if "icon_family" in want:
        for name in sorted(compose.ICON_PATHS):
            out.append(S(deliverable="icon_family", name=f"icon-{name}.svg", capability=Capability.VECTOR_SVG, width=48, height=48,
                         source={"svg": compose.icon_svg(genome, name)}))
    if "color_system" in want:
        svg = color_system_svg(genome)
        out += [S(deliverable="color_system", name="color-system.svg", capability=Capability.VECTOR_SVG, width=1200, height=720, source={"svg": svg}),
                S(deliverable="color_system", name="color-system.pdf", capability=Capability.DOCUMENT_PDF, width=1200, height=720, source={"svg": svg})]
    if "typography_specimen" in want:
        out.append(S(deliverable="typography_specimen", name="typography-specimen.svg", capability=Capability.VECTOR_SVG, width=1200,
                     height=800, source={"svg": typography_specimen_svg(genome)}))
    headline, subhead, cta, meta = (copy.get(k, "") for k in ("headline", "subhead", "cta", "meta"))
    if not headline:
        headline = genome.brand_name
    if "poster" in want:
        ir = compose.poster(genome, headline=headline, subhead=subhead, cta=cta, meta=meta, width=1200, height=1697)
        irs["poster"] = ir
        svg = compose.to_svg(ir, genome)
        out += [S(deliverable="poster", name="poster.svg", capability=Capability.VECTOR_SVG, width=1200, height=1697, source={"svg": svg}),
                S(deliverable="poster", name="poster.png", capability=Capability.RASTER_PNG, width=1200, height=1697, source={"svg": svg}),
                S(deliverable="poster", name="poster.pdf", capability=Capability.DOCUMENT_PDF, width=1200, height=1697, source={"svg": svg})]
    if "social_graphics" in want:
        for preset in ("social.square", "social.portrait_4x5", "web.open_graph"):
            spec = PLATFORM_PRESETS[preset]
            ir = compose.poster(genome, headline=headline, subhead=subhead, cta=cta, width=spec.width, height=spec.height)
            irs[f"social_graphics:{preset}"] = ir
            svg = compose.to_svg(ir, genome)
            stem = preset.replace(".", "-")
            out += [S(deliverable="social_graphics", name=f"{stem}.png", capability=Capability.RASTER_PNG, width=spec.width,
                      height=spec.height, source={"svg": svg}, safe_margin=spec.safe_margin),
                    S(deliverable="social_graphics", name=f"{stem}.webp", capability=Capability.RASTER_WEBP, width=spec.width,
                      height=spec.height, source={"svg": svg}, safe_margin=spec.safe_margin)]
    if "presentation" in want:
        ir = compose.poster(genome, headline=headline, subhead=subhead, meta=meta, width=1920, height=1080)
        irs["presentation"] = ir
        svg = compose.to_svg(ir, genome)
        out += [S(deliverable="presentation", name="title-slide.svg", capability=Capability.VECTOR_SVG, width=1920, height=1080, source={"svg": svg}),
                S(deliverable="presentation", name="title-slide.pdf", capability=Capability.DOCUMENT_PDF, width=1920, height=1080, source={"svg": svg})]
    if "editorial_layout" in want:
        ir = compose.poster(genome, headline=headline, subhead=subhead, meta=meta, width=794, height=1123)
        irs["editorial_layout"] = ir
        out.append(S(deliverable="editorial_layout", name="editorial-a4.pdf", capability=Capability.DOCUMENT_PDF, width=794, height=1123,
                     source={"svg": compose.to_svg(ir, genome)}))
    if "brand_guidelines" in want:
        if guidelines is None:
            raise ValueError("brand_guidelines is rendered from the approved projection; pass the brand book HTML")
        html, width, height = guidelines
        out.append(S(deliverable="brand_guidelines", name="brand-guidelines.pdf", capability=Capability.DOCUMENT_PDF, width=width,
                     height=height, source={"html": html}))
    return out, irs


# --------------------------------------------------------------------------- validators


def _check(name: str, passed: Optional[bool], detail: str, *, severity: str = "ERROR") -> dict[str, Any]:
    return {"check": name, "passed": passed, "detail": detail, "severity": severity,
            "status": "NOT_RUN" if passed is None else ("PASSED" if passed else "FAILED")}


def text_contrast(ir: CompositionIR, genome: CreativeGenome) -> dict[str, Any]:
    pal = genome.palette.roles()
    bad = []
    for t in ir.text:
        ratio = wcag_contrast_ratio(pal[t.fill], pal[ir.background])
        floor = 3.0 if t.size >= 24 else 4.5  # WCAG large text: 24px regular / 18.66px bold
        if ratio < floor:
            bad.append(f"{t.role} {ratio}:1 < {floor}:1")
    return _check("text_contrast", not bad, "; ".join(bad) or f"{len(ir.text)} text block(s) meet WCAG 2.2 AA")


def _text_box(t: Any) -> tuple[float, float, float, float]:
    width = len(t.text) * t.size * 0.55
    x0 = t.x - (width if t.anchor == "end" else width / 2 if t.anchor == "middle" else 0)
    return x0, t.y - t.size * 0.8, x0 + width, t.y + t.size * 0.2


def text_overlap(ir: CompositionIR) -> dict[str, Any]:
    """Conservative preflight only; font geometry must also be measured after rendering."""
    overlaps = []
    for i, a in enumerate(ir.text):
        ax0, ay0, ax1, ay1 = _text_box(a)
        for b in ir.text[i + 1:]:
            bx0, by0, bx1, by1 = _text_box(b)
            if min(ax1, bx1) - max(ax0, bx0) > 1 and min(ay1, by1) - max(ay0, by0) > 1:
                overlaps.append(f"{a.role}/{b.role}")
    return _check("estimated_text_overlap", not overlaps,
                  "estimated text boxes overlap: " + ", ".join(overlaps) if overlaps else
                  "estimated text boxes do not overlap; rendered geometry still needs review")


def rendered_text_layout(ir: CompositionIR, genome: CreativeGenome, *, margin: float, work: Any) -> dict[str, Any]:
    """Check the actual text bounding boxes in the isolated local browser.

    Text elements are constructed as textContent from the IR, never as inline
    caller-supplied markup. This checks text/text and canvas bounds, not every
    decorative primitive or the human judgment of visual quality.
    """
    from services.langgraph.agency.foundry import compose
    from services.langgraph.agency.visual.browser import measure_svg_text

    elements = [{"role": t.role, "text": t.text, "x": t.x, "y": t.y, "size": t.size, "weight": t.weight,
                 "family": compose._family(genome, t.family),  # noqa: SLF001 - same font stack as SVG serialization
                 "anchor": t.anchor, "tracking": round(t.tracking * t.size, 2), "rotation": t.rotation}
                for t in ir.text]
    result = measure_svg_text(elements, width=ir.width, height=ir.height, margin=margin, out_dir=work)
    if result["status"] != "MEASURED":
        return _check("rendered_text_layout", None, result.get("reason", "browser measurement unavailable"))
    overlaps, outside = result["overlaps"], result["outside"]
    ok = not overlaps and not outside
    return _check("rendered_text_layout", ok,
                  f"rendered boxes: {len(overlaps)} overlap(s), {len(outside)} outside safe area; "
                  "decorative artwork and creative quality need human review")


def safe_area(ir: CompositionIR, margin: float) -> dict[str, Any]:
    m = margin * min(ir.width, ir.height)
    outside = []
    for t in ir.text:
        x0, y0, x1, y1 = _text_box(t)
        if x0 < m - 1 or y0 < m - 1 or x1 > ir.width - m + 1 or y1 > ir.height - m + 1:
            outside.append(t.role)
    return _check("safe_area", not outside, f"text outside the {margin:.0%} safe area: {sorted(set(outside))}" if outside else
                  f"all text inside a {margin:.0%} safe area (estimated text widths)")


def crop_behavior(ir: CompositionIR, aspect: float) -> dict[str, Any]:
    """Which text survives a centre crop to ``aspect`` (w/h). Informational: crops are a layout decision."""
    if ir.width / ir.height > aspect:
        cw, ch = ir.height * aspect, ir.height
    else:
        cw, ch = ir.width, ir.width / aspect
    left, top = (ir.width - cw) / 2, (ir.height - ch) / 2
    clipped = sorted({t.role for t in ir.text if (b := _text_box(t)) and (b[0] < left or b[2] > left + cw or b[1] < top or b[3] > top + ch)})
    return _check(f"crop_{aspect:.2f}", not clipped, f"clipped by a centre crop: {clipped}" if clipped else "all text survives",
                  severity="WARNING")


def stroke_consistency(svgs: list[str]) -> dict[str, Any]:
    widths = [float(w) for svg in svgs for w in re.findall(r'stroke-width="([0-9.]+)"', svg)]
    if not widths:
        return _check("stroke_consistency", None, "no strokes found")
    spread = (statistics.pstdev(widths) / statistics.mean(widths)) if len(widths) > 1 else 0.0
    return _check("stroke_consistency", spread <= 0.05, f"{len(widths)} strokes, coefficient of variation {spread:.3f}")


def palette_check(svg: str, genome: CreativeGenome) -> dict[str, Any]:
    v = palette_conformance(svg, genome.palette.roles().values())
    return _check("palette_conformance", v.passed, v.detail)


def stored_palette(data: bytes, genome: CreativeGenome) -> dict[str, Any]:
    """Palette conformance of the bytes that were stored, not of the markup that was requested."""
    v = palette_conformance(data.decode("utf-8", errors="replace"), genome.palette.roles().values())
    return _check("stored_palette", v.passed, v.detail)


def master_bytes(data: bytes, master: MasterMark) -> dict[str, Any]:
    digest = hashlib.sha256(data).hexdigest()
    return _check("master_bytes", digest == master.sha256, f"stored {digest[:16]}, approved master {master.sha256[:16]}")


def mark_contrast(svg: str, ground: str) -> dict[str, Any]:
    """Each paint of the mark against its ground, 3:1 (WCAG 2.2 SC 1.4.11). Logos are exempt from WCAG, so this warns."""
    low = [f"{c} {wcag_contrast_ratio(c, ground)}:1" for c in paints(svg) if c != ground.lower() and wcag_contrast_ratio(c, ground) < 3]
    return _check("mark_contrast", not low, f"below 3:1 on {ground}: {', '.join(low)}" if low else f"every paint is at least 3:1 on {ground}",
                  severity="WARNING")


def one_colour_separation(master: MasterMark, paper: str) -> dict[str, Any]:
    merged = [c for c in paints(knockout(master, paper)) if c != paper.lower()]
    return _check("one_colour_separation", len(merged) <= 1, f"{len(merged)} colours became one; shapes that touch may merge, so look at it"
                  if len(merged) > 1 else "the master already uses one colour", severity="WARNING")


MATCH_TOLERANCE = 0.05   # differing pixels as a share of the mark's own area: antialiased edges and the trace's half-unit tile overlap
MATCH_DELTA_E = 10.0


def matches_master(png_bytes: bytes, master: MasterMark, *, ground: str, work: Any) -> dict[str, Any]:
    """The stored PNG laid over the master's ground, compared with a fresh render of the approved master."""
    from pathlib import Path

    from services.langgraph.agency.avic import png
    from services.langgraph.agency.visual.browser import probe_browser, rasterize_svg

    from .directions.measure import delta_e, hex_rgb

    if not probe_browser().get("available"):
        return _check("matches_master", None, "NOT_RUN: local Chromium unavailable")
    made = png.decode(png_bytes)
    reference = on_canvas(master.svg, width=made.width, height=made.height, title="master", ground=ground)
    run = rasterize_svg(reference, width=made.width, height=made.height, out_dir=Path(work))
    if run["status"] != "PASSED":
        return _check("matches_master", None, "NOT_RUN: " + ", ".join(run["findings"]))
    want, base = png.decode(Path(run["capture"]).read_bytes()), hex_rgb(ground)
    step = max(1, min(made.width, made.height) // 128)
    spots = [(y * made.width + x) * 4 for y in range(0, made.height, step) for x in range(0, made.width, step)]

    def over(raster: Any, i: int) -> tuple[int, int, int]:
        r, g, b, a = raster.rgba[i:i + 4]
        return tuple(round((c * a + p * (255 - a)) / 255) for c, p in zip((r, g, b), base))  # type: ignore[return-value]
    pairs = [(over(made, i), over(want, i)) for i in spots]
    drawn = sum(1 for _, b in pairs if delta_e(b, base) > MATCH_DELTA_E)
    if not drawn:
        return _check("matches_master", False, "the approved master shows nothing on its ground")
    share = sum(1 for a, b in pairs if a != b and delta_e(a, b) > MATCH_DELTA_E) / drawn
    return _check("matches_master", share <= MATCH_TOLERANCE, f"differs from the approved master by {share:.1%} of the mark's area "
                                                              f"(limit {MATCH_TOLERANCE:.0%}, {len(spots)} sampled pixels)")


_PNG_MODES = {0: "L", 2: "RGB", 4: "LA", 6: "RGBA"}   # the colour type byte of the header


def raster_metrics(data: bytes) -> dict[str, Any]:
    from services.langgraph.agency.avic import png

    r = png.decode(data)
    w, h = r.width, r.height
    corners = [r.pixel(x, y)[3] for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    total = sx = sy = 0
    for y in range(0, h, max(1, h // 128)):
        for x in range(0, w, max(1, w // 128)):
            a = r.pixel(x, y)[3]
            if a > 16:
                total += a
                sx += x * a
                sy += y * a
    centroid = (sx / total / w, sy / total / h) if total else (None, None)
    return {"mode": _PNG_MODES[data[25]], "size": (w, h), "corner_alpha": corners, "centroid": centroid}


def transparency(png: bytes) -> dict[str, Any]:
    m = raster_metrics(png)
    ok = m["mode"] in ("RGBA", "LA") and max(m["corner_alpha"]) == 0
    return _check("transparency", ok, f"mode {m['mode']}, corner alpha {m['corner_alpha']}")


def optical_centre(png: bytes, *, tolerance: float = 0.06) -> dict[str, Any]:
    cx, cy = raster_metrics(png)["centroid"]
    if cx is None:
        return _check("optical_centre", False, "no visible pixels")
    off = max(abs(cx - 0.5), abs(cy - 0.5))
    return _check("optical_centre", off <= tolerance, f"ink centroid offset {off:.3f} of the canvas (tolerance {tolerance})",
                  severity="WARNING")


def _foreground_share(data: bytes) -> float:
    """Share of pixels whose luma differs from the most common one."""
    from services.langgraph.agency.avic import png

    px = png.decode(data).rgba
    luma = [(299 * px[i] + 587 * px[i + 1] + 114 * px[i + 2]) // 1000 for i in range(0, len(px), 4)]
    hist = Counter(luma)
    background = max(range(256), key=lambda v: hist[v])
    return sum(n for v, n in hist.items() if abs(v - background) > 24) / len(luma)


def min_reproduction(svg: str, *, sizes: tuple[int, ...] = (16, 24, 32), work: Any) -> dict[str, Any]:
    """Render the mark small in Chromium and require visible, non-solid coverage at every size."""
    from services.langgraph.agency.visual.browser import capture_svg_sizes, probe_browser

    if not probe_browser().get("available"):
        return _check("min_reproduction", None, "NOT_RUN: local Chromium unavailable")
    run = capture_svg_sizes(svg, sizes=sizes, out_dir=work)
    results = [(entry["size"], round(_foreground_share((work / entry["capture"]).read_bytes()), 3))
               for entry in run.get("result", {}).get("sizes", [])]
    ok = len(results) == len(sizes) and all(0.03 <= f <= 0.97 for _, f in results)
    return _check("min_reproduction", ok, "foreground coverage by size: " + ", ".join(f"{s}px {f:.0%}" for s, f in results))


__all__ = ["IDENTITY_DELIVERABLES", "MARK_DELIVERABLES", "OutputSpec", "PROVIDER_FOR", "color_system_svg", "crop_behavior",
           "min_reproduction", "monogram_svg", "optical_centre", "palette_check", "raster_metrics", "safe_area", "specs",
           "stroke_consistency", "text_contrast", "text_overlap", "rendered_text_layout", "transparency", "transparent_svg",
           "typography_specimen_svg"]
