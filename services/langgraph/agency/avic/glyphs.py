"""Original letterforms for the FREQUENCY pilot, authored here as plain contours. No font file is read or traced.

Units: ``u`` runs 0..6 across a glyph, ``v`` runs 0..7 down it, one ``v`` unit per scan band. Band 7..8 is the silent line
between two rows; only the tail of Q descends into it. A glyph is a list of
closed contours filled even-odd, so a second contour is a counter. Horizontal bars start and end on whole bands,
which is what keeps each letter readable when it is drawn as seven separate bands.

Only the letters the pilot needs exist. ``glyph`` refuses any other character; nothing is substituted.
"""

from __future__ import annotations

from services.langgraph.agency.execution.canonical import canonical_hash

GLYPH_SET_ID = "amc-signal-block"
GLYPH_SET_VERSION = "1"
UNITS_U, UNITS_V = 6.0, 7
MIN_OPENING = 0.4          # glyph units; about 42 px in the pilot
Contour = tuple[tuple[float, float], ...]

GLYPHS: dict[str, tuple[Contour, ...]] = {
    "F": (((0, 0), (6, 0), (6, 2), (2, 2), (2, 3), (5.2, 3), (5.2, 4), (2, 4), (2, 7), (0, 7)),),
    "R": (((0, 0), (4.8, 0), (6, 1.2), (6, 3), (5, 4), (6, 7), (3.9, 7), (3, 4), (2, 4), (2, 7), (0, 7)),
          ((2, 2), (4, 2), (4, 3), (2, 3))),
    "E": (((0, 0), (6, 0), (6, 2), (2, 2), (2, 3), (5.2, 3), (5.2, 4), (2, 4), (2, 5), (6, 5), (6, 7), (0, 7)),),
    "Q": (((1.2, 0), (4.8, 0), (6, 1.2), (6, 5.8), (4.8, 7), (5, 8), (3.4, 8), (3.1, 7), (1.2, 7), (0, 5.8), (0, 1.2)),
          ((2, 2), (4, 2), (4, 5), (2, 5))),
    "U": (((0, 0), (2, 0), (2, 5), (4, 5), (4, 0), (6, 0), (6, 5.8), (4.8, 7), (1.2, 7), (0, 5.8)),),
    "N": (((0, 0), (2, 0), (4.1, 3.7), (4.1, 0), (6, 0), (6, 7), (4, 7), (1.9, 3.3), (1.9, 7), (0, 7)),),
    "C": (((1.2, 0), (4.8, 0), (6, 1.2), (6, 3), (4, 3), (4, 2), (2, 2), (2, 5), (4, 5), (4, 4), (6, 4), (6, 5.8), (4.8, 7),
           (1.2, 7), (0, 5.8), (0, 1.2)),),
    "Y": (((0, 0), (2.1, 0), (3, 1.4), (3.9, 0), (6, 0), (4, 4.2), (4, 7), (2, 7), (2, 4.2)),),
}


class GlyphUnavailable(ValueError):
    pass


def glyph(char: str) -> tuple[Contour, ...]:
    if char not in GLYPHS:
        raise GlyphUnavailable(f"no authored glyph for {char!r}; the pilot set is {''.join(sorted(GLYPHS))}")
    return GLYPHS[char]


def glyph_ref(char: str) -> str:
    """Stable reference to one letterform: set, version, character and the digest of its contours."""
    return f"{GLYPH_SET_ID}@{GLYPH_SET_VERSION}:{char}:{canonical_hash([list(map(list, c)) for c in glyph(char)])[:12]}"


def _merged(spans: list[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    """Join pieces separated by less than ``MIN_OPENING``: an opening is either visible or not there."""
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if out and a - out[-1][1] < MIN_OPENING:
            out[-1] = (out[-1][0], b)
        elif b > a:
            out.append((a, b))
    return tuple(out)


def spans_at(char: str, v: float) -> tuple[tuple[float, float], ...]:
    """Filled ``u`` intervals of a glyph on the horizontal line ``v`` (even-odd rule)."""
    hits: list[float] = []
    for contour in glyph(char):
        for (u0, v0), (u1, v1) in zip(contour, contour[1:] + contour[:1]):
            if (v0 <= v < v1) or (v1 <= v < v0):
                hits.append(u0 + (v - v0) * (u1 - u0) / (v1 - v0))
    hits.sort()
    return _merged(list(zip(hits[::2], hits[1::2])))


__all__ = ["GLYPHS", "GLYPH_SET_ID", "GLYPH_SET_VERSION", "GlyphUnavailable", "UNITS_U", "UNITS_V", "glyph", "glyph_ref", "spans_at"]
