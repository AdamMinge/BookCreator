import json
import re
import sys
import threading
import time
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
        assert ok.status_code == 200 and ok.json() == {"books": [], "test_mode": False}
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


class FakeWindow:
    """Records what the launcher asks of the window; `answer` plays the page's reply."""

    def __init__(self, reply="finish", fail=None):
        self.reply, self.fail = reply, fail
        self.scripts, self.destroyed = [], 0
        self.threads = []

    def evaluate_js(self, script, callback=None):
        self.threads.append(threading.current_thread())
        self.scripts.append(script)
        if self.fail:
            raise self.fail
        if self.reply is not None:
            callback(json.dumps(self.reply))
        return "true"

    def destroy(self):
        self.destroyed += 1


def make_guard(tmp_path, window, active=True):
    ctx = make_ctx(tmp_path)
    ctx.has_active_jobs = lambda: active
    stops = []
    ctx.stop_jobs = stops.append
    done = threading.Event()
    original_destroy = window.destroy

    def destroy():
        original_destroy()
        done.set()

    window.destroy = destroy
    guard = launcher.CloseGuard(window, ctx)
    return guard, stops, done


def test_closing_with_nothing_running_just_closes(tmp_path):
    window = FakeWindow()
    guard, stops, _ = make_guard(tmp_path, window, active=False)
    assert guard.on_closing() is True
    assert window.scripts == [] and stops == []


def test_closing_with_work_running_is_cancelled_then_asks_the_page_from_another_thread(tmp_path):
    window = FakeWindow(reply="finish")
    guard, stops, done = make_guard(tmp_path, window)
    assert guard.on_closing() is False  # the GUI thread is never blocked on the page
    assert done.wait(5)
    assert len(window.scripts) == 1 and "bookcreatorBeforeClose" in window.scripts[0]
    assert window.threads[0] is not threading.current_thread()
    assert stops == ["finish"] and window.destroyed == 1
    assert guard.on_closing() is True  # the destroy() that follows must not be stopped again


def test_cancel_stops_the_work_and_closes(tmp_path):
    window = FakeWindow(reply="cancel")
    guard, stops, done = make_guard(tmp_path, window)
    assert guard.on_closing() is False
    assert done.wait(5)
    assert stops == ["cancel"] and window.destroyed == 1


def test_stay_keeps_the_window_open_and_allows_asking_again(tmp_path):
    window = FakeWindow(reply="stay")
    guard, stops, done = make_guard(tmp_path, window)
    assert guard.on_closing() is False
    deadline = time.monotonic() + 5
    while len(window.scripts) < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not done.wait(0.2)
    assert stops == [] and window.destroyed == 0
    window.reply = "finish"
    assert guard.on_closing() is False  # asks again
    assert done.wait(5)
    assert stops == ["finish"]


def test_a_second_close_while_the_question_is_open_does_not_ask_twice(tmp_path):
    window = FakeWindow(reply=None)  # the page has not answered yet
    guard, stops, _ = make_guard(tmp_path, window)
    assert guard.on_closing() is False
    assert guard.on_closing() is False
    deadline = time.monotonic() + 5
    while not window.scripts and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.1)
    assert len(window.scripts) == 1


def test_an_unanswerable_page_cancels_the_work_and_still_closes(tmp_path):
    window = FakeWindow(fail=RuntimeError("no js"))
    guard, stops, done = make_guard(tmp_path, window)
    assert guard.on_closing() is False
    assert done.wait(5)
    assert stops == ["cancel"] and window.destroyed == 1


def test_unexpected_answers_are_treated_as_stay(tmp_path):
    window = FakeWindow(reply="banana")
    guard, stops, done = make_guard(tmp_path, window)
    assert guard.on_closing() is False
    assert not done.wait(0.3)
    assert stops == [] and window.destroyed == 0


def test_the_script_always_returns_a_promise_even_if_the_hook_is_missing():
    script = launcher.BEFORE_CLOSE_JS
    assert script.startswith("Promise.resolve(") and "typeof window.bookcreatorBeforeClose" in script


