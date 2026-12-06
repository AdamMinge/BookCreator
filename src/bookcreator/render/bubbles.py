"""Speech bubbles as vector shapes.

A bubble is stored in normalized panel coordinates (`Bubble.x/y/w/h/tail_x/tail_y`, each 0-1 of
the panel). The shapes here are drawn in an inline SVG whose `viewBox` is the panel in
millimetres, so a bubble at `x = 0.1` has its body at 10% of the panel's width and the strokes
keep their shape in any panel. The words are not in the SVG: they are an HTML block over the body
(see `html.py`), so they are fitted, selectable and found in the PDF text.
"""

from __future__ import annotations

import html as _html
from dataclasses import dataclass

from bookcreator.core.models import Bubble

STROKE_MM = 0.5
INK = "#1d1b1a"
# Painted with attributes, not CSS: WeasyPrint does not apply the page's style sheet inside an SVG.
OUTLINE = f'fill="#fff" stroke="{INK}" stroke-width="{STROKE_MM}" stroke-linejoin="round"'
JOIN = f'stroke="#fff" stroke-width="{STROKE_MM * 1.8:g}"'
CORNER_MM = 4.0  # radius of the body's corners
TAIL_HALF_BASE_MM = 3.0  # half the width of the tail where it leaves the body
TEXT_PAD_MM = 2.5  # between the edge of the body and its words
MIN_TEXT_MM = 1.0  # a body can be dragged small; the words keep at least this much room


@dataclass(frozen=True)
class Body:
    x: float
    y: float
    w: float
    h: float


def _esc(text: str) -> str:
    return _html.escape(text, quote=True)


def num(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def body_of(bubble: Bubble, panel_w: float, panel_h: float) -> Body:
    return Body(bubble.x * panel_w, bubble.y * panel_h, bubble.w * panel_w, bubble.h * panel_h)


def text_box(body: Body) -> Body:
    """Where the words go: the body, less the padding (never thinner than `MIN_TEXT_MM`)."""
    pad_x = min(TEXT_PAD_MM, max(0.0, (body.w - MIN_TEXT_MM) / 2))
    pad_y = min(TEXT_PAD_MM, max(0.0, (body.h - MIN_TEXT_MM) / 2))
    return Body(body.x + pad_x, body.y + pad_y, body.w - 2 * pad_x, body.h - 2 * pad_y)


def _inside(body: Body, x: float, y: float) -> bool:
    return body.x <= x <= body.x + body.w and body.y <= y <= body.y + body.h


def tail_points(body: Body, tx: float, ty: float) -> list[tuple[float, float]] | None:
    """The corners of the tail: two on the edge of the body that faces the target, and the tip at
    the target. None when the target is inside the body (nothing to point out of it)."""
    if _inside(body, tx, ty):
        return None
    cx, cy = body.x + body.w / 2, body.y + body.h / 2
    horizontal = abs(tx - cx) / max(body.w, 1e-9) > abs(ty - cy) / max(body.h, 1e-9)
    radius = min(CORNER_MM, body.w / 2, body.h / 2)
    if horizontal:
        edge_x = body.x + body.w if tx > cx else body.x
        along, lo, length = ty, body.y, body.h
    else:
        edge_y = body.y + body.h if ty > cy else body.y
        along, lo, length = tx, body.x, body.w
    half = min(TAIL_HALF_BASE_MM, max(0.5, length / 2 - radius))
    centre = min(max(along, lo + radius + half), lo + length - radius - half)
    if lo + radius + half > lo + length - radius - half:  # too short an edge: use its middle
        centre = lo + length / 2
    if horizontal:
        return [(edge_x, centre - half), (tx, ty), (edge_x, centre + half)]
    return [(centre - half, edge_y), (tx, ty), (centre + half, edge_y)]


def bubble_shapes(bubble: Bubble, panel_w: float, panel_h: float) -> str:
    """The SVG of one bubble: its tail, its body, and a stroke over the join of the two."""
    body = body_of(bubble, panel_w, panel_h)
    radius = min(CORNER_MM, body.w / 2, body.h / 2)
    parts = []
    points = tail_points(body, bubble.tail_x * panel_w, bubble.tail_y * panel_h)
    if points is not None:
        (ax, ay), (tx, ty), (bx, by) = points
        parts.append(
            f'<path class="bubble-tail" data-bubble="{_esc(bubble.id)}" {OUTLINE} '
            f'd="M{num(ax)} {num(ay)} L{num(tx)} {num(ty)} L{num(bx)} {num(by)} Z"/>'
        )
    parts.append(
        f'<rect class="bubble-body" data-bubble="{_esc(bubble.id)}" {OUTLINE} x="{num(body.x)}" y="{num(body.y)}" '
        f'width="{num(body.w)}" height="{num(body.h)}" rx="{num(radius)}"/>'
    )
    if points is not None:  # hide the body's outline where the tail joins it
        parts.append(
            f'<line class="bubble-join" {JOIN} x1="{num(points[0][0])}" y1="{num(points[0][1])}" '
            f'x2="{num(points[2][0])}" y2="{num(points[2][1])}"/>'
        )
    return "".join(parts)


def panel_svg(bubbles: list[Bubble], panel_id: str, w: float, h: float, style: str) -> str:
    """One SVG over a panel of `w` x `h` mm, placed by `style`, holding all of its bubbles."""
    shapes = "".join(bubble_shapes(b, w, h) for b in bubbles)
    return (
        f'<svg class="bubbles" data-panel-id="{_esc(panel_id)}" xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {num(w)} {num(h)}" style="{style}">{shapes}</svg>'
    )
