"""The FastAPI app: security first, then the routes, then the built web UI.

Security (every HTTP request and WebSocket, no exceptions):
  * `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (stops DNS rebinding);
  * `Origin`, when sent, must be `http://<that host>` (stops other web pages using the API);
  * a valid token must come in the `X-BookCreator-Token` header or the cookie.
The one way in without either is `GET /?token=<token>`, which sets the cookie and serves the UI.
"""

from __future__ import annotations

import asyncio
import secrets
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Receive, Scope, Send

from bookcreator.api.deps import ApiError, FieldErrors
from bookcreator.api.events import EventHub
from bookcreator.api.routes import (
    books,
    characters,
    engine,
    export,
    files,
    images,
    jobs,
    layout,
    library,
    local,
    openai_key,
    places,
    plan,
    presets,
    settings,
    story,
)
from bookcreator.context import AppContext
from bookcreator.core.store import BookChangedOnDisk, BookError

TOKEN_HEADER = "x-bookcreator-token"
TOKEN_COOKIE = "bookcreator_token"
DEFAULT_WEB_DIST = Path(__file__).resolve().parent.parent / "web_dist"

NOT_BUILT_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>BookCreator</title></head>
<body style="font-family: sans-serif; margin: 3rem;">
<h1>BookCreator</h1>
<p>Web UI not built: run npm --prefix web ci && npm --prefix web run build</p>
</body></html>
"""


def _same(given: str | None, expected: str) -> bool:
    return given is not None and secrets.compare_digest(given.encode(), expected.encode())


class SecurityMiddleware:
    """Pure ASGI, so that it covers WebSockets as well as HTTP."""

    def __init__(self, app: ASGIApp, token: str, port: int):
        self.app = app
        self.token = token
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _refusal(self, scope: Scope) -> str | None:
        """Why this request is refused (a fixed text, never anything the client sent), or None."""
        conn = HTTPConnection(scope)
        host = conn.headers.get("host", "").lower()
        if host not in self.hosts:
            return "Host not allowed"
        origin = conn.headers.get("origin")
        if origin is not None and origin != f"http://{host}":
            return "Origin not allowed"
        if _same(conn.headers.get(TOKEN_HEADER), self.token):
            return None
        if _same(conn.cookies.get(TOKEN_COOKIE), self.token):
            return None
        if scope["type"] == "websocket" and _same(self._query_token(conn), self.token):
            return None
        if (
            scope["type"] == "http"
            and scope["method"] == "GET"
            and scope["path"] == "/"
            and _same(self._query_token(conn), self.token)
        ):
            return None
        return "A valid token is required"

    @staticmethod
    def _query_token(conn: HTTPConnection) -> str | None:
        values = parse_qs(conn.url.query).get("token")
        return values[0] if values else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        reason = self._refusal(scope)
        if reason is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await receive()  # the connect message; closing before accepting answers 403
            await send({"type": "websocket.close", "code": 1008})
        else:
            response = JSONResponse({"code": "forbidden", "message": reason}, status_code=403)
            await response(scope, receive, send)


def create_app(
    ctx: AppContext, token: str, port: int, web_dist: Path | None = None
) -> FastAPI:
    web_dist = DEFAULT_WEB_DIST if web_dist is None else Path(web_dist)
    app = FastAPI(title="BookCreator", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = ctx
    app.state.events = hub = EventHub()
    ctx.publish = hub.publish

    @app.exception_handler(ApiError)
    async def _api_error(request, exc: ApiError) -> JSONResponse:
        return JSONResponse({**exc.details, "code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(BookChangedOnDisk)
    async def _changed(request, exc: BookChangedOnDisk) -> JSONResponse:
        return JSONResponse({"code": "changed_on_disk", "message": str(exc)}, status_code=409)

    @app.exception_handler(BookError)
    async def _book_error(request, exc: BookError) -> JSONResponse:
        return JSONResponse({"code": "book_error", "message": str(exc)}, status_code=400)

    @app.exception_handler(FieldErrors)
    async def _field_errors(request, exc: FieldErrors) -> JSONResponse:
        return JSONResponse({"detail": exc.errors}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def _invalid_request(request, exc: RequestValidationError) -> JSONResponse:
        # Only where and why: FastAPI's default also repeats the input, which may be a secret.
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    for module in (settings, library, books, presets, jobs, characters, places, story, plan, layout, images, files, export, local, engine, openai_key):
        app.include_router(module.router, prefix="/api")

    @app.websocket("/api/events")
    async def _events(websocket: WebSocket) -> None:
        subscription = hub.subscribe(websocket.query_params.get("book_id"))
        await websocket.accept()

        async def pump() -> None:
            while True:
                await websocket.send_json(await subscription.queue.get())

        async def watch_for_disconnect() -> None:
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass

        tasks = [asyncio.create_task(pump()), asyncio.create_task(watch_for_disconnect())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            hub.unsubscribe(subscription)
            for task in tasks:
                task.add_done_callback(lambda t: t.cancelled() or t.exception())  # seen: the client is gone
                task.cancel()
            # Not `gather`: cancelled here, it raises a CancelledError without the message by which
            # anyio knows its own cancellation, which then escapes the cancel scope.
            await asyncio.wait(tasks)

    index = web_dist / "index.html"

    @app.get("/", include_in_schema=False)
    def _index(request: Request) -> Response:
        response: Response
        if index.is_file():
            response = FileResponse(index, media_type="text/html")
        else:
            response = HTMLResponse(NOT_BUILT_HTML)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        if _same(request.query_params.get("token"), token):
            response.set_cookie(
                TOKEN_COOKIE, token, httponly=True, samesite="strict", path="/"
            )
        return response

    if web_dist.is_dir():
        app.mount("/", StaticFiles(directory=web_dist), name="web")

    app.add_middleware(SecurityMiddleware, token=token, port=port)
    return app
