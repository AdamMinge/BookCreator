import asyncio
import os
import shutil
import threading
import time
from pathlib import Path

import keyring
import keyring.backend
import keyring.backends.fail
import keyring.errors
import pytest
import yaml
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import Illustration, Page, PagePlan, Panel, Target
from bookcreator.core.staleness import illustration_fingerprint
from bookcreator.core.store import BOOK_FILE, BookStore
from bookcreator.images.base import ImageRequest
from bookcreator.images.fake import FakeImageProvider
from bookcreator.jobs.queue import ImageWork
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.settings.secrets import SECRET_ENV, Secrets

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WS = f"ws://127.0.0.1:{PORT}"
HEADERS = {"X-BookCreator-Token": TOKEN}
NEW_BOOK = {
    "title": "My Book",
    "format_id": "square-picture-book",
    "style_id": "anime-film",
    "language": "en",
    "audience": "children",
    "content_pages": 12,
}


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.items[(service, username)]
        except KeyError:
            raise keyring.errors.PasswordDeleteError("not found") from None


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in SECRET_ENV.values():
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def memory_keyring():
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


class GatedProvider(FakeImageProvider):
    """A fake provider whose first call waits until the test opens the gate."""

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.proceed = threading.Event()

    def generate(self, request):
        self.started.set()
        assert self.proceed.wait(10), "the test never opened the gate"
        return super().generate(request)


def make_ctx(root: Path, name: str = "config") -> AppContext:
    config = root / name
    prefs = Preferences(books_dir=str(root / "books"), cache_dir=str(root / "cache"))
    return AppContext(
        config_dir=config,
        prefs=prefs,
        secrets=Secrets(),
        library=Library(config),
        presets_dir=config / "presets",
    )


@pytest.fixture
def ctx(tmp_path):
    ctx = make_ctx(tmp_path)
    yield ctx
    ctx.shutdown()


@pytest.fixture
def web_dist(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>the ui</html>")
    (dist / "app.js").write_text("console.log(1)")
    return dist


@pytest.fixture
def client(ctx, web_dist):
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=web_dist), base_url=BASE) as c:
        c.headers.update(HEADERS)
        yield c


def anonymous(app_client: TestClient) -> TestClient:
    return TestClient(app_client.app, base_url=BASE)


def create_book(client: TestClient, **overrides) -> str:
    response = client.post("/api/books", json={**NEW_BOOK, **overrides})
    assert response.status_code == 200, response.text
    return response.json()["book_id"]


# --------------------------------------------------------------------- security


def test_requires_token(client):
    bare = anonymous(client)
    assert bare.get("/api/library").status_code == 403
    assert bare.get("/api/library", headers={"X-BookCreator-Token": "wrong"}).status_code == 403
    assert bare.get("/").status_code == 403
    assert bare.get("/?token=wrong").status_code == 403
    assert client.get("/api/library").status_code == 200


def test_403_bodies_never_echo_the_token(client):
    bare = anonymous(client)
    for response in (
        bare.get("/api/library", headers={"X-BookCreator-Token": "wrong-guess"}),
        bare.get("/?token=wrong-guess"),
        client.get("/api/library", headers={"Host": "evil.test"}),
    ):
        assert response.status_code == 403
        assert "wrong-guess" not in response.text
        assert TOKEN not in response.text


