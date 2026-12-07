"""Comics: panel templates, speech bubbles, their checks, and the routes that edit them."""

import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    BookSpec,
    Bubble,
    CastMember,
    Character,
    GenerationSettings,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    StoryDraft,
    StoryInputs,
    Target,
)
from bookcreator.core.staleness import illustration_fingerprint
from bookcreator.core.store import BookError, BookStore
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.render.checks import check_book
from bookcreator.render.export import export_book
from bookcreator.render.geometry import COMIC_CAPTION_BAND, page_box, sheets, template_slots
from bookcreator.render.html import render_html
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.story.planner import default_bubbles, panel_text

POLISH = "Zażółć gęślą jaźń"
MM = 72 / 25.4
TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"


def make_spec(reading="ltr", gutter=4.0, safe=None, font="comic") -> BookSpec:
    formats = {f.id: f for f in list_formats(Path("/nonexistent"))}
    fmt = formats["a4-comic"].model_copy(deep=True)
    fmt.comic.reading = reading
    fmt.comic.gutter_mm = gutter
    fmt.typography.font = font
    if safe is not None:
        fmt.safe_margin_mm = safe
    return BookSpec(
        id="my-comic",
        title="Wielki Komiks",
        language="pl",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[Character(id="max", name="Max"), Character(id="rosa", name="Rosa")],
        style=list_styles(Path("/nonexistent"))[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="m", local_engine="e"
        ),
    )


def comic_plan(*pages, covers=True) -> PagePlan:
    """`pages` are lists of panels; a panel is `(narration, [line texts])` or a ready `Panel`."""
    out, scenes = [], []
    for n, panels in enumerate(pages, start=1):
        built = []
        for q, item in enumerate(panels, start=1):
            if isinstance(item, Panel):
                built.append(item)
                illustration_id = item.illustration_id
            else:
                narration, texts = item
                lines = [Line(speaker="max" if i % 2 == 0 else "rosa", text=t) for i, t in enumerate(texts)]
                illustration_id = f"ill-{n}-{q}"
                built.append(
                    Panel(
                        id=f"panel-{n}-{q}",
                        beat_ids=[f"b{n}-{q}"],
                        illustration_id=illustration_id,
                        narration=narration,
                        lines=lines,
                        bubbles=default_bubbles(f"panel-{n}-{q}", lines, caption=bool(narration)),
                    )
                )
            scenes.append(
                Illustration(
                    id=illustration_id,
                    description=f"Scene {n}.{q}",
                    cast=[CastMember(character_id="max", outfit="everyday")],
                    aspect_ratio=1.0,
                )
            )
        out.append(Page(id=f"page-{n}", template=f"comic_{len(built)}", panels=built))
    extra = [Illustration(id="cover", kind="cover", description="Cover", aspect_ratio=0.7)] if covers else []
    return PagePlan(pages=out, illustrations=[*scenes, *extra])


def png(size=(300, 300), color="#3a7") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def pick(store, illustration_id, size=(300, 300)):
    staged = store.root / f"staged-{illustration_id}.png"
    staged.write_bytes(png(size))
    target = Target(kind="illustration", id=illustration_id)
    candidate = store.add_candidate(target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)})
    staged.unlink()
    store.select(target.key, candidate.id)


def seed(store, plan, choose=True, size=(300, 300)):
    store.save_revision("plan", plan)
    if choose:
        for ill in plan.illustrations:
            pick(store, ill.id, size)
    return plan


@pytest.fixture
def store(tmp_path):
    s = BookStore.create(tmp_path / "book", make_spec())
    yield s
    s.close()


def side_of(store, page_id="page-1"):
    """The hand the page is on: the margin is a little wider at the spine."""
    plan = store.load_revision("plan")
    return next(s.side for s in sheets(store.spec, plan) if s.page_id == page_id)


def attrs(tag: str) -> dict[str, str]:
    return dict(re.findall(r'([\w:-]+)="([^"]*)"', tag))


def tags(html: str, pattern: str) -> list[dict[str, str]]:
    return [attrs(m) for m in re.findall(pattern, html)]


def pdf_positions(path, page_index) -> list[tuple[str, float, float]]:
    """(text, x, y) in points of every text run on a PDF page, in content-stream order."""
    found = []

    def visit(text, _cm, tm, _font, _size):
        if text.strip():
            found.append((text.strip(), float(tm[4]), float(tm[5])))

    PdfReader(str(path)).pages[page_index].extract_text(visitor_text=visit)
    return found


def codes(issues):
    return [i["code"] for i in issues]


def real(issues):
    return [i for i in issues if i["code"] != "low_resolution"]


# ------------------------------------------------------------------------ geometry


@pytest.mark.parametrize("template,count", [("comic_1", 1), ("comic_2", 2), ("comic_3", 3), ("comic_4", 4)])
def test_comic_templates_have_one_image_slot_per_panel_inside_the_page(store, template, count):
    box = page_box(store.spec)
    ids = [f"p{i}" for i in range(count)]
    slots = template_slots(template, box, "right", store.spec, panel_ids=ids)
    assert [s.kind for s in slots] == ["image"] * count
    assert [s.panel_id for s in slots] == ids
    for s in slots:  # inside the trim: comic panels do not run into the bleed
        assert s.x_mm >= 0 and s.y_mm >= 0
        assert s.x_mm + s.w_mm <= box.trim_w_mm and s.y_mm + s.h_mm <= box.trim_h_mm
    for i, a in enumerate(slots):  # and never over each other
        for b in slots[i + 1 :]:
            apart = (
                a.x_mm + a.w_mm <= b.x_mm + 1e-9 or b.x_mm + b.w_mm <= a.x_mm + 1e-9
                or a.y_mm + a.h_mm <= b.y_mm + 1e-9 or b.y_mm + b.h_mm <= a.y_mm + 1e-9
            )
            assert apart


def test_gutters_follow_the_format(store):
    for gutter in (2.0, 7.5):
        spec = make_spec(gutter=gutter)
        box = page_box(spec)
        two = template_slots("comic_2", box, "right", spec)
        assert two[1].y_mm - (two[0].y_mm + two[0].h_mm) == pytest.approx(gutter)
        grid = template_slots("comic_4", box, "right", spec)
        assert grid[1].x_mm - (grid[0].x_mm + grid[0].w_mm) == pytest.approx(gutter)
        assert grid[2].y_mm - (grid[0].y_mm + grid[0].h_mm) == pytest.approx(gutter)
        three = template_slots("comic_3", box, "right", spec)
        assert three[0].w_mm == pytest.approx(three[1].w_mm * 2 + gutter)
        assert three[2].x_mm - (three[1].x_mm + three[1].w_mm) == pytest.approx(gutter)


def test_rtl_mirrors_the_panel_positions_and_keeps_the_order(store):
    ltr_spec, rtl_spec = make_spec("ltr"), make_spec("rtl")
    box = page_box(ltr_spec)
    for template in ("comic_2", "comic_3", "comic_4"):
        a = template_slots(template, box, "right", ltr_spec)
        b = template_slots(template, box, "right", rtl_spec)
        for left, right in zip(a, b, strict=True):
            assert (left.y_mm, left.w_mm, left.h_mm) == (right.y_mm, right.w_mm, right.h_mm)
    a = template_slots("comic_4", box, "right", ltr_spec)
    b = template_slots("comic_4", box, "right", rtl_spec)
    assert a[0].x_mm < a[1].x_mm and b[0].x_mm > b[1].x_mm  # first panel: left, or right
    assert b[0].x_mm == a[1].x_mm and b[1].x_mm == a[0].x_mm
    c = template_slots("comic_3", box, "right", rtl_spec)
    assert c[1].x_mm > c[2].x_mm  # the second panel is read before the third


