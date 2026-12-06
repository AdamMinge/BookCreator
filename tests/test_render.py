"""Picture-book rendering: geometry, HTML, text fitting, checks, export, and their routes."""

import io
import json
import logging
import os
import re
import socketserver
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fontTools.ttLib import TTFont
from PIL import Image
from pypdf import PdfReader

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    BookSpec,
    CastMember,
    Character,
    Crop,
    GenerationSettings,
    Illustration,
    Line,
    Page,
    PagePlan,
    Panel,
    StoryInputs,
    Target,
)
from bookcreator.core.staleness import accept_stale, illustration_fingerprint
from bookcreator.core.store import BookError, BookStore
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.render import fit as fit_module
from bookcreator.render.checks import check_book
from bookcreator.render.export import ExportRefused, export_book, export_fingerprint, list_exports
from bookcreator.render.fetch import FONT_DIR, Refused, RenderFetcher, render_document
from bookcreator.render.fit import fit_text
from bookcreator.render.geometry import page_box, sheets, template_slots
from bookcreator.render.html import render_html
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
POLISH = "Zażółć gęślą jaźń"
MM = 72 / 25.4


def words(n: int) -> str:
    return " ".join(["słowo"] * n)


def make_spec(fmt_id="square-picture-book", **front) -> BookSpec:
    formats = {f.id: f for f in list_formats(Path("/nonexistent"))}
    fmt = formats[fmt_id].model_copy(deep=True)
    for key, value in front.items():
        setattr(fmt.front_matter, key, value)
    return BookSpec(
        id="my-book",
        title="Wielka Księga",
        language="pl",
        page_size=fmt.default_page_size,
        dedication="Dla Zosi",
        end_text="Koniec",
        story=StoryInputs(premise="A day out"),
        characters=[Character(id="max", name="Max"), Character(id="rosa", name="Rosa")],
        style=list_styles(Path("/nonexistent"))[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="m", local_engine="e"
        ),
    )


def png(size=(2400, 2400), color="#3a7") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def pick(store, illustration_id, size=(2400, 2400), color="#3a7") -> str:
    """Add a candidate made from the current inputs of the illustration, and choose it."""
    staged = store.root / f"staged-{illustration_id}.png"
    staged.write_bytes(png(size, color))
    target = Target(kind="illustration", id=illustration_id)
    candidate = store.add_candidate(
        target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)}
    )
    staged.unlink()
    store.select(target.key, candidate.id)
    return candidate.id


def make_plan(
    count=12, narration=None, templates=None, lines=None, covers=True, back=False
) -> PagePlan:
    pages, scenes = [], []
    for n in range(1, count + 1):
        template = (templates or {}).get(n, "image_above_text")
        pages.append(
            Page(
                id=f"page-{n}",
                template=template,
                panels=[
                    Panel(
                        id=f"panel-{n}-1",
                        beat_ids=[f"b{n}"],
                        illustration_id=f"ill-{n}",
                        narration=(narration or {}).get(n, f"Max went up the hill {n}."),
                        lines=(lines or {}).get(n, []),
                    )
                ],
            )
        )
        scenes.append(
            Illustration(
                id=f"ill-{n}",
                description=f"Scene {n}",
                cast=[CastMember(character_id="max", outfit="everyday")],
                aspect_ratio=1.0,
            )
        )
    extra = []
    if covers:
        extra.append(Illustration(id="cover", kind="cover", description="Cover", aspect_ratio=1.0))
    if back:
        extra.append(Illustration(id="back-cover", kind="back_cover", description="Back", aspect_ratio=1.0))
    return PagePlan(pages=pages, illustrations=[*scenes, *extra])


SMALL = (300, 300)  # for tests that only count pages: encoding big pictures is slow


def seed(store, plan=None, choose=True, size=(2400, 2400), **plan_args):
    plan = plan or make_plan(**plan_args)
    store.save_revision("plan", plan)
    if choose:
        for illustration in plan.illustrations:
            pick(store, illustration.id, size=size)
    return plan


@pytest.fixture
def store(tmp_path):
    s = BookStore.create(tmp_path / "book", make_spec())
    yield s
    s.close()


def pdf_of(path) -> PdfReader:
    return PdfReader(str(path))


def exported_pdf(store, **kw) -> PdfReader:
    result = export_book(store, formats={"pdf"}, **kw)
    return pdf_of(result.pdf)


def codes(issues):
    return [i["code"] for i in issues]


def real(issues):
    """The issues without the resolution warnings that the small test pictures cause."""
    return [i for i in issues if i["code"] != "low_resolution"]


# ------------------------------------------------------------------ fonts and geometry


@pytest.mark.parametrize("path", sorted(FONT_DIR.glob("*.ttf")), ids=lambda p: p.name)
def test_bundled_fonts_cover_polish(path):
    cmap = TTFont(path).getBestCmap()
    assert [c for c in POLISH + "ĄĆĘŁŃÓŚŹŻ" if c != " " and ord(c) not in cmap] == []
    assert any((FONT_DIR / f"OFL-{n}.txt").exists() for n in ("NotoSerif", "NotoSans", "ComicNeue"))


def test_geometry_slots_stay_in_the_safe_margin_and_images_reach_the_bleed(store):
    box = page_box(store.spec)
    assert (box.trim_w_mm, box.bleed_mm, box.safe_mm) == (210, 3, 10)
    for template in ("image_above_text", "image_beside_text", "full_page_caption", "spread"):
        for side in ("left", "right"):
            for slot in template_slots(template, box, side, store.spec, text_side=side):
                if slot.kind == "image":
                    assert slot.x_mm == -3 and slot.y_mm == -3  # into the bleed
                else:
                    assert slot.x_mm >= 10 - 1e-9 and slot.y_mm >= 10 - 1e-9
                    assert slot.x_mm + slot.w_mm <= 210 - 10 + 1e-9
                    assert slot.y_mm + slot.h_mm <= 210 - 10 + 1e-9
    left = template_slots("image_above_text", box, "left", store.spec)[1]
    right = template_slots("image_above_text", box, "right", store.spec)[1]
    assert right.x_mm == left.x_mm + 5  # the extra inner margin is on the spine side
    assert left.x_mm + left.w_mm == right.x_mm + right.w_mm - 5


