"""The desktop launcher: a local API server in a background thread, shown in a native window."""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import socket
import threading
import time
import traceback
from datetime import datetime
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import uvicorn

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, default_context

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
WINDOW_TITLE = "BookCreator"
MIN_WINDOW_SIZE = (960, 640)
# What the window opens at (pywebview would pick 800x600, which Qt then raises to the minimum).
DEFAULT_WINDOW_SIZE = (1280, 800)
_START_TIMEOUT = 15.0
_STOP_TIMEOUT = 10.0
# The page answers "finish", "cancel" or "stay". It always returns a promise, so that a page
# without the hook (still loading, or broken) answers "cancel" instead of leaving the user
# unable to close the window.
BEFORE_CLOSE_JS = (
    "Promise.resolve(typeof window.bookcreatorBeforeClose === 'function' "
    "? window.bookcreatorBeforeClose() : 'cancel')"
)


@dataclass
class RunningServer:
    server: uvicorn.Server
    thread: threading.Thread
    port: int
    token: str

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}"

    @property
    def window_url(self) -> str:
        return f"{self.url}/?token={self.token}"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(_STOP_TIMEOUT)


def start_server(ctx: AppContext, token: str | None = None) -> RunningServer:
    """Serve the API on a free local port in a background thread; returns once it answers.

    The listening socket is opened here, so the port is known and cannot be taken by another
    program between choosing it and listening on it.
    """
    token = token or secrets.token_urlsafe(32)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind((HOST, 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(
        create_app(ctx, token, port),
        host=HOST,
        port=port,
        log_level="warning",
        access_log=False,  # an access log would print the launch URL, which carries the token
        ws="websockets-sansio",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, name="bookcreator-api", daemon=True
    )
    thread.start()
    deadline = time.monotonic() + _START_TIMEOUT
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            server.should_exit = True
            thread.join(_STOP_TIMEOUT)
            sock.close()
            raise RuntimeError("The local BookCreator server did not start")
        time.sleep(0.02)
    return RunningServer(server, thread, port, token)


class DesktopApi:
    """What the page may ask of the desktop shell (pywebview `js_api`).

    Everything public here is callable from the page, so it holds only what the UI needs, and its
    state is private (pywebview would otherwise expose it too).
    """

    def __init__(self, folder_dialog: Any):
        self._folder_dialog = folder_dialog
        self._window: Any = None

    def _bind(self, window: Any) -> None:
        self._window = window

    def choose_folder(self, start: str | None = None) -> str | None:
        """Show the system folder picker; the chosen folder, or None if cancelled."""
        if self._window is None:
            return None
        directory = ""
        if start:
            nearest = Path(start).expanduser()
            while not nearest.is_dir() and nearest != nearest.parent:
                nearest = nearest.parent
            directory = str(nearest) if nearest.is_dir() else ""
        try:
            chosen = self._window.create_file_dialog(
                self._folder_dialog, directory=directory, allow_multiple=False
            )
        except Exception:  # no dialog is not a reason to fail; the text box still works
            log.warning("Could not show the folder picker", exc_info=True)
            return None
        return str(chosen[0]) if chosen else None


class CloseGuard:
    """What closing the window does while work is running.

    The `closing` event runs on the GUI thread, which must never wait for the page (on Qt the
    page's JavaScript is run by that same thread, so waiting would deadlock). So with work
    running the close is cancelled at once, and the question goes to the page from another
    thread. The page answers "finish" (finish the current item, then quit), "cancel" (stop the
    work, then quit) or "stay". For the first two the backend is told, then the window is
    destroyed; `destroy()` raises `closing` again, which is let through.
    """

    def __init__(self, window: Any, ctx: AppContext):
        self.window = window
        self.ctx = ctx
        self._lock = threading.Lock()
        self._asking = False
        self._confirmed = False

    def on_closing(self) -> bool:
        """The `closing` handler. False cancels the close.

        Every call is logged at debug level (see `_log_closing`): in earlier testing the window
        closed by itself while idle, and the log says who asked, when and what was decided."""
        if self._confirmed:
            self._log_closing(True, "confirmed by the app (the answer to its own question)")
            return True
        if not self.ctx.has_active_jobs():
            self._log_closing(True, "nothing is running")
            return True
        with self._lock:
            if self._asking:  # the question is already on screen
                self._log_closing(False, "work is running and the question is already on screen")
                return False
            self._asking = True
        self._log_closing(False, "work is running; asking the page what to do")
        self._in_thread(self._ask)
        return False

    @staticmethod
    def _log_closing(allowed: bool, reason: str) -> None:
        """One debug record per `closing` event: a timestamp, the decision and a short stack."""
        if not log.isEnabledFor(logging.DEBUG):
            return
        stack = " <- ".join(
            f"{Path(frame.filename).name}:{frame.lineno} {frame.name}"
            for frame in reversed(traceback.extract_stack(limit=8)[:-2])
        )
        log.debug(
            "closing event at %s: %s (%s); thread %s; stack: %s",
            datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "allowed" if allowed else "cancelled",
            reason,
            threading.current_thread().name,
            stack,
        )

    @staticmethod
    def _in_thread(target: Callable[[], None]) -> None:
        threading.Thread(target=target, name="bookcreator-close", daemon=True).start()

    def _ask(self) -> None:
        try:
            self.window.evaluate_js(BEFORE_CLOSE_JS, self._answered)
        except Exception:  # a window we cannot ask must still be closable
            log.warning("Could not ask before quitting", exc_info=True)
            self._leave("cancel")

    def _answered(self, raw: Any) -> None:
        """Called with the page's answer (JSON text) on a thread of the web view."""
        choice = raw
        if isinstance(raw, str):
            try:
                choice = json.loads(raw)
            except ValueError:
                choice = raw
        if choice in ("finish", "cancel"):
            self._in_thread(lambda: self._leave(choice))  # "finish" may take a while
        else:  # "stay", or anything unexpected: never quit on a doubtful answer
            with self._lock:
                self._asking = False

    def _leave(self, mode: Literal["finish", "cancel"]) -> None:
        try:
            self.ctx.stop_jobs(mode)
        except Exception:
            log.warning("Stopping the running work failed", exc_info=True)
        self._confirmed = True
        self.window.destroy()


def configure_qt_environment() -> None:
    """Settings Qt needs on some hosts. Anything the user has set themselves is kept.

    On GNOME hosts whose settings-daemon schema lacks the `antialiasing` key, Qt's default GNOME
    platform theme aborts the whole process (GLib-GIO-ERROR, exit 134) when the first QApplication
    starts. Qt's built-in "generic" theme does not read those settings.
    """
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "generic")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="bookcreator", description="Make picture books and comics with AI.")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="log what the app does at debug level, including every window close event",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.debug:
        # Debug level for the app's own records only, on a handler of their own (stderr, the
        # terminal the app was started from; timestamps are in the records). The root logger stays
        # at WARNING: the Anthropic and OpenAI libraries log full request options at debug level
        # (prompts, and the photos of characters that opted in), and those must never be printed.
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        app_logger = logging.getLogger("bookcreator")
        app_logger.addHandler(handler)
        app_logger.setLevel(logging.DEBUG)
        app_logger.propagate = False
    configure_qt_environment()  # before Qt is imported or started
    import webview  # imported here: it loads Qt, which tests and the API never need

    ctx = default_context()
    server = start_server(ctx)
    log.debug("serving on %s", server.url)  # no token: it would end up in a log
    try:
        dialogs = getattr(webview, "FileDialog", None)
        api = DesktopApi(dialogs.FOLDER if dialogs else webview.FOLDER_DIALOG)
        window = webview.create_window(
            WINDOW_TITLE,
            server.window_url,
            width=DEFAULT_WINDOW_SIZE[0],
            height=DEFAULT_WINDOW_SIZE[1],
            min_size=MIN_WINDOW_SIZE,
            js_api=api,
        )
        api._bind(window)
        window.events.closing += CloseGuard(window, ctx).on_closing
        webview.start(gui="qt")
    finally:
        log.debug("the window is gone; shutting down")
        ctx.shutdown()
        server.stop()


if __name__ == "__main__":
    main()
