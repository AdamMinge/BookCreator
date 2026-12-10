"""How much text a picture-book page has and how often a page has a picture: the book's settings, the
lengths the writer is asked for, the templates, pages without a picture, and drawing them."""

import re

import pytest
from pydantic import ValidationError

from bookcreator.context import AppContext
from bookcreator.core.models import (
    TEXT_TEMPLATES,
    Beat,
    BookSpec,
    CastMember,
    Character,
    Illustration,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    Place,
    StoryDraft,
)
from bookcreator.core.store import BookStore
from bookcreator.core.validate import validate_plan
from bookcreator.images.budget import reference_budget
from bookcreator.images.engine_options import declared_capabilities
from bookcreator.render.fit import fit_text
from bookcreator.render.geometry import STACKED, page_box, template_slots
from bookcreator.render.html import render_html
from bookcreator.services import OpenBook
from bookcreator.services import illustrations as illustration_service
from bookcreator.services import plan as plan_service
from bookcreator.services.plan_ids import carry_ids
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.story import planner
from bookcreator.story.capacity import page_word_capacity
from bookcreator.testing.fake_providers import FakeStoryLLM


def make_spec(tmp_path, pages=6, format_id="square-picture-book", **overrides):
    return new_book_spec(
        Preferences(), "Moon Trip", format_id, "anime-film", tmp_path / "presets", content_pages=pages,
        characters=[Character(id="max", name="Max", description="a boy", looks="A boy with red hair")], **overrides,
    )


def outline_of(n):
    beats = [OutlineBeat(id=f"b{i}", summary=f"Summary {i}") for i in range(1, n + 1)]
    return Outline(title_suggestion="T", beats=beats, continuity=[])


def draft_of(n, narration="Max walks on."):
    beats = [
        Beat(id=f"b{i}", narration=f"{narration} {i}", action=f"Max does thing {i}", location="the moon", time="night",
             cast=[CastMember(character_id="max", outfit="everyday")])
        for i in range(1, n + 1)
    ]
    return StoryDraft(outline=outline_of(n), beats=beats)


def open_book(tmp_path, spec):
    config = tmp_path / "config"
    ctx = AppContext(config_dir=config, prefs=Preferences(), library=Library(config), presets_dir=config / "presets")
    return OpenBook.open(BookStore.create(tmp_path / "book", spec), ctx)


# ------------------------------------------------------------------ the settings


def test_new_books_have_more_text_and_old_ones_stay_as_they_were(tmp_path):
    spec = make_spec(tmp_path)
    assert (spec.page_text, spec.pictures_every) == ("medium", 1)
    old = {k: v for k, v in spec.model_dump().items() if k not in ("page_text", "pictures_every")}
    assert (BookSpec.model_validate(old).page_text, BookSpec.model_validate(old).pictures_every) == ("short", 1)
    with pytest.raises(ValidationError):
        make_spec(tmp_path).model_validate({**old, "pictures_every": 4})
    chosen = new_book_spec(Preferences(default_page_text="long", default_pictures_every=2), "T", "square-picture-book",
                           "anime-film", tmp_path)
    assert (chosen.page_text, chosen.pictures_every) == ("long", 2)


def test_every_picture_book_has_the_templates_for_more_text_and_no_comic_has(tmp_path):
    spec = make_spec(tmp_path)
    spec.format.templates = ["full_page_caption"]
    assert spec.templates == ["full_page_caption", *TEXT_TEMPLATES]
    comic = make_spec(tmp_path, format_id="a4-comic")
    assert not set(comic.templates) & set(TEXT_TEMPLATES)


# ------------------------------------------------------------------- the lengths


@pytest.mark.parametrize("language", ["en", "pl"])
def test_medium_and_long_pages_are_asked_for_clearly_more_words(tmp_path, language):
    asked = {}
    for level in ("short", "medium", "long"):
        spec = make_spec(tmp_path, language=language, page_text=level)
        low, high = planner.word_targets(spec, outline_of(6))["b1"]
        asked[level] = (low, high)
        assert 0 < low < high <= page_word_capacity(spec, "small_image_text")
    assert asked["medium"][0] > asked["short"][0] * 1.25 and asked["long"][0] > asked["medium"][0] * 1.15
    assert asked["medium"][1] >= 70  # several sentences, not two


