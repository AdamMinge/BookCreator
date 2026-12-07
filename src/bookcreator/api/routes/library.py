"""The library: the list of book folders, opening, locating and removing them."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from bookcreator.api.deps import ApiError, get_ctx, open_book, service_errors
from bookcreator.api.routes.files import cover_url
from bookcreator.context import AppContext
from bookcreator.core.store import BOOK_FILE, BookError, BookStore
from bookcreator.services import Conflict
from bookcreator.settings.library import normalize_path

router = APIRouter()


class PathBody(BaseModel):
    path: str = Field(min_length=1)


class RelocateBody(BaseModel):
    old: str = Field(min_length=1)
    new: str = Field(min_length=1)


class RemoveBody(PathBody):
    delete_files: bool = False


@router.get("/library")
def list_library(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    with ctx.books_lock:
        open_ids = {b.store.root.resolve(): book_id for book_id, b in ctx.open_books.items()}
    books = []
    for entry in ctx.library.entries():
        books.append(
            {
                "path": str(entry.path),
                "title": entry.title,
                "format_name": entry.format_name,
                "cover": entry.cover,
                "cover_url": cover_url(entry.path) if entry.cover else None,
                "content_pages": entry.content_pages,
                "progress_label": entry.progress_label,
                "missing": entry.missing,
                "test_mode": entry.test_mode,
                "book_id": open_ids.get(entry.path),
            }
        )
    # `test_mode`: the fake providers are in use (development only), and the UI says so
    return {"books": books, "test_mode": ctx.fake_providers}


@router.post("/library/open")
def open_library_book(body: PathBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Open a book folder (adding it to the library) and return its id for the other routes."""
    book = open_book(ctx, Path(body.path))
    try:
        ctx.library.add(book.store.root)
    except (BookError, OSError) as exc:
        raise ApiError(400, "invalid_book", str(exc)) from exc
    return {"book_id": book.store.spec.id, "read_only": book.store.read_only}


@router.post("/library/relocate")
def relocate(body: RelocateBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, bool]:
    try:
        ctx.library.relocate(Path(body.old), Path(body.new))
    except (BookError, OSError) as exc:
        raise ApiError(400, "invalid_book", str(exc)) from exc
    return {"ok": True}


@router.delete("/library")
def remove(body: RemoveBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, bool]:
    """Take a book out of the library; with `delete_files` also delete its folder."""
    path = normalize_path(body.path)
    if path not in ctx.library.paths():
        raise ApiError(404, "not_found", "That book is not in the library")
    with ctx.books_lock:
        # pictures still being made would write into the folder again (or its staging dirs)
        with service_errors():
            for book in ctx.open_books.values():
                if book.store.root.resolve() == path and book.has_active_jobs():
                    raise Conflict(
                        "jobs_running",
                        "Work is running on this book right now (pictures, the story or an export). "
                        "Pause or cancel it, then remove the book.",
                    )
        for book_id, book in list(ctx.open_books.items()):
            if book.store.root.resolve() == path:
                del ctx.open_books[book_id]
                book.close()
        if body.delete_files and (path / BOOK_FILE).is_file():
            _delete_book_folder(path)
        ctx.library.remove(path)
    return {"ok": True}


def _delete_book_folder(path: Path) -> None:
    try:
        store: BookStore | None = BookStore.open(path)
    except BookError:
        store = None  # damaged, but it has a book.yaml and the user asked to delete it
    try:
        if store is not None and store.read_only:
            raise ApiError(
                409,
                "read_only",
                "This book is open in another BookCreator window. Close it there first.",
            )
        shutil.rmtree(path)
    except OSError as exc:
        raise ApiError(500, "delete_failed", f"Cannot delete the folder: {exc.strerror}") from exc
    finally:
        if store is not None:
            store.close()
