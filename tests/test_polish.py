"""Task 18 polish: the sidebar's Layout and Export statuses, and the test-mode marker."""

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    StoryDraft,
    Target,
)
from bookcreator.core.staleness import illustration_fingerprint
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

TOKEN = "t0ken-for-tests"
PORT = 5557
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 60.0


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


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1800, 1800), "red").save(out, "PNG")
    return out.getvalue()


def make_book(client, ctx, with_pictures=True, narration="A short line."):
    book_id = client.post(
        "/api/books",
        json={"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film", "content_pages": 2},
    ).json()["book_id"]
    client.post(f"/api/books/{book_id}/characters", json={"name": "Max", "description": "x"})
    store = ctx.open_books[book_id].store
    ids = ["b1", "b2"]
    store.save_revision(
        "story",
        StoryDraft(
            outline=Outline(title_suggestion="T", beats=[OutlineBeat(id=i, summary=i) for i in ids], continuity=[]),
            beats=[
                Beat(id=i, narration=narration, lines=[Line(speaker="max", text="Hi")], action="a", location="m",
                     cast=[{"character_id": "max", "outfit": "everyday"}])
                for i in ids
            ],
        ),
    )
    pages = [
        Page(id=f"page-{n}", template="image_above_text",
             panels=[Panel(id=f"panel-{n}-1", beat_ids=[f"b{n}"], illustration_id=f"ill-{n}-1", narration=narration, lines=[])])
        for n in (1, 2)
    ]
    illustrations = [
        Illustration(id=f"ill-{n}-1", description=f"Scene {n}", cast=[{"character_id": "max", "outfit": "everyday"}], aspect_ratio=1.613)
        for n in (1, 2)
    ] + [Illustration(id="cover", kind="cover", description="The cover", aspect_ratio=1.0)]
    store.save_revision("plan", PagePlan(pages=pages, illustrations=illustrations))
    if with_pictures:
        for ill in illustrations:
            staged = store.root / "staged.png"
            staged.write_bytes(png())
            target = Target(kind="illustration", id=ill.id)
            candidate = store.add_candidate(target, staged, {"fingerprint": illustration_fingerprint(store, ill.id)})
            staged.unlink()
            store.select(target.key, candidate.id)
    return book_id


def status(client, book_id):
    response = client.get(f"/api/books/{book_id}/step-status")
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------- Layout and Export statuses


def test_layout_is_done_when_the_checks_find_no_layout_errors(client, ctx):
    book_id = make_book(client, ctx)
    layout = status(client, book_id)["layout"]
    assert layout == {"status": "done", "errors": 0}


def test_layout_needs_attention_when_the_checks_report_layout_errors(client, ctx):
    book_id = make_book(client, ctx, narration="Word " * 3000)  # far more than a page holds
    checks = client.get(f"/api/books/{book_id}/checks").json()
    assert any(i["step"] == "layout" and i["severity"] == "error" for i in checks["issues"])
    layout = status(client, book_id)["layout"]
    assert layout["status"] == "attention" and layout["errors"] >= 1


def test_layout_has_not_started_without_pages(client, ctx):
    book_id = client.post(
        "/api/books", json={"title": "Empty", "format_id": "square-picture-book", "style_id": "anime-film"}
    ).json()["book_id"]
    assert status(client, book_id)["layout"] == {"status": "todo", "errors": 0}
    assert status(client, book_id)["export"]["status"] == "todo"


def test_layout_has_not_started_while_pictures_are_missing(client, ctx):
    book_id = make_book(client, ctx, with_pictures=False)
    assert status(client, book_id)["layout"]["status"] == "todo"


def export(client, ctx, book_id, draft=False):
    assert client.post(f"/api/books/{book_id}/export", json={"draft": draft, "formats": ["pdf"]}).status_code == 200
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def test_export_is_done_only_with_an_up_to_date_final_export(client, ctx):
    book_id = make_book(client, ctx)
    assert status(client, book_id)["export"]["status"] == "todo"
    export(client, ctx, book_id, draft=True)
    # a draft is not the book: it is not "done" (and it is up to date, so nothing needs attention)
    assert status(client, book_id)["export"]["status"] == "todo"
    export(client, ctx, book_id)
    assert status(client, book_id)["export"] == {"status": "done", "out_of_date": 0}


