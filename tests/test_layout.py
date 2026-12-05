import pytest
from PIL import Image
from pypdf import PdfReader

from bookcreator.backends.fake import FakeImageBackend
from bookcreator.illustrate import illustrate
from bookcreator.layout.pages import PAGE_SIZES, image_size_for
from bookcreator.layout.picture_book import build_pdf, render_page_html, upscale_to
from bookcreator.project import ProjectError
from bookcreator.schemas import Scene


def scene(narration="Once upon a time.", dialog=None, i=1):
    return Scene.model_validate({"id": i, "narration": narration, "dialog": dialog or [],
                                 "image": {"setting": "s", "action": "a",
                                           "characters": [{"name": "Max", "position": "left"}]}})


def test_image_size_for_square_is_1216x832():
    assert image_size_for(PAGE_SIZES["square21"]) == (1216, 832)


def test_image_size_multiples_of_64():
    for page in PAGE_SIZES.values():
        w, h = image_size_for(page)
        assert w % 64 == 0 and h % 64 == 0


def test_html_escapes_special_characters():
    html = render_page_html(scene('Tom & "Jerry" <b>bold</b>', [{"speaker": "A<", "text": "x & y"}]),
                            "file:///x.png", PAGE_SIZES["square21"])
    assert "Tom &amp; &quot;Jerry&quot; &lt;b&gt;bold&lt;/b&gt;" in html
    assert "<b>" not in html
    assert "A&lt;" in html and "x &amp; y" in html


def test_polish_diacritics_preserved():
    text = "Zażółć gęślą jaźń"
    html = render_page_html(scene(text), "file:///x.png", PAGE_SIZES["square21"])
    assert text in html


def test_long_text_uses_small_size_class():
    page = PAGE_SIZES["square21"]
    short = render_page_html(scene("Short."), "x", page)
    long = render_page_html(scene("word " * 120), "x", page)
    assert "size-normal" in short and "size-small" in long


def test_upscale_never_downsizes():
    img = Image.new("RGB", (100, 50))
    assert upscale_to(img, 400).size == (400, 200)
    assert upscale_to(img, 50).size == (100, 50)


@pytest.fixture
def illustrated(project):
    for i in (1, 2, 3):
        project.save_scene(scene(f"Page {i} Zażółć & <co>", [{"speaker": "Max", "text": "Hi!"}], i))
    illustrate(project, FakeImageBackend(), size=(304, 208))
    return project


def test_build_pdf_creates_file_with_expected_page_count(illustrated):
    out = build_pdf(illustrated)
    assert out == illustrated.root / "build" / "book.pdf"
    reader = PdfReader(out)
    assert len(reader.pages) == 4  # cover + 3 scenes
    w_mm = float(reader.pages[0].mediabox.width) * 25.4 / 72
    h_mm = float(reader.pages[0].mediabox.height) * 25.4 / 72
    assert abs(w_mm - 216) < 0.5 and abs(h_mm - 216) < 0.5
    text = reader.pages[1].extract_text()
    assert "Page 1" in text and "Zażółć" in text


def test_build_pdf_upscales_print_images(illustrated):
    build_pdf(illustrated)
    assert Image.open(illustrated.print_image_path(1)).width >= round(216 / 25.4 * 300)


def test_build_pdf_lists_missing_images(illustrated):
    illustrated.image_path(2).unlink()
    with pytest.raises(ProjectError, match="2"):
        build_pdf(illustrated)


def test_build_pdf_without_scenes_raises(project):
    with pytest.raises(ProjectError):
        build_pdf(project)