def test_default_bubbles_stay_below_the_caption_band_when_there_is_narration():
    lines = [Line(speaker="max", text=f"l{i}") for i in range(6)]
    for caption in (False, True):
        bubbles = default_bubbles("p", lines, caption=caption)
        assert len(bubbles) == 6
        assert all(b.y + b.h <= 1 + 1e-9 for b in bubbles)
        if caption:
            assert min(b.y for b in bubbles) >= COMIC_CAPTION_BAND


def conversation(n, speakers=("max", "rosa")):
    return [Line(speaker=speakers[i % len(speakers)], text=f"line {i}") for i in range(n)]


def overlap(a, b):
    """True if the bodies of two bubbles share some area (touching edges do not count)."""
    return a.x < b.x + b.w - 1e-9 and b.x < a.x + a.w - 1e-9 and a.y < b.y + b.h - 1e-9 and b.y < a.y + a.h - 1e-9


def assert_laid_out(bubbles, top=0.0):
    for b in bubbles:
        assert b.x >= 0 and b.y >= top - 1e-9 and b.x + b.w <= 1 + 1e-9 and b.y + b.h <= 1 + 1e-9
    for i, a in enumerate(bubbles):
        for b in bubbles[i + 1:]:
            assert not overlap(a, b), (a, b)


@pytest.mark.parametrize("aspect", [None, 195 / 287, 195 / 141.5, 95.5 / 141.5])
@pytest.mark.parametrize("caption", [False, True])
def test_default_bubbles_place_a_conversation_in_reading_order(caption, aspect):
    lines = conversation(5)
    ltr = default_bubbles("p", lines, caption=caption, aspect=aspect)
    rtl = default_bubbles("p", lines, caption=caption, rtl=True, aspect=aspect)
    for bubbles in (ltr, rtl):
        assert [b.line_index for b in bubbles] == [0, 1, 2, 3, 4]
        assert len({b.id for b in bubbles}) == 5
        assert_laid_out(bubbles, COMIC_CAPTION_BAND if caption else 0.0)
    # in rows of two, read top-left to bottom-right: each row lower than the one before
    assert ltr[0].y == ltr[1].y < ltr[2].y == ltr[3].y < ltr[4].y
    assert sorted(range(5), key=lambda i: (ltr[i].y, ltr[i].x)) == [0, 1, 2, 3, 4]
    # the speakers take turns on the left and on the right
    assert ltr[0].x < ltr[1].x and ltr[2].x < ltr[3].x and ltr[4].x == ltr[0].x
    # right to left: the same rows, mirrored, so the first bubble of a row is on the right
    assert sorted(range(5), key=lambda i: (rtl[i].y, -rtl[i].x)) == [0, 1, 2, 3, 4]
    for a, b in zip(ltr, rtl, strict=True):
        assert (b.y, b.w, b.h) == (a.y, a.w, a.h)
        assert abs(b.x - (1 - a.x - a.w)) < 1e-9
    if caption:  # under the caption box, which takes the top of the panel
        assert min(b.y for b in ltr) >= 0.22 - 1e-9


@pytest.mark.parametrize("aspect", [None, 195 / 287, 195 / 141.5, 95.5 / 141.5])
def test_default_bubbles_shrink_with_the_count(aspect):
    sizes = []
    for n in range(1, 9):
        bubbles = default_bubbles("p", conversation(n), aspect=aspect)
        assert len({(b.w, b.h) for b in bubbles}) == 1  # one size for all bubbles of a panel
        sizes.append((bubbles[0].w, bubbles[0].h))
    assert sizes[0] == sizes[1] == sizes[2] == (0.44, 0.2)  # a short exchange keeps the usual size
    for (w1, h1), (w2, h2) in zip(sizes, sizes[1:]):
        assert w2 <= w1 and h2 <= h1
    areas = [w * h for w, h in sizes[2:]]
    assert all(b < a for a, b in zip(areas, areas[1:]))  # from four lines on, each more is smaller


@pytest.mark.parametrize("n", [7, 12, 20, 40])
@pytest.mark.parametrize("caption", [False, True])
def test_more_lines_than_a_panel_holds_are_all_placed_smaller_and_never_overlap(n, caption):
    for rtl in (False, True):
        bubbles = default_bubbles("p", conversation(n), caption=caption, rtl=rtl, aspect=95.5 / 141.5)
        assert [b.line_index for b in bubbles] == list(range(n))
        assert_laid_out(bubbles, COMIC_CAPTION_BAND if caption else 0.0)


def test_a_bubble_tail_points_out_of_its_body_and_into_no_other_bubble():
    from bookcreator.render.bubbles import body_of, tail_points

    for n in (1, 2, 5, 6, 12):
        for caption in (False, True):
            bubbles = default_bubbles("p", conversation(n), caption=caption, aspect=195 / 287)
            for b in bubbles:
                assert tail_points(body_of(b, 195, 287), b.tail_x * 195, b.tail_y * 287) is not None
                for other in bubbles:
                    inside = other.x <= b.tail_x <= other.x + other.w and other.y <= b.tail_y <= other.y + other.h
                    assert not inside


WORDS = (
    "we have to go now before the tide comes back and the old boat will not wait for anyone "
    "who is late so take the lamp and the map and do not forget the rope this time"
).split()


def speech(words, start=0):
    return " ".join(WORDS[(start + i) % len(WORDS)] for i in range(words))


def test_a_five_line_conversation_fits_its_panel_at_the_default_size(store):
    """The default A4 comic: the panel that holds five bubbles of the longest a bubble may be
    (25 words) is the one-panel page. Five lines of 25 words each are placed without overflow."""
    from bookcreator.story.capacity import MAX_BUBBLE_WORDS, panel_bubble_budget, panel_shape

    bubbles, words = panel_bubble_budget(store.spec, "comic_1", 0)
    assert bubbles >= 5 and words == MAX_BUBBLE_WORDS == 25
    for caption in ("", "Meanwhile, at the harbour."):
        lines = [Line(speaker="max" if i % 2 == 0 else "rosa", text=speech(25, 7 * i)) for i in range(5)]
        panel = Panel(
            id="panel-1-1", beat_ids=["b1"], illustration_id="ill-1-1", narration=caption, lines=lines,
            bubbles=default_bubbles("panel-1-1", lines, caption=bool(caption), aspect=panel_shape(store.spec, "comic_1", 0)),
        )
        seed(store, comic_plan([panel]))
        issues = check_book(store)
        assert "bubble_overflow" not in codes(issues) and "text_overflow" not in codes(issues)
        html = render_html(store, "print")
        assert len(tags(html, r'<rect class="bubble-body"[^>]*>')) == 5


@pytest.mark.parametrize("template", ["comic_2", "comic_3", "comic_4"])
def test_every_default_panel_holds_its_bubble_budget_without_overflow(store, template):
    """What the story writer is told a panel holds (`panel_bubble_budget`) is what the first-guess
    bubbles hold on the page: every panel full, at its number of bubbles and words per bubble."""
    from bookcreator.story.capacity import panel_bubble_budget, panel_shape

    panels = []
    for q in range(int(template[-1])):
        bubbles, words = panel_bubble_budget(store.spec, template, q)
        lines = [Line(speaker="max" if i % 2 == 0 else "rosa", text=speech(words, 5 * i)) for i in range(bubbles)]
        panel_id = f"panel-1-{q + 1}"
        panels.append(Panel(
            id=panel_id, beat_ids=[f"b{q}"], illustration_id=f"ill-1-{q + 1}", narration="Later.", lines=lines,
            bubbles=default_bubbles(panel_id, lines, caption=True, aspect=panel_shape(store.spec, template, q)),
        ))
    seed(store, comic_plan(panels))
    issues = check_book(store)
    assert "bubble_overflow" not in codes(issues) and "text_overflow" not in codes(issues)


