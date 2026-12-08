"""The Illustrations step: the grid, estimates, the pilot, batches, accepting, and clean-up.

Picking a version (`POST /select`), undoing a pick (`POST /undo-selection`) and listing versions
(`GET /candidates`) are the generic routes in `characters.py`; they work for `illustration/<id>`.
Every route that changes the book refuses a read-only book with 409 `read_only`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from bookcreator.api.deps import ApiError, field_error, get_book, get_ctx, service_errors, writable_book
from bookcreator.api.routes.books import book_payload
from bookcreator.api.routes.plan import plan_errors
from bookcreator.context import AppContext
from bookcreator.services import OpenBook, illustrations

router = APIRouter()

Versions = Field(default=None, ge=1, le=20)


class EstimateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["ids", "pilot", "remaining"] = "ids"
    ids: list[str] | None = None
    versions: int | None = Versions


class PilotBody(BaseModel):
    """A start says what the author was shown: the pictures and the story and plan revisions of
    the estimate (all three must still hold, or the server answers 409 `estimate_changed`)."""

    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1)
    story_revision: str | None  # required, but null when the book has no story yet
    plan_revision: str | None
    versions: int | None = Versions
    approve: bool = False  # approve the story and page plan ("Approve these changes and generate?")

    def estimated(self) -> illustrations.Estimated:
        return illustrations.Estimated(self.ids, self.story_revision, self.plan_revision)


class GenerateBody(PilotBody):
    pass


class RemainingBody(PilotBody):
    skip_pilot: bool = False


class AcceptBody(BaseModel):
    """One target (`target`), or several accepted together (`targets`): exactly one of the two."""

    model_config = ConfigDict(extra="forbid")
    target: str | None = None
    targets: list[str] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _one_way(self) -> AcceptBody:
        if (self.target is None) == (self.targets is None):
            raise ValueError("Send either target or targets")
        return self


class CastBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_id: str
    outfit: str


class EditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(default=None, max_length=4000)
    cast: list[CastBody] | None = None
    places: list[str] | None = None  # the ids of the declared places and things in it; [] for none
    reference_detail: Literal["full", "light"] | None = None  # "light": one image per character


class CleanupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool  # said every time: a deleting call is never an accident of a default
    # What the author confirmed (from the dry run). Deleting needs it, and deletes nothing else.
    paths: list[str] | None = None


def answer(book: OpenBook) -> dict[str, Any]:
    return {**illustrations.list_view(book), "book": book_payload(book)}


def _started(book: OpenBook, run_id: str) -> dict[str, Any]:
    """What was queued, read from the run itself: its pictures and its number of requests."""
    assert book.queue is not None
    items = book.queue.run_items(run_id)
    ids = list(dict.fromkeys(item["target"].removeprefix("illustration/") for item in items))
    return {"run_id": run_id, "ids": ids, "requests": len(items)}


@router.get("/books/{book_id}/illustrations")
def read_illustrations(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return answer(get_book(ctx, book_id))


@router.post("/books/{book_id}/illustrations/estimate")
def estimate(book_id: str, body: EstimateBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """What a batch would make: the same count `generate` submits (nothing is started)."""
    book = get_book(ctx, book_id)
    with service_errors():
        if body.scope == "pilot":
            ids = illustrations.pilot_scope(book)
        elif body.scope == "remaining":
            ids = illustrations.remaining_ids(book)
        else:
            ids = body.ids or []
            if not ids:
                raise field_error("ids", msg="Choose at least one picture")
        if not ids:
            raise ApiError(
                409,
                "nothing_left" if body.scope == "remaining" else "no_scenes",
                "Every picture already has versions made from what it is now."
                if body.scope == "remaining"
                else "The plan has no scenes to make a pilot of.",
            )
        return {
            **illustrations.batch_estimate(book, ids, body.versions),
            "approvals": illustrations.approvals_needed(book),
            "pilot_ok": illustrations.pilot_ok(book),
        }


@router.post("/books/{book_id}/illustrations/generate")
async def generate(book_id: str, body: GenerateBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        run_id = await illustrations.generate(
            book, body.ids, body.versions, approve=body.approve, estimated=body.estimated()
        )
    return _started(book, run_id)


@router.post("/books/{book_id}/illustrations/pilot")
async def pilot(book_id: str, body: PilotBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        run_id = await illustrations.generate_pilot(
            book, body.versions, approve=body.approve, estimated=body.estimated()
        )
    return _started(book, run_id)


@router.post("/books/{book_id}/illustrations/pilot-ok")
def pilot_ok(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        illustrations.mark_pilot_ok(book)
    return answer(book)


@router.post("/books/{book_id}/illustrations/remaining")
async def remaining(book_id: str, body: RemainingBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        run_id = await illustrations.generate_remaining(
            book, body.skip_pilot, body.versions, approve=body.approve, estimated=body.estimated()
        )
    return _started(book, run_id)


@router.put("/books/{book_id}/illustrations/{illustration_id}")
def edit(
    book_id: str, illustration_id: str, body: EditBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        illustrations.edit_illustration(
            book,
            illustration_id,
            body.description,
            [m.model_dump() for m in body.cast] if body.cast is not None else None,
            body.places,
            body.reference_detail,
        )
    return answer(book)


@router.post("/books/{book_id}/accept-stale")
def accept_stale(book_id: str, body: AcceptBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """"Accept as is" for `illustration/<id>` or `references/<character id>`; with `targets`,
    for all of them at once ("Keep all as they are"): all are accepted, or none is."""
    book = writable_book(ctx, book_id)
    with service_errors():  # an unknown character, place or thing is a 404
        if body.targets is not None:
            illustrations.accept_stale_many(book, body.targets)
        else:
            assert body.target is not None
            illustrations.accept_stale(book, body.target)
    return book_payload(book)


@router.post("/books/{book_id}/images/cleanup")
def cleanup(book_id: str, body: CleanupBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Unchosen versions nobody needs. A dry run says what would go (count, size and the list);
    deleting takes that list back and removes only what is on it (and still unused)."""
    if body.dry_run:
        book = get_book(ctx, book_id)
        listed = illustrations.cleanup_unused(book, dry_run=True)
        return {
            "count": len(listed),
            "bytes": sum(_size(book, path) for path in listed),
            "deleted": False,
            "paths": listed,
        }
    book = writable_book(ctx, book_id)
    if body.paths is None:
        raise field_error("paths", msg="Say which pictures to delete: the list the dry run gave")
    size = {path: _size(book, path) for path in body.paths}
    gone = illustrations.cleanup_unused(book, dry_run=False, only=set(body.paths))
    return {
        "count": len(gone),
        "bytes": sum(size.get(path, 0) for path in gone),
        "deleted": True,
        "paths": gone,
    }


def _size(book: OpenBook, path: str) -> int:
    try:
        return book.store.path(path).stat().st_size
    except OSError:
        return 0