def test_sequence_alternates_sides_and_spreads_take_two(store):
    plan = make_plan(3, templates={2: "spread"})
    pages = sheets(store.spec, plan)
    assert [(s.kind, s.page_id, s.half) for s in pages] == [
        ("cover", "cover", None),
        ("title", "title-page", None),
        ("content", "page-1", None),
        ("content", "page-2", "left"),
        ("content", "page-2", "right"),
        ("content", "page-3", None),
    ]
    assert [s.number for s in pages] == [1, 2, 3, 4, 5, 6]
    assert [s.side for s in pages[1:]] == ["right", "left", "right", "left", "right"]


# ------------------------------------------------------------------------ the PDF


def test_picture_book_page_sequence_and_size(store):
    seed(store, count=12, size=SMALL)
    reader = exported_pdf(store)
    assert len(reader.pages) == 14  # cover, title page, 12 pages
    box = reader.pages[0].mediabox
    assert float(box.width) == pytest.approx(216 * MM, abs=0.5)
    assert float(box.height) == pytest.approx(216 * MM, abs=0.5)
    trim = reader.pages[0].trimbox
    assert float(trim.width) == pytest.approx(210 * MM, abs=0.5)


def test_front_and_back_matter_follow_the_format(tmp_path):
    spec = make_spec(dedication=True, end_page=True, back_cover=True)
    with BookStore.create(tmp_path / "b", spec) as s:
        seed(s, count=2, back=True, size=SMALL)
        text = [p.extract_text() for p in exported_pdf(s).pages]
    assert len(text) == 7  # cover, title, dedication, 2 content, end, back
    assert "Dla Zosi" in text[2] and "Koniec" in text[5]


def test_spread_consumes_two_pages(store):
    seed(store, count=3, templates={2: "spread"}, size=SMALL)
    reader = exported_pdf(store)
    assert len(reader.pages) == 2 + 4
    html = render_html(store, "print")
    assert html.count('data-page-id="page-2"') >= 2
    # one picture over both halves: each page shows its half of the same spread-wide image
    assert html.count('class="pic spread"') == 2


def test_spread_on_the_last_page(tmp_path):
    spec = make_spec(back_cover=False)
    with BookStore.create(tmp_path / "b", spec) as s:
        seed(s, count=2, templates={2: "spread"}, size=SMALL)
        assert len(exported_pdf(s).pages) == 2 + 1 + 2


def test_unicode_text_extractable(store):
    seed(store, count=2, narration={1: POLISH}, size=SMALL)
    reader = exported_pdf(store)
    assert POLISH in reader.pages[2].extract_text()
    assert "Wielka Księga" in reader.pages[0].extract_text()


def test_html_escapes_markup(store):
    seed(store, count=1, narration={1: "<b>&"})
    html = render_html(store, "print")
    assert "&lt;b&gt;&amp;" in html
    assert "<b>" not in html


def test_dialogue_shows_the_speakers_name(store):
    seed(store, count=1, lines={1: [Line(speaker="rosa", text="Hej <i>Max</i>!")]})
    html = render_html(store, "print")
    assert "Rosa:" in html and "Hej &lt;i&gt;Max&lt;/i&gt;!" in html


def normalized(html: str) -> str:
    return re.sub(r'src="[^"]*"', 'src="IMG"', html)


def test_preview_equals_print_modulo_image_urls(store):
    seed(store, count=3, templates={2: "spread"}, narration={1: POLISH})
    preview = render_html(store, "preview")
    print_ = render_html(store, "print")
    assert preview != print_
    assert "/api/books/my-book/files/images/" in preview and "file://" in print_
    assert normalized(preview) == normalized(print_)
    sizes = {"text:panel-1-1": 12.5}
    assert normalized(render_html(store, "preview", font_sizes=sizes)) == normalized(
        render_html(store, "print", font_sizes=sizes)
    )


def test_crop_becomes_object_position_and_scale(store):
    plan = seed(store, count=1)
    plan.pages[0].panels[0].crop = Crop(focus_x=0.25, focus_y=0.75, zoom=2)
    store.save_revision("plan", plan)
    html = render_html(store, "print")
    assert "object-position:25% 75%" in html and "transform:scale(2)" in html
    assert "transform-origin:25% 75%" in html


def test_the_placeholder_uses_a_bundled_font(store):
    seed(store, count=1, choose=False, size=SMALL)
    html = render_html(store, "print", draft=True)
    rule = re.search(r"\.placeholder\{[^}]*\}", html).group(0)
    assert 'font-family:"BookSans"' in rule
    declared = set(re.findall(r'@font-face\{font-family:"(\w+)"', html))
    used = set(re.findall(r'font-family:"(\w+)"', html.split("</style>")[0].split("@page")[1]))
    assert used <= declared


def test_pages_option_renders_only_those_pages(store):
    seed(store, count=3)
    html = render_html(store, "preview", pages=[3])
    assert html.count('<section class="page"') == 1 and 'data-number="3"' in html


# ---------------------------------------------------------------- fitting and overflow