def test_export_needs_attention_when_the_exports_are_out_of_date(client, ctx):
    book_id = make_book(client, ctx)
    export(client, ctx, book_id)
    assert status(client, book_id)["export"]["status"] == "done"
    # a crop edit makes the export older than the book
    crop = {"focus_x": 0.2, "focus_y": 0.8, "zoom": 2}
    assert client.put(f"/api/books/{book_id}/layout/panels/panel-1-1", json={"crop": crop}).status_code == 200
    now = status(client, book_id)["export"]
    assert now["status"] == "attention" and now["out_of_date"] == 1
    export(client, ctx, book_id)  # a new final export makes it done again, the old one is history
    assert status(client, book_id)["export"]["status"] == "done"


# ------------------------------------------------------------------------------ test mode


def test_a_book_made_in_test_mode_is_marked(client, ctx):
    ctx.fake_providers = True
    book_id = client.post(
        "/api/books", json={"title": "Fake", "format_id": "square-picture-book", "style_id": "anime-film"}
    ).json()["book_id"]
    payload = client.get(f"/api/books/{book_id}").json()
    assert payload["state"]["test_mode"] is True
    assert ctx.open_books[book_id].store.state.test_mode is True
    card = next(b for b in client.get("/api/library").json()["books"] if b["book_id"] == book_id)
    assert card["test_mode"] is True
    # the mark is on disk: closing and reopening the book keeps it
    state_file = ctx.open_books[book_id].store.root / "state.json"
    assert '"test_mode": true' in state_file.read_text(encoding="utf-8")


def test_a_real_book_is_not_marked(client, ctx):
    book_id = client.post(
        "/api/books", json={"title": "Real", "format_id": "square-picture-book", "style_id": "anime-film"}
    ).json()["book_id"]
    assert client.get(f"/api/books/{book_id}").json()["state"]["test_mode"] is False
    card = next(b for b in client.get("/api/library").json()["books"] if b["book_id"] == book_id)
    assert card["test_mode"] is False


def test_a_book_from_before_the_mark_reads_as_real(client, ctx):
    book_id = make_book(client, ctx)
    store = ctx.open_books[book_id].store
    state_file = store.root / "state.json"
    import json

    data = json.loads(state_file.read_text(encoding="utf-8"))
    data.pop("test_mode", None)
    state_file.write_text(json.dumps(data), encoding="utf-8")
    store.reload()
    assert store.state.test_mode is False


# ------------------------------------------------------------------------------ the e2e server


def test_the_end_to_end_server_runs_on_the_fake_providers_inside_its_own_folder(tmp_path):
    from bookcreator.testing import fake_providers
    from bookcreator.testing.serve import build_context

    ctx = build_context(tmp_path / "e2e")
    try:
        assert ctx.fake_providers is True
        # the fake story writer, slowed only when the e2e data folder says so (`text-delay`)
        assert isinstance(ctx.text_factory(None, None), fake_providers.FakeStoryLLM)
        # the same fake pictures, slowed only when the e2e data folder says so (`image-delay`)
        from bookcreator.testing.fakes import VaryingImageProvider

        assert isinstance(ctx.image_factory(None, None), VaryingImageProvider)
        for place in (ctx.config_dir, ctx.presets_dir, Path(ctx.prefs.books_dir), Path(ctx.prefs.cache_dir)):
            assert Path(place).is_relative_to(tmp_path / "e2e"), place
    finally:
        ctx.shutdown()


def test_the_environment_switch_is_read_only_by_the_default_context(tmp_path, monkeypatch):
    """The e2e server does not need the variable: it asks for the fake providers itself."""
    from bookcreator import context as context_module

    monkeypatch.delenv(context_module.FAKE_PROVIDERS_ENV, raising=False)
    from bookcreator.testing.serve import build_context

    assert build_context(tmp_path / "x").fake_providers is True
    assert context_module.default_context(tmp_path / "y").fake_providers is False