def test_rejects_foreign_origin_and_host(client):
    assert client.get("/api/library", headers={"Origin": "http://evil.test"}).status_code == 403
    assert client.get("/api/library", headers={"Origin": f"http://127.0.0.1:{PORT + 1}"}).status_code == 403
    assert client.get("/api/library", headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/library", headers={"Host": "evil.test"}).status_code == 403
    assert client.get("/api/library", headers={"Host": f"evil.test:{PORT}"}).status_code == 403
    assert client.get("/api/library", headers={"Host": "127.0.0.1:9999"}).status_code == 403
    # the same origin and the localhost spelling are fine
    assert client.get("/api/library", headers={"Origin": BASE}).status_code == 200
    ok = client.get(
        "/api/library", headers={"Host": f"localhost:{PORT}", "Origin": f"http://localhost:{PORT}"}
    )
    assert ok.status_code == 200


def test_host_is_checked_even_with_a_valid_token_in_the_url(client):
    bare = anonymous(client)
    assert bare.get(f"/?token={TOKEN}", headers={"Host": "evil.test"}).status_code == 403


def test_token_cookie_flow(client):
    bare = anonymous(client)
    first = bare.get(f"/?token={TOKEN}")
    assert first.status_code == 200
    assert "the ui" in first.text
    cookie = first.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert TOKEN in first.headers["set-cookie"]
    # the cookie alone now opens the API (the test client keeps it)
    assert bare.get("/api/library").status_code == 200
    assert bare.get("/app.js").status_code == 200


def test_query_token_only_works_on_the_index(client):
    bare = anonymous(client)
    assert bare.get(f"/api/library?token={TOKEN}").status_code == 403


def test_missing_web_dist_serves_a_hint(ctx, tmp_path):
    app = create_app(ctx, TOKEN, PORT, web_dist=tmp_path / "nope")
    with TestClient(app, base_url=BASE) as c:
        page = c.get(f"/?token={TOKEN}")
    assert page.status_code == 200
    assert "Web UI not built: run npm --prefix web ci && npm --prefix web run build" in page.text
    assert "text/html" in page.headers["content-type"]


def test_events_websocket_requires_token(client):
    bare = anonymous(client)
    with pytest.raises(WebSocketDisconnect):
        with bare.websocket_connect(WS + "/api/events"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with bare.websocket_connect(WS + "/api/events?token=wrong"):
            pass
    with pytest.raises(WebSocketDisconnect):
        with bare.websocket_connect(
            f"/api/events?token={TOKEN}", headers={"Origin": "http://evil.test"}
        ):
            pass
    with pytest.raises(WebSocketDisconnect):
        with bare.websocket_connect(f"{WS}/api/events?token={TOKEN}", headers={"Host": "evil.test"}):
            pass


def test_events_websocket_streams_published_events(client):
    hub = client.app.state.events
    with client.websocket_connect(WS + "/api/events") as ws:
        hub.publish("some-book", {"type": "job.progress", "done": 1})
        assert ws.receive_json() == {"type": "job.progress", "done": 1, "book_id": "some-book"}
        hub.publish(None, {"type": "hello"})
        assert ws.receive_json() == {"type": "hello", "book_id": None}
    # the token in the query works too
    with anonymous(client).websocket_connect(f"{WS}/api/events?token={TOKEN}") as ws:
        hub.publish(None, {"type": "again"})
        assert ws.receive_json()["type"] == "again"


def test_events_can_be_filtered_by_book(client):
    hub = client.app.state.events
    with client.websocket_connect(WS + "/api/events?book_id=a") as ws:
        hub.publish("b", {"type": "other"})
        hub.publish("a", {"type": "mine"})
        assert ws.receive_json()["type"] == "mine"


def test_publish_without_subscribers_is_harmless(client):
    client.app.state.events.publish("x", {"type": "nobody-listens"})


# ------------------------------------------------------------------------ books


def test_create_book_lists_in_library(client, ctx):
    book_id = create_book(client)
    assert book_id == "my-book"
    books = client.get("/api/library").json()["books"]
    assert [b["title"] for b in books] == ["My Book"]
    assert books[0]["progress_label"] == "Add your characters"
    assert books[0]["missing"] is False
    assert books[0]["book_id"] == "my-book"
    assert Path(books[0]["path"]) == Path(ctx.prefs.books_dir) / "my-book"
    assert (Path(ctx.prefs.books_dir) / "my-book" / BOOK_FILE).is_file()


def test_same_title_gets_a_unique_folder_and_id(client, ctx):
    ids = [create_book(client) for _ in range(3)]
    assert ids == ["my-book", "my-book-2", "my-book-3"]
    assert {p.name for p in Path(ctx.prefs.books_dir).iterdir()} == set(ids)
    # an existing folder (not a book) is skipped too
    (Path(ctx.prefs.books_dir) / "other").mkdir()
    assert create_book(client, title="Other") == "other-2"


def test_create_book_defaults_come_from_preferences(client, ctx):
    ctx.prefs.default_content_pages = 8
    ctx.prefs.default_language = "de"
    body = {k: NEW_BOOK[k] for k in ("title", "format_id", "style_id")}
    book_id = client.post("/api/books", json=body).json()["book_id"]
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    assert spec["content_pages"] == 8 and spec["language"] == "de"


def test_create_book_validation(client):
    response = client.post("/api/books", json={**NEW_BOOK, "content_pages": 0})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "content_pages"
    response = client.post("/api/books", json={**NEW_BOOK, "format_id": "nope"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "format_id"
    response = client.post("/api/books", json={**NEW_BOOK, "title": "  "})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "title"


def test_get_book(client):
    book_id = create_book(client)
    data = client.get(f"/api/books/{book_id}").json()
    assert data["spec"]["title"] == "My Book" and data["spec"]["id"] == book_id
    assert data["read_only"] is False
    assert data["progress"]["step"] == "characters"
    assert data["statuses"] == {"references": {}, "reference_reasons": {}, "illustrations": {}}
    assert "current" in data["state"]
    assert client.get("/api/books/missing").status_code == 404


def test_spec_put_saves(client, ctx):
    book_id = create_book(client)
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    spec["dedication"] = "For Mia"
    response = client.put(f"/api/books/{book_id}/spec", json=spec)
    assert response.status_code == 200
    assert response.json()["spec"]["dedication"] == "For Mia"
    on_disk = yaml.safe_load((Path(ctx.prefs.books_dir) / book_id / BOOK_FILE).read_text())
    assert on_disk["dedication"] == "For Mia"


def test_spec_validation_errors_are_field_level(client):
    book_id = create_book(client)
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    spec["content_pages"] = 0
    response = client.put(f"/api/books/{book_id}/spec", json=spec)
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert errors[0]["loc"][-1] == "content_pages"
    assert set(errors[0]) == {"loc", "msg"}
    # changing the id is refused as a field error as well
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    spec["id"] = "renamed"
    response = client.put(f"/api/books/{book_id}/spec", json=spec)
    assert response.status_code == 422 and response.json()["detail"][0]["loc"][-1] == "id"
    assert client.put(f"/api/books/{book_id}/spec", json=[1]).status_code == 422


def test_external_edit_returns_409(client, ctx):
    book_id = create_book(client)
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    book_file = Path(ctx.prefs.books_dir) / book_id / BOOK_FILE
    book_file.write_text(book_file.read_text() + "\n# edited elsewhere\n")
    spec["dedication"] = "x"
    response = client.put(f"/api/books/{book_id}/spec", json=spec)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "changed_on_disk"
    assert "changed on disk" in body["message"]


def test_reload_picks_up_an_external_edit_and_saving_works_again(client, ctx):
    book_id = create_book(client)
    book_file = Path(ctx.prefs.books_dir) / book_id / BOOK_FILE
    book_file.write_text(book_file.read_text().replace("title: My Book", "title: Edited Outside"))
    spec = client.get(f"/api/books/{book_id}").json()["spec"]
    spec["dedication"] = "x"
    assert client.put(f"/api/books/{book_id}/spec", json=spec).status_code == 409

    reloaded = client.post(f"/api/books/{book_id}/reload")
    assert reloaded.status_code == 200
    assert reloaded.json()["spec"]["title"] == "Edited Outside"
    spec = reloaded.json()["spec"]
    spec["dedication"] = "x"
    saved = client.put(f"/api/books/{book_id}/spec", json=spec)
    assert saved.status_code == 200 and saved.json()["spec"]["dedication"] == "x"
    assert client.post("/api/books/nope/reload").status_code == 404


def test_library_lists_the_page_count(client):
    create_book(client, content_pages=8)
    [book] = client.get("/api/library").json()["books"]
    assert book["content_pages"] == 8


def test_second_instance_read_only(client, ctx, tmp_path, web_dist):
    book_id = create_book(client)
    path = str(Path(ctx.prefs.books_dir) / book_id)
    other_ctx = make_ctx(tmp_path, "config2")
    try:
        with TestClient(create_app(other_ctx, TOKEN, PORT, web_dist=web_dist), base_url=BASE) as other:
            other.headers.update(HEADERS)
            opened = other.post("/api/library/open", json={"path": path})
            assert opened.status_code == 200
            assert opened.json() == {"book_id": book_id, "read_only": True}
            data = other.get(f"/api/books/{book_id}").json()
            assert data["read_only"] is True
            spec = data["spec"]
            spec["dedication"] = "nope"
            response = other.put(f"/api/books/{book_id}/spec", json=spec)
            assert response.status_code == 409
            assert response.json()["code"] == "read_only"
            assert "another" in response.json()["message"]
    finally:
        other_ctx.shutdown()


def test_close_releases_the_book(client, ctx, tmp_path):
    book_id = create_book(client)
    path = Path(ctx.prefs.books_dir) / book_id
    assert client.post(f"/api/books/{book_id}/close").status_code == 200
    assert client.get(f"/api/books/{book_id}").status_code == 404
    assert book_id not in ctx.open_books
    with BookStore.open(path) as store:  # the lock is free again
        assert store.read_only is False
    assert client.post(f"/api/books/{book_id}/close").status_code == 404


def test_library_open_reuses_an_open_book(client, ctx):
    book_id = create_book(client)
    path = Path(ctx.prefs.books_dir) / book_id
    again = client.post("/api/library/open", json={"path": str(path / ".." / book_id)})
    assert again.json() == {"book_id": book_id, "read_only": False}
    assert len(ctx.open_books) == 1
    assert len(client.get("/api/library").json()["books"]) == 1


def test_library_open_rejects_non_books_and_duplicate_ids(client, ctx, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    response = client.post("/api/library/open", json={"path": str(empty)})
    assert response.status_code == 400 and response.json()["code"] == "invalid_book"
    book_id = create_book(client)
    copy = tmp_path / "copy"
    shutil.copytree(Path(ctx.prefs.books_dir) / book_id, copy, ignore=shutil.ignore_patterns(".bookcreator.lock"))
    response = client.post("/api/library/open", json={"path": str(copy)})
    assert response.status_code == 409 and response.json()["code"] == "duplicate_book_id"


def test_library_relocate_and_remove(client, ctx, tmp_path):
    book_id = create_book(client)
    old = Path(ctx.prefs.books_dir) / book_id
    client.post(f"/api/books/{book_id}/close")
    new = tmp_path / "moved"
    shutil.move(old, new)
    listed = client.get("/api/library").json()["books"]
    assert listed[0]["missing"] is True
    response = client.post("/api/library/relocate", json={"old": str(old), "new": str(new)})
    assert response.status_code == 200
    listed = client.get("/api/library").json()["books"]
    assert [Path(b["path"]) for b in listed] == [new] and listed[0]["missing"] is False
    bad = client.post("/api/library/relocate", json={"old": str(new), "new": str(tmp_path)})
    assert bad.status_code == 400
    # removing leaves the folder alone
    removed = client.request("DELETE", "/api/library", json={"path": str(new), "delete_files": False})
    assert removed.status_code == 200
    assert new.is_dir() and client.get("/api/library").json()["books"] == []


def test_library_delete_files(client, ctx, tmp_path):
    book_id = create_book(client)
    path = Path(ctx.prefs.books_dir) / book_id
    response = client.request("DELETE", "/api/library", json={"path": str(path), "delete_files": True})
    assert response.status_code == 200
    assert not path.exists() and book_id not in ctx.open_books
    assert client.get("/api/library").json()["books"] == []
    # only a book in the library can be deleted this way
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    (stranger / "keep.txt").write_text("x")
    response = client.request("DELETE", "/api/library", json={"path": str(stranger), "delete_files": True})
    assert response.status_code == 404 and (stranger / "keep.txt").is_file()


def test_delete_book_with_active_jobs_is_refused(client, ctx):
    book_id = create_book(client)
    path = Path(ctx.prefs.books_dir) / book_id
    book = ctx.open_books[book_id]
    book.store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text", panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-1")])],
            illustrations=[Illustration(id="ill-1", description="A scene", aspect_ratio=1.0)],
        ),
    )
    gated = GatedProvider()
    ctx.image_factory = lambda spec, secrets: gated
    request = ImageRequest("scene", "draw it", "", [], 32, 32)
    work = ImageWork(Target(kind="illustration", id="ill-1"), request, illustration_fingerprint(book.store, "ill-1"))
    asyncio.run(book.queue.submit_images("A picture", [work]))
    assert gated.started.wait(10) and book.has_active_jobs()
    try:
        for delete_files in (True, False):
            response = client.request("DELETE", "/api/library", json={"path": str(path), "delete_files": delete_files})
            assert response.status_code == 409 and response.json()["code"] == "jobs_running"
            assert path.is_dir() and book_id in ctx.open_books  # nothing was closed or deleted
    finally:
        gated.proceed.set()
    assert book.queue.wait_idle(10)
    response = client.request("DELETE", "/api/library", json={"path": str(path), "delete_files": True})
    assert response.status_code == 200 and not path.exists()