def test_stop_jobs_reaches_every_open_book(tmp_path):
    ctx = make_ctx(tmp_path)
    spec = new_book_spec(ctx.prefs, "T", "square-picture-book", "anime-film", ctx.presets_dir)
    store = BookStore.create(tmp_path / "t", spec)
    book = OpenBook(store, ctx)
    seen = []
    book.stop_jobs = lambda mode, timeout=None: seen.append(mode)
    ctx.open_books["t"] = book
    ctx.stop_jobs("cancel")
    assert seen == ["cancel"]
    ctx.shutdown()


def test_the_server_never_writes_an_access_log(tmp_path, monkeypatch):
    # an access log would print "/?token=..." (the launch URL) once log_level is raised to info
    seen = {}
    real_config = launcher.uvicorn.Config

    def recording(*args, **kwargs):
        seen.update(kwargs)
        return real_config(*args, **kwargs)

    monkeypatch.setattr(launcher.uvicorn, "Config", recording)
    server = launcher.start_server(make_ctx(tmp_path))
    server.stop()
    assert seen["access_log"] is False


class DialogWindow:
    def __init__(self, result):
        self.result, self.calls = result, []

    def create_file_dialog(self, dialog_type, directory="", **kwargs):
        self.calls.append((dialog_type, directory, kwargs))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_choose_folder_returns_the_picked_folder_and_starts_where_asked(tmp_path):
    window = DialogWindow([str(tmp_path / "picked")])
    api = launcher.DesktopApi("FOLDER")
    api._bind(window)
    assert api.choose_folder(str(tmp_path)) == str(tmp_path / "picked")
    assert window.calls == [("FOLDER", str(tmp_path), {"allow_multiple": False})]


def test_choose_folder_starts_at_the_nearest_existing_parent(tmp_path):
    window = DialogWindow([str(tmp_path)])
    api = launcher.DesktopApi("FOLDER")
    api._bind(window)
    api.choose_folder(str(tmp_path / "not" / "there"))
    assert window.calls[0][1] == str(tmp_path)
    api.choose_folder(None)
    assert window.calls[1][1] == ""


def test_choose_folder_returns_none_when_cancelled_or_unavailable():
    api = launcher.DesktopApi("FOLDER")
    assert api.choose_folder(None) is None  # no window yet
    for result in (None, [], ()):
        api._bind(DialogWindow(result))
        assert api.choose_folder(None) is None
    api._bind(DialogWindow(RuntimeError("no dialog")))
    assert api.choose_folder(None) is None


def test_the_js_api_exposes_nothing_but_choose_folder():
    public = [n for n in vars(launcher.DesktopApi) if not n.startswith("_")]
    # pywebview offers every public method and attribute to the page
    assert public == ["choose_folder"]
    assert not [n for n in vars(launcher.DesktopApi("F")) if not n.startswith("_")]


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

    fake = types.SimpleNamespace(
        create_window=create_window, start=start, FileDialog=types.SimpleNamespace(FOLDER="FOLDER")
    )
    monkeypatch.setitem(sys.modules, "webview", fake)
    launcher.main([])
    title, url, kwargs = calls["window"]
    api = kwargs.pop("js_api")
    assert isinstance(api, launcher.DesktopApi)
    assert title == "BookCreator"
    # it opens at its own size, which is bigger than the smallest it may shrink to
    assert kwargs == {"min_size": (960, 640), "width": 1280, "height": 800}
    assert launcher.DEFAULT_WINDOW_SIZE == (1280, 800)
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
        FileDialog=types.SimpleNamespace(FOLDER="FOLDER"),
    )
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(builtins, "__import__", recording_import)
    monkeypatch.setattr(launcher, "default_context", lambda: make_ctx(tmp_path))
    launcher.main([])
    assert order == ["configure", "import webview"]


# ------------------------------------------------------------------ closing events are logged


def closing_records(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "bookcreator.app" and "closing" in r.getMessage()]


