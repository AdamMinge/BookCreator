import io
import os
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import Illustration, Page, PagePlan, Panel, Target
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
NEW_BOOK = {"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film"}


def png_bytes(size=(600, 400), color="red", fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt)
    return out.getvalue()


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
def book(client, ctx):
    book_id = client.post("/api/books", json=NEW_BOOK).json()["book_id"]
    return ctx.open_books[book_id]


def files(book, tail=""):
    return f"/api/books/{book.store.spec.id}/files/{tail}"


def add_image(book, rel="characters/max/designs/pic.png", data=None) -> str:
    path = book.store.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data or png_bytes())
    return rel


# --------------------------------------------------------------------- serving


def test_serves_an_image_of_the_book(client, book):
    rel = add_image(book)
    response = client.get(files(book, rel))
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == png_bytes()
    assert client.get(files(book, "characters/max/designs/none.png")).status_code == 404
    assert client.get("/api/books/nobody/files/x.png").status_code == 404


def test_the_type_comes_from_the_picture_not_the_name(client, book):
    rel = add_image(book, "characters/max/photos/me.jpg", png_bytes(fmt="JPEG"))
    assert client.get(files(book, rel)).headers["content-type"] == "image/jpeg"
    lying = add_image(book, "characters/max/photos/lie.png", png_bytes(fmt="JPEG"))
    assert client.get(files(book, lying)).headers["content-type"] == "image/jpeg"


def test_thumbnails_are_resized_and_cached_in_the_cache_folder(client, book, tmp_path):
    rel = add_image(book)
    first = client.get(files(book, rel), params={"w": 256})
    assert first.status_code == 200 and first.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(first.content)) as img:
        assert img.size == (256, 171)
    cached = list((tmp_path / "cache" / "thumbnails").glob("*.png"))
    assert len(cached) == 1 and cached[0].read_bytes() == first.content
    again = client.get(files(book, rel), params={"w": 256})
    assert again.content == first.content and len(list((tmp_path / "cache" / "thumbnails").iterdir())) == 1
    other = client.get(files(book, rel), params={"w": 128})
    assert Image.open(io.BytesIO(other.content)).width == 128
    assert len(list((tmp_path / "cache" / "thumbnails").iterdir())) == 2
    small = client.get(files(book, rel), params={"w": 2000})  # never enlarged
    assert Image.open(io.BytesIO(small.content)).size == (600, 400)
    for bad in ("0", "5", "99999", "abc"):
        assert client.get(files(book, rel), params={"w": bad}).status_code == 422


def test_a_changed_picture_gets_a_new_thumbnail(client, book):
    rel = add_image(book)
    before = client.get(files(book, rel), params={"w": 64}).content
    add_image(book, rel, png_bytes(color="blue", size=(300, 200)))
    assert client.get(files(book, rel), params={"w": 64}).content != before


@pytest.mark.parametrize(
    "path",
    [
        "%2e%2e/outside.png",
        "characters/%2e%2e/%2e%2e/outside.png",
        "characters/max/designs/%2e%2e/%2e%2e/%2e%2e/%2e%2e/outside.png",
        "..%2foutside.png",
        "/outside.png",  # absolute
        "%2foutside.png",
        "C:/outside.png",
        "characters%5cmax%5cdesigns%5cpic.png",  # a backslash
        "characters//max/designs/pic.png",
        "characters/max/designs/pic.png%00.png",
        "characters/max/designs/.hidden.png",
        "",
    ],
)
def test_refuses_traversal_absolute_and_odd_paths(client, book, tmp_path, path):
    add_image(book)
    (book.store.root.parent / "outside.png").write_bytes(png_bytes())
    (tmp_path / "outside.png").write_bytes(png_bytes())
    response = client.get(files(book, path))
    assert response.status_code in (400, 404)
    assert response.headers["content-type"].startswith("application/json")
    assert not response.content.startswith(b"\x89PNG")