def test_the_page_uses_the_panel_shape_for_a_line_without_a_saved_bubble(store):
    from bookcreator.story.capacity import panel_shape

    lines = conversation(6)
    panel = Panel(id="panel-1-1", beat_ids=["b1"], illustration_id="ill-1-1", lines=lines, bubbles=[])
    seed(store, comic_plan([panel, ("", [])]))
    html = render_html(store, "print")
    rects = tags(html, r'<rect class="bubble-body"[^>]*>')
    slot = template_slots("comic_2", page_box(store.spec), side_of(store), store.spec)[0]
    expected = default_bubbles("panel-1-1", lines, aspect=panel_shape(store.spec, "comic_2", 0))
    assert len(rects) == 6
    for rect, b in zip(rects, expected, strict=True):
        assert abs(float(rect["width"]) - b.w * slot.w_mm) < 0.01 and abs(float(rect["height"]) - b.h * slot.h_mm) < 0.01


# ----------------------------------------------------------------------- the PDF


def test_comic_page_count_and_size_a4(store):
    seed(store, comic_plan([("n", ["a"]), ("", [])], [("", [])] * 4, [("", ["x"])]))
    result = export_book(store, formats={"pdf"})
    reader = PdfReader(str(result.pdf))
    assert len(reader.pages) == 5  # cover, title page, 3 comic pages
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(216 * MM, abs=0.5)  # 210 mm + 3 mm bleed each side
    assert float(box.height) == pytest.approx(303 * MM, abs=0.5)
    assert float(reader.pages[2].trimbox.width) == pytest.approx(210 * MM, abs=0.5)


def test_comic_reading_order_in_pdf_text(store):
    plan = comic_plan(
        [("AAA caption", ["BBB hello"]), ("", ["CCC reply", "DDD again"]), ("EEE last", [])]
    )
    seed(store, plan)
    result = export_book(store, formats={"pdf"})
    text = PdfReader(str(result.pdf)).pages[2].extract_text()
    order = [text.index(word) for word in ("AAA", "BBB", "CCC", "DDD", "EEE")]
    assert order == sorted(order)


def test_rtl_pages_read_right_to_left_but_the_text_order_stays_the_panel_order(tmp_path):
    spec = make_spec("rtl")
    with BookStore.create(tmp_path / "rtl", spec) as rtl:
        seed(rtl, comic_plan([("PANEL-ONE", []), ("PANEL-TWO", []), ("PANEL-THREE", []), ("PANEL-FOUR", [])]))
        result = export_book(rtl, formats={"pdf"})
        runs = pdf_positions(result.pdf, 2)
    words = [(t, x, y) for t, x, y in runs]
    order = [t for t, _x, _y in words]
    assert order.index("PANEL-ONE") < order.index("PANEL-TWO") < order.index("PANEL-THREE") < order.index("PANEL-FOUR")
    where = {t: x for t, x, _y in words}
    assert where["PANEL-ONE"] > where["PANEL-TWO"]  # the first panel is on the right
    assert where["PANEL-THREE"] > where["PANEL-FOUR"]
    # the book language still sets the text direction: nothing is reversed
    html = render_html(rtl, "print")
    assert 'lang="pl"' in html and 'dir="rtl"' not in html and "direction:rtl" not in html


def test_polish_dialogue_and_captions_reach_the_pdf(store):
    seed(store, comic_plan([(POLISH, [POLISH + "!", "Łódź, żółw, Ąę"])]))
    result = export_book(store, formats={"pdf"})
    text = PdfReader(str(result.pdf)).pages[2].extract_text()
    for word in ("Zażółć", "gęślą", "jaźń", "Łódź", "żółw", "Ąę"):
        assert word in text
    assert "missing_glyph" not in codes(check_book(store))


# ---------------------------------------------------------------------- the HTML


def test_bubble_positions_roundtrip_and_render_coordinates(store):
    panel = comic_plan([("", ["Cześć"])]).pages[0].panels[0]
    panel.bubbles = [Bubble(id="bubble-1", line_index=0, x=0.1, y=0.2, w=0.4, h=0.25, tail_x=0.3, tail_y=0.9)]
    plan = seed(store, comic_plan([panel]))
    assert store.load_revision("plan").pages[0].panels[0].bubbles[0].x == 0.1  # saved as dragged
    html = render_html(store, "print")
    box = page_box(store.spec)
    slot = template_slots("comic_1", box, side_of(store), store.spec, panel_ids=[panel.id])[0]
    body = tags(html, r'<rect class="bubble-body"[^>]*>')[0]
    assert float(body["x"]) == pytest.approx(0.1 * slot.w_mm, abs=0.001)
    assert float(body["y"]) == pytest.approx(0.2 * slot.h_mm, abs=0.001)
    assert float(body["width"]) == pytest.approx(0.4 * slot.w_mm, abs=0.001)
    assert float(body["height"]) == pytest.approx(0.25 * slot.h_mm, abs=0.001)
    # the svg covers exactly the panel, so these are panel coordinates
    svg = tags(html, r'<svg class="bubbles"[^>]*>')[0]
    assert svg["data-panel-id"] == panel.id
    view = [float(v) for v in svg["viewBox"].split()]
    assert view == pytest.approx([0, 0, slot.w_mm, slot.h_mm], abs=0.001)
    # the text block sits over the body, inside it
    block = tags(html, r'<div class="slot[^"]*bubble-text[^"]*"[^>]*>')[0]
    left = float(block["style"].split("left:")[1].split("mm")[0])
    assert left > slot.x_mm + 0.1 * slot.w_mm and left < slot.x_mm + 0.5 * slot.w_mm
    assert block["data-fit-kind"] == "bubble" and block["data-page-id"] == "page-1"
    assert "Cześć" in html
    assert plan.pages[0].panels[0].bubbles[0].tail_y == 0.9


def test_a_bubble_shows_the_words_and_no_speaker_name(store):
    seed(store, comic_plan([("", ["Cześć, jestem Max"])]))
    html = render_html(store, "print")
    assert "Cześć, jestem Max" in html
    assert "Max:" not in html and 'class="who"' not in html


def test_the_tail_points_at_its_target_and_is_left_out_when_the_target_is_inside_the_body(store):
    panel = comic_plan([("", ["a", "b"])]).pages[0].panels[0]
    panel.bubbles = [
        Bubble(id="bubble-1", line_index=0, x=0.1, y=0.1, w=0.4, h=0.2, tail_x=0.7, tail_y=0.8),
        Bubble(id="bubble-2", line_index=1, x=0.5, y=0.5, w=0.4, h=0.2, tail_x=0.6, tail_y=0.55),  # inside
    ]
    seed(store, comic_plan([panel]))
    html = render_html(store, "print")
    slot = template_slots("comic_1", page_box(store.spec), side_of(store), store.spec)[0]
    tails = tags(html, r'<path class="bubble-tail"[^>]*>')
    assert [t["data-bubble"] for t in tails] == ["bubble-1"]
    nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", tails[0]["d"])]
    points = list(zip(nums[0::2], nums[1::2], strict=False))
    tip = (0.7 * slot.w_mm, 0.8 * slot.h_mm)
    assert any(abs(x - tip[0]) < 0.01 and abs(y - tip[1]) < 0.01 for x, y in points)
    # its other two corners are on the edge of the body nearest to the target (the bottom)
    base_y = 0.3 * slot.h_mm
    assert sum(abs(y - base_y) < 0.01 for _x, y in points) >= 2