def test_a_page_without_a_picture_is_asked_for_half_as_much_again_and_never_more_than_it_holds(tmp_path):
    spec = make_spec(tmp_path, pictures_every=2)
    targets = planner.word_targets(spec, outline_of(6))
    assert targets["b2"][0] == round(targets["b1"][0] * 1.5) and targets["b1"] == targets["b3"]
    spec.format.typography.body_pt = 34
    low, high = planner.word_targets(spec, outline_of(6))["b2"]
    assert low <= high <= round(page_word_capacity(spec, "text_only") * 0.9)


def test_more_text_is_written_fewer_pages_at_a_time(tmp_path):
    sizes = [planner.chunk_beats(make_spec(tmp_path, page_text=level)) for level in ("short", "medium", "long")]
    assert sizes == [4, 2, 1]
    assert planner.chunk_beats(make_spec(tmp_path, format_id="a4-comic", page_text="long")) == planner.COMIC_CHUNK_BEATS


def test_the_fake_writer_fills_every_page_as_asked(tmp_path):
    for level in ("short", "medium", "long"):
        spec = make_spec(tmp_path, page_text=level, pictures_every=3)
        draft = planner.write_story(spec, outline_of(6), FakeStoryLLM())
        targets = planner.word_targets(spec, draft.outline)
        assert all(len(b.narration.split()) >= targets[b.id][0] * 0.9 and not b.lines for b in draft.beats)


# --------------------------------------------------------------------- the pages


def test_a_page_takes_the_largest_picture_over_a_box_that_holds_its_words(tmp_path):
    spec = make_spec(tmp_path, pages=4)
    holds = [page_word_capacity(spec, t) for t in STACKED]
    assert holds == sorted(holds)
    draft = draft_of(4)
    for beat, words in zip(draft.beats, (holds[0] - 5, holds[0] + 5, holds[1] + 5, holds[2] + 50)):
        beat.narration = " ".join(["word"] * words)
    plan = planner.plan_pages(spec, draft, FakeStoryLLM())
    assert [p.template for p in plan.pages] == ["image_above_text", "half_image_text", "small_image_text", "small_image_text"]
    width, height = spec.format.page_sizes[spec.page_size]
    assert plan.illustrations[1].aspect_ratio == round(width / (height * STACKED["half_image_text"]), 3)


@pytest.mark.parametrize(("every", "pictures"), [(1, [1, 2, 3, 4, 5, 6]), (2, [1, 3, 5]), (3, [1, 4])])
def test_only_every_nth_page_has_a_picture_and_only_those_are_asked_for(tmp_path, every, pictures):
    spec = make_spec(tmp_path, pictures_every=every)
    draft, llm = draft_of(6), FakeStoryLLM()
    plan = planner.plan_pages(spec, draft, llm)
    assert validate_plan(spec, draft, plan) == []
    assert [n for n, p in enumerate(plan.pages, 1) if p.panels[0].illustration_id] == pictures
    assert [p.panels[0].beat_ids for p in plan.pages] == [[f"b{i}"] for i in range(1, 7)]
    assert all((p.template == "text_only") == (p.panels[0].illustration_id is None) for p in plan.pages)
    assert len([i for i in plan.illustrations if i.kind == "scene"]) == len(pictures)
    asked = [int(n) for _s, user in llm.calls for n in re.findall(r"^Page (\d+): ", user, re.M)]
    assert asked == pictures
    if every == 2:
        assert "pages 1, 3 and 5" in llm.calls[0][1]
        assert "(Then page 2, text only, with no picture of its own: Max does thing 2)" in llm.calls[0][1]


def test_a_page_without_words_always_has_a_picture(tmp_path):
    spec = make_spec(tmp_path, pages=6, pictures_every=3)
    draft = draft_of(3)  # three beats for six pages: three pages without words
    plan = planner.plan_pages(spec, draft, FakeStoryLLM())
    assert validate_plan(spec, draft, plan) == []
    assert all(p.panels[0].illustration_id for p in plan.pages if not p.panels[0].beat_ids)


def test_a_comic_ignores_both_settings(tmp_path):
    spec = make_spec(tmp_path, pages=2, format_id="a4-comic", page_text="long", pictures_every=3)
    draft = draft_of(4)
    plan = planner.plan_pages(spec, draft, FakeStoryLLM())
    assert all(panel.illustration_id for page in plan.pages for panel in page.panels)


