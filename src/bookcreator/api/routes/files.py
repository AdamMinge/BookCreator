"""Pictures of a book: its files (optionally as thumbnails) and the library's cover pictures.

What is served is decided here, not by the browser: a path must be relative, stay inside the
book (links that lead out are refused), name an image file and really be a PNG, JPEG or WebP.
Nothing else in a book folder (book.yaml, state.json, job logs, locks) can be read through it.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageOps

from bookcreator.api.deps import ApiError, get_book, get_ctx
from bookcreator.api.routes.settings import THUMBNAILS_DIR  # under the cache folder
from bookcreator.context import AppContext
from bookcreator.core.store import BookError, BookStore, atomic_write
from bookcreator.settings.library import cover_of, normalize_path

router = APIRouter()
log = logging.getLogger(__name__)

IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
THUMBNAIL_WIDTHS = (16, 2048)
_HEADERS = {"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"}


def _refused() -> ApiError:
    return ApiError(400, "invalid_path", "That file cannot be shown.")


def _check_path(store: BookStore, rel: str) -> tuple[Path, str]:
    """The real file for a book-relative `rel` and its image type, or an error."""
    parts = rel.split("/")
    if (
        not rel
        or "\0" in rel
        or "\\" in rel
        or rel.startswith("/")
        or re.match(r"^[A-Za-z]:", rel)
        or any(part in ("", ".", "..") or part.startswith(".") for part in parts)
        or Path(rel).suffix.lower() not in IMAGE_SUFFIXES
    ):
        raise _refused()
    try:
        path = store.path(rel)  # resolves links: one that leaves the book is refused
    except BookError:
        raise _refused() from None
    if not path.is_file():
        raise ApiError(404, "not_found", "That picture is not in the book.")
    try:
        with Image.open(path) as img:
            media_type = IMAGE_TYPES.get(img.format or "")
    except (OSError, ValueError, Image.DecompressionBombError):
        media_type = None
    if media_type is None:
        raise _refused()
    return path, media_type


def _thumbnail(ctx: AppContext, path: Path, width: int) -> Response:
    stat = path.stat()
    key = hashlib.sha256(f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{width}".encode()).hexdigest()
    cached = Path(ctx.prefs.cache_dir).expanduser() / THUMBNAILS_DIR / f"{key}.png"
    if cached.is_file():
        return FileResponse(cached, media_type="image/png", headers=_HEADERS)
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.width <= width:
                return FileResponse(path, media_type=Image.MIME[img.format or "PNG"], headers=_HEADERS)
            img = img.convert("RGBA" if "A" in img.mode else "RGB")
            img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
            out = io.BytesIO()
            img.save(out, "PNG")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise _refused() from None
    try:
        atomic_write(cached, out.getvalue())
    except OSError as exc:  # an unwritable cache only costs speed
        log.warning("Cannot cache thumbnail %s: %s", cached, exc)
    return Response(out.getvalue(), media_type="image/png", headers=_HEADERS)


def serve_image(ctx: AppContext, store: BookStore, rel: str, width: int | None) -> Response:
    path, media_type = _check_path(store, rel)
    if width is None:
        return FileResponse(path, media_type=media_type, headers=_HEADERS)
    return _thumbnail(ctx, path, width)


_WIDTH = Query(default=None, ge=THUMBNAIL_WIDTHS[0], le=THUMBNAIL_WIDTHS[1], alias="w")


@router.get("/books/{book_id}/files/{path:path}")
def book_file(
    book_id: str,
    path: str,
    width: int | None = _WIDTH,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """A picture of an open book. `?w=256` gives a thumbnail 256 pixels wide (cached)."""
    return serve_image(ctx, get_book(ctx, book_id).store, path, width)


def cover_url(book_path: Path) -> str:
    return f"/api/library/cover?path={quote(str(book_path), safe='')}&w=256"


@router.get("/library/cover")
def library_cover(
    path: str,
    width: int | None = _WIDTH,
    ctx: AppContext = Depends(get_ctx),
) -> Response:
    """The cover picture of a book in the library (it need not be open)."""
    folder = normalize_path(path)
    if folder not in ctx.library.paths():
        raise ApiError(404, "not_found", "That book is not in the library.")
    try:
        store = BookStore.peek(folder)
    except (BookError, OSError, ValueError):
        raise ApiError(404, "not_found", "That book cannot be read.") from None
    rel = cover_of(store)
    if rel is None:
        raise ApiError(404, "not_found", "That book has no picture yet.")
    return serve_image(ctx, store, rel, width)