def test_text_shrinks_before_overflow(store):
    seed(store, count=1, narration={1: words(150)})
    sizes, issues = fit_text(store, lambda s: render_html(store, "print", font_sizes=s))
    typo = store.spec.format.typography
    size = sizes["text:panel-1-1"]
    assert typo.min_pt <= size < typo.body_pt
    assert (size * 2) % 1 == 0  # half-point steps
    assert issues == []
    assert "text_overflow" not in codes(check_book(store))


def test_text_that_fits_keeps_the_body_size(store):
    seed(store, count=1)
    sizes, issues = fit_text(store, lambda s: render_html(store, "print", font_sizes=s))
    assert sizes["text:panel-1-1"] == store.spec.format.typography.body_pt and issues == []


def test_overflowing_text_is_reported_and_export_refuses(store):
    seed(store, count=2, narration={2: words(2000)}, size=SMALL)
    issues = [i for i in check_book(store) if i["code"] == "text_overflow"]
    assert [(i["severity"], i["page_id"]) for i in issues] == [("error", "page-2")]
    assert issues[0]["block_id"] == "text:panel-2-1" and issues[0]["step"] == "layout"
    with pytest.raises(ExportRefused) as refused:
        export_book(store)
    assert "text_overflow" in codes(refused.value.issues)
    assert not (store.root / "exports").exists() or not list((store.root / "exports").iterdir())


def test_overflow_at_minimum_size_is_reported_and_only_a_draft_exports_it(store):
    seed(store, count=1, narration={1: words(2000)}, size=SMALL)
    sizes, issues = fit_text(store, lambda s: render_html(store, "print", font_sizes=s))
    assert sizes["text:panel-1-1"] == store.spec.format.typography.min_pt
    assert len(issues) == 1
    # a final export refuses it; a draft export is allowed, reports it, and its PDF cuts what
    # runs off the page (so the report is the only record of the lost text)
    with pytest.raises(ExportRefused):
        export_book(store, formats={"pdf"})
    result = export_book(store, draft=True, formats={"pdf"})
    assert "text_overflow" in codes(result.issues)
    in_pdf = pdf_of(result.pdf).pages[2].extract_text().count("słowo")
    assert 100 < in_pdf < 2000


def test_very_long_unbroken_word_is_reported_not_clipped(store):
    seed(store, count=1, narration={1: "x" * 4000})
    assert "text_overflow" in codes(check_book(store))


def test_empty_narration_has_no_text_block(store):
    seed(store, count=1, narration={1: ""}, size=SMALL)
    html = render_html(store, "print")
    assert "text:panel-1-1" not in html
    assert len(exported_pdf(store).pages) == 3


def test_rtl_and_emoji_text_does_not_crash(store):
    seed(store, count=1, narration={1: "שלום עולם مرحبا 😀🎉 Zażółć"}, size=SMALL)
    assert len(exported_pdf(store).pages) == 3


def test_bubble_blocks_are_warnings(store):
    seed(store, count=1)

    def builder(sizes):
        size = (sizes or {}).get("b1", 12)
        return (
            "<!DOCTYPE html><html><body style='margin:0'>"
            f'<div data-fit="b1" data-fit-kind="bubble" data-page-id="page-1" data-fit-max="12" '
            f'data-fit-min="11" style="position:absolute;width:20mm;height:8mm;font-size:{size}pt">'
            f"<div>{words(30)}</div></div></body></html>"
        )

    sizes, issues = fit_text(store, builder)
    assert sizes["b1"] == 11
    assert [(i["code"], i["severity"], i["block_id"]) for i in issues] == [("bubble_overflow", "warning", "b1")]