def test_paragraphs_survive_when_two_beats_share_a_page():
    def beat(beat_id, text):
        return Beat(id=beat_id, narration=text, action="a")

    plain = {"a": beat("a", "One."), "b": beat("b", "Two.")}
    assert planner.panel_text(plain, ["a", "b"])[0] == "One. Two."  # as books from before paragraphs have it
    prose = {"a": beat("a", "One.\n— Hi."), "b": beat("b", "Two.")}
    assert planner.panel_text(prose, ["a", "b"])[0] == "One.\n— Hi.\nTwo."


def test_a_plan_is_refused_when_a_text_page_has_a_picture_or_another_page_has_none(tmp_path):
    spec, draft = make_spec(tmp_path, pages=2), draft_of(2)
    picture = Illustration(id="ill-1", description="d", aspect_ratio=1)
    plan = PagePlan(
        pages=[
            Page(id="p1", template="text_only", panels=[Panel(id="a", beat_ids=["b1"], illustration_id="ill-1")]),
            Page(id="p2", template="half_image_text", panels=[Panel(id="b", beat_ids=["b2"], illustration_id=None)]),
        ],
        illustrations=[picture],
    )
    assert validate_plan(spec, draft, plan) == [
        "page p1: a text-only page has no picture", "page p2: template half_image_text needs a picture",
    ]


# ------------------------------------------------------------------ editing pages


@pytest.fixture
def book(tmp_path):
    spec = make_spec(tmp_path, pages=4, pictures_every=2)
    book = open_book(tmp_path, spec)
    draft = draft_of(4)
    book.store.save_revision("story", draft)
    book.store.save_revision("plan", planner.plan_pages(spec, draft, FakeStoryLLM()))
    return book


def panel_of(book, page):
    return book.store.current_plan().pages[page - 1].panels[0]


def test_a_text_page_gets_a_picture_described_by_its_beats(book):
    plan_service.set_template(book, "page-2", "half_image_text")
    plan = book.store.current_plan()
    picture = next(i for i in plan.illustrations if i.id == panel_of(book, 2).illustration_id)
    assert picture.description == "Max does thing 2. Setting: the moon, night."
    assert [m.character_id for m in picture.cast] == ["max"] and picture.aspect_ratio > 1.5
    assert validate_plan(book.store.spec, book.store.current_story(), plan) == []
    assert illustration_service.scene_name(plan, picture) == "Page 2"


def test_a_new_picture_for_a_text_page_stays_within_what_the_engine_takes(book):
    spec = book.store.spec.model_copy(deep=True)
    spec.characters.append(Character(id="zo", name="Zo"))
    spec.places = [Place(id=f"place-{n}", name=f"Place {n}") for n in range(1, 5)]
    book.store.save_spec(spec)
    draft = book.store.current_story().model_copy(deep=True)
    draft.beats[1].cast.append(CastMember(character_id="zo", outfit="everyday"))
    draft.beats[1].places = [p.id for p in spec.places]
    book.store.save_revision("story", draft)
    plan_service.set_template(book, "page-2", "half_image_text")
    picture = next(i for i in book.store.current_plan().illustrations if i.id == panel_of(book, 2).illustration_id)
    needed, limit = reference_budget(declared_capabilities(spec), picture)
    assert needed <= limit and len(picture.cast) == 2 and picture.places[0] == "place-1"


def test_a_picture_taken_off_a_page_comes_back_as_it_was(book):
    before = panel_of(book, 1).illustration_id
    plan = book.store.current_plan().model_copy(deep=True)
    plan.illustrations[0].description = "The author's own words"
    plan_service.replace_plan(book, plan)
    plan_service.set_template(book, "page-1", "text_only")
    plan = book.store.current_plan()
    assert panel_of(book, 1).illustration_id is None and all(i.id != before for i in plan.illustrations)
    plan_service.set_template(book, "page-1", "image_above_text")
    assert panel_of(book, 1).illustration_id == before  # the same id: its versions and its choice are back
    picture = next(i for i in book.store.current_plan().illustrations if i.id == before)
    assert picture.description == "The author's own words"


def test_merging_a_text_page_keeps_the_picture_of_the_other(book):
    book.store.save_spec(book.store.spec.model_copy(update={"content_pages": 3}))
    picture = panel_of(book, 3).illustration_id
    plan_service.merge_pages(book, "page-2", "page-3")  # text only, then a picture
    page = book.store.current_plan().pages[1]
    assert page.template != "text_only" and page.panels[0].illustration_id == picture
    assert page.panels[0].beat_ids == ["b2", "b3"]