def test_every_closing_event_is_logged_with_the_decision_a_time_and_a_stack(tmp_path, caplog):
    import logging

    window = FakeWindow(reply="stay")
    guard, _, _ = make_guard(tmp_path, window, active=True)
    with caplog.at_level(logging.DEBUG, logger="bookcreator.app"):
        assert guard.on_closing() is False  # work is running: the close is cancelled and asked about
        guard.ctx.has_active_jobs = lambda: False
        assert guard.on_closing() is True  # nothing running: it goes through
    first, second = closing_records(caplog)
    assert "cancelled" in first and "work is running" in first
    assert "allowed" in second and "nothing is running" in second
    for line in (first, second):
        assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", line)  # a timestamp
        assert "test_every_closing_event" in line  # the stack shows who called


def test_a_confirmed_close_is_logged_as_ours(tmp_path, caplog):
    import logging

    window = FakeWindow(reply="cancel")
    guard, _, done = make_guard(tmp_path, window)
    guard.on_closing()
    assert done.wait(5)
    with caplog.at_level(logging.DEBUG, logger="bookcreator.app"):
        assert guard.on_closing() is True
    assert "confirmed by the app" in closing_records(caplog)[-1]


def test_debug_flag(monkeypatch):
    assert launcher.parse_args([]).debug is False
    assert launcher.parse_args(["--debug"]).debug is True


def test_debug_flag_turns_on_debug_logging_for_the_app_only(tmp_path, monkeypatch):
    """--debug logs the app's own records at debug level. The root logger stays at WARNING, so that
    the Anthropic and OpenAI libraries (which log full request options: prompts, and photos for
    characters that opted in) never print to the terminal."""
    import logging

    ctx = make_ctx(tmp_path)
    monkeypatch.setattr(launcher, "default_context", lambda: ctx)
    seen = {}
    app_logger = logging.getLogger("bookcreator")
    root = logging.getLogger()
    before = (root.level, list(root.handlers), app_logger.level, list(app_logger.handlers), app_logger.propagate)

    class Closing:
        def __iadd__(self, handler):
            return self

    window = types.SimpleNamespace(events=types.SimpleNamespace(closing=Closing()))

    def started(**kwargs):
        seen["root"] = root.getEffectiveLevel()
        seen["app"] = app_logger.getEffectiveLevel()
        seen["sdk"] = logging.getLogger("openai").getEffectiveLevel()
        seen["handlers"] = list(app_logger.handlers)
        seen["propagate"] = app_logger.propagate

    fake = types.SimpleNamespace(
        create_window=lambda *a, **k: window,
        start=started,
        FileDialog=types.SimpleNamespace(FOLDER="FOLDER"),
    )
    monkeypatch.setitem(sys.modules, "webview", fake)
    try:
        launcher.main(["--debug"])
    finally:
        for handler in list(app_logger.handlers):
            if handler not in before[3]:
                app_logger.removeHandler(handler)
        app_logger.setLevel(before[2])
        app_logger.propagate = before[4]
    assert seen["app"] == logging.DEBUG
    assert seen["root"] >= logging.WARNING and seen["sdk"] >= logging.WARNING
    assert len(seen["handlers"]) == len(before[3]) + 1 and seen["propagate"] is False
    assert (root.level, list(root.handlers)) == (before[0], before[1])  # the root logger was never touched


def test_without_debug_the_loggers_are_left_alone(tmp_path, monkeypatch):
    import logging

    ctx = make_ctx(tmp_path)
    monkeypatch.setattr(launcher, "default_context", lambda: ctx)
    app_logger = logging.getLogger("bookcreator")
    handlers = list(app_logger.handlers)

    class Closing:
        def __iadd__(self, handler):
            return self

    window = types.SimpleNamespace(events=types.SimpleNamespace(closing=Closing()))
    fake = types.SimpleNamespace(
        create_window=lambda *a, **k: window,
        start=lambda **k: None,
        FileDialog=types.SimpleNamespace(FOLDER="FOLDER"),
    )
    monkeypatch.setitem(sys.modules, "webview", fake)
    launcher.main([])
    assert list(app_logger.handlers) == handlers


def test_the_window_may_shrink_to_the_compact_layouts():
    # below 1100 px and 880 px wide the page has compact layouts; the window has to be able to show them
    assert launcher.MIN_WINDOW_SIZE == (960, 640)