def test_fit_is_cached_by_document_content(store, monkeypatch):
    seed(store, count=1, narration={1: words(150)})
    builder = lambda s: render_html(store, "print", font_sizes=s)  # noqa: E731
    first = fit_text(store, builder)
    calls = []
    real = fit_module.render_document
    monkeypatch.setattr(fit_module, "render_document", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert fit_text(store, builder) == first and calls == []


# --------------------------------------------------------------------------- checks


def test_clean_book_has_no_issues(store):
    seed(store, count=3)
    assert check_book(store) == []


def test_issue_shape_and_unchosen_missing_images(store):
    plan = seed(store, count=3, choose=False)
    pick(store, "ill-1")
    store.state.selections.pop("illustration/ill-1")  # a version exists but none is chosen
    store.save_state()
    issues = {(i["code"], i["target"]): i for i in check_book(store)}
    assert issues[("unchosen_image", "illustration/ill-1")]["severity"] == "error"
    assert issues[("missing_image", "illustration/ill-2")]["page_id"] == "page-2"
    assert issues[("missing_image", "illustration/cover")]["message"].startswith("Cover")
    assert issues[("missing_image", "illustration/ill-2")]["message"].startswith("Page 2")
    for issue in issues.values():
        assert {"code", "severity", "message", "step", "target", "page_id"} <= issue.keys()
        assert issue["step"] == "illustrations"
    assert len(plan.pages) == 3


def test_draft_downgrades_missing_to_warnings(store):
    seed(store, count=2, choose=False)
    issues = check_book(store, draft=True)
    assert issues and {i["severity"] for i in issues} == {"warning"}


def test_stale_selection_blocks_final_but_draft_allowed(store):
    seed(store, count=2, size=SMALL)
    plan = store.load_revision("plan")
    plan.illustrations[0] = plan.illustrations[0].model_copy(update={"description": "Changed"})
    store.save_revision("plan", plan)
    stale = [i for i in check_book(store) if i["code"] == "stale_image"]
    assert [(i["severity"], i["target"]) for i in stale] == [("error", "illustration/ill-1")]
    with pytest.raises(ExportRefused):
        export_book(store)
    assert [i["severity"] for i in check_book(store, draft=True) if i["code"] == "stale_image"] == ["warning"]
    result = export_book(store, draft=True, formats={"pdf"})
    assert result.pdf.exists() and result.dir.name.endswith("-draft")


def test_accepted_stale_does_not_block(store):
    seed(store, count=2)
    plan = store.load_revision("plan")
    plan.illustrations[0] = plan.illustrations[0].model_copy(update={"description": "Changed"})
    store.save_revision("plan", plan)
    accept_stale(store, "illustration/ill-1")
    issues = check_book(store)
    assert [(i["code"], i["severity"]) for i in issues] == [("accepted_image", "info")]
    result = export_book(store, formats={"pdf"})  # not refused
    assert result.pdf.exists() and codes(result.issues) == ["accepted_image"]


def test_a_missing_picture_file_is_a_missing_image(store):
    seed(store, count=1)
    store.path(store.selected("illustration/ill-1").path).unlink()
    assert "missing_image" in codes(check_book(store))


def test_low_resolution_warning_reports_dpi(store):
    plan = seed(store, count=1, choose=False)
    for illustration in plan.illustrations:
        pick(store, illustration.id, size=(600, 600) if illustration.id == "ill-1" else (2400, 2400))
    issues = check_book(store)
    low = [i for i in issues if i["code"] == "low_resolution"]
    assert len(low) == 1 and low[0]["severity"] == "warning" and low[0]["page_id"] == "page-1"
    assert low[0]["source_px"] == [600, 600]
    assert 55 < low[0]["effective_dpi"] < 75  # 600 px over 21 cm is about 72 dpi
    assert low[0]["target_dpi"] == 300
    assert f"{low[0]['effective_dpi']:.0f} dpi" in low[0]["message"]
    result = export_book(store, formats={"pdf"})  # a warning does not block
    assert result.pdf.exists()


def test_zoom_lowers_the_effective_dpi(store):
    plan = seed(store, count=1, choose=False)
    plan.pages[0].panels[0].crop = Crop(zoom=2)
    store.save_revision("plan", plan)
    for illustration in plan.illustrations:
        pick(store, illustration.id, size=(2400, 2400))
    low = [i for i in check_book(store) if i["code"] == "low_resolution"]
    assert len(low) == 1 and low[0]["effective_dpi"] < 225


def test_a_book_with_no_covers(store):
    seed(store, count=1, covers=False)
    issues = check_book(store)
    assert [(i["code"], i["target"]) for i in issues] == [("missing_image", "illustration/cover")]
    assert issues[0]["step"] == "pages"
    html = render_html(store, "print", draft=True)
    assert "Cover: not planned" in html
    assert export_book(store, draft=True, formats={"pdf"}).pdf.exists()


def test_missing_selected_image_in_draft_mode_is_a_placeholder(store):
    seed(store, count=2, choose=False, size=SMALL)
    pick(store, "ill-1", size=SMALL)
    pick(store, "cover", size=SMALL)
    with pytest.raises(BookError, match="Page 2"):
        render_html(store, "print")
    html = render_html(store, "print", draft=True)
    assert "Page 2: no picture yet" in html
    assert len(exported_pdf(store, draft=True).pages) == 4


def test_a_spread_that_starts_on_a_right_hand_page_is_a_warning(store):
    # cover, title page (right), page-1 (left): the spread would start on a right-hand page
    seed(store, count=3, templates={2: "spread"}, size=SMALL)
    found = [i for i in check_book(store) if i["code"] == "spread_alignment"]
    assert [(i["severity"], i["page_id"], i["step"]) for i in found] == [("warning", "page-2", "layout")]
    seed(store, count=3, templates={1: "spread"}, size=SMALL)  # starts on the left: facing
    assert "spread_alignment" not in codes(check_book(store))


def test_enabled_front_matter_without_text_is_a_warning(tmp_path):
    spec = make_spec(dedication=True)
    spec = spec.model_copy(update={"dedication": ""})
    with BookStore.create(tmp_path / "b", spec) as s:
        seed(s, count=1)
        issue = [i for i in check_book(s) if i["code"] == "empty_front_matter"]
        assert len(issue) == 1 and issue[0]["severity"] == "warning" and issue[0]["step"] == "settings"


def test_glyphs_the_font_lacks_are_a_warning(store):
    seed(store, count=1, narration={1: "Hello 漢字"}, size=SMALL)
    found = [i for i in check_book(store) if i["code"] == "missing_glyph"]
    assert len(found) == 1 and found[0]["severity"] == "warning" and found[0]["characters"] == ["漢", "字"]
    seed(store, count=1, narration={1: POLISH}, size=SMALL)
    assert "missing_glyph" not in codes(check_book(store))


def test_no_plan_is_one_clear_issue(store):
    assert [(i["code"], i["step"]) for i in check_book(store)] == [("no_plan", "pages")]
    with pytest.raises(BookError):
        render_html(store, "print")


def test_a_page_the_renderer_cannot_draw_is_one_error(store):
    # comic pages are drawn now (see test_comics.py); a template that wants two panels, given one, is not
    plan = seed(store, count=1, size=SMALL)
    plan.pages[0].template = "comic_2"
    store.save_revision("plan", plan)
    found = [i for i in check_book(store) if i["code"] == "layout_failed"]
    assert len(found) == 1 and found[0]["severity"] == "error" and "comic_2" in found[0]["message"]


def test_rendering_logs_no_warnings(store, caplog):
    seed(store, count=3, templates={2: "spread"}, lines={1: [Line(speaker="max", text="Hej!")]}, size=SMALL)
    with caplog.at_level(logging.INFO):
        check_book(store)
        export_book(store, formats={"pdf", "html"})
    noisy = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert noisy == []


# -------------------------------------------------------------- what WeasyPrint may load


class _Counter(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self):
        type(self).hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.end_headers()
        self.wfile.write(png((4, 4)))

    def log_message(self, *args):
        pass


def test_fetcher_allows_only_book_pictures_and_fonts(store, tmp_path):
    seed(store, count=1)
    rel = store.selected("illustration/ill-1").path
    fetcher = RenderFetcher(store)
    allowed = [
        (store.path(rel).as_uri(), "image/png"),
        (f"http://bookcreator.invalid/api/books/my-book/files/{rel}", "image/png"),
        (f"http://bookcreator.invalid/api/books/my-book/files/{rel}?w=256", "image/png"),
        ("http://bookcreator.invalid/api/fonts/NotoSerif-Regular.ttf", "font/ttf"),
        ((FONT_DIR / "ComicNeue-Bold.ttf").as_uri(), "font/ttf"),
    ]
    for url, media in allowed:
        assert fetcher.resolve(url)[1] == media, url
    outside = tmp_path / "outside.png"
    outside.write_bytes(png((2, 2)))
    (store.root / "images" / "link.png").symlink_to(outside)
    refused = [
        "http://example.com/x.png",
        "https://example.com/x.png",
        "http://127.0.0.1:1/x.png",
        "ftp://example.com/x.png",
        "data:image/png;base64,AAAA",
        "file:///etc/passwd",
        outside.as_uri(),
        (FONT_DIR / "README.md").as_uri(),
        (store.root / "book.yaml").as_uri(),
        (store.root / "state.json").as_uri(),
        "file://otherhost/etc/passwd",
        "http://bookcreator.invalid/api/books/other-book/files/" + rel,
        "http://bookcreator.invalid/api/books/my-book/files/book.yaml",
        "http://bookcreator.invalid/api/books/my-book/files/../book.yaml",
        "http://bookcreator.invalid/api/books/my-book/files/images/link.png",
        "http://bookcreator.invalid/api/fonts/../fonts/NotoSerif-Regular.ttf",
        "http://bookcreator.invalid/api/fonts/missing.ttf",
        "http://bookcreator.invalid/etc/passwd",
        "http://other.invalid/api/fonts/NotoSerif-Regular.ttf",
    ]
    for url in refused:
        with pytest.raises(Refused):
            fetcher.resolve(url)
        with pytest.raises(Refused):
            fetcher(url)


def test_a_raw_document_cannot_reach_the_network_or_the_disk(store, tmp_path, caplog):
    seed(store, count=1)
    _Counter.hits = []
    with socketserver.TCPServer(("127.0.0.1", 0), _Counter) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        secret = tmp_path / "secret.png"
        secret.write_bytes(png((2, 2)))
        html = (
            f'<html><body><img src="http://127.0.0.1:{port}/a.png"><img src="{secret.as_uri()}">'
            '<img src="file:///etc/passwd"><div style="background:url(http://127.0.0.1:%d/b.png)">x</div>'
            "</body></html>" % port
        )
        with caplog.at_level(logging.WARNING):
            document = render_document(html, store)
        server.shutdown()
    assert document.pages and _Counter.hits == []
    assert any("Failed to load" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------- export


def pictures_in(reader) -> list[tuple[int, int]]:
    """The size of every picture embedded in the PDF (WeasyPrint shares one resource list)."""
    return sorted({(img.image.width, img.image.height) for page in reader.pages for img in page.images})


def test_a_book_in_a_folder_with_percent_and_space_keeps_its_pictures(tmp_path):
    folder = tmp_path / "Books 50%41" / "my book 100%"
    with BookStore.create(folder, make_spec()) as s:
        seed(s, count=2, size=SMALL)
        result = export_book(s, formats={"pdf"})  # a final export
        counts = pictures_in(pdf_of(result.pdf))
    assert counts == [(300, 300)]  # the cover and the two pages, all there
    assert len(pdf_of(result.pdf).pages[0].images) == 3


def test_the_fetcher_records_what_it_refuses_and_what_fails(store):
    seed(store, count=1, size=SMALL)
    rel = store.selected("illustration/ill-1").path
    fetcher = RenderFetcher(store)
    for url in ("http://example.com/x.png", store.path(rel).as_uri()):
        try:
            fetcher(url).close()
        except Refused:
            pass
    assert [f["url"] for f in fetcher.failures] == ["http://example.com/x.png"]
    store.path(rel).unlink()  # gone after the check
    with pytest.raises(Refused):
        fetcher(store.path(rel).as_uri())
    assert len(fetcher.failures) == 2


def lose_a_picture_after_the_checks(monkeypatch, store, rel):
    """The picture vanishes between the checks and the PDF (the checks cannot see it)."""
    import bookcreator.render.export as export_module

    real_build = export_module.build_html

    def build(*args, **kwargs):
        built = real_build(*args, **kwargs)
        store.path(rel).unlink()
        return built

    monkeypatch.setattr(export_module, "build_html", build)


def test_a_picture_the_pdf_cannot_load_fails_a_final_export(store, monkeypatch):
    seed(store, count=2, size=SMALL)
    rel = store.selected("illustration/ill-1").path
    lose_a_picture_after_the_checks(monkeypatch, store, rel)
    with pytest.raises(BookError) as failed:
        export_book(store, formats={"pdf"})
    assert rel in str(failed.value)
    assert not [p for p in (store.root / "exports").iterdir()]  # nothing published, no leftovers


def test_a_picture_the_pdf_cannot_load_is_an_issue_in_a_draft(store, monkeypatch):
    seed(store, count=2, size=SMALL)
    rel = store.selected("illustration/ill-1").path
    lose_a_picture_after_the_checks(monkeypatch, store, rel)
    result = export_book(store, draft=True, formats={"pdf"})
    lost = [i for i in result.issues if i["code"] == "picture_not_loaded"]
    assert len(lost) == 1 and lost[0]["severity"] == "error" and rel in lost[0]["message"]
    info = json.loads((result.dir / "export.json").read_text(encoding="utf-8"))
    assert "picture_not_loaded" in codes(info["issues"])


def test_export_writes_pdf_html_and_result_json(store):
    seed(store, count=2, narration={1: POLISH}, size=SMALL)
    result = export_book(store)
    assert result.dir.parent == store.root / "exports" and not result.dir.name.endswith("-draft")
    assert result.pdf.name == "book.pdf" and result.html.name == "book.html"
    info = json.loads((result.dir / "export.json").read_text(encoding="utf-8"))
    assert info["export_fingerprint"] == export_fingerprint(store) and info["draft"] is False
    assert info["files"] == {"pdf": "book.pdf", "html": "book.html"}
    html = result.html.read_text(encoding="utf-8")
    assert POLISH in html and "file://" not in html and "/api/" not in html
    for src in re.findall(r'src="([^"]+)"', html):
        assert (result.dir / src).is_file()
    assert (result.dir / "assets/fonts/NotoSerif-Regular.ttf").is_file()
    assert [p.name for p in (store.root / "exports").iterdir()] == [result.dir.name]


def test_export_only_the_requested_formats(store):
    seed(store, count=1, size=SMALL)
    result = export_book(store, formats={"html"})
    assert result.pdf is None and result.html.exists() and not (result.dir / "book.pdf").exists()


def test_export_fingerprint_follows_pictures_plan_typography_and_crops(store):
    plan = seed(store, count=2)
    base = export_fingerprint(store)
    assert export_fingerprint(store) == base
    pick(store, "ill-1", color="#a33")  # another picture, same size
    after_picture = export_fingerprint(store)
    assert after_picture != base
    plan = store.load_revision("plan")
    plan.pages[0].panels[0].crop = Crop(zoom=1.5)
    store.save_revision("plan", plan)
    after_crop = export_fingerprint(store)
    assert after_crop != after_picture
    spec = store.spec.model_copy(deep=True)
    spec.format.typography.body_pt = 14
    store.save_spec(spec)
    assert export_fingerprint(store) != after_crop


def test_renaming_a_character_changes_the_export_fingerprint(store):
    seed(store, count=1, lines={1: [Line(speaker="rosa", text="Hej!")]}, size=SMALL)
    export_book(store, formats={"html"})
    assert list_exports(store)[0]["up_to_date"] is True
    spec = store.spec.model_copy(deep=True)
    spec.characters[1].name = "Różyczka"
    store.save_spec(spec)
    assert "Różyczka:" in render_html(store, "print")
    assert list_exports(store)[0]["up_to_date"] is False


def test_export_fingerprint_uses_candidate_content_hashes(store):
    seed(store, count=1)
    selected = store.selected("illustration/ill-1")
    other = tmp = store.root / "same.png"
    other.write_bytes(png())
    twin = store.add_candidate(Target(kind="illustration", id="ill-1"), tmp, {"fingerprint": "x"})
    assert twin.fingerprint == selected.fingerprint and twin.id != selected.id
    before = export_fingerprint(store)
    store.select("illustration/ill-1", twin.id)
    assert export_fingerprint(store) == before  # same bytes, same export


def test_failed_export_keeps_previous_export(store, monkeypatch):
    seed(store, count=2, size=SMALL)
    first = export_book(store, formats={"pdf"})
    import bookcreator.render.export as export_module

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(export_module, "write_pdf", boom)
    with pytest.raises(RuntimeError):
        export_book(store, formats={"pdf"})
    names = [p.name for p in (store.root / "exports").iterdir()]
    assert names == [first.dir.name]
    assert first.pdf.exists() and len(pdf_of(first.pdf).pages) == 4


def test_a_cancelled_export_leaves_nothing_and_earlier_ones_stay(store):
    from bookcreator.render.export import prepare_export

    seed(store, count=1, size=SMALL)
    first = export_book(store, formats={"pdf"})
    prepared = prepare_export(store, formats={"pdf"})
    assert [p.name for p in (store.root / "exports").iterdir() if p.name.startswith(".")]
    prepared.discard()
    assert [p.name for p in (store.root / "exports").iterdir()] == [first.dir.name]
    abandoned = prepare_export(store, formats={"pdf"})  # never committed or discarded
    again = export_book(store, formats={"pdf"})  # the next export clears what was left behind
    assert abandoned.temp is not None and not abandoned.temp.exists()
    assert sorted(p.name for p in (store.root / "exports").iterdir()) == sorted([first.dir.name, again.dir.name])


def test_cancelling_the_export_job_publishes_nothing(client, api_book, monkeypatch):
    book_id, book = api_book
    import bookcreator.services.export as service

    started, proceed = threading.Event(), threading.Event()
    real_prepare = service.prepare_export

    def slow(*args, **kwargs):
        prepared = real_prepare(*args, **kwargs)
        started.set()
        assert proceed.wait(30)
        return prepared

    monkeypatch.setattr(service, "prepare_export", slow)
    earlier = export_book(book.store, formats={"html"})
    run_id = client.post(f"/api/books/{book_id}/export", json={"formats": ["html"]}).json()["run_id"]
    assert started.wait(30)
    client.post(f"/api/books/{book_id}/jobs/cancel", json={"run_id": run_id})
    proceed.set()
    assert book.queue.wait_idle(30)
    shown = [p.name for p in (book.store.root / "exports").iterdir() if not p.name.startswith(".")]
    assert shown == [earlier.dir.name]
    export_book(book.store, formats={"html"})  # the next export clears the abandoned folder
    assert not [p for p in (book.store.root / "exports").iterdir() if p.name.startswith(".")]


def test_two_exports_in_one_second_do_not_collide(store):
    seed(store, count=1, size=SMALL)
    a = export_book(store, formats={"html"})
    b = export_book(store, formats={"html"})
    assert a.dir != b.dir and a.html.exists() and b.html.exists()


def test_export_refuses_a_read_only_book(store):
    seed(store, count=1, size=SMALL)
    store.read_only = True
    with pytest.raises(BookError, match="read-only"):
        export_book(store)
    assert not (store.root / "exports").exists()
    assert render_html(store, "preview") and real(check_book(store)) == []  # looking is fine


# ----------------------------------------------------------------------------- routes


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic", books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets"
    )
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
def api_book(ctx, client):
    response = client.post(
        "/api/books",
        json={"title": "Wielka Księga", "format_id": "square-picture-book", "style_id": "anime-film", "content_pages": 3},
    )
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    book = ctx.open_books[book_id]
    seed(book.store, count=3, templates={1: "spread"}, narration={2: POLISH}, size=SMALL)
    return book_id, book


def test_preview_route_serves_html_with_the_fitted_sizes(client, api_book):
    book_id, _ = api_book
    response = client.get(f"/api/books/{book_id}/preview", params={"page": 5})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert POLISH in response.text and response.text.count('<section class="page"') == 1
    assert f"/api/books/{book_id}/files/images/" in response.text
    assert "default-src 'none'" in response.headers["content-security-policy"]
    spread = client.get(f"/api/books/{book_id}/preview", params={"page": 4})  # the right half
    assert spread.text.count('<section class="page"') == 2
    assert client.get(f"/api/books/{book_id}/preview", params={"page": 99}).status_code == 404
    whole = client.get(f"/api/books/{book_id}/preview")
    assert whole.text.count('<section class="page"') == 6


def test_preview_shows_placeholders_for_missing_pictures(client, api_book):
    book_id, book = api_book
    del book.store.state.selections["illustration/ill-2"]
    book.store.save_state()
    assert "Page 2: no picture yet" in client.get(f"/api/books/{book_id}/preview", params={"page": 5}).text


def test_pages_route_lists_the_sequence(client, api_book):
    book_id, _ = api_book
    pages = client.get(f"/api/books/{book_id}/preview/pages").json()["pages"]
    assert [(p["number"], p["kind"], p["page_id"], p["half"]) for p in pages][2:5] == [
        (3, "content", "page-1", "left"),
        (4, "content", "page-1", "right"),
        (5, "content", "page-2", None),
    ]


def test_fonts_route_serves_only_bundled_fonts(client, api_book):
    book_id, _ = api_book
    ok = client.get("/api/fonts/NotoSerif-Regular.ttf")
    assert ok.status_code == 200 and len(ok.content) > 100_000
    assert client.get("/api/fonts/README.md").status_code == 404
    assert client.get("/api/fonts/..%2Fgeometry.py").status_code in (400, 404)


def test_checks_route(client, api_book):
    book_id, book = api_book
    body = client.get(f"/api/books/{book_id}/checks").json()
    assert real(body["issues"]) == [] and body["export_fingerprint"] == export_fingerprint(book.store)
    del book.store.state.selections["illustration/ill-1"]
    book.store.save_state()
    issues = real(client.get(f"/api/books/{book_id}/checks").json()["issues"])
    assert codes(issues) == ["unchosen_image"]
    draft = real(client.get(f"/api/books/{book_id}/checks", params={"draft": "true"}).json()["issues"])
    assert draft[0]["severity"] == "warning"


def wait_run(book, timeout=60):
    assert book.queue.wait_idle(timeout)


def test_export_route_is_a_job_and_lists_the_result(client, api_book):
    book_id, book = api_book
    response = client.post(f"/api/books/{book_id}/export", json={})
    assert response.status_code == 200 and re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", response.json()["run_id"])
    wait_run(book)
    run = next(r for r in client.get(f"/api/books/{book_id}/jobs").json()["runs"] if r["target"] == "export")
    assert run["state"] == "complete", run
    exports = client.get(f"/api/books/{book_id}/exports").json()["exports"]
    assert len(exports) == 1
    latest = exports[0]
    assert latest["draft"] is False and latest["up_to_date"] is True
    assert latest["files"]["pdf"].endswith("book.pdf") and latest["files"]["pdf"].startswith("exports/")
    assert (book.store.root / latest["files"]["pdf"]).is_file()


def test_export_route_job_fails_with_the_issues(client, api_book):
    book_id, book = api_book
    del book.store.state.selections["illustration/ill-1"]
    book.store.save_state()
    assert client.post(f"/api/books/{book_id}/export", json={}).status_code == 200
    wait_run(book)
    run = next(r for r in client.get(f"/api/books/{book_id}/jobs").json()["runs"] if r["target"] == "export")
    assert run["state"] == "failed" and "Page 1" in run["error"]
    assert client.get(f"/api/books/{book_id}/exports").json()["exports"] == []
    draft = client.post(f"/api/books/{book_id}/export", json={"draft": True, "formats": ["pdf"]})
    assert draft.status_code == 200
    wait_run(book)
    exports = client.get(f"/api/books/{book_id}/exports").json()["exports"]
    assert [e["draft"] for e in exports] == [True]


def test_export_route_refuses_bad_formats(client, api_book):
    book_id, _ = api_book
    assert client.post(f"/api/books/{book_id}/export", json={"formats": ["docx"]}).status_code == 422
    assert client.post(f"/api/books/{book_id}/export", json={"formats": []}).status_code == 422


def test_a_second_export_while_one_runs_is_refused(client, api_book, monkeypatch):
    book_id, book = api_book
    import bookcreator.services.export as service

    started, proceed = threading.Event(), threading.Event()
    real_prepare = service.prepare_export

    def held(*args, **kwargs):
        started.set()
        assert proceed.wait(30)
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(service, "prepare_export", held)
    first = client.post(f"/api/books/{book_id}/export", json={"formats": ["html"]})
    assert first.status_code == 200 and started.wait(30)
    second = client.post(f"/api/books/{book_id}/export", json={"formats": ["html"]})
    assert second.status_code == 409 and second.json()["code"] == "job_running"
    proceed.set()
    assert book.queue.wait_idle(60)
    assert len(client.get(f"/api/books/{book_id}/exports").json()["exports"]) == 1


def test_export_route_refuses_a_read_only_book(client, ctx, api_book):
    book_id, book = api_book
    book.store.read_only = True
    response = client.post(f"/api/books/{book_id}/export", json={})
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert client.get(f"/api/books/{book_id}/checks").status_code == 200
    assert client.get(f"/api/books/{book_id}/preview").status_code == 200


# --------------------------------------------------------------------------- open-path


@pytest.fixture
def opened(monkeypatch):
    calls = []

    class FakePopen:
        def __init__(self, args, **kwargs):
            calls.append((args, kwargs))

    import bookcreator.services.export as service

    monkeypatch.setattr(service.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(service.os, "startfile", lambda p: calls.append((["startfile", p], {})), raising=False)
    return calls


def test_open_path_uses_an_argument_list_without_a_shell(client, api_book, opened, monkeypatch):
    book_id, book = api_book
    result = export_book(book.store, formats={"pdf"})
    import bookcreator.services.export as service

    rel = f"exports/{result.dir.name}/book.pdf"
    for platform, command in (("linux", "xdg-open"), ("darwin", "open")):
        opened.clear()
        monkeypatch.setattr(service.sys, "platform", platform)
        response = client.post(f"/api/books/{book_id}/open-path", json={"path": rel})
        assert response.status_code == 200, response.text
        args, kwargs = opened[0]
        assert args == [command, str(result.pdf.resolve())] and not kwargs.get("shell")
    opened.clear()
    monkeypatch.setattr(service.sys, "platform", "win32")
    assert client.post(f"/api/books/{book_id}/open-path", json={"path": rel}).status_code == 200
    assert opened == [(["startfile", str(result.pdf.resolve())], {})]


def test_open_path_allows_the_book_folder_and_exports_folders(client, api_book, opened):
    book_id, book = api_book
    result = export_book(book.store, formats={"html"})
    root = str(book.store.root.resolve())
    for path in (root, str(result.dir), f"exports/{result.dir.name}", "exports"):
        opened.clear()
        response = client.post(f"/api/books/{book_id}/open-path", json={"path": path})
        assert response.status_code == 200, (path, response.text)
        assert len(opened) == 1


def test_open_path_refuses_everything_outside(client, api_book, opened, tmp_path):
    book_id, book = api_book
    outside = tmp_path / "outside"
    outside.mkdir()
    (book.store.root / "exports").mkdir(exist_ok=True)
    (book.store.root / "exports" / "escape").symlink_to(outside)
    for path in (
        "/etc/passwd",
        "/",
        str(tmp_path),
        str(book.store.root.parent),
        "../outside",
        "exports/../../outside",
        "exports/escape",
        "exports/escape/x",
        "book.yaml",
        "state.json",
        "images",
        "",
        "-h",
        "bad\0path",
    ):
        response = client.post(f"/api/books/{book_id}/open-path", json={"path": path})
        assert response.status_code in (400, 404, 422), (path, response.status_code)
        if response.status_code != 422:
            assert response.json()["code"] in ("invalid_path", "not_found")
    assert opened == []


def test_open_path_refuses_bundles_special_files_and_nested_folders(client, api_book, opened):
    book_id, book = api_book
    result = export_book(book.store, formats={"pdf", "html"})
    exports = book.store.root / "exports"
    bundle = exports / "20200101-000000.app"  # an export-looking folder that is a macOS bundle
    bundle.mkdir()
    (bundle / "export.json").write_text("{}")
    plain = exports / "20200102-000000"  # no export.json: not an export
    plain.mkdir()
    fifo = result.dir / "pipe.pdf"
    os.mkfifo(fifo)
    for path in (
        f"exports/{bundle.name}",
        f"exports/{plain.name}",
        f"exports/{result.dir.name}/assets",
        f"exports/{result.dir.name}/assets/fonts",
        f"exports/{result.dir.name}/export.json",  # not a file a reader opens
        f"exports/{result.dir.name}/pipe.pdf",
        f"exports/{result.dir.name}/missing.pdf",
    ):
        response = client.post(f"/api/books/{book_id}/open-path", json={"path": path})
        assert response.status_code in (400, 404), (path, response.status_code)
    assert opened == []
    for path in (f"exports/{result.dir.name}/book.pdf", f"exports/{result.dir.name}/book.html"):
        assert client.post(f"/api/books/{book_id}/open-path", json={"path": path}).status_code == 200


def test_open_path_reports_a_missing_opener(client, api_book, monkeypatch):
    book_id, book = api_book
    import bookcreator.services.export as service

    def missing(*args, **kwargs):
        raise FileNotFoundError("xdg-open")

    monkeypatch.setattr(service.subprocess, "Popen", missing)
    monkeypatch.setattr(service.sys, "platform", "linux")
    response = client.post(f"/api/books/{book_id}/open-path", json={"path": str(book.store.root)})
    assert response.status_code == 409 and response.json()["code"] == "cannot_open"


def test_open_path_works_on_a_read_only_book(client, api_book, opened):
    book_id, book = api_book
    book.store.read_only = True
    assert client.post(f"/api/books/{book_id}/open-path", json={"path": str(book.store.root)}).status_code == 200
