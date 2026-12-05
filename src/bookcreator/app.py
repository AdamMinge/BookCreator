"""The desktop launcher: a local API server in a background thread, shown in a native window."""

from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any

import uvicorn

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, default_context

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
WINDOW_TITLE = "BookCreator"
MIN_WINDOW_SIZE = (1280, 800)
_START_TIMEOUT = 15.0
_STOP_TIMEOUT = 10.0
CONFIRM_QUIT_JS = (
    "window.confirm('Pages are still being generated. Quit anyway? "
    "Unfinished work is kept; the running step is cancelled.')"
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


def confirm_quit(window: Any, ctx: AppContext) -> bool:
    """True if the window may close: nothing is running, or the user agreed in the UI."""
    if not ctx.has_active_jobs():
        return True
    try:
        return bool(window.evaluate_js(CONFIRM_QUIT_JS))
    except Exception:  # a window we cannot ask must still be closable
        log.warning("Could not ask before quitting", exc_info=True)
        return True


def configure_qt_environment() -> None:
    """Settings Qt needs on some hosts. Anything the user has set themselves is kept.

    On GNOME hosts whose settings-daemon schema lacks the `antialiasing` key, Qt's default GNOME
    platform theme aborts the whole process (GLib-GIO-ERROR, exit 134) when the first QApplication
    starts. Qt's built-in "generic" theme does not read those settings.
    """
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "generic")


def main() -> None:
    configure_qt_environment()  # before Qt is imported or started
    import webview  # imported here: it loads Qt, which tests and the API never need

    ctx = default_context()
    server = start_server(ctx)
    try:
        window = webview.create_window(
            WINDOW_TITLE, server.window_url, min_size=MIN_WINDOW_SIZE
        )
        window.events.closing += lambda: confirm_quit(window, ctx)
        webview.start(gui="qt")
    finally:
        ctx.shutdown()
        server.stop()


if __name__ == "__main__":
    main()