def test_a_panel_without_lines_has_no_bubbles_and_a_caption_is_not_one(store):
    seed(store, comic_plan([("Tylko opis", []), ("", [])]))
    html = render_html(store, "print")
    assert "<svg" not in html and 'data-fit-kind="bubble"' not in html
    assert "Tylko opis" in html and 'data-fit="text:panel-1-1"' in html


def test_a_line_without_a_bubble_is_still_shown(store):
    panel = comic_plan([("", ["jeden", "dwa"])]).pages[0].panels[0]
    panel.bubbles = panel.bubbles[:1]  # the second line lost its bubble
    seed(store, comic_plan([panel]))
    html = render_html(store, "print")
    assert "jeden" in html and "dwa" in html  # nothing is dropped silently
    assert len(tags(html, r'<rect class="bubble-body"[^>]*>')) == 2


def test_a_draft_still_lays_out_bubbles_and_captions_over_a_placeholder(store):
    seed(store, comic_plan([("Opis", ["Cześć"]), ("", ["Hej"])]), choose=False)
    with pytest.raises(BookError, match="no picture"):
        render_html(store, "print")
    html = render_html(store, "preview", draft=True)
    assert html.count('class="placeholder"') == 3 and "no picture yet" in html  # two panels and the cover
    assert "Cześć" in html and "Hej" in html and "Opis" in html
    assert len(tags(html, r'<rect class="bubble-body"[^>]*>')) == 2


def test_comic_preview_equals_print(store):
    seed(store, comic_plan([(POLISH, [POLISH, "ąę"]), ("", ["x"]), ("", ["y"])], [("", [])] * 4))
    preview = render_html(store, "preview")
    print_ = render_html(store, "print")
    assert preview != print_ and "file://" in print_ and "/api/books/my-comic/files/" in preview
    norm = lambda h: re.sub(r'src="[^"]*"', 'src="IMG"', h)  # noqa: E731
    assert norm(preview) == norm(print_)
    sizes = {"bubble:panel-1-1:bubble-1": 11.5, "text:panel-1-1": 11.0}
    assert norm(render_html(store, "preview", font_sizes=sizes)) == norm(render_html(store, "print", font_sizes=sizes))
    assert 'font-size:11.5pt' in render_html(store, "print", font_sizes=sizes)


def test_a_comic_page_with_the_wrong_number_of_panels_is_a_clear_error(store):
    plan = comic_plan([("", []), ("", [])])
    plan.pages[0].template = "comic_3"
    store.save_revision("plan", plan)
    with pytest.raises(BookError, match="comic_3"):
        render_html(store, "print", draft=True)


# ---------------------------------------------------------------- fit and checks


LONG = "To jest bardzo długa kwestia, którą ktoś wypowiada w wąskim kadrze komiksu. " * 4


def test_long_dialogue_in_narrow_panel_reports_bubble_overflow(store):
    seed(store, comic_plan([("", [LONG + "ąę"]), ("", []), ("", []), ("", [])]))
    issues = check_book(store)
    found = [i for i in issues if i["code"] == "bubble_overflow"]
    assert [i["block_id"] for i in found] == ["bubble:panel-1-1:bubble-1"]
    assert found[0]["severity"] == "warning" and found[0]["page_id"] == "page-1"
    assert found[0]["step"] == "layout" and found[0]["target"] == "page/page-1"
    assert "text_overflow" not in codes(issues)
    # nothing is cut: the words are in the HTML and in the PDF
    html = render_html(store, "print")
    assert "ąę" in html and "wąskim kadrze" in html
    result = export_book(store, formats={"pdf"})  # a warning does not stop a final export
    assert "kadrze" in PdfReader(str(result.pdf)).pages[2].extract_text()


def test_bubble_text_shrinks_to_the_minimum_before_it_overflows(store):
    from bookcreator.render.fit import fitted

    def sizes_for(width):
        panel = comic_plan([("", ["Słowo " * 10]), ("", []), ("", []), ("", [])]).pages[0].panels[0]
        panel.bubbles = [Bubble(id="bubble-1", line_index=0, x=0.1, y=0.3, w=width, h=0.2, tail_x=0.5, tail_y=0.8)]
        seed(store, comic_plan([panel, ("", []), ("", []), ("", [])]))
        return fitted(store)

    roomy, issues = sizes_for(0.5)
    assert roomy["bubble:panel-1-1:bubble-1"] == 12 and issues == []  # the format's body size
    snug, issues = sizes_for(0.38)
    assert snug["bubble:panel-1-1:bubble-1"] == 11 and issues == []  # smaller, but it fits
    tight, issues = sizes_for(0.3)
    assert tight["bubble:panel-1-1:bubble-1"] == 11  # the format's minimum, never below
    assert [i["code"] for i in issues] == ["bubble_overflow"]


def test_a_caption_that_does_not_fit_is_a_text_overflow_error(store):
    seed(store, comic_plan([(LONG * 3, []), ("", []), ("", []), ("", [])]))
    issues = check_book(store)
    found = [i for i in issues if i["code"] == "text_overflow"]
    assert [i["block_id"] for i in found] == ["text:panel-1-1"] and found[0]["severity"] == "error"
    assert "bubble_overflow" not in codes(issues)
    assert "wąskim kadrze" in render_html(store, "print")


def test_six_lines_in_one_narrow_panel_are_all_laid_out_and_reported_not_lost(store):
    texts = [f"Kwestia numer {i} z długim tekstem żeby było ciasno" for i in range(1, 7)]
    seed(store, comic_plan([("", texts), ("", []), ("", []), ("", [])]))
    html = render_html(store, "print")
    for text in texts:
        assert text in html
    assert len(tags(html, r'<rect class="bubble-body"[^>]*>')) == 6
    issues = check_book(store)
    assert set(codes(issues)) <= {"low_resolution", "bubble_overflow"}


def test_every_panel_picture_is_checked(store):
    plan = comic_plan([("", ["a"]), ("", ["b"])], [("", ["c"])])
    store.save_revision("plan", plan)
    pick(store, "ill-1-1")
    pick(store, "cover")
    found = real(check_book(store))
    wanted = {(i["code"], i["target"]) for i in found if i["code"] in ("missing_image", "unchosen_image")}
    assert wanted == {("missing_image", "illustration/ill-1-2"), ("missing_image", "illustration/ill-2-1")}
    draft = check_book(store, draft=True)
    assert {i["severity"] for i in draft if i["code"] == "missing_image"} == {"warning"}


def test_picture_resolution_is_measured_at_the_size_of_its_panel(store):
    store.save_revision("plan", comic_plan([("", [])] * 4))
    for ill in ("ill-1-1", "ill-1-2", "ill-1-3", "ill-1-4", "cover"):
        pick(store, ill, size=(900, 1200))
    found = [i for i in check_book(store) if i["code"] == "low_resolution" and i["target"] != "illustration/cover"]
    # a quarter of an A4 page is about 95 x 141 mm: 900 px over 95 mm is about 240 dpi
    assert len(found) == 4 and all(200 < i["effective_dpi"] < 260 for i in found)
    store.save_revision("plan", comic_plan([("", [])]))
    pick(store, "ill-1-1", size=(900, 1200))
    one = [i for i in check_book(store) if i["code"] == "low_resolution" and i["target"] != "illustration/cover"]
    assert one and one[0]["effective_dpi"] < found[0]["effective_dpi"]  # the same picture, a bigger panel


