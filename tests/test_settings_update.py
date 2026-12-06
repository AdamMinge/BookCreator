"""Book settings are changed one field at a time on the server (PUT /settings), never by sending
the whole spec back: characters, places and the style are not this form's to change."""

import pytest
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.store import BookError, BookStore
from bookcreator.services import OpenBook, characters, settings_update
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
NEW_BOOK = {"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film"}


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(tmp_path / "books"),
        cache_dir=str(tmp_path / "cache"),
        openai_concurrency=1,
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
def book_id(client):
    response = client.post("/api/books", json=NEW_BOOK)
    assert response.status_code == 200, response.text
    return response.json()["book_id"]


@pytest.fixture
def book(ctx, tmp_path):
    spec = new_book_spec(ctx.prefs, "Settings Book", "square-picture-book", "anime-film", ctx.presets_dir)
    book = OpenBook.open(BookStore.create(tmp_path / "settings-book", spec), ctx)
    yield book
    book.close()


def settings_url(book_id):
    return f"/api/books/{book_id}/settings"


def test_settings_put_merges_fields(client, ctx, book_id):
    client.post(f"/api/books/{book_id}/characters", json={"name": "Max"})
    before = ctx.open_books[book_id].store.spec
    response = client.put(
        settings_url(book_id),
        json={
            "title": "A New Title",
            "age_range": [3, 5],
            "typography": {"body_pt": 18},
            "generation": {"design_versions": 4},
        },
    )
    assert response.status_code == 200, response.text
    spec = response.json()["spec"]
    assert spec["title"] == "A New Title" and spec["age_range"] == [3, 5]
    assert spec["format"]["typography"]["body_pt"] == 18
    assert spec["format"]["typography"]["min_pt"] == before.format.typography.min_pt  # merged, not replaced
    assert spec["generation"]["design_versions"] == 4
    assert spec["generation"]["image_provider"] == before.generation.image_provider
    assert spec["language"] == before.language and [c["id"] for c in spec["characters"]] == ["max"]
    on_disk = BookStore.peek(ctx.open_books[book_id].store.root).spec
    assert on_disk.title == "A New Title" and on_disk.generation.design_versions == 4


def test_settings_put_can_clear_an_optional_field(client, book_id):
    client.put(settings_url(book_id), json={"age_range": [3, 5], "generation": {"text_model": "m"}})
    cleared = client.put(settings_url(book_id), json={"age_range": None, "generation": {"text_model": None}})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["spec"]["age_range"] is None
    assert cleared.json()["spec"]["generation"]["text_model"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"characters": []},
        {"style": {"id": "x"}},
        {"places": []},
        {"id": "another-id"},
        {"format": {}},
        {"story": {"premise": "x"}},
        {"title": "ok", "characters": []},  # one allowed key does not excuse a refused one
    ],
)
def test_settings_put_refuses_characters_and_style(client, ctx, book_id, body):
    client.post(f"/api/books/{book_id}/characters", json={"name": "Max"})
    before = ctx.open_books[book_id].store.spec.model_dump()
    response = client.put(settings_url(book_id), json=body)
    assert response.status_code == 422, response.text
    assert ctx.open_books[book_id].store.spec.model_dump() == before


def test_settings_put_reports_a_bad_value_by_its_field(client, ctx, book_id):
    before = ctx.open_books[book_id].store.spec.model_dump()
    response = client.put(settings_url(book_id), json={"generation": {"design_versions": 0}})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "generation", "design_versions"]
    assert client.put(settings_url(book_id), json={"typography": {"body_pt": "big"}}).status_code == 422
    assert client.put(settings_url(book_id), json={"page_size": "nowhere"}).status_code == 422
    assert ctx.open_books[book_id].store.spec.model_dump() == before


def test_the_old_whole_spec_route_is_gone(client, ctx, book_id):
    spec = ctx.open_books[book_id].store.spec.model_dump(mode="json")
    assert client.put(f"/api/books/{book_id}/spec", json=spec).status_code in (404, 405)


def test_a_read_only_book_refuses_settings(client, ctx, book_id):
    ctx.open_books[book_id].store.read_only = True
    response = client.put(settings_url(book_id), json={"title": "x"})
    assert response.status_code == 409 and response.json()["code"] == "read_only"


def test_update_settings_keeps_a_character_added_meanwhile(book):
    """The change is made to the book as it is now, not to a copy the client loaded earlier."""
    characters.create_character(book, {"name": "Zoe"})
    settings_update.update_settings(book, {"title": "Renamed"})
    assert book.store.spec.title == "Renamed"
    assert [c.id for c in book.store.spec.characters] == ["zoe"]


def test_update_settings_refuses_other_keys_and_changes_nothing(book):
    before = book.store.spec.model_dump()
    with pytest.raises(BookError, match="characters"):
        settings_update.update_settings(book, {"title": "x", "characters": []})
    assert book.store.spec.model_dump() == before


def test_story_inputs_are_saved_through_the_service(client, ctx, book_id):
    client.post(f"/api/books/{book_id}/characters", json={"name": "Max"})
    response = client.put(
        f"/api/books/{book_id}/story-inputs",
        json={"premise": "A rabbit on the moon", "tone": "", "themes": [], "must_include": [], "avoid": []},
    )
    assert response.status_code == 200, response.text
    spec = ctx.open_books[book_id].store.spec
    assert spec.story.premise == "A rabbit on the moon" and [c.id for c in spec.characters] == ["max"]
