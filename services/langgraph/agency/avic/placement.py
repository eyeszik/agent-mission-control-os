"""Where an artwork will be seen, and how large it then appears. Pure rules for visual notes.

The placement comes from the brief. Its size comes from a person, in the units of that placement: a width in CSS px on a
screen, a printed width and a viewing distance in mm on a print. An export size, a window width or the preview on this
page is none of these, so without a stated size a note can be written and looked at, but not decided.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import Field, model_validator

from .contracts import Refused, Strict

PREVIEW_WIDTH_PX = 448          # how wide the Visual Compiler shows a proof: for browsing, never the basis of a verdict
MIN_SEEN_PX = 40
# CSS defines its px as 1/96 inch seen from 28 inches, so a print looks as wide as this many CSS px per mm/mm.
PX_PER_WIDTH_OVER_DISTANCE = 28 * 96


class Placement(Strict):
    name: str
    medium: Literal["print", "screen"]


class Viewing(Strict):
    """The stated size. One form or the other, never a mixture and never half of one."""
    display_width_css_px: Optional[int] = Field(default=None, ge=MIN_SEEN_PX, le=20_000)
    print_width_mm: Optional[int] = Field(default=None, ge=10, le=50_000)
    viewing_distance_mm: Optional[int] = Field(default=None, ge=50, le=500_000)

    @model_validator(mode="after")
    def one_complete_form(self):
        on_print = (self.print_width_mm is not None, self.viewing_distance_mm is not None)
        if (self.display_width_css_px is not None) == any(on_print) or (any(on_print) and not all(on_print)):
            raise ValueError("give the width on screen, or both the printed width and the viewing distance")
        return self

    @property
    def seen_width_px(self) -> int:
        if self.display_width_css_px is not None:
            return self.display_width_css_px
        return round(self.print_width_mm / self.viewing_distance_mm * PX_PER_WIDTH_OVER_DISTANCE)

    def describe(self) -> str:
        if self.display_width_css_px is not None:
            return f"shown {self.display_width_css_px} CSS px wide"
        return f"printed {self.print_width_mm} mm wide, seen from {self.viewing_distance_mm} mm"


def check(placement: Placement, viewing: Viewing) -> None:
    if (viewing.display_width_css_px is not None) != (placement.medium == "screen"):
        wanted = "a printed width and a viewing distance" if placement.medium == "print" else "a width on screen"
        raise Refused(f"{placement.name} is a {placement.medium} placement, so it needs {wanted}")
    if viewing.seen_width_px < MIN_SEEN_PX:
        raise Refused("at this size and distance the whole artwork is too small to judge any part of it")


def question(placement: Placement) -> str:
    if placement.medium == "print":
        return f"How wide will {placement.name} be printed, and from how far away must this be readable?"
    return f"How wide will the artwork itself appear as {placement.name}, in CSS px?"


def view(viewing: Optional[Viewing]) -> dict:
    """What a proof shown on screen stands for. A print is only imitated in size; ink, paper and light are not."""
    if viewing is None:
        return {"basis": "PREVIEW_ONLY", "width_px": PREVIEW_WIDTH_PX}
    return {"basis": "SCREEN_SIZE" if viewing.display_width_css_px is not None else "SIMULATED_PRINT_SIZE", "width_px": viewing.seen_width_px}


__all__ = ["PREVIEW_WIDTH_PX", "Placement", "Viewing", "check", "question", "view"]
