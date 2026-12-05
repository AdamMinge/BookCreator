import sys
import threading
import types

import httpx

from bookcreator import app as launcher
from bookcreator.context import AppContext
from bookcreator.core.store import BookStore
from bookcreator.services import OpenBook
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.settings.secrets import Secrets


def make_ctx(tmp_path) -> AppContext:
    config = tmp_path / "config"
    return AppContext(
        config_dir=config,
        prefs=Preferences(books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")),
        secrets=Secrets(),
        library=Library(config),
        presets_dir=config / "presets",
    )


def server_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "bookcreator-api"]


def test_start_server_serves_the_api_and_stops_cleanly(tmp_path):
    ctx = make_ctx(tmp_path)
    server = launcher.start_server(ctx, token="launch-token")
    try:
        assert server.url.startswith("http://127.0.0.1:") and server.window_url.endswith("?token=launch-token")
        assert httpx.get(f"{server.url}/api/library").status_code == 403
        ok = httpx.get(f"{server.url}/api/library", headers={"X-BookCreator-Token": "launch-token"})
        assert ok.status_code == 200 and ok.json() == {"books": []}
        # the real thing, with a WebSocket: an event published by a worker thread arrives
        import websockets.sync.client as ws_client

        with ws_client.connect(
            f"ws://127.0.0.1:{server.port}/api/events?token=launch-token"
        ) as ws:
            ctx.publish("b", {"type": "ping"})
            assert '"ping"' in ws.recv(timeout=5)
    finally:
        server.stop()
    assert not server_threads()
    assert not server.thread.is_alive()


def test_servers_use_different_ports_and_tokens(tmp_path):
    first = launcher.start_server(make_ctx(tmp_path))
    second = launcher.start_server(make_ctx(tmp_path))
    try:
        assert first.port != second.port and first.token != second.token
        assert len(first.token) >= 32
    finally:
        first.stop()
        second.stop()
    assert not server_threads()


def test_shutdown_closes_books_and_is_repeatable(tmp_path):
    ctx = make_ctx(tmp_path)
    spec = new_book_spec(ctx.prefs, "T", "square-picture-book", "anime-film", ctx.presets_dir)
    store = BookStore.create(tmp_path / "t", spec)
    ctx.open_books["t"] = OpenBook(store, ctx)
    assert not ctx.has_active_jobs()
    ctx.shutdown()
    ctx.shutdown()
    assert ctx.open_books == {} and store.read_only
    with BookStore.open(tmp_path / "t") as again:  # the lock was released
        assert again.read_only is False


def test_confirm_quit(tmp_path):
    ctx = make_ctx(tmp_path)

    class Window:
        def __init__(self, answer):
            self.answer, self.asked = answer, 0

        def evaluate_js(self, js):
            self.asked += 1
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    idle = Window(False)
    assert launcher.confirm_quit(idle, ctx) is True and idle.asked == 0  # nothing running: no prompt

    ctx.has_active_jobs = lambda: True
    assert launcher.confirm_quit(Window(True), ctx) is True
    assert launcher.confirm_quit(Window(False), ctx) is False
    assert launcher.confirm_quit(Window(RuntimeError("no js")), ctx) is True


def test_main_opens_a_window_and_cleans_up(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    monkeypatch.setattr(launcher, "default_context", lambda: ctx)
    calls = {}

    class Closing:
        def __init__(self):
            self.handlers = []

        def __iadd__(self, handler):
            self.handlers.append(handler)
            return self

    window = types.SimpleNamespace(events=types.SimpleNamespace(closing=Closing()))

    def create_window(title, url, **kwargs):
        calls["window"] = (title, url, kwargs)
        return window

    def start(**kwargs):
        calls["start"] = kwargs
        title, url, _ = calls["window"]
        token = url.split("?token=")[1]
        calls["status"] = httpx.get(url.split("/?")[0] + "/api/library").status_code
        calls["status_with_token"] = httpx.get(
            url.split("/?")[0] + "/api/library", headers={"X-BookCreator-Token": token}
        ).status_code

    fake = types.SimpleNamespace(create_window=create_window, start=start)
    monkeypatch.setitem(sys.modules, "webview", fake)
    launcher.main()
    title, url, kwargs = calls["window"]
    assert title == "BookCreator" and kwargs == {"min_size": (1280, 800)}
    assert url.startswith("http://127.0.0.1:") and "/?token=" in url
    assert calls["start"] == {"gui": "qt"}
    assert (calls["status"], calls["status_with_token"]) == (403, 200)
    assert len(window.events.closing.handlers) == 1
    assert window.events.closing.handlers[0]() is True
    assert not server_threads()


def test_qt_platform_theme_defaults_to_generic_but_respects_the_user(monkeypatch):
    monkeypatch.delenv("QT_QPA_PLATFORMTHEME", raising=False)
    launcher.configure_qt_environment()
    assert launcher.os.environ["QT_QPA_PLATFORMTHEME"] == "generic"

    monkeypatch.setenv("QT_QPA_PLATFORMTHEME", "gtk3")
    launcher.configure_qt_environment()
    assert launcher.os.environ["QT_QPA_PLATFORMTHEME"] == "gtk3"


def test_main_configures_qt_before_importing_webview(tmp_path, monkeypatch):
    import builtins

    order = []
    monkeypatch.setattr(launcher, "configure_qt_environment", lambda: order.append("configure"))
    real_import = builtins.__import__

    def recording_import(name, *args, **kwargs):
        if name == "webview":
            order.append("import webview")
        return real_import(name, *args, **kwargs)

    class Closing:
        def __iadd__(self, handler):
            return self

    fake = types.SimpleNamespace(
        create_window=lambda *a, **k: types.SimpleNamespace(
            events=types.SimpleNamespace(closing=Closing())
        ),
        start=lambda **k: None,
    )
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(builtins, "__import__", recording_import)
    monkeypatch.setattr(launcher, "default_context", lambda: make_ctx(tmp_path))
    launcher.main()
    assert order == ["configure", "import webview"]
