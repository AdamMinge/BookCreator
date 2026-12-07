"""How many words a page's text box, or a comic panel, holds at the book's type size."""

from pathlib import Path

import pytest

from bookcreator.core.models import BookSpec, Character, GenerationSettings, StoryInputs
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.render.geometry import page_box, template_slots
from bookcreator.story.capacity import (
    MAX_BUBBLE_WORDS,
    MAX_BUBBLES,
    page_word_capacity,
    panel_bubble_budget,
    words_in,
)


def make_spec(fmt_id="square-picture-book", body_pt=None) -> BookSpec:
    fmt = {f.id: f for f in list_formats(Path("/nonexistent"))}[fmt_id].model_copy(deep=True)
    if body_pt is not None:
        fmt.typography.body_pt = body_pt
    return BookSpec(
        id="my-book",
        title="Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(),
        characters=[Character(id="max", name="Max")],
        style=list_styles(Path("/nonexistent"))[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="m", local_engine="e"
        ),
    )


def test_the_formula_is_chars_per_line_times_lines_over_six():
    spec = make_spec(body_pt=12)
    typo = spec.format.typography
    em = 12 * 25.4 / 72
    # 40 average glyphs (half an em each) on a line, 5 lines of 12 pt x line height
    width, height = 40 * em / 2 + 0.01, 5 * em * typo.line_height + 0.01
    assert words_in(width, height, typo) == 40 * 5 // 6
    assert words_in(0, 50, typo) == 0


def test_a_page_holds_what_its_text_box_holds():
    spec = make_spec()
    box = page_box(spec)
    text = next(s for s in template_slots("image_above_text", box, "right", spec) if s.kind == "text")
    expected = words_in(text.w_mm, text.h_mm, spec.format.typography)
    assert page_word_capacity(spec, "image_above_text") == expected > 15


def test_capacity_grows_with_the_text_box():
    square, a4 = make_spec("square-picture-book"), make_spec("a4-picture-book")
    assert page_word_capacity(a4, "image_above_text") > page_word_capacity(square, "image_above_text")
    # a caption over a full-page picture holds less than the text half of a page
    assert page_word_capacity(square, "full_page_caption") < page_word_capacity(square, "image_above_text")
    assert page_word_capacity(square, "spread") > 0  # its text side has a caption


def test_capacity_shrinks_with_the_type_size():
    for template in ("image_above_text", "image_beside_text", "full_page_caption", "spread"):
        assert page_word_capacity(make_spec(body_pt=12), template) > page_word_capacity(make_spec(body_pt=16), template)
    comic_small, comic_big = make_spec("a4-comic", body_pt=12), make_spec("a4-comic", body_pt=16)
    assert page_word_capacity(comic_small, "comic_4", 0) > page_word_capacity(comic_big, "comic_4", 0)


def test_a_page_with_no_text_box_holds_nothing():
    # a comic page has no text box of its own: its words are in its panels
    assert page_word_capacity(make_spec("a4-comic"), "comic_2") == 0


@pytest.mark.parametrize(("template", "panels"), [("comic_1", 1), ("comic_2", 2), ("comic_3", 3), ("comic_4", 4)])
def test_every_comic_panel_has_room_for_one_to_six_bubbles(template, panels):
    for body_pt in (10, 12, 16, 24):
        spec = make_spec("a4-comic", body_pt=body_pt)
        for index in range(panels):
            bubbles, words = panel_bubble_budget(spec, template, index)
            assert 1 <= bubbles <= MAX_BUBBLES == 6
            assert 1 <= words <= MAX_BUBBLE_WORDS == 25
            assert page_word_capacity(spec, template, index) >= bubbles * words


def test_a_big_panel_takes_more_bubbles_than_a_small_one():
    spec = make_spec("a4-comic")
    big, small = panel_bubble_budget(spec, "comic_1", 0), panel_bubble_budget(spec, "comic_4", 0)
    assert big[0] * big[1] > small[0] * small[1]
    assert page_word_capacity(spec, "comic_1", 0) > page_word_capacity(spec, "comic_4", 0)


def test_a_picture_book_page_has_no_bubbles_and_a_missing_panel_is_refused():
    assert panel_bubble_budget(make_spec(), "image_above_text", 0) == (0, 0)
    with pytest.raises(IndexError):
        panel_bubble_budget(make_spec("a4-comic"), "comic_2", 2)


def test_words_are_estimated_from_the_languages_average_word_length():
    from bookcreator.story.capacity import DEFAULT_WORD_CHARS, WORD_CHARS, word_chars

    assert WORD_CHARS["en"] == 6.0 and WORD_CHARS["pl"] == 7.0 and DEFAULT_WORD_CHARS == 6.5
    assert word_chars("en") == 6.0 and word_chars("en-GB") == 6.0 and word_chars("pl_PL") == 7.0
    assert word_chars("de") == 6.5 and word_chars("zz") == 6.5
    spec = make_spec(body_pt=12)
    typo = spec.format.typography
    em = 12 * 25.4 / 72
    width, height = 42 * em / 2 + 0.01, 5 * em * typo.line_height + 0.01  # 210 characters
    assert words_in(width, height, typo) == 35 == words_in(width, height, typo, "en")
    assert words_in(width, height, typo, "pl") == 30
    assert words_in(width, height, typo, "de") == 32
    polish = spec.model_copy(update={"language": "pl"})
    assert page_word_capacity(polish, "image_above_text") < page_word_capacity(spec, "image_above_text")
    comic = make_spec("a4-comic")
    polish_comic = comic.model_copy(update={"language": "pl"})
    assert panel_bubble_budget(polish_comic, "comic_4", 0)[1] < panel_bubble_budget(comic, "comic_4", 0)[1]
    assert page_word_capacity(polish_comic, "comic_4", 0) < page_word_capacity(comic, "comic_4", 0)
