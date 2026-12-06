"""Preview, checks and export of the book, and opening an export.

Reading (preview, checks, the list of exports, opening a file) works on a read-only book too.
Exporting writes into the book folder, so it refuses a read-only book with 409 `read_only`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from bookcreator.api.deps import ApiError, get_book, get_ctx, service_errors, writable_book
from bookcreator.context import AppContext
from bookcreator.core.store import BookError
from bookcreator.render.fetch import FONT_DIR, font_names
from bookcreator.services import export as service

router = APIRouter()

# The preview is shown in a sandboxed frame: it needs its own pictures and fonts, nothing else.
PREVIEW_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; font-src 'self'; style-src 'unsafe-inline'",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: bool = False
    formats: list[Literal["pdf", "html"]] = Field(default_factory=lambda: ["pdf", "html"], min_length=1)


class OpenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=4096)


@router.get("/fonts/{name}")
def font(name: str) -> FileResponse:
    """The bundled fonts, so that the preview (in the browser) uses the same ones as the PDF."""
    if name not in font_names():
        raise ApiError(404, "not_found", "No such font.")
    return FileResponse(
        FONT_DIR / name,
        media_type="font/ttf",
        headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/books/{book_id}/preview")
def preview(
    book_id: str, page: int | None = Query(default=None, ge=1), ctx: AppContext = Depends(get_ctx)
) -> HTMLResponse:
    """The whole book, or page `page` (with the other half of a spread), as HTML."""
    book = get_book(ctx, book_id)
    with service_errors():
        return HTMLResponse(service.preview_html(book, page), headers=PREVIEW_HEADERS)


@router.get("/books/{book_id}/preview/pages")
def preview_pages(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """The pages of the PDF in order, so that the UI knows which numbers `preview` takes."""
    return {"pages": service.sheet_list(get_book(ctx, book_id))}


@router.get("/books/{book_id}/checks")
def checks(book_id: str, draft: bool = False, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return service.checks_view(get_book(ctx, book_id), draft)


@router.get("/books/{book_id}/step-status")
def step_status(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """The sidebar's status for Layout and Export (they need the checks and the exports)."""
    return service.step_status(get_book(ctx, book_id))


@router.post("/books/{book_id}/export")
async def export(book_id: str, body: ExportBody | None = None, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    body = body or ExportBody()
    book = writable_book(ctx, book_id)
    with service_errors():
        return {"run_id": await service.start_export(book, body.draft, list(dict.fromkeys(body.formats)))}


@router.get("/books/{book_id}/exports")
def exports(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return service.exports_view(get_book(ctx, book_id))


@router.post("/books/{book_id}/open-path")
def open_path(book_id: str, body: OpenBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    """Open the book folder, or a file or folder in its `exports/`, with the system's program."""
    book = get_book(ctx, book_id)
    try:
        with service_errors():
            return {"opened": service.open_path(book, body.path)}
    except service.PathRefused as exc:
        raise ApiError(400, "invalid_path", str(exc)) from exc
    except service.CannotOpen as exc:
        raise ApiError(409, "cannot_open", str(exc)) from exc
    except BookError as exc:
        raise ApiError(400, "invalid_path", str(exc)) from exc