def test_library_delete_files_refuses_a_book_open_elsewhere(client, ctx, tmp_path, web_dist):
    book_id = create_book(client)
    path = Path(ctx.prefs.books_dir) / book_id
    other_ctx = make_ctx(tmp_path, "config2")
    try:
        other_ctx.library.add(path)
        with TestClient(create_app(other_ctx, TOKEN, PORT, web_dist=web_dist), base_url=BASE) as other:
            other.headers.update(HEADERS)
            response = other.request("DELETE", "/api/library", json={"path": str(path), "delete_files": True})
            assert response.status_code == 409 and response.json()["code"] == "read_only"
            assert path.is_dir()
    finally:
        other_ctx.shutdown()


# --------------------------------------------------------------------- settings


def test_settings_roundtrip(client, ctx):
    assert client.get("/api/settings").json()["default_content_pages"] == 12
    response = client.put("/api/settings", json={"default_content_pages": 20, "pilot_count": 2})
    assert response.status_code == 200
    assert response.json()["default_content_pages"] == 20
    assert ctx.prefs.default_content_pages == 20
    assert yaml.safe_load((ctx.config_dir / "prefs.yaml").read_text())["pilot_count"] == 2
    assert client.get("/api/settings").json()["pilot_count"] == 2


def test_settings_validation_is_field_level(client, ctx):
    response = client.put("/api/settings", json={"default_content_pages": 0})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "default_content_pages"
    assert ctx.prefs.default_content_pages == 12


