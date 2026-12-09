"""Hit tests and sizing for added content. Pure functions with no engine or Qt dependency."""

from __future__ import annotations

import math

from openmarkup.engine.base import Annotation, AnnotKind, Box, Point

# How close (in points) a click must be to a line or drawing to pick it.
LINE_HIT_TOLERANCE = 5.0
# Largest side of a picture placed with a single click, in points.
DEFAULT_IMAGE_SIDE = 200.0
# Size of a text box made with a single click, in points.
DEFAULT_TEXT_BOX = (200.0, 40.0)


def distance_to_segment(p: Point, a: Point, b: Point) -> float:
    """Distance from point ``p`` to the segment ``a``-``b``."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def hits(annot: Annotation, x: float, y: float, tolerance: float = LINE_HIT_TOLERANCE) -> bool:
    """True if a click at ``(x, y)`` picks ``annot``.

    Lines, arrows and drawings are picked near the drawn line only, so their
    (often large) box does not block clicks on the text around them.
    """
    if annot.kind in (AnnotKind.LINE, AnnotKind.ARROW, AnnotKind.INK) and annot.strokes:
        reach = tolerance + annot.line_width / 2
        for stroke in annot.strokes:
            if len(stroke) == 1 and distance_to_segment((x, y), stroke[0], stroke[0]) <= reach:
                return True
            for a, b in zip(stroke, stroke[1:], strict=False):
                if distance_to_segment((x, y), a, b) <= reach:
                    return True
        return False
    return annot.box.contains(x, y)


def normalized(x0: float, y0: float, x1: float, y1: float) -> Box:
    """Box with its corners in order."""
    return Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def clamp_box(box: Box, width: float, height: float) -> Box:
    """Slide ``box`` (without resizing, where it fits) so it lies on a page of this size."""
    w = min(box.x1 - box.x0, width)
    h = min(box.y1 - box.y0, height)
    x0 = max(0.0, min(box.x0, width - w))
    y0 = max(0.0, min(box.y0, height - h))
    return Box(x0, y0, x0 + w, y0 + h)


def image_box(
    image_width: int,
    image_height: int,
    area: Box,
    page_width: float,
    page_height: float,
    max_side: float = DEFAULT_IMAGE_SIDE,
) -> Box:
    """Where a picture goes, keeping its shape.

    If ``area`` is a real box (the user dragged one) the picture is fitted
    inside it, centred. If it is a point (a click) the picture is centred on
    that point at its natural size (1 pixel = 1 point), shrunk so its longer
    side is at most ``max_side``. The result is kept on the page.
    """
    if image_width <= 0 or image_height <= 0:
        raise ValueError("Picture has no size")
    aspect = image_width / image_height
    width, height = area.x1 - area.x0, area.y1 - area.y0
    if width >= 4 and height >= 4:
        if width / height > aspect:
            w, h = height * aspect, height
        else:
            w, h = width, width / aspect
        cx, cy = (area.x0 + area.x1) / 2, (area.y0 + area.y1) / 2
    else:
        scale = min(1.0, max_side / max(image_width, image_height))
        w, h = image_width * scale, image_height * scale
        cx, cy = area.x0, area.y0
    fit = min(1.0, page_width / w, page_height / h)
    w, h = w * fit, h * fit
    return clamp_box(Box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), page_width, page_height)


def text_box_area(area: Box, page_width: float, page_height: float) -> Box:
    """Area for a new text box: the dragged box, or a default box at a click."""
    if area.x1 - area.x0 >= 10 and area.y1 - area.y0 >= 8:
        return area
    w, h = DEFAULT_TEXT_BOX
    return clamp_box(Box(area.x0, area.y0, area.x0 + w, area.y0 + h), page_width, page_height)


def resized(box: Box, x: float, y: float, keep_aspect: bool, minimum: float = 8.0) -> Box:
    """``box`` with its bottom-right corner dragged to ``(x, y)``."""
    w = max(minimum, x - box.x0)
    h = max(minimum, y - box.y0)
    if keep_aspect and box.x1 > box.x0 and box.y1 > box.y0:
        aspect = (box.x1 - box.x0) / (box.y1 - box.y0)
        if w / h > aspect:
            w = h * aspect
        else:
            h = w / aspect
    return Box(box.x0, box.y0, box.x0 + w, box.y0 + h)
