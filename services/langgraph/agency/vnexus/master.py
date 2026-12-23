"""The approved identity master as drawable geometry: one source for every output that shows the mark (A05).

A frozen creative direction pins ``visual.logo.master_artifact`` + ``master_sha256`` in the genome. This module reads
those stored bytes and places or recolours them; it never draws a substitute. A master that is not native, safe vector
geometry raises ``MasterUnusable``. So does a recolour whose paints are not plain attributes: guessing at a stylesheet
or a gradient would invent a design decision a designer has to make.

Pure: no storage, no browser.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Iterator, Optional
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .genome import _Strict

_ROOT = re.compile(r"<svg\b[^>]*>")
_SIZING = re.compile(r"""\s(?:x|y|width|height)\s*=\s*("[^"]*"|'[^']*')""")
_PAINT = re.compile(r'\b(fill|stroke)="(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6})"')
_HEX = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
_SHAPES = ("path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "text")
_SKIPPED = ("defs", "title", "desc", "metadata", "clipPath", "mask", "symbol", "pattern", "marker")
_TILE = re.compile(r'<rect id="r\d+"[^>]*\bfill="(#[0-9a-fA-F]{6})"[^>]*/>')
_TILE_SIDE = re.compile(r'\b(width|height)="([0-9.]+)"')
TILE_OVERLAP = 0.5   # agency.avic.optimize widens every tile by this so neighbours leave no seam
TRACE_LAYER = 'id="fidelity-layer"'   # agency.avic.optimize: rectangles that partition the canvas, ground included


# Every reason a master is refused, in the words a person reads. Reports look the sentence up by code, so parser and
# exception text never reaches a response.
UNUSABLE = {
    "MALFORMED": "the file is not well-formed SVG",
    "RASTER": "the master embeds a raster; it is not vector geometry",
    "UNSAFE": "the master is too large, or has a forbidden element, an event handler or an external reference",
    "ROOT_PREFIXED": "the master uses a prefixed svg root; export it with the default namespace",
    "NO_ROOT": "the master has no svg root",
    "VIEW_BOX": "the master needs a numeric viewBox with a positive size",
    "NO_SHAPES": "the master has no native shapes",
    "STYLED_PAINT": "the master is painted through styles, masks or filters; a designer has to supply this variant",
    "UNDECLARED_PAINT": "the master has undeclared, named or gradient paints; a designer has to supply this variant",
}


class MasterUnusable(ValueError):
    """``code`` is a key of ``UNUSABLE``."""

    def __init__(self, code: str) -> None:
        super().__init__(UNUSABLE[code])
        self.code = code


class MasterMark(_Strict):
    artifact_id: str
    sha256: str
    svg: str
    view_box: tuple[float, float, float, float]

    def size(self) -> tuple[int, int]:
        return max(1, round(self.view_box[2])), max(1, round(self.view_box[3]))


def _local(el: ET.Element) -> str:
    return el.tag.split("}", 1)[-1]


def _view_box(root: ET.Element) -> tuple[float, float, float, float]:
    try:
        box = [float(v) for v in re.split(r"[\s,]+", (root.get("viewBox") or "").strip())]
    except ValueError as exc:
        raise MasterUnusable("VIEW_BOX") from exc
    if len(box) != 4 or not all(math.isfinite(v) for v in box) or box[2] <= 0 or box[3] <= 0:
        raise MasterUnusable("VIEW_BOX")
    return box[0], box[1], box[2], box[3]


def parse(data: bytes, *, artifact_id: str) -> MasterMark:
    from services.langgraph.agency.execution_fabric.verifiers import svg_safety

    from .brandbook.assets import AssetKind, classify_svg

    try:
        text = data.decode("utf-8")
        root = ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError) as exc:
        raise MasterUnusable("MALFORMED") from exc
    if classify_svg(text) is not AssetKind.VECTOR:
        raise MasterUnusable("RASTER")
    if not svg_safety(text).passed:
        raise MasterUnusable("UNSAFE")
    if not _ROOT.search(text):
        raise MasterUnusable("ROOT_PREFIXED")
    box = _view_box(root)
    if next(_drawn(root), None) is None:
        raise MasterUnusable("NO_SHAPES")
    return MasterMark(artifact_id=artifact_id, sha256=hashlib.sha256(data).hexdigest(), svg=text, view_box=box)


def _drawn(root: ET.Element, inherited: Optional[dict[str, str]] = None) -> Iterator[tuple[ET.Element, dict[str, str]]]:
    """Drawn elements in paint order with the presentation attributes they inherit."""
    here = {**(inherited or {}), **{k: v for k, v in root.attrib.items() if k in ("fill", "stroke", "transform")}}
    if _local(root) in _SHAPES:
        yield root, here
        return
    for child in root:
        if _local(child) not in _SKIPPED:
            yield from _drawn(child, here)


# --------------------------------------------------------------------------- placing