def test_secrets_never_echoed(client):
    assert client.get("/api/secrets").json()["secrets"]["openai_api_key"] == {"source": None, "hint": ""}
    response = client.put(
        "/api/secrets/openai_api_key", json={"value": "sk-abcdef1234", "persist": True}
    )
    assert response.status_code == 200
    assert response.json() == {"source": "keyring", "hint": "1234"}
    listed = client.get("/api/secrets")
    assert listed.json()["secrets"]["openai_api_key"] == {"source": "keyring", "hint": "1234"}
    assert listed.json()["keyring_available"] is True
    assert "sk-abcdef" not in listed.text and "sk-abcdef" not in response.text
    deleted = client.delete("/api/secrets/openai_api_key")
    assert deleted.status_code == 200
    assert client.get("/api/secrets").json()["secrets"]["openai_api_key"]["source"] is None


def test_secret_validation_errors_do_not_echo_the_input(client):
    response = client.put("/api/secrets/openai_api_key", json={"value": ["sk-leaky1234"]})
    assert response.status_code == 422
    assert "sk-leaky" not in response.text
    response = client.put("/api/secrets/openai_api_key", json={"value": "  "})
    assert response.status_code == 422 and response.json()["detail"][0]["loc"][-1] == "value"


def test_secrets_without_keyring(client):
    previous = keyring.get_keyring()
    keyring.set_keyring(keyring.backends.fail.Keyring())
    try:
        assert client.get("/api/secrets").json()["keyring_available"] is False
        response = client.put(
            "/api/secrets/openai_api_key", json={"value": "sk-abcdef1234", "persist": True}
        )
        assert response.status_code == 409
        assert response.json()["code"] == "no_keyring" and response.json()["message"]
        assert "sk-abcdef" not in response.text
        session = client.put(
            "/api/secrets/openai_api_key", json={"value": "sk-abcdef1234", "persist": False}
        )
        assert session.json() == {"source": "session", "hint": "1234"}
    finally:
        keyring.set_keyring(previous)