def test_refuses_links_that_leave_the_book(client, book, tmp_path):
    outside = tmp_path / "secret.png"
    outside.write_bytes(png_bytes())
    designs = book.store.root / "characters/max/designs"
    designs.mkdir(parents=True)
    os.symlink(outside, designs / "link.png")
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "inner.png").write_bytes(png_bytes())
    os.symlink(other, book.store.root / "characters/linked")
    for rel in ("characters/max/designs/link.png", "characters/linked/inner.png"):
        response = client.get(files(book, rel))
        assert response.status_code == 400 and response.json()["code"] == "invalid_path"
        assert client.get(files(book, rel), params={"w": 64}).status_code == 400
    # a link that stays inside the book is fine
    add_image(book, "characters/max/designs/real.png")
    os.symlink(designs / "real.png", designs / "alias.png")
    assert client.get(files(book, "characters/max/designs/alias.png")).status_code == 200


def test_refuses_files_that_are_not_images(client, book):
    for rel in ("book.yaml", "state.json", ".bookcreator.lock", "story/r1.json"):
        response = client.get(files(book, rel))
        assert response.status_code in (400, 404) and b"schema_version" not in response.content
    book.store.save_revision("plan", PagePlan(pages=[], illustrations=[]))
    plan = book.store.state.current["plan"]
    assert client.get(files(book, f"plan/{plan}.json")).status_code == 400
    # an image name is not enough: the contents must be an image
    add_image(book, "characters/max/designs/text.png", b"schema_version: 1\nsecret: yes\n")
    add_image(book, "characters/max/designs/page.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    gif = io.BytesIO()
    Image.new("RGB", (4, 4)).save(gif, "GIF")
    add_image(book, "characters/max/designs/anim.png", gif.getvalue())
    for rel in ("text.png", "page.svg", "anim.png"):
        response = client.get(files(book, f"characters/max/designs/{rel}"))
        assert response.status_code == 400 and b"secret" not in response.content


def test_a_read_only_book_still_shows_its_pictures(client, book):
    rel = add_image(book)
    book.store.read_only = True
    assert client.get(files(book, rel)).status_code == 200


# ---------------------------------------------------------------- library covers


def choose_cover(book):
    store = book.store
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text",
                        panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="cover")])],
            illustrations=[Illustration(id="cover", kind="cover", description="x", aspect_ratio=1.0)],
        ),
    )  # fmt: skip
    staged = store.root / "staged.png"
    staged.write_bytes(png_bytes(color="green"))
    candidate = store.add_candidate(Target(kind="illustration", id="cover"), staged, {})
    store.select("illustration/cover", candidate.id)


def library_entry(client, book):
    entries = client.get("/api/library").json()["books"]
    return next(e for e in entries if e["book_id"] == book.store.spec.id)


def test_library_card_has_a_cover_thumbnail_once_there_is_a_cover(client, book):
    assert library_entry(client, book)["cover_url"] is None  # a placeholder is shown
    choose_cover(book)
    entry = library_entry(client, book)
    assert entry["cover_url"].startswith("/api/library/cover?path=")
    response = client.get(entry["cover_url"])
    assert response.status_code == 200
    assert Image.open(io.BytesIO(response.content)).size == (256, 171)
    assert response.headers["content-type"] == "image/png"


def test_library_card_falls_back_to_the_first_characters_canonical_look(client, book):
    from bookcreator.services import characters

    characters.create_character(book, {"name": "Max"})
    staged = book.store.root / "staged.png"
    staged.write_bytes(png_bytes(color="pink"))
    design = book.store.add_candidate(Target(kind="design", id="max"), staged, {})
    book.store.select("design/max", design.id)
    entry = library_entry(client, book)
    assert entry["cover"] == design.path
    assert client.get(entry["cover_url"]).status_code == 200


def test_library_cover_only_serves_library_books_and_never_arbitrary_files(client, book, tmp_path):
    choose_cover(book)
    entry = library_entry(client, book)
    assert client.get("/api/library/cover", params={"path": str(tmp_path)}).status_code == 404
    assert client.get("/api/library/cover", params={"path": "/etc"}).status_code == 404
    assert client.get("/api/library/cover", params={"path": entry["path"], "rel": "book.yaml"}).status_code == 200
    plain = client.get("/api/library/cover", params={"path": entry["path"], "rel": "book.yaml"})
    assert plain.headers["content-type"] == "image/png"  # the extra rel is ignored: always the cover
    # a book without a picture has no cover to give
    other = client.post("/api/books", json={**NEW_BOOK, "title": "Empty"}).json()["book_id"]
    other_path = next(e["path"] for e in client.get("/api/library").json()["books"] if e["book_id"] == other)
    assert client.get("/api/library/cover", params={"path": other_path}).status_code == 404
