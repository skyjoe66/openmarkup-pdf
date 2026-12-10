"""Print layout: where each PDF page goes on the paper. No engine or Qt dependency."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from openmarkup.core.pages import parse_page_ranges
from openmarkup.engine.base import PageSize

# Rendering resolution for printing. 300 dpi is sharp for text on office
# printers; higher costs memory (a Letter page at 600 dpi is about 100 MB).
PRINT_DPI = 300


class Sizing(StrEnum):
    """How a page is scaled to the paper."""

    FIT = "fit"  # grow or shrink to fill the printable area
    SHRINK = "shrink"  # shrink pages that are too big, print others at actual size
    ACTUAL = "actual"  # always 100%; parts past the paper edge are cut off


class PageChoice(StrEnum):
    """Which pages to print."""

    ALL = "all"
    CURRENT = "current"
    RANGE = "range"


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a page lands on the printable area, in points from its top-left.

    ``rotate`` means the page is turned 90 degrees clockwise so a landscape
    page fills portrait paper (or the reverse). ``width`` and ``height`` are
    the page's size on paper after turning and scaling.
    """

    x: float
    y: float
    width: float
    height: float
    scale: float
    rotate: bool


def place(
    page: PageSize,
    paper_width: float,
    paper_height: float,
    sizing: Sizing,
    auto_rotate: bool = True,
) -> Placement:
    """Scale, turn and centre ``page`` on a printable area of the given size."""
    if paper_width <= 0 or paper_height <= 0 or page.width <= 0 or page.height <= 0:
        raise ValueError("Page and paper sizes must be positive")
    page_landscape = page.width > page.height
    paper_landscape = paper_width > paper_height
    rotate = (
        auto_rotate
        and page.width != page.height
        and paper_width != paper_height
        and page_landscape != paper_landscape
    )
    w, h = (page.height, page.width) if rotate else (page.width, page.height)
    fit = min(paper_width / w, paper_height / h)
    if sizing == Sizing.FIT:
        scale = fit
    elif sizing == Sizing.SHRINK:
        scale = min(1.0, fit)
    else:
        scale = 1.0
    width, height = w * scale, h * scale
    return Placement(
        x=(paper_width - width) / 2,
        y=(paper_height - height) / 2,
        width=width,
        height=height,
        scale=scale,
        rotate=rotate,
    )


def pages_to_print(choice: PageChoice, ranges: str, page_count: int, current: int) -> list[int]:
    """0-based pages for a print choice. Raise ``RangeError`` for a bad range."""
    if choice == PageChoice.ALL:
        return list(range(page_count))
    if choice == PageChoice.CURRENT:
        return [max(0, min(current, page_count - 1))]
    return parse_page_ranges(ranges, page_count)