def test_unknown_secret_is_404(client):
    assert client.put("/api/secrets/nope", json={"value": "abcdefgh1234"}).status_code == 404
    assert client.delete("/api/secrets/nope").status_code == 404


def test_secret_from_environment_is_reported(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env-9999")
    assert client.get("/api/secrets").json()["secrets"]["openai_api_key"] == {
        "source": "env",
        "hint": "9999",
    }


def test_test_images_without_a_key_says_so(client):
    response = client.post("/api/settings/test-images")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False and "OpenAI API key" in body["message"]


def test_test_images_for_a_local_book_says_the_engine_is_missing(client, ctx):
    ctx.prefs = ctx.prefs.model_copy(update={"image_provider": "local"})
    body = client.post("/api/settings/test-images").json()
    # not installed, or no model yet (it depends on this machine): either way it says so
    assert body["ok"] is False and "local image engine is not ready" in body["message"]
    assert "OpenAI" in body["message"]  # offered as an alternative, never used instead


def test_test_images_checks_model_access_and_never_generates(client, ctx):
    import httpx

    from bookcreator.images.openai import OpenAIImageProvider

    client.put("/api/secrets/openai_api_key", json={"value": "sk-secret-value-1234"})
    seen = []

    def respond(request):
        seen.append((request.method, request.url.path, request.headers["authorization"]))
        if request.url.path.endswith("/models/refused"):
            return httpx.Response(401, json={"error": {"message": "bad key sk-secret-value-1234"}})
        return httpx.Response(200, json={"id": "ok"})

    http = httpx.Client(transport=httpx.MockTransport(respond))
    models = ["gpt-image-ok"]
    ctx.image_factory = lambda spec, secrets: OpenAIImageProvider(
        secrets.get("openai_api_key"), models[0], "low", client=http
    )
    body = client.post("/api/settings/test-images").json()
    assert body["ok"] is True and "gpt-image-ok" in body["message"]
    assert seen == [("GET", "/v1/models/gpt-image-ok", "Bearer sk-secret-value-1234")]

    models[0] = "refused"
    body = client.post("/api/settings/test-images").json()
    assert body["ok"] is False and "401" in body["message"] and "secret" not in body["message"]
    assert all(method == "GET" for method, _, _ in seen)


def test_test_text_without_a_key_says_so_and_never_sends_a_prompt(client, ctx):
    ctx.prefs = ctx.prefs.model_copy(update={"text_provider": "anthropic"})
    body = client.post("/api/settings/test-text").json()
    assert body["ok"] is False and "Anthropic API key" in body["message"]


def test_test_text_sends_one_tiny_prompt_and_scrubs_the_key(client, ctx):
    prompts = []

    class Backend:
        def complete(self, system, user):
            prompts.append((system, user))
            return "ok"

    ctx.text_factory = lambda spec, secrets: Backend()
    assert client.post("/api/settings/test-text").json() == {"ok": True, "message": "Connected."}
    assert len(prompts) == 1 and len(prompts[0][1]) < 100

    client.put("/api/secrets/anthropic_api_key", json={"value": "sk-ant-secret-value-1234"})

    class Failing:
        def complete(self, system, user):
            raise RuntimeError("401 for key sk-ant-secret-value-1234")

    ctx.text_factory = lambda spec, secrets: Failing()
    body = client.post("/api/settings/test-text").json()
    assert body["ok"] is False and "sk-ant-secret-value-1234" not in body["message"]


def test_test_backends_use_the_factories_check_and_scrub_keys(client, ctx):
    calls = []

    class Backend:
        def check(self):
            calls.append("text")
            return "Connected."

    ctx.text_factory = lambda spec, secrets: Backend()
    assert client.post("/api/settings/test-text").json() == {"ok": True, "message": "Connected."}
    assert calls == ["text"]

    client.put("/api/secrets/openai_api_key", json={"value": "sk-secret-value-1234"})

    class Failing:
        def check(self):
            raise RuntimeError("401 for key sk-secret-value-1234")

    ctx.image_factory = lambda spec, secrets: Failing()
    body = client.post("/api/settings/test-images").json()
    assert body["ok"] is False
    assert "sk-secret-value" not in body["message"] and "401" in body["message"]


def test_clear_cache_only_touches_the_cache_dir(client, ctx, tmp_path):
    cache = Path(ctx.prefs.cache_dir)
    (cache / "thumbnails").mkdir(parents=True)
    (cache / "thumbnails" / "a.png").write_bytes(b"x")
    (cache / "models" / "m1").mkdir(parents=True)
    (cache / "models" / "m1" / "w.bin").write_bytes(b"x")
    book_id = create_book(client)
    book = Path(ctx.prefs.books_dir) / book_id

    assert client.post("/api/settings/clear-cache").status_code == 200
    assert not (cache / "thumbnails").exists()
    assert (cache / "models" / "m1" / "w.bin").is_file()
    assert cache.is_dir() and (book / BOOK_FILE).is_file()

    assert client.post("/api/settings/clear-cache", json={"models": True}).status_code == 200
    assert list(cache.iterdir()) == []
    assert (book / BOOK_FILE).is_file()


def test_clear_cache_keeps_unrelated_files_in_the_cache_dir(client, ctx, tmp_path):
    """A cache_dir pointed at an existing folder must lose only the app's own subfolders."""
    folder = tmp_path / "Pictures"
    (folder / "thumbnails").mkdir(parents=True)
    (folder / "thumbnails" / "a.png").write_bytes(b"x")
    (folder / "models").mkdir()
    (folder / "models" / "w.bin").write_bytes(b"x")
    (folder / "holiday.jpg").write_bytes(b"x")
    (folder / "albums" / "2024").mkdir(parents=True)
    (folder / "albums" / "2024" / "b.jpg").write_bytes(b"x")
    ctx.prefs.cache_dir = str(folder)

    assert client.post("/api/settings/clear-cache").json()["removed"] == 1
    assert not (folder / "thumbnails").exists()
    assert (folder / "models" / "w.bin").is_file()

    assert client.post("/api/settings/clear-cache", json={"models": True}).json()["removed"] == 1
    assert not (folder / "models").exists()
    assert (folder / "holiday.jpg").is_file()
    assert (folder / "albums" / "2024" / "b.jpg").is_file()


def test_clear_cache_refuses_dangerous_cache_dirs(client, ctx, tmp_path):
    book_id = create_book(client)
    for unsafe in (ctx.prefs.books_dir, str(Path.home()), str(ctx.config_dir), str(tmp_path), "/"):
        ctx.prefs.cache_dir = unsafe
        response = client.post("/api/settings/clear-cache", json={"models": True})
        assert response.status_code == 409, unsafe
        assert response.json()["code"] == "unsafe_cache_dir"
    assert (Path(ctx.prefs.books_dir) / book_id / BOOK_FILE).is_file()


def test_clear_cache_without_a_cache_dir(client, ctx):
    assert not Path(ctx.prefs.cache_dir).exists()
    assert client.post("/api/settings/clear-cache").json()["removed"] == 0


def test_clear_cache_never_follows_symlinks(client, ctx, tmp_path):
    cache = Path(ctx.prefs.cache_dir)
    cache.mkdir()
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "keep.txt").write_text("x")
    os.symlink(precious, cache / "thumbnails")
    os.symlink(precious, cache / "models")
    client.post("/api/settings/clear-cache", json={"models": True})
    assert (precious / "keep.txt").is_file()
    assert not (cache / "thumbnails").is_symlink() and not (cache / "models").is_symlink()


