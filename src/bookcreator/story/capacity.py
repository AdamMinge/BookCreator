"""How many words fit in a page's text box, or in a comic panel, at the book's type size.

An estimate for the story writer's length targets, not a fit check (`render.fit` measures the
real text): a line holds the box's width in average glyphs of half an em, a box holds its height
in lines of `body_pt x line_height`, and a word is as long as the book's language makes it, its
space included (`WORD_CHARS`: six characters in English, seven in Polish).

A comic panel's words are its caption (at the top of the panel) and its speech bubbles. The
bubbles may cover part of the panel below the caption, never most of it: the picture must show.
That area is shared by as many bubbles as still hold a useful few words each, at most six, and a
bubble holds at most 25 words (a longer speech is split over several bubbles).
"""

from __future__ import annotations

import math

from bookcreator.core.models import BookSpec, Typography
from bookcreator.render.bubbles import TEXT_PAD_MM
from bookcreator.render.geometry import (
    COMIC_CAPTION_BAND,
    COMIC_CAPTION_PAD_MM,
    SPREAD_TEXT_SIDE,
    Slot,
    comic_caption,
    comic_panels,
    page_box,
    template_slots,
)

MM_PER_PT = 25.4 / 72
GLYPH_EM = 0.5  # the width of an average glyph, in em
# An average word, its space included, by language; any other language takes the default.
# Polish words are longer than English ones, so a Polish page holds fewer of them.
WORD_CHARS = {"en": 6.0, "pl": 7.0}
DEFAULT_WORD_CHARS = 6.5
CAPTION_PAD_MM = 3.0  # the padding of a caption over a picture (`.caption` in render/html.py)

MAX_CAPTION_WORDS = 30  # a comic caption is a line or two of narration, however big the panel
MAX_BUBBLES = 6
MAX_BUBBLE_WORDS = 25
MIN_BUBBLE_WORDS = 6  # a bubble too small for this many words is not worth drawing
BUBBLE_SHARE = 0.4  # of the panel below its caption band, the most the bubbles may cover
BUBBLE_ASPECT = 2.0  # a bubble is about twice as wide as it is tall


def language_code(language: str) -> str:
    """The language without its region, in lower case: "pl-PL" -> "pl"."""
    return language.lower().split("-")[0].split("_")[0]


def word_chars(language: str) -> float:
    """The characters of an average word of `language` (a code such as "pl" or "en-GB"), its space included."""
    return WORD_CHARS.get(language_code(language), DEFAULT_WORD_CHARS)


def words_in(width_mm: float, height_mm: float, typo: Typography, language: str = "en") -> int:
    """The words of `language` a box of this size holds at `typo.body_pt`: whole lines of whole glyphs."""
    if width_mm <= 0 or height_mm <= 0:
        return 0
    em_mm = typo.body_pt * MM_PER_PT
    chars = math.floor(width_mm / (em_mm * GLYPH_EM))
    lines = math.floor(height_mm / (em_mm * typo.line_height))
    return int(chars * lines // word_chars(language))


def _slot_words(slot: Slot, typo: Typography, language: str) -> int:
    pad = CAPTION_PAD_MM if slot.kind == "caption" else 0.0
    return words_in(slot.w_mm - 2 * pad, slot.h_mm - 2 * pad, typo, language)


def _panel(spec: BookSpec, template: str, panel_index: int) -> Slot:
    # Panels have the same size on a left-hand and a right-hand page; only their place moves.
    cells = comic_panels(template, page_box(spec), "right", spec)  # type: ignore[arg-type]
    x, y, w, h = cells[panel_index]  # IndexError for a panel the template does not have
    return Slot("image", x, y, w, h)


def panel_shape(spec: BookSpec, template: str, panel_index: int) -> float:
    """The width over the height of one panel of a comic page, as it is drawn."""
    panel = _panel(spec, template, panel_index)
    return panel.w_mm / panel.h_mm


def panel_bubble_budget(spec: BookSpec, template: str, panel_index: int) -> tuple[int, int]:
    """`(bubbles, words per bubble)` for one panel of a comic page; `(0, 0)` for a page that is
    not a comic page. Every panel takes at least one bubble of at least one word."""
    if not template.startswith("comic_"):
        return 0, 0
    panel = _panel(spec, template, panel_index)
    typo = spec.format.typography
    area = panel.w_mm * panel.h_mm * (1 - COMIC_CAPTION_BAND) * BUBBLE_SHARE
    words = 0
    for count in range(MAX_BUBBLES, 0, -1):
        each = area / count
        width = min(math.sqrt(each * BUBBLE_ASPECT), panel.w_mm)
        height = each / width
        words = words_in(width - 2 * TEXT_PAD_MM, height - 2 * TEXT_PAD_MM, typo, spec.language)
        if words >= MIN_BUBBLE_WORDS:
            return count, min(words, MAX_BUBBLE_WORDS)
    return 1, max(1, min(words, MAX_BUBBLE_WORDS))


def page_word_capacity(spec: BookSpec, template: str, panel_index: int | None = None) -> int:
    """The words that fit in the text of a page with this template, or (with `panel_index`) in
    one panel of a comic page: its caption and its bubbles.

    A page without a text box holds 0: a comic page asked for as a whole (its words are in its
    panels). A comic caption counts for at most `MAX_CAPTION_WORDS`. A picture-book page takes the smaller of its left-hand and right-hand versions, since
    the text moves away from the spine; a spread's text is on its text side."""
    typo = spec.format.typography
    if template.startswith("comic_"):
        if panel_index is None:
            return 0
        panel = _panel(spec, template, panel_index)
        caption = comic_caption(panel, page_box(spec))
        pad = COMIC_CAPTION_PAD_MM
        bubbles, per_bubble = panel_bubble_budget(spec, template, panel_index)
        narration = min(words_in(caption.w_mm - 2 * pad, caption.h_mm - 2 * pad, typo, spec.language), MAX_CAPTION_WORDS)
        return narration + bubbles * per_bubble
    box = page_box(spec)
    sides = (SPREAD_TEXT_SIDE,) if template == "spread" else ("left", "right")
    return min(
        sum(_slot_words(s, typo, spec.language) for s in template_slots(template, box, side, spec) if s.kind != "image")  # type: ignore[arg-type]
        for side in sides
    )