def placed(svg: str, *, x: float, y: float, width: float, height: float) -> str:
    """The master's own markup as a nested ``<svg>``; its aspect ratio is kept and it is centred in the box."""
    root = _ROOT.search(svg)
    if root is None:
        raise MasterUnusable("NO_ROOT")
    opening = _SIZING.sub("", root.group(0))
    opening = f'<svg x="{x:.2f}" y="{y:.2f}" width="{width:.2f}" height="{height:.2f}"' + opening.removeprefix("<svg")
    return opening + svg[root.end():].rstrip()


def on_canvas(svg: str, *, width: int, height: int, title: str, ground: Optional[str] = None) -> str:
    rect = f'<rect width="{width}" height="{height}" fill="{ground}"/>' if ground else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(title, {chr(34): "&quot;"})}"><title>{escape(title)}</title>{rect}'
            f"{placed(svg, x=0, y=0, width=width, height=height)}</svg>\n")


# --------------------------------------------------------------------------- the ground


def _is_ground(el: ET.Element, paints: dict[str, str], box: tuple[float, float, float, float], paper: str) -> bool:
    if _local(el) != "rect" or "transform" in paints or (paints.get("fill") or "").lower() != paper.lower():
        return False

    def number(name: str, whole: float) -> float:
        raw = (el.get(name) or "0").strip()
        try:
            return float(raw[:-1]) * whole / 100 if raw.endswith("%") else float(raw)
        except ValueError:
            return float("nan")
    x, y = number("x", box[2]), number("y", box[3])
    return x <= box[0] and y <= box[1] and x + number("width", box[2]) >= box[0] + box[2] \
        and y + number("height", box[3]) >= box[1] + box[3]


def _trim(side: re.Match) -> str:
    return f'{side.group(1)}="{max(0.0, float(side.group(2)) - TILE_OVERLAP):g}"'


def knockout(master: MasterMark, paper: str) -> str:
    """The master without its paper ground, for use on any background. Paper-coloured artwork stays.

    A local trace has no ground shape: its rectangles partition the canvas, so its paper tiles are the ground,
    and the overlap each remaining tile painted underneath them goes too.
    """
    if TRACE_LAYER in master.svg:
        return _TILE.sub(lambda m: "" if m.group(1).lower() == paper.lower() else _TILE_SIDE.sub(_trim, m.group(0)), master.svg)
    first = next(_drawn(ET.fromstring(master.svg)), None)
    if first is None or not _is_ground(*first, master.view_box, paper):
        return master.svg
    body = _ROOT.search(master.svg)
    start = body.end() if body else 0
    defs = master.svg.rfind("</defs>")
    rect = re.compile(r"<rect\b[^>]*?(?:/>|>.*?</rect>)", re.S).search(master.svg, max(start, defs + 1))
    if rect is None:
        return master.svg
    out = master.svg[:rect.start()] + master.svg[rect.end():]
    # The text search and the parsed tree must have found the same rectangle (a commented-out one is not a shape).
    count = sum(1 for _ in _drawn(ET.fromstring(master.svg)))
    return out if sum(1 for _ in _drawn(ET.fromstring(out))) == count - 1 else master.svg


# --------------------------------------------------------------------------- colour


def _plain(value: Optional[str], *, needed: bool) -> bool:
    if value is None:
        return not needed          # SVG's default stroke is none; its default fill is an undeclared black
    return value == "none" or bool(_HEX.fullmatch(value))


def _long(value: str) -> str:
    v = value.lower()
    return v if len(v) == 7 else "#" + "".join(c * 2 for c in v[1:])


def paints(svg: str) -> tuple[str, ...]:
    """Every colour the mark is painted with. Raises when a paint is not a plain hex attribute."""
    root = ET.fromstring(svg)
    if any(_local(el) in ("style", "mask", "pattern", "filter") or "style" in el.attrib or "class" in el.attrib for el in root.iter()):
        raise MasterUnusable("STYLED_PAINT")
    found = set()
    for _, have in _drawn(root):
        if not _plain(have.get("fill"), needed=True) or not _plain(have.get("stroke"), needed=False):
            raise MasterUnusable("UNDECLARED_PAINT")
        found |= {_long(v) for k, v in have.items() if k in ("fill", "stroke") and v != "none"}
    return tuple(sorted(found))


def recoloured(master: MasterMark | str, colours: dict[str, str]) -> str:
    """Swap exact paints. Geometry is untouched."""
    svg = master if isinstance(master, str) else master.svg
    paints(svg)
    wanted = {_long(k): v for k, v in colours.items()}
    return _PAINT.sub(lambda m: f'{m.group(1)}="{wanted.get(_long(m.group(2)), m.group(2))}"', svg)


__all__ = ["UNUSABLE", "MasterMark", "MasterUnusable", "knockout", "on_canvas", "paints", "parse", "placed", "recoloured"]