# ---------------------------------------------------------------------- presets


def test_presets_list_and_user_crud(client, ctx):
    listing = client.get("/api/presets").json()
    style = next(s for s in listing["styles"] if s["id"] == "watercolor")
    assert style["builtin"] is True and style["user"] is False
    assert {f["id"] for f in listing["formats"]} >= {"square-picture-book", "a4-comic"}

    custom = {k: v for k, v in style.items() if k not in ("builtin", "user")}
    custom["id"] = "my-style"
    custom["name"] = "My style"
    assert client.put("/api/presets/style/my-style", json=custom).status_code == 200
    listing = client.get("/api/presets").json()
    mine = next(s for s in listing["styles"] if s["id"] == "my-style")
    assert mine["name"] == "My style" and mine["user"] is True and mine["builtin"] is False
    assert (ctx.presets_dir / "styles" / "my-style.yaml").is_file()

    assert client.delete("/api/presets/style/my-style").status_code == 200
    assert not (ctx.presets_dir / "styles" / "my-style.yaml").exists()
    assert client.delete("/api/presets/style/my-style").status_code == 404


def test_preset_validation_and_builtin_delete(client):
    listing = client.get("/api/presets").json()
    style = {k: v for k, v in listing["styles"][0].items() if k not in ("builtin", "user")}
    mismatch = client.put("/api/presets/style/other-id", json=style)
    assert mismatch.status_code == 422 and mismatch.json()["detail"][0]["loc"][-1] == "id"
    broken = {**style, "name": 5}
    response = client.put(f"/api/presets/style/{style['id']}", json=broken)
    assert response.status_code == 422 and response.json()["detail"][0]["loc"][-1] == "name"
    assert client.put("/api/presets/nonsense/x", json=style).status_code == 404
    refused = client.delete(f"/api/presets/style/{style['id']}")
    assert refused.status_code == 409 and refused.json()["code"] == "builtin_preset"


