"""Page geometry in millimetres, and the order of the physical pages of a book.

Coordinates are relative to the top-left corner of the trimmed page. The PDF page is the trim
size plus the bleed on every side, so a slot that touches an edge of the page has a negative
`x_mm`/`y_mm` (or runs past the trim width) to reach into the bleed.

A page template is code: `template_slots` says where the picture and the text go. Format presets
only choose which templates a book may use.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from bookcreator.core.models import BookSpec, Page, PagePlan, TemplateId
from bookcreator.core.store import BookError

Side = Literal["left", "right"]
SlotKind = Literal["image", "text", "caption"]
SheetKind = Literal["cover", "title", "dedication", "content", "end", "back_cover"]

# Extra inner margin on the side of the spine, so that text is not lost in the binding.
GUTTER_EXTRA_MM = 5.0
# How much of the page the picture of the stacked / side-by-side templates takes. The planner
# gives each picture the matching shape (`story.planner._aspect`).
IMAGE_ABOVE_FRACTION = 0.62
IMAGE_BESIDE_FRACTION = 0.55
GAP_MM = 6.0  # between a picture and its text
CAPTION_FRACTION = 0.25  # height of the caption box over a full-page picture
SPREAD_TEXT_SIDE: Side = "right"  # the half of a two-page spread that carries the text


@dataclass(frozen=True)
class PageBox:
    trim_w_mm: float
    trim_h_mm: float
    bleed_mm: float
    safe_mm: float

    @property
    def full_w_mm(self) -> float:
        return self.trim_w_mm + 2 * self.bleed_mm

    @property
    def full_h_mm(self) -> float:
        return self.trim_h_mm + 2 * self.bleed_mm


@dataclass(frozen=True)
class Slot:
    kind: SlotKind
    x_mm: float
    y_mm: float
    w_mm: float
    h_mm: float
    panel_id: str | None = None


def page_box(spec: BookSpec) -> PageBox:
    width, height = spec.format.page_sizes[spec.page_size]
    return PageBox(width, height, spec.format.bleed_mm, spec.format.safe_margin_mm)


def text_span(box: PageBox, side: Side) -> tuple[float, float]:
    """Left edge and width of text on a page: inside the safe margin, and a little further from
    the spine (the right edge of a left-hand page, the left edge of a right-hand one)."""
    left = box.safe_mm + (GUTTER_EXTRA_MM if side == "right" else 0.0)
    right = box.safe_mm + (GUTTER_EXTRA_MM if side == "left" else 0.0)
    return left, box.trim_w_mm - left - right


def full_bleed(box: PageBox) -> tuple[float, float, float, float]:
    b = box.bleed_mm
    return -b, -b, box.full_w_mm, box.full_h_mm


def spread_image_box(box: PageBox) -> tuple[float, float, float, float]:
    """The whole picture of a spread in the coordinates of its *left* page: it runs from the
    bleed of the left page to the bleed of the right page. On the right page, move it by one
    page width to the left."""
    b = box.bleed_mm
    return -b, -b, 2 * box.trim_w_mm + 2 * b, box.full_h_mm


def _caption(box: PageBox, side: Side) -> Slot:
    x, w = text_span(box, side)
    h = box.trim_h_mm * CAPTION_FRACTION
    return Slot("caption", x, box.trim_h_mm - box.safe_mm - h, w, h)


def template_slots(
    template: TemplateId,
    box: PageBox,
    side: Side,
    spec: BookSpec,
    text_side: Side = SPREAD_TEXT_SIDE,
) -> list[Slot]:
    """The slots of one page. For `spread`, `side` is the half of the spread this page shows."""
    b, width, height = box.bleed_mm, box.trim_w_mm, box.trim_h_mm
    x0, y0, fw, fh = full_bleed(box)
    if template == "image_above_text":
        image_h = height * IMAGE_ABOVE_FRACTION
        x, w = text_span(box, side)
        y = image_h + GAP_MM
        return [
            Slot("image", x0, y0, fw, image_h + b),
            Slot("text", x, y, w, height - box.safe_mm - y),
        ]
    if template == "image_beside_text":
        image_w = width * IMAGE_BESIDE_FRACTION
        x = image_w + GAP_MM
        right = box.safe_mm + (GUTTER_EXTRA_MM if side == "left" else 0.0)
        return [
            Slot("image", x0, y0, image_w + b, fh),
            Slot("text", x, box.safe_mm, width - x - right, height - 2 * box.safe_mm),
        ]
    if template == "full_page_caption":
        return [Slot("image", x0, y0, fw, fh), _caption(box, side)]
    if template == "spread":
        slots = [Slot("image", x0, y0, fw, fh)]
        if side == text_side:
            slots.append(_caption(box, side))
        return slots
    raise BookError(f"The template {template} cannot be drawn by the picture-book renderer")


# --------------------------------------------------------------------------- sequence


@dataclass(frozen=True)
class Sheet:
    """One physical page of the PDF."""

    number: int  # 1-based, the position in the PDF
    kind: SheetKind
    side: Side  # which hand the page is on (the front cover is a right-hand page)
    page_id: str  # the plan's page id, or cover / title-page / dedication / end-page / back-cover
    page: Page | None = None
    half: Side | None = None  # for a spread: the half of the picture this page shows


def sheets(spec: BookSpec, plan: PagePlan) -> list[Sheet]:
    """The pages in order: cover, title page, dedication, the content pages (a spread is two),
    end page, back cover. Inside, pages alternate right, left, right ... starting at the first
    page after the cover."""
    front = spec.format.front_matter
    out: list[Sheet] = []

    def add(kind: SheetKind, page_id: str, page: Page | None = None, half: Side | None = None) -> None:
        interior = kind not in ("cover", "back_cover")
        index = sum(s.kind not in ("cover", "back_cover") for s in out)
        side: Side = ("right" if index % 2 == 0 else "left") if interior else (
            "right" if kind == "cover" else "left"
        )
        out.append(Sheet(len(out) + 1, kind, side, page_id, page, half))

    if front.cover:
        add("cover", "cover")
    if front.title_page:
        add("title", "title-page")
    if front.dedication:
        add("dedication", "dedication")
    for page in plan.pages:
        if page.template == "spread":
            add("content", page.id, page, "left")
            add("content", page.id, page, "right")
        else:
            add("content", page.id, page)
    if front.end_page:
        add("end", "end-page")
    if front.back_cover:
        add("back_cover", "back-cover")
    return out


def spread_partner(all_sheets: list[Sheet], number: int) -> list[Sheet]:
    """The pages shown together with page `number`: both halves of a spread, else just it."""
    chosen = next((s for s in all_sheets if s.number == number), None)
    if chosen is None:
        raise BookError(f"There is no page {number}")
    if chosen.half is None:
        return [chosen]
    return [s for s in all_sheets if s.page_id == chosen.page_id and s.half is not None]