def test_a_bubble_mostly_outside_the_safe_margin_is_a_warning(tmp_path):
    spec = make_spec(safe=30)  # a big safe margin: the panels reach into it
    with BookStore.create(tmp_path / "safe", spec) as s:
        panel = comic_plan([("", ["a", "b"])]).pages[0].panels[0]
        panel.bubbles = [
            Bubble(id="bubble-1", line_index=0, x=0.0, y=0.4, w=0.1, h=0.1, tail_x=0.5, tail_y=0.5),  # in the margin
            Bubble(id="bubble-2", line_index=1, x=0.4, y=0.4, w=0.3, h=0.1, tail_x=0.5, tail_y=0.9),
        ]
        seed(s, comic_plan([panel]))
        found = [i for i in check_book(s) if i["code"] == "bubble_outside_safe"]
    assert [i["target"] for i in found] == ["page/page-1"] and found[0]["severity"] == "warning"
    assert found[0]["bubble_id"] == "bubble-1"


# --------------------------------------------------------- beats shared by panels


def shared_story(*, comic=True):
    """Three beats; the second panel of the plan shows b1 again (the action spans both panels)."""
    beats = [
        Beat(
            id=i, narration=f"Narracja {i}", lines=[Line(speaker="max", text=f"Kwestia {i}")],
            action="a", location="l", cast=[CastMember(character_id="max", outfit="everyday")],
        )
        for i in ("b1", "b2", "b3")
    ]
    return StoryDraft(
        outline=Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary=b.id) for b in beats], continuity=[]),
        beats=beats,
    )


def shared_panels():
    return [["b1"], ["b1", "b2"], ["b3"]]  # b1 spans panels 1 and 2


def test_panel_text_gives_a_beat_to_the_first_panel_only_when_asked_to():
    beats = {b.id: b for b in shared_story().beats}
    shown: set[str] = set()
    first = panel_text(beats, ["b1"], shown)
    second = panel_text(beats, ["b1", "b2"], shown)
    assert first == ("Narracja b1", [Line(speaker="max", text="Kwestia b1")])
    assert second == ("Narracja b2", [Line(speaker="max", text="Kwestia b2")])  # b1's text is not repeated
    assert shown == {"b1", "b2"}
    # without a record of what was shown (picture books), nothing changes
    assert panel_text(beats, ["b1"]) == first == panel_text(beats, ["b1"])


def test_planner_output_shows_a_shared_beat_once_in_a_comic_and_in_each_page_of_a_picture_book():
    from bookcreator.story.planner import plan_pages
    from bookcreator.testing.fakes import ScriptedLLM
    import json as _json

    draft = shared_story()
    comic = make_spec().model_copy(update={"content_pages": 2})
    reply = _json.dumps(
        {
            "pages": [
                {"template": "comic_2", "panels": [{"beats": ["b1"], "illustration": {"description": "d1"}}, {"beats": ["b1", "b2"], "illustration": {"description": "d2"}}]},
                {"template": "comic_1", "panels": [{"beats": ["b3"], "illustration": {"description": "d3"}}]},
            ],
            "cover": {"description": "c"},
        }
    )
    plan = plan_pages(comic, draft, ScriptedLLM([reply]))
    one, two = plan.pages[0].panels
    assert (one.narration, [x.text for x in one.lines]) == ("Narracja b1", ["Kwestia b1"])
    assert (two.narration, [x.text for x in two.lines]) == ("Narracja b2", ["Kwestia b2"])  # not "Narracja b1 Narracja b2"
    assert [b.line_index for b in two.bubbles] == [0]  # a bubble for each line shown, none for b1 again
    assert plan.pages[0].panels[1].beat_ids == ["b1", "b2"]  # the plan still says b1 is shown there

    # a picture book has one panel to a page and is not changed: each page keeps the text of its beats
    book = make_spec("ltr", font="serif").model_copy(deep=True)
    book.format = next(f for f in list_formats(Path("/nonexistent")) if f.id == "square-picture-book").model_copy(deep=True)
    assert book.format.kind == "picture_book"
    book = book.model_copy(update={"content_pages": 2, "page_size": book.format.default_page_size})
    reply = _json.dumps(
        {
            "pages": [
                {"template": book.format.templates[0], "panels": [{"beats": ["b1"], "illustration": {"description": "d1"}}]},
                {"template": book.format.templates[0], "panels": [{"beats": ["b1", "b2", "b3"], "illustration": {"description": "d2"}}]},
            ],
            "cover": {"description": "c"},
        }
    )
    plan = plan_pages(book, draft, ScriptedLLM([reply]))
    assert plan.pages[0].panels[0].narration == "Narracja b1"
    assert plan.pages[1].panels[0].narration == "Narracja b1 Narracja b2 Narracja b3"


def test_a_story_edit_keeps_a_shared_beat_once_and_renders_it_once(client, ctx, book_id):
    from types import SimpleNamespace

    from bookcreator.services.plan import follow_story, sync_text

    book = ctx.open_books[book_id]
    store = book.store
    plan = store.load_revision("plan")
    plan.pages[0].panels[1].beat_ids = ["b1", "b2"]  # panel-1-2 shows b1 again, then b2
    store.save_revision("plan", plan)
    synced = follow_story(SimpleNamespace(store=store), store.load_revision("plan"))
    one, two = synced.pages[0].panels
    assert one.narration == "Narracja b1" and two.narration == "Narracja b2"
    assert [x.text for x in two.lines] == ["Cześć b2", "Hej b2"]
    # through the routes: edit b1 in the first panel and see it once
    edit = {"beats": [{"id": "b1", "narration": "Zażółć gęślą jaźń", "lines": [{"speaker": "max", "text": "Cześć b1"}, {"speaker": "zo", "text": "Hej b1"}]}]}
    assert client.put(f"/api/books/{book_id}/layout/panels/panel-1-1/text", json=edit).status_code == 200
    saved = store.load_revision("plan").pages[0].panels
    assert saved[0].narration == "Zażółć gęślą jaźń" and saved[1].narration == "Narracja b2"
    assert sync_text(book) is False  # nothing more to follow
    html = render_html(store, "print")
    assert html.count("Zażółć gęślą jaźń") == 1 and html.count("Cześć b1") == 1 and html.count("Narracja b2") == 1


def test_a_picture_book_keeps_a_shared_beat_on_each_page_it_is_on(store):
    from types import SimpleNamespace

    from bookcreator.services.plan import follow_story

    book = SimpleNamespace(store=store)
    store.save_revision("story", shared_story())
    store.spec.format.kind = "picture_book"
    plan = comic_plan([("", [])], [("", [])])
    plan.pages[0].template = plan.pages[1].template = "image_above_text"
    plan.pages[0].panels[0].beat_ids = ["b1"]
    plan.pages[1].panels[0].beat_ids = ["b1", "b2"]
    synced = follow_story(book, plan)
    assert synced.pages[0].panels[0].narration == "Narracja b1"
    assert synced.pages[1].panels[0].narration == "Narracja b1 Narracja b2"