def test_preset_override_can_be_removed_again(client, ctx):
    style = next(s for s in client.get("/api/presets").json()["styles"] if s["id"] == "watercolor")
    override = {k: v for k, v in style.items() if k not in ("builtin", "user", "sample_url")}
    override["name"] = "Changed"
    refused = client.put("/api/presets/style/watercolor", json=override)  # a built-in is read-only
    assert refused.status_code == 409 and refused.json()["code"] == "builtin_preset"
    import yaml  # the override is a file the author drops into the presets folder

    (ctx.presets_dir / "styles").mkdir(parents=True)
    (ctx.presets_dir / "styles" / "watercolor.yaml").write_text(yaml.safe_dump(override), encoding="utf-8")
    changed = next(s for s in client.get("/api/presets").json()["styles"] if s["id"] == "watercolor")
    assert changed["name"] == "Changed" and changed["builtin"] and changed["user"]
    assert client.delete("/api/presets/style/watercolor").status_code == 200
    restored = next(s for s in client.get("/api/presets").json()["styles"] if s["id"] == "watercolor")
    assert restored["name"] == style["name"]


def test_open_presets_folder(client, ctx, monkeypatch):
    opened = []
    monkeypatch.setattr("bookcreator.api.routes.presets.open_in_file_manager", opened.append)
    response = client.post("/api/presets/open-folder")
    assert response.status_code == 200
    assert opened == [ctx.presets_dir]
    assert ctx.presets_dir.is_dir()
