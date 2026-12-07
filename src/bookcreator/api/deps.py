"""Shared pieces of the route modules: errors with a stable shape, and book lookup."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import Request
from pydantic import ValidationError

from bookcreator.context import AppContext
from bookcreator.core.store import BookError, BookStore
from bookcreator.services import Conflict, NotFound, OpenBook


class ApiError(Exception):
    """An error the UI can show: HTTP status, a stable `code` and a readable `message`."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = dict(details or {})  # more fields of the answer, next to code and message


class FieldErrors(Exception):
    """422: one or more invalid fields, as `[{loc, msg}]`. Never carries the invalid input."""

    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("invalid fields")
        self.errors = errors


def field_error(*loc: str | int, msg: str) -> FieldErrors:
    return FieldErrors([{"loc": ["body", *loc], "msg": msg}])


def from_validation_error(exc: ValidationError) -> FieldErrors:
    return FieldErrors(
        [{"loc": ["body", *error["loc"]], "msg": error["msg"]} for error in exc.errors()]
    )


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def open_book(ctx: AppContext, path: Path) -> OpenBook:
    """Open the book folder (read-only if another window holds it) and register it by spec id."""
    path = Path(path).expanduser().resolve()
    with ctx.books_lock:
        for book in ctx.open_books.values():
            if book.store.root.resolve() == path:
                return book
        try:
            store = BookStore.open(path)
        except BookError as exc:
            raise ApiError(400, "invalid_book", str(exc)) from exc
        book_id = store.spec.id
        if book_id in ctx.open_books:
            store.close()
            raise ApiError(
                409,
                "duplicate_book_id",
                f"Another open book already uses the id {book_id!r}. Close it first.",
            )
        book = OpenBook.open(store, ctx)
        ctx.open_books[book_id] = book
        return book


def get_book(ctx: AppContext, book_id: str) -> OpenBook:
    with ctx.books_lock:
        book = ctx.open_books.get(book_id)
    if book is None:
        raise ApiError(404, "not_found", f"No open book {book_id!r}")
    return book


def writable_book(ctx: AppContext, book_id: str) -> OpenBook:
    """The open book for a route that changes it; a read-only book is refused with 409."""
    book = get_book(ctx, book_id)
    if book.store.read_only:
        raise ApiError(
            409,
            "read_only",
            "This book is open read-only because another BookCreator window has it open. "
            "Close it there to make changes here.",
        )
    return book


@contextmanager
def service_errors() -> Iterator[None]:
    """Turn what a service says about the request into the API's errors (409 and 404)."""
    try:
        yield
    except Conflict as exc:
        raise ApiError(409, exc.code, exc.message, exc.details) from exc
    except NotFound as exc:
        raise ApiError(404, "not_found", str(exc)) from exc