# --------------------------------------------------------------------- the routes


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic", books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")
    )
    ctx = AppContext(config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets")
    yield ctx
    ctx.shutdown()


@pytest.fixture
def client(ctx, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as c:
        c.headers.update({"X-BookCreator-Token": TOKEN})
        yield c


@pytest.fixture
def book_id(client, ctx):
    response = client.post("/api/books", json={"title": "Komiks", "format_id": "a4-comic", "style_id": "ink-comic", "content_pages": 2, "language": "pl"})
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    for name in ("Max", "Zo"):
        assert client.post(f"/api/books/{book_id}/characters", json={"name": name, "description": "x"}).status_code == 200
    store = ctx.open_books[book_id].store
    ids = ["b1", "b2", "b3", "b4"]
    story = StoryDraft(
        outline=Outline(title_suggestion="T", beats=[OutlineBeat(id=i, summary=i) for i in ids], continuity=[]),
        beats=[
            Beat(
                id=i, narration=f"Narracja {i}",
                lines=[Line(speaker="max", text=f"Cześć {i}"), Line(speaker="zo", text=f"Hej {i}")],
                action="a boy walks", location="moon", cast=[{"character_id": "max", "outfit": "everyday"}],
            )
            for i in ids
        ],
    )
    store.save_revision("story", story)
    beats = {b.id: b for b in story.beats}
    pages, scenes = [], []
    for n, groups in enumerate((["b1", "b2"], ["b3", "b4"]), start=1):
        panels = []
        for q, beat_id in enumerate(groups, start=1):
            narration, lines = panel_text(beats, [beat_id])
            panels.append(
                Panel(
                    id=f"panel-{n}-{q}", beat_ids=[beat_id], illustration_id=f"ill-{n}-{q}", narration=narration,
                    lines=lines, bubbles=default_bubbles(f"panel-{n}-{q}", lines, caption=True),
                )
            )
            scenes.append(Illustration(id=f"ill-{n}-{q}", description="s", cast=[{"character_id": "max", "outfit": "everyday"}], aspect_ratio=1.414))
        pages.append(Page(id=f"page-{n}", template="comic_2", panels=panels))
    scenes.append(Illustration(id="cover", kind="cover", description="c", aspect_ratio=0.7))
    store.save_revision("plan", PagePlan(pages=pages, illustrations=scenes))
    for ill in scenes:
        pick(store, ill.id)
    return book_id


def put_bubbles(client, book_id, panel_id, bubbles):
    return client.put(f"/api/books/{book_id}/layout/panels/{panel_id}", json={"bubbles": bubbles})


def bubble(i=1, **over):
    base = {"id": f"bubble-{i}", "line_index": i - 1, "x": 0.1, "y": 0.3, "w": 0.4, "h": 0.2, "tail_x": 0.5, "tail_y": 0.8}
    return {**base, **over}


def test_dragging_a_bubble_saves_it_and_the_preview_follows(client, ctx, book_id):
    before = client.get(f"/api/books/{book_id}/preview", params={"page": 3}).text
    response = put_bubbles(client, book_id, "panel-1-1", [bubble(1, x=0.3, y=0.5), bubble(2, line_index=1, x=0.5)])
    assert response.status_code == 200, response.text
    panel = response.json()["plan"]["pages"][0]["panels"][0]
    assert (panel["bubbles"][0]["x"], panel["bubbles"][0]["y"]) == (0.3, 0.5)
    stored = ctx.open_books[book_id].store.load_revision("plan").pages[0].panels[0].bubbles
    assert stored[0].x == 0.3 and stored[1].x == 0.5
    after = client.get(f"/api/books/{book_id}/preview", params={"page": 3}).text
    assert after != before and "Cześć b1" in after
    # the picture is not made stale by a bubble
    assert set(response.json()["book"]["statuses"]["illustrations"].values()) == {"fresh"}


def test_a_bubble_dragged_out_of_its_panel_is_refused_with_the_reason(client, ctx, book_id):
    store = ctx.open_books[book_id].store
    before = store.state.current["plan"]
    for bad in (bubble(1, x=0.8), bubble(1, y=0.9), bubble(1, x=-0.1), bubble(1, tail_x=1.2)):
        response = put_bubbles(client, book_id, "panel-1-1", [bad, bubble(2, line_index=1)])
        assert response.status_code == 422, response.text
    response = put_bubbles(client, book_id, "panel-1-1", [bubble(1, line_index=7)])
    assert response.status_code == 422 and "line_index" in response.text
    assert store.state.current["plan"] == before  # nothing was saved


def test_a_tail_target_outside_the_body_but_inside_the_panel_is_fine(client, book_id):
    response = put_bubbles(client, book_id, "panel-1-1", [bubble(1, tail_x=0.0, tail_y=1.0)])
    assert response.status_code == 200, response.text


def test_a_read_only_book_refuses_bubble_edits(client, ctx, book_id):
    store = ctx.open_books[book_id].store
    before = store.state.current["plan"]
    store.read_only = True
    refused = put_bubbles(client, book_id, "panel-1-1", [bubble(1, x=0.3)])
    assert refused.status_code == 409 and refused.json()["code"] == "read_only"
    assert store.state.current["plan"] == before
    store.read_only = False
    assert put_bubbles(client, book_id, "panel-1-1", [bubble(1, x=0.3)]).status_code == 200


def test_changing_the_number_of_lines_keeps_the_dragged_bubbles_and_adds_or_drops_only_the_difference(client, ctx, book_id):
    assert put_bubbles(client, book_id, "panel-1-1", [bubble(1, x=0.31), bubble(2, line_index=1, x=0.12)]).status_code == 200
    # same number of lines: the author's bubbles stay
    r = client.put(
        f"/api/books/{book_id}/layout/panels/panel-1-1/text",
        json={"beats": [{"id": "b1", "narration": "Nowa", "lines": [{"speaker": "max", "text": "Zażółć"}, {"speaker": "zo", "text": "gęślą"}]}]},
    )
    assert r.status_code == 200, r.text
    panel = r.json()["plan"]["pages"][0]["panels"][0]
    assert [b["x"] for b in panel["bubbles"]] == [0.31, 0.12]
    # a third line: the dragged ones stay where they are, and only the new line gets a first-guess bubble
    r = client.put(
        f"/api/books/{book_id}/layout/panels/panel-1-1/text",
        json={"beats": [{"id": "b1", "narration": "Nowa", "lines": [{"speaker": "max", "text": "a"}, {"speaker": "zo", "text": "b"}, {"speaker": "max", "text": "c"}]}]},
    )
    panel = r.json()["plan"]["pages"][0]["panels"][0]
    assert [b["line_index"] for b in panel["bubbles"]] == [0, 1, 2]
    assert [b["x"] for b in panel["bubbles"][:2]] == [0.31, 0.12]
    assert len({b["id"] for b in panel["bubbles"]}) == 3
    # a line removed: its bubble goes, the others stay
    r = client.put(
        f"/api/books/{book_id}/layout/panels/panel-1-1/text",
        json={"beats": [{"id": "b1", "narration": "Nowa", "lines": [{"speaker": "max", "text": "a"}]}]},
    )
    panel = r.json()["plan"]["pages"][0]["panels"][0]
    assert [(b["line_index"], b["x"]) for b in panel["bubbles"]] == [(0, 0.31)]


def test_a_comic_book_exports_in_reading_order_with_the_dialogue(client, ctx, book_id):
    store = ctx.open_books[book_id].store
    assert put_bubbles(client, book_id, "panel-1-2", [bubble(1, x=0.55, y=0.5), bubble(2, line_index=1, y=0.7)]).status_code == 200
    result = export_book(store, formats={"pdf"}, draft=False)
    text = PdfReader(str(result.pdf)).pages[2].extract_text()
    wanted = ["Narracja b1", "Cześć b1", "Hej b1", "Narracja b2", "Cześć b2", "Hej b2"]
    assert [text.index(w) for w in wanted] == sorted(text.index(w) for w in wanted)


def test_a_comic_template_must_match_the_number_of_panels(client, book_id):
    path = f"/api/books/{book_id}/layout/pages/page-1/template"
    refused = client.put(path, json={"template": "comic_3"})
    assert refused.status_code == 422 and "comic_3 needs 3 panels" in refused.text
    assert client.put(path, json={"template": "comic_2"}).status_code == 200


def test_the_export_fingerprint_follows_the_gutter_and_the_reading_direction(store):
    from bookcreator.render.export import export_fingerprint

    seed(store, comic_plan([("", ["a"]), ("", ["b"])]))
    prints = [export_fingerprint(store)]
    store.spec.format.comic.reading = "rtl"
    prints.append(export_fingerprint(store))
    store.spec.format.comic.gutter_mm = 6.0
    prints.append(export_fingerprint(store))
    assert len(set(prints)) == 3  # the same plan, pictures and text: only the panels moved


def test_a_comic_format_has_no_spread_and_refuses_one(client, book_id):
    path = f"/api/books/{book_id}/layout/pages/page-1/template"
    refused = client.put(path, json={"template": "spread"})
    assert refused.status_code == 422 and "not available in this format" in refused.text


# ------------------------------------------------------- a whole comic, in test mode


def drive_comic(http, wait, pages=2):
    """Make a comic from nothing through the HTTP API, as the UI does (fake providers), drag a
    bubble, and export. Returns `(book_id, plan, moved, export)`."""
    api = "/api"

    def ok(response):
        assert response.status_code == 200, f"{response.request.method} {response.request.url}: {response.text}"
        return response.json()

    book_id = ok(
        http.post(
            f"{api}/books",
            json={"title": "Komiks Testowy", "format_id": "a4-comic", "style_id": "ink-comic", "content_pages": pages, "language": "pl"},
        )
    )["book_id"]
    base = f"{api}/books/{book_id}"
    for name in ("Max", "Zo"):
        char_id = ok(http.post(f"{base}/characters", json={"name": name, "description": "a child"}))["character_id"]
        ok(http.post(f"{base}/characters/{char_id}/designs"))
        wait()
        design = ok(http.get(f"{base}/candidates", params={"target": f"design/{char_id}"}))["candidates"][0]["id"]
        ok(http.post(f"{base}/select", json={"target": f"design/{char_id}", "candidate_id": design}))
        ok(http.post(f"{base}/characters/{char_id}/views", json={"canonical_candidate_id": design}))
        wait()
        for role in ("face", "body", "three_quarter"):
            target = f"view/{char_id}/{role}"
            view = ok(http.get(f"{base}/candidates", params={"target": target}))["candidates"][0]["id"]
            ok(http.post(f"{base}/select", json={"target": target, "candidate_id": view}))
        ok(http.post(f"{base}/characters/{char_id}/approve"))
    ok(http.put(f"{base}/story-inputs", json={"premise": "Two friends find a kite", "tone": "warm", "themes": [], "must_include": [], "avoid": []}))
    ok(http.post(f"{base}/story/outline"))
    wait()
    ok(http.post(f"{base}/story/write"))
    wait()
    ok(http.post(f"{base}/story/approve"))
    ok(http.post(f"{base}/plan/generate"))
    wait()
    plan = ok(http.post(f"{base}/plan/approve"))
    assert plan["problems"] == [] and len(plan["plan"]["pages"]) == pages
    ids = [i["id"] for i in ok(http.get(f"{base}/illustrations"))["illustrations"]]
    estimate = ok(http.post(f"{base}/illustrations/estimate", json={"scope": "ids", "ids": ids, "versions": 1}))
    ok(
        http.post(
            f"{base}/illustrations/generate",
            json={"ids": estimate["ids"], "story_revision": estimate["story_revision"], "plan_revision": estimate["plan_revision"], "versions": 1, "approve": False},
        )
    )
    wait()
    for illustration in ids:
        found = ok(http.get(f"{base}/candidates", params={"target": f"illustration/{illustration}"}))["candidates"]
        ok(http.post(f"{base}/select", json={"target": f"illustration/{illustration}", "candidate_id": found[0]["id"]}))

    first = plan["plan"]["pages"][0]["panels"][0]
    # the text first: a second line makes new first-guess bubbles, which the drag then moves
    edited = ok(
        http.put(
            f"{base}/layout/panels/{first['id']}/text",
            json={"beats": [{"id": first["beat_ids"][0], "narration": "Zażółć gęślą jaźń.", "lines": [{"speaker": "max", "text": "Cześć, Zo!"}, {"speaker": "zo", "text": "Łódź, żółw i ąę!"}]}]},
        )
    )
    guessed = edited["plan"]["pages"][0]["panels"][0]["bubbles"]
    assert len(guessed) == 2
    moved = [{**b, "x": 0.3, "y": 0.55} if i == 0 else b for i, b in enumerate(guessed)]
    ok(http.put(f"{base}/layout/panels/{first['id']}", json={"bubbles": moved}))
    checks = ok(http.get(f"{base}/checks"))
    assert [i for i in checks["issues"] if i["severity"] == "error"] == [], checks["issues"]
    ok(http.post(f"{base}/export", json={"draft": False, "formats": ["pdf"]}))
    wait()
    exports = ok(http.get(f"{base}/exports"))["exports"]
    assert len(exports) == 1 and exports[0]["up_to_date"] is True
    return book_id, ok(http.get(f"{base}/plan"))["plan"], moved, exports[0]


def test_test_mode_makes_a_two_page_comic_whose_pdf_has_the_reading_order_and_the_polish_dialogue(tmp_path, monkeypatch):
    from bookcreator import context as context_module
    from bookcreator.context import default_context

    monkeypatch.setenv(context_module.FAKE_PROVIDERS_ENV, "1")
    ctx = default_context(tmp_path / "config")
    ctx.prefs = ctx.prefs.model_copy(update={"books_dir": str(tmp_path / "books"), "cache_dir": str(tmp_path / "cache")})
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    try:
        with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as http:
            http.headers.update({"X-BookCreator-Token": TOKEN})

            def wait():
                for book in list(ctx.open_books.values()):
                    assert book.queue.wait_idle(60)

            book_id, plan, moved, export = drive_comic(http, wait)
            first = plan["pages"][0]["panels"][0]
            assert [p["template"] for p in plan["pages"]] == ["comic_2", "comic_2"]
            assert (first["bubbles"][0]["x"], first["bubbles"][0]["y"]) == (0.3, 0.55)  # the drag was kept
            assert len(first["bubbles"]) == 2  # the text edit made two lines, which kept two bubbles
            root = ctx.open_books[book_id].store.root
            pdf = PdfReader(str(root / export["files"]["pdf"]))
            assert len(pdf.pages) == 4  # cover, title page, two comic pages
            text = pdf.pages[2].extract_text()
            wanted = ["Zażółć gęślą jaźń.", "Cześć, Zo!", "Łódź, żółw i ąę!", "This is page 2 of the test story."]
            assert all(w in text for w in wanted), text
            assert [text.index(w) for w in wanted] == sorted(text.index(w) for w in wanted)
            second = pdf.pages[3].extract_text()
            assert second.index("page 3") < second.index("page 4")
    finally:
        ctx.shutdown()


# --------------------------------------------------- bubbles follow the lines (fix round 1)


def test_reconcile_keeps_what_exists_adds_what_is_missing_and_keeps_ids_unique():
    from bookcreator.story.planner import reconcile_bubbles

    lines = [Line(speaker="max", text=str(i)) for i in range(3)]
    kept = [
        Bubble(id="bubble-3", line_index=0, x=0.2, y=0.6, w=0.3, h=0.2, tail_x=0.1, tail_y=0.1),  # an id the defaults would use
        Bubble(id="b", line_index=5, x=0.2, y=0.2, w=0.3, h=0.2, tail_x=0.1, tail_y=0.1),  # its line is gone
    ]
    out = reconcile_bubbles("p", kept, lines, caption=True)
    assert [b.line_index for b in out] == [0, 1, 2]
    assert (out[0].x, out[0].y, out[0].id) == (0.2, 0.6, "bubble-3")
    assert len({b.id for b in out}) == 3
    for b in out:
        assert b.x + b.w <= 1 + 1e-9 and b.y + b.h <= 1 + 1e-9
    assert reconcile_bubbles("p", out, lines, caption=True) == out  # nothing to do the second time
    assert reconcile_bubbles("p", out, lines[:1], caption=True) == out[:1]


def test_default_bubbles_put_the_first_speaker_on_the_right_when_the_book_reads_right_to_left():
    lines = [Line(speaker="max", text="a"), Line(speaker="rosa", text="b"), Line(speaker="max", text="c")]
    ltr = default_bubbles("p", lines)
    rtl = default_bubbles("p", lines, rtl=True)
    assert ltr[0].x < ltr[1].x and rtl[0].x > rtl[1].x
    assert [b.x for b in rtl] == [ltr[1].x, ltr[0].x, ltr[1].x]
    assert [b.y for b in rtl] == [b.y for b in ltr]


def test_a_rtl_book_makes_right_to_left_defaults_for_new_lines_and_for_a_line_without_a_bubble(tmp_path):
    from types import SimpleNamespace

    from bookcreator.services.plan import follow_story

    with BookStore.create(tmp_path / "rtl2", make_spec("rtl")) as rtl:
        rtl.save_revision("story", shared_story())
        plan = comic_plan([("", [])])
        plan.pages[0].panels[0].beat_ids = ["b1"]
        synced = follow_story(SimpleNamespace(store=rtl), plan)
        bubbles = synced.pages[0].panels[0].bubbles
        assert [b.line_index for b in bubbles] == [0] and bubbles[0].x > 0.5
        lines = [Line(speaker="max", text="jeden"), Line(speaker="rosa", text="dwa")]
        panel = Panel(id="panel-1-1", beat_ids=[], illustration_id="ill-1-1", lines=lines, bubbles=[])
        seed(rtl, comic_plan([panel]))
        html = render_html(rtl, "print")
        xs = [float(t["x"]) for t in tags(html, r'<rect class="bubble-body"[^>]*>')]
        assert xs[0] > xs[1]  # the first speaker's bubble is the right-hand one


def test_new_lines_of_a_story_edit_get_bubbles_shaped_for_their_panel(store):
    from types import SimpleNamespace

    from bookcreator.services.plan import follow_story
    from bookcreator.story.capacity import panel_shape

    story = shared_story()
    story.beats[0].lines = conversation(6)
    store.save_revision("story", story)
    plan = comic_plan([("", []), ("", [])])
    plan.pages[0].panels[0].beat_ids, plan.pages[0].panels[1].beat_ids = ["b1"], ["b2"]
    synced = follow_story(SimpleNamespace(store=store), plan)
    panel = synced.pages[0].panels[0]
    assert panel.bubbles == default_bubbles(panel.id, panel.lines, caption=True, aspect=panel_shape(store.spec, "comic_2", 0))
    assert_laid_out(panel.bubbles, COMIC_CAPTION_BAND)


# ---------------------------------------------------- text stays inside the safe margin


def text_rects(spec, template, side, bubbles_per_panel, caption):
    """The rectangles of every caption text and bubble text of a default page, in mm on the page."""
    from bookcreator.render.bubbles import body_of, text_box
    from bookcreator.render.geometry import COMIC_CAPTION_PAD_MM, comic_caption

    box = page_box(spec)
    out = []
    for slot in template_slots(template, box, side, spec):
        aspect = slot.w_mm / slot.h_mm
        if caption:
            c = comic_caption(slot, box)
            out.append((c.x_mm + COMIC_CAPTION_PAD_MM, c.y_mm + COMIC_CAPTION_PAD_MM, c.w_mm - 2 * COMIC_CAPTION_PAD_MM, c.h_mm - 2 * COMIC_CAPTION_PAD_MM))
        lines = [Line(speaker="max", text="x")] * bubbles_per_panel
        for b in default_bubbles("p", lines, caption=caption, rtl=spec.format.comic.reading == "rtl", aspect=aspect):
            t = text_box(body_of(b, slot.w_mm, slot.h_mm))
            out.append((slot.x_mm + t.x, slot.y_mm + t.y, t.w, t.h))
    return box, out


@pytest.mark.parametrize("reading", ["ltr", "rtl"])
@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("template", ["comic_1", "comic_2", "comic_3", "comic_4"])
def test_default_captions_and_bubbles_have_their_text_inside_the_safe_margin(template, side, reading):
    spec = make_spec(reading)
    for caption, count in ((True, 6), (False, 6), (True, 12), (False, 12)):  # 12: more than a panel holds
        box, rects = text_rects(spec, template, side, count, caption)
        for x, y, w, h in rects:
            assert x >= box.safe_mm - 1e-6 and y >= box.safe_mm - 1e-6, (x, y)
            assert x + w <= box.trim_w_mm - box.safe_mm + 1e-6 and y + h <= box.trim_h_mm - box.safe_mm + 1e-6


def test_the_pictures_of_a_comic_may_still_reach_toward_the_edge(store):
    box = page_box(store.spec)
    slots = template_slots("comic_1", box, "left", store.spec)
    assert slots[0].x_mm < box.safe_mm  # the frame is outside the safe margin; only the text is kept in


def test_a_bubble_dragged_to_the_edge_is_reported_because_its_text_leaves_the_safe_margin(store):
    panel = comic_plan([("", ["a", "b"])]).pages[0].panels[0]
    panel.bubbles = [
        Bubble(id="bubble-1", line_index=0, x=0.0, y=0.5, w=0.4, h=0.2, tail_x=0.5, tail_y=0.9),  # at the edge
        Bubble(id="bubble-2", line_index=1, x=0.1, y=0.2, w=0.4, h=0.2, tail_x=0.5, tail_y=0.9),  # well inside
    ]
    seed(store, comic_plan([panel]))
    found = [i for i in check_book(store) if i["code"] == "bubble_outside_safe"]
    assert [i["bubble_id"] for i in found] == ["bubble-1"]
    assert found[0]["severity"] == "warning" and found[0]["target"] == "page/page-1" and found[0]["step"] == "layout"


def test_an_unusable_gutter_is_refused_by_the_model_and_by_the_geometry(store):
    from pydantic import ValidationError

    from bookcreator.core.models import ComicSettings

    for bad in (-1, 80):
        with pytest.raises(ValidationError):
            ComicSettings(gutter_mm=bad)
    spec = make_spec(gutter=30)  # fine for the model, too large for a small page
    spec.format.page_sizes = {"A4": (60, 60)}
    with pytest.raises(BookError, match="gutter"):
        template_slots("comic_4", page_box(spec), "right", spec)
    with BookStore.create(store.root.parent / "narrow", spec) as narrow:
        seed(narrow, comic_plan([("", ["a"]), ("", []), ("", []), ("", [])]), choose=False)
        found = [i for i in check_book(narrow, draft=True) if i["code"] == "layout_failed"]
        assert len(found) == 1 and "gutter" in found[0]["message"]  # reported, not a crash


def test_ids_in_the_svg_are_escaped():
    from bookcreator.render.bubbles import panel_svg

    evil = Bubble.model_construct(id='a"><script>x', line_index=0, x=0.1, y=0.1, w=0.3, h=0.2, tail_x=0.8, tail_y=0.9)
    svg = panel_svg([evil], 'p"><b>', 100, 100, "left:0mm")
    assert "<script>" not in svg and "<b>" not in svg and "&lt;script&gt;" in svg
