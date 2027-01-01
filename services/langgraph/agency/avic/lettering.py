"""Small lettering drawn as shapes, so a poster's two text lines look the same on every machine.

The letterforms are authored here as plain contours. No font file is read or traced. They share the cut corners and the
7-unit height of the title letters in ``glyphs.py`` but are one unit heavy instead of two, because the title's weight
closes up at this size. Outer contours run clockwise and counters run the other way, so the default fill rule leaves
counters open.

``read`` is the matching check: it recovers the words from the path data in an SVG. An altered or moved letter
makes a line unreadable, and a missing one leaves a gap that does too; nothing is guessed, and no label in the file is
trusted. It does not see another object drawn on top of a letter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from xml.etree import ElementTree as ET

Point = tuple[float, float]
Contour = tuple[Point, ...]

LETTERING_ID = "amc-signal-text@1"
CAP_HEIGHT = 7
UNIT = 3.5                 # px per unit: capitals are 24.5 px high and strokes 3.5 px wide
TRACK, SPACE = 2.4, 2.6    # units after every letter, and the extra width of a space
ROLE = "annotation"
TOLERANCE = 0.011          # the emitter writes two decimals, so a difference of two coordinates may be off by 0.01

_BOWL: Contour = ((1.6, 1), (1, 1.6), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 1.6), (3.4, 1))
_SIX: tuple[Contour, ...] = (
    ((1.2, 0), (3.8, 0), (5, 1.2), (5, 1.9), (4, 1.9), (4, 1.6), (3.4, 1), (1.6, 1), (1, 1.6), (1, 2.8), (3.8, 2.8), (5, 4), (5, 5.8),
     (3.8, 7), (1.2, 7), (0, 5.8), (0, 1.2)),
    ((1, 3.8), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 4.4), (3.4, 3.8)))


def _turned(contours: tuple[Contour, ...]) -> tuple[Contour, ...]:
    """The same shape upside down: a 6 becomes a 9."""
    return tuple(tuple((round(5 - u, 4), round(CAP_HEIGHT - v, 4)) for u, v in c) for c in contours)


LETTERS: dict[str, tuple[Contour, ...]] = {
    "C": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 2.2), (4, 2.2), (4, 1.6), (3.4, 1), (1.6, 1), (1, 1.6), (1, 5.4), (1.6, 6), (3.4, 6),
           (4, 5.4), (4, 4.8), (5, 4.8), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 1.2)),),
    "E": (((0, 0), (4.6, 0), (4.6, 1), (1, 1), (1, 3), (4.2, 3), (4.2, 4), (1, 4), (1, 6), (4.6, 6), (4.6, 7), (0, 7)),),
    "F": (((0, 0), (4.6, 0), (4.6, 1), (1, 1), (1, 3), (4.2, 3), (4.2, 4), (1, 4), (1, 7), (0, 7)),),
    "I": (((0, 0), (1, 0), (1, 7), (0, 7)),),
    "L": (((0, 0), (1, 0), (1, 6), (4.4, 6), (4.4, 7), (0, 7)),),
    "N": (((0, 0), (1.1, 0), (4, 5.2), (4, 0), (5, 0), (5, 7), (3.9, 7), (1, 1.8), (1, 7), (0, 7)),),
    "P": (((0, 0), (3.8, 0), (5, 1.2), (5, 2.9), (3.8, 4.1), (1, 4.1), (1, 7), (0, 7)),
          ((1, 1), (1, 3.1), (3.4, 3.1), (4, 2.5), (4, 1.6), (3.4, 1))),
    "Q": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 5.8), (3.8, 7), (4.4, 8.2), (3.3, 8.2), (2.7, 7), (1.2, 7), (0, 5.8), (0, 1.2)), _BOWL),
    "R": (((0, 0), (3.8, 0), (5, 1.2), (5, 2.9), (3.8, 4.1), (3.5, 4.1), (5, 7), (3.85, 7), (2.35, 4.1), (1, 4.1), (1, 7), (0, 7)),
          ((1, 1), (1, 3.1), (3.4, 3.1), (4, 2.5), (4, 1.6), (3.4, 1))),
    "S": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 1.9), (4, 1.9), (4, 1.6), (3.4, 1), (1.6, 1), (1, 1.6), (1, 2.4), (1.6, 3), (3.8, 3),
           (5, 4.2), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 5.1), (1, 5.1), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 4.6),
           (3.4, 4), (1.2, 4), (0, 2.8), (0, 1.2)),),
    "U": (((0, 0), (1, 0), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 0), (5, 0), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8)),),
    "X": (((0, 0), (1.2, 0), (2.5, 2.45), (3.8, 0), (5, 0), (3.1, 3.5), (5, 7), (3.8, 7), (2.5, 4.55), (1.2, 7), (0, 7), (1.9, 3.5)),),
    "Y": (((0, 0), (1.15, 0), (2.5, 2.9), (3.85, 0), (5, 0), (3, 4.2), (3, 7), (2, 7), (2, 4.2)),),
    "0": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 1.2)), _BOWL),
    "1": (((1.5, 0), (2.5, 0), (2.5, 7), (1.5, 7), (1.5, 1.3), (0, 2.5), (0, 1.2)),),
    "2": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 2.7), (1.5, 6), (5, 6), (5, 7), (0, 7), (0, 6), (4, 2.25), (4, 1.6), (3.4, 1), (1.6, 1),
           (1, 1.6), (1, 2.2), (0, 2.2), (0, 1.2)),),
    "3": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 2.7), (4.2, 3.5), (5, 4.3), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 4.9), (1, 4.9),
           (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 4.6), (3.4, 4), (1.8, 4), (1.8, 3), (3.4, 3), (4, 2.4), (4, 1.6), (3.4, 1),
           (1.6, 1), (1, 1.6), (1, 2.1), (0, 2.1), (0, 1.2)),),
    "4": (((3, 0), (4.2, 0), (4.2, 4.4), (5, 4.4), (5, 5.4), (4.2, 5.4), (4.2, 7), (3.2, 7), (3.2, 5.4), (0, 5.4), (0, 4.4)),
          ((3.2, 1.5), (1.2, 4.4), (3.2, 4.4))),
    "5": (((0, 0), (4.7, 0), (4.7, 1), (1, 1), (1, 2.7), (3.8, 2.7), (5, 3.9), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 5.1),
           (1, 5.1), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 4.3), (3.4, 3.7), (0, 3.7)),),
    "6": _SIX,
    "7": (((0, 0), (5, 0), (5, 1), (2.3, 7), (1.2, 7), (3.85, 1), (0, 1)),),
    "8": (((1.2, 0), (3.8, 0), (5, 1.2), (5, 2.7), (4.2, 3.5), (5, 4.3), (5, 5.8), (3.8, 7), (1.2, 7), (0, 5.8), (0, 4.3), (0.8, 3.5),
           (0, 2.7), (0, 1.2)),
          ((1.6, 1), (1, 1.6), (1, 2.4), (1.6, 3), (3.4, 3), (4, 2.4), (4, 1.6), (3.4, 1)),
          ((1.6, 4), (1, 4.6), (1, 5.4), (1.6, 6), (3.4, 6), (4, 5.4), (4, 4.6), (3.4, 4))),
    "9": _turned(_SIX),
    "/": (((2.3, 0), (3.3, 0), (1, 7), (0, 7)),),
    ".": (((0, 6), (1, 6), (1, 7), (0, 7)),),
    "-": (((0, 3), (3, 3), (3, 4), (0, 4)),),
}


class LetterUnavailable(ValueError):
    pass


def _width(char: str) -> float:
    return max(u for contour in LETTERS[char] for u, _ in contour)


def outline(text: str, x: float, baseline: float) -> tuple[Contour, ...]:
    """Closed contours in px for one line of capitals, starting at ``x`` and standing on ``baseline``."""
    out: list[Contour] = []
    cursor, top = 0.0, baseline - CAP_HEIGHT * UNIT
    for char in text:
        if char == " ":
            cursor += SPACE
            continue
        if char not in LETTERS:
            raise LetterUnavailable(f"no small letter for {char!r}; the set is {''.join(sorted(LETTERS))}")
        out += [tuple((x + (cursor + u) * UNIT, top + v * UNIT) for u, v in contour) for contour in LETTERS[char]]
        cursor += _width(char) + TRACK
    return tuple(out)


# ------------------------------------------------------------------ read back from SVG text


@dataclass(frozen=True)
class Line:
    text: Optional[str]       # None: the shapes are not exactly a line of these letters
    right: float              # rightmost drawn coordinate, px


_DATA = re.compile(r"(?:M -?[\d.]+ -?[\d.]+(?: L -?[\d.]+ -?[\d.]+)+ Z ?)+")
_POINT = re.compile(r"[ML] (-?[\d.]+) (-?[\d.]+)")
_HIDING = {"transform", "opacity", "fill-opacity", "clip-path", "mask", "filter", "fill-rule", "stroke"}


def _fits(drawn: list[Contour], shape: tuple[Contour, ...], x: float, top: float) -> bool:
    return len(drawn) == len(shape) and all(
        len(d) == len(c) and all(abs(px - x - u * UNIT) <= TOLERANCE and abs(py - top - v * UNIT) <= TOLERANCE
                                 for (px, py), (u, v) in zip(d, c)) for d, c in zip(drawn, shape))


def _next(contours: list[Contour], top: Optional[float]) -> Optional[tuple[str, float, float]]:
    """The letter the next contours draw, its left edge and the top of its line. The largest match wins."""
    for char, shape in sorted(LETTERS.items(), key=lambda kv: -len(kv[1])):
        (u, v), (px, py) = shape[0][0], contours[0][0]
        x, y = px - u * UNIT, py - v * UNIT
        if (top is None or abs(y - top) <= TOLERANCE) and _fits(contours[:len(shape)], shape, x, y):
            return char, x, y
    return None


def _text(contours: list[Contour]) -> Optional[str]:
    text, top, expected = "", None, None
    while contours:
        found = _next(contours, top)
        if found is None:
            return None
        char, x, y = found
        gap = 0.0 if expected is None else x - expected
        if abs(gap) > TOLERANCE:
            if abs(gap - SPACE * UNIT) > TOLERANCE:
                return None
            text += " "
        text, top, expected = text + char, y if top is None else top, x + (_width(char) + TRACK) * UNIT
        contours = contours[len(LETTERS[char]):]
    return text


def read(svg_text: str) -> dict[str, Line]:
    """Every annotation drawn as a path, by element id, with the words its shapes spell."""
    out: dict[str, Line] = {}
    for el in ET.fromstring(svg_text).iter("{http://www.w3.org/2000/svg}path"):
        if el.attrib.get("data-role") != ROLE:
            continue
        data = el.attrib.get("d", "")
        contours = [tuple((float(x), float(y)) for x, y in _POINT.findall(part)) for part in data.split("Z") if part.strip()]
        plain = bool(_DATA.fullmatch(data)) and not _HIDING & set(el.attrib)
        out[el.attrib.get("id", "")] = Line(_text(contours) if plain else None, max((x for c in contours for x, _ in c), default=0.0))
    return out


__all__ = ["CAP_HEIGHT", "LETTERING_ID", "LETTERS", "LetterUnavailable", "Line", "UNIT", "outline", "read"]
