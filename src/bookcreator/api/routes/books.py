"""Creating, reading, saving and closing books."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

from bookcreator.api.deps import (
    ApiError,
    field_error,
    from_validation_error,
    get_book,
    get_ctx,
    writable_book,
)
from bookcreator.context import AppContext
from bookcreator.core.models import PageText, PicturesEvery, StoryInputs
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import all_subjects, pictures_with
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.services import OpenBook, settings_update
from bookcreator.settings.prefs import new_book_spec, slugify

router = APIRouter()

_MAX_ID = 64
GENRE_MAX = 60  # characters of a genre the author types; the book itself does not limit it


class NewBookBody(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    format_id: str
    style_id: str
    # Left out: the preferences' default is used.
    language: str | None = Field(default=None, min_length=1)
    audience: str | None = None
    content_pages: PositiveInt | None = None
    page_text: PageText | None = None
    pictures_every: PicturesEvery | None = None
    # a genre id of `story.genres.GENRES`, or the author's own words
    genre: str | None = Field(default=None, max_length=GENRE_MAX)


def book_payload(book: OpenBook) -> dict[str, Any]:
    store = book.store
    view = StalenessView(store)  # one plan load and one hash per photo for the whole payload
    plan = view.plan
    subjects = all_subjects(store.spec)
    return {
        "spec": store.spec.model_dump(mode="json"),
        "state": store.state.model_dump(mode="json"),
        "read_only": store.read_only,
        "progress": view.progress(),
        "statuses": {
            # the approved references of each character, and the look of each place or thing
            "references": {s.id: view.references_status(s.id) for s in subjects},
            # why they are stale, in words for the author
            "reference_reasons": {
                s.id: reason
                for s in subjects
                if (reason := view.references_stale_reason(s.id)) is not None
            },
            "illustrations": (
                {i.id: view.illustration_status(i.id) for i in plan.illustrations}
                if plan is not None
                else {}
            ),
            # the pictures each subject is in ("Max is in 4 pictures")
            "used_in": {s.id: pictures_with(plan, s.id) for s in subjects},
        },
    }


def _free_id(ctx: AppContext, title: str) -> tuple[str, Path]:
    """`<slug>`, then `<slug>-2`, ...: not an open book's id and not an existing folder."""
    books_dir = Path(ctx.prefs.books_dir).expanduser()
    slug = slugify(title)
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        book_id = slug[: _MAX_ID - len(suffix)].rstrip("-") + suffix
        if book_id not in ctx.open_books and not (books_dir / book_id).exists():
            return book_id, books_dir / book_id
        n += 1


@router.post("/books")
def create_book(body: NewBookBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    if not any(f.id == body.format_id for f in list_formats(ctx.presets_dir)):
        raise field_error("format_id", msg=f"No format preset {body.format_id!r}")
    if not any(s.id == body.style_id for s in list_styles(ctx.presets_dir)):
        raise field_error("style_id", msg=f"No style preset {body.style_id!r}")
    overrides: dict[str, Any] = {
        k: v
        for k, v in (
            ("language", body.language),
            ("audience", body.audience),
            ("content_pages", body.content_pages),
            ("page_text", body.page_text),
            ("pictures_every", body.pictures_every),
        )
        if v is not None
    }
    if body.genre:
        overrides["story"] = StoryInputs(genre=body.genre)
    with ctx.books_lock:
        book_id, folder = _free_id(ctx, body.title)
        try:
            spec = new_book_spec(
                ctx.prefs,
                body.title,
                body.format_id,
                body.style_id,
                ctx.presets_dir,
                id=book_id,
                **overrides,
            )
            store = BookStore.create(folder, spec)
            if ctx.fake_providers:  # nothing made in this book is real: say so, for good
                store.state.test_mode = True
                store.save_state()
        except OSError as exc:
            raise ApiError(500, "cannot_create", f"Cannot create {folder}: {exc.strerror}") from exc
        ctx.open_books[book_id] = OpenBook.open(store, ctx)
    try:
        ctx.library.add(folder)
    except (BookError, OSError) as exc:
        raise ApiError(500, "cannot_create", f"The book was created but not listed: {exc}") from exc
    return {"book_id": book_id}


@router.get("/books/{book_id}")
def read_book(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return book_payload(get_book(ctx, book_id))


_CLEARABLE = {"age_range"}  # the only setting that may be sent as null


class SettingsBody(BaseModel):
    """The settings the Settings step changes; every field is optional, so a PUT changes only
    what it names. Characters, places, the style and the book's id are not here, and sending
    one is a 422."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    language: str | None = None
    audience: str | None = None
    age_range: tuple[int, int] | None = None  # None clears it
    content_pages: int | None = None
    page_text: PageText | None = None
    pictures_every: PicturesEvery | None = None
    page_size: str | None = None
    dedication: str | None = None
    end_text: str | None = None
    genre: str | None = Field(default=None, max_length=GENRE_MAX)  # the story's genre (`spec.story.genre`)
    typography: dict[str, Any] | None = None  # merged into the book's text settings
    generation: dict[str, Any] | None = None  # merged into the book's generation settings

    def given(self) -> dict[str, Any]:
        """What was sent, `null` included; the fields that are not optional in the book refuse it."""
        sent = self.model_dump(exclude_unset=True)
        for key in sent:
            if sent[key] is None and key not in _CLEARABLE:
                raise field_error(key, msg="Input should not be null")
        return sent



@router.put("/books/{book_id}/settings")
def save_settings(
    book_id: str, body: SettingsBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    fields = body.given()
    try:
        settings_update.update_settings(book, fields)
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    return book_payload(book)


@router.post("/books/{book_id}/reload")
def reload_book(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Re-read the book from disk (after something else changed it) and return it."""
    book = get_book(ctx, book_id)
    if book.has_active_jobs():
        raise ApiError(
            409,
            "jobs_running",
            "Pictures are being made from this book right now. Pause or cancel them, then reload.",
        )
    book.store.reload()
    return book_payload(book)


@router.post("/books/{book_id}/close")
def close_book(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, bool]:
    with ctx.books_lock:
        book = get_book(ctx, book_id)
        del ctx.open_books[book_id]
    book.close()
    return {"ok": True}