def test_splitting_a_text_page_makes_two_text_pages(book):
    book.store.save_spec(book.store.spec.model_copy(update={"content_pages": 3}))
    draft = book.store.current_story()
    plan = book.store.current_plan().model_copy(deep=True)
    plan.pages[1].panels[0].beat_ids = ["b2", "b3"]
    gone = plan.pages.pop(2).panels[0].illustration_id
    plan.illustrations = [i for i in plan.illustrations if i.id != gone]
    book.store.save_revision("plan", plan)
    assert validate_plan(book.store.spec, draft, plan) == []
    book.store.save_spec(book.store.spec.model_copy(update={"content_pages": 4}))
    plan_service.split_page(book, "page-2")
    pages = book.store.current_plan().pages
    assert [p.template for p in pages[1:3]] == ["text_only"] * 2
    assert [p.panels[0].beat_ids for p in pages[1:3]] == [["b2"], ["b3"]]


def test_planning_again_never_gives_two_panels_one_id(tmp_path):
    spec, draft = make_spec(tmp_path, pages=6), draft_of(6)
    old = planner.plan_pages(spec, draft, FakeStoryLLM())
    used = {i.id for i in old.illustrations} | {p.id for page in old.pages for p in page.panels}
    for every in (2, 3):
        fewer = planner.plan_pages(spec.model_copy(update={"pictures_every": every}), draft, FakeStoryLLM())
        carried = carry_ids(old, fewer, used)
        assert validate_plan(spec, draft, carried) == []
        assert [p.panels[0].id for p in carried.pages] == [p.panels[0].id for p in old.pages]  # the same beats
    moved = draft.model_copy(deep=True)
    moved.beats = [b.model_copy(update={"id": f"n{b.id}"}) for b in moved.beats]
    other = planner.plan_pages(spec.model_copy(update={"pictures_every": 2}), moved, FakeStoryLLM())
    ids = [p.panels[0].id for p in carry_ids(old, other, used).pages]
    assert len(set(ids)) == 6 and not set(ids) & used


# ------------------------------------------------------------------- drawing them


def test_a_text_page_is_drawn_in_the_middle_of_its_page_without_a_picture(book):
    html = render_html(book.store, "pdf", draft=True)
    page = html.split('data-page-id="page-2"', 1)[1].split("</section>", 1)[0]
    assert "text-page" in page and "Max walks on. 2" in page
    assert "placeholder" not in page and 'class="slot art"' not in page
    first = html.split('data-page-id="page-1"', 1)[1].split("</section>", 1)[0]
    assert "placeholder" in first and "text-page" not in first


@pytest.mark.parametrize("format_id", ["square-picture-book", "a4-picture-book"])
def test_full_pages_of_every_level_fit_without_the_smallest_type(tmp_path, format_id):
    for level in ("medium", "long"):
        spec = make_spec(tmp_path, pages=2, format_id=format_id, page_text=level, pictures_every=2, language="pl")
        book = open_book(tmp_path / level, spec)
        draft = draft_of(2)
        targets = planner.word_targets(spec, draft.outline)
        for beat in draft.beats:
            words = ["powiedziała"[: 3 + n % 9] for n in range(targets[beat.id][1])]
            beat.narration = "\n".join(" ".join(words[i : i + 14]) + "." for i in range(0, len(words), 14))
        book.store.save_revision("story", draft)
        book.store.save_revision("plan", planner.plan_pages(spec, draft, FakeStoryLLM()))
        sizes, issues = fit_text(book.store, lambda sizes: render_html(book.store, "pdf", True, sizes))  # noqa: B023
        assert issues == []
        texts = [size for block, size in sizes.items() if block.startswith("text:")]
        assert len(texts) == 2 and min(texts) > spec.format.typography.min_pt


def test_the_text_of_the_new_templates_stays_inside_the_safe_margin(tmp_path):
    spec = make_spec(tmp_path)
    box = page_box(spec)
    for template in TEXT_TEMPLATES:
        for side in ("left", "right"):
            slots = template_slots(template, box, side, spec)
            text = next(s for s in slots if s.kind == "text")
            assert (template == "text_only") == all(s.kind == "text" for s in slots)
            assert text.x_mm >= box.safe_mm and text.x_mm + text.w_mm <= box.trim_w_mm - box.safe_mm + 1e-6
            assert text.y_mm >= box.safe_mm and text.y_mm + text.h_mm <= box.trim_h_mm - box.safe_mm + 1e-6
