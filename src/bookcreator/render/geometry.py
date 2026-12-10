"""Page geometry in millimetres, and the order of the physical pages of a book.

Coordinates are relative to the top-left corner of the trimmed page. The PDF page is the trim
size plus the bleed on every side, so a slot that touches an edge of the page has a negative
`x_mm`/`y_mm` (or runs past the trim width) to reach into the bleed.

A page template is code: `template_slots` says where the picture and the text go. Format presets
only choose which templates a book may use.
"""

from __future__ import annotations

from collections.abc import Sequence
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
HALF_IMAGE_FRACTION = 0.52  # a picture above a paragraph or two
SMALL_IMAGE_FRACTION = 0.4  # a picture above a page of story
# The templates with the picture on top and the text below it: the picture's share of the height.
STACKED = {
    "image_above_text": IMAGE_ABOVE_FRACTION,
    "half_image_text": HALF_IMAGE_FRACTION,
    "small_image_text": SMALL_IMAGE_FRACTION,
}
GAP_MM = 6.0  # between a picture and its text
CAPTION_FRACTION = 0.25  # height of the caption box over a full-page picture
SPREAD_TEXT_SIDE: Side = "right"  # the half of a two-page spread that carries the text
COMIC_MARGIN_MM = 5.0  # between the panels and the edge of the trimmed page
COMIC_CAPTION_BAND = 0.18  # share of a panel's height that its caption box takes at the top
COMIC_CAPTION_INSET_MM = 2.0  # the caption box sits this far inside its panel
COMIC_CAPTION_PAD_MM = 1.9  # between the edge of a caption box (its border included) and its words
COMIC_MIN_PANEL_MM = 10.0  # a gutter that leaves less than this for a panel is refused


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


def comic_panels(
    template: TemplateId, box: PageBox, side: Side, spec: BookSpec
) -> list[tuple[float, float, float, float]]:
    """`(x, y, w, h)` of each panel of a comic page, in reading order.

    The panels fill the page inside a margin (a little more on the side of the spine), with the
    format's gutter between them. The first panel is on the left, or on the right when the book
    is read right to left (the order stays the same, the positions are mirrored)."""
    comic = spec.format.comic
    gutter = comic.gutter_mm if comic else 4.0
    rtl = bool(comic and comic.reading == "rtl")
    left = COMIC_MARGIN_MM + (GUTTER_EXTRA_MM if side == "right" else 0.0)
    right = COMIC_MARGIN_MM + (GUTTER_EXTRA_MM if side == "left" else 0.0)
    top = COMIC_MARGIN_MM
    width = box.trim_w_mm - left - right
    height = box.trim_h_mm - 2 * top
    rows = (height - gutter) / 2
    cols = (width - gutter) / 2
    if min(rows, cols) < COMIC_MIN_PANEL_MM:
        raise BookError(
            f"The gutter of {gutter:g} mm leaves no room for the panels of a {box.trim_w_mm:g} x "
            f"{box.trim_h_mm:g} mm page. Choose a smaller gutter."
        )
    if template == "comic_1":
        cells = [(left, top, width, height)]
    elif template == "comic_2":
        cells = [(left, top, width, rows), (left, top + rows + gutter, width, rows)]
    elif template == "comic_3":
        cells = [
            (left, top, width, rows),
            (left, top + rows + gutter, cols, rows),
            (left + cols + gutter, top + rows + gutter, cols, rows),
        ]
    elif template == "comic_4":
        cells = [
            (left, top, cols, rows),
            (left + cols + gutter, top, cols, rows),
            (left, top + rows + gutter, cols, rows),
            (left + cols + gutter, top + rows + gutter, cols, rows),
        ]
    else:
        raise BookError(f"The template {template} cannot be drawn by the comic renderer")
    if rtl:  # mirror inside the panel area, keeping the margins where they are
        cells = [(left + width - (x - left) - w, y, w, h) for x, y, w, h in cells]
    return cells


def comic_caption(panel: Slot, box: PageBox) -> Slot:
    """The caption box at the top of a comic panel. The frames reach toward the edge of the page,
    but words must stay inside the safe margin, so on a side that touches it the box is drawn
    further in, enough that its text is at the margin (`box.safe_mm`) or inside it."""
    inset, pad = COMIC_CAPTION_INSET_MM, COMIC_CAPTION_PAD_MM
    left = max(panel.x_mm + inset, box.safe_mm - pad)
    top = max(panel.y_mm + inset, box.safe_mm - pad)
    right = min(panel.x_mm + panel.w_mm - inset, box.trim_w_mm - box.safe_mm + pad)
    return Slot("caption", left, top, max(right - left, 1.0), panel.h_mm * COMIC_CAPTION_BAND, panel.panel_id)


def template_slots(
    template: TemplateId,
    box: PageBox,
    side: Side,
    spec: BookSpec,
    text_side: Side = SPREAD_TEXT_SIDE,
    panel_ids: Sequence[str] = (),
) -> list[Slot]:
    """The slots of one page. For `spread`, `side` is the half of the spread this page shows.
    A comic page has one `image` slot per panel, in reading order, named by `panel_ids`."""
    b, width, height = box.bleed_mm, box.trim_w_mm, box.trim_h_mm
    if template.startswith("comic_"):
        return [
            Slot("image", x, y, w, h, panel_ids[i] if i < len(panel_ids) else None)
            for i, (x, y, w, h) in enumerate(comic_panels(template, box, side, spec))
        ]
    x0, y0, fw, fh = full_bleed(box)
    if template in STACKED:
        image_h = height * STACKED[template]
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
    if template == "text_only":
        x, w = text_span(box, side)
        return [Slot("text", x, box.safe_mm, w, height - 2 * box.safe_mm)]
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
