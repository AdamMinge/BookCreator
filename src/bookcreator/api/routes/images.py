"""The Illustrations step: the grid, estimates, the pilot, batches, accepting, and clean-up.

Picking a version (`POST /select`), undoing a pick (`POST /undo-selection`) and listing versions
(`GET /candidates`) are the generic routes in `characters.py`; they work for `illustration/<id>`.
Every route that changes the book refuses a read-only book with 409 `read_only`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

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


class GenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1)
    versions: int | None = Versions
    approve: bool = False  # approve the story and page plan first ("Approve these changes and generate?")


class PilotBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    versions: int | None = Versions
    approve: bool = False


class RemainingBody(PilotBody):
    skip_pilot: bool = False


class AcceptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str


class CastBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_id: str
    outfit: str


class EditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None = Field(default=None, max_length=4000)
    cast: list[CastBody] | None = None


class CleanupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool  # said every time: a deleting call is never an accident of a default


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
    """What a batch would cost: the same count `generate` submits (nothing is started)."""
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
        run_id = await illustrations.generate(book, body.ids, body.versions, approve=body.approve)
    return _started(book, run_id)


@router.post("/books/{book_id}/illustrations/pilot")
async def pilot(
    book_id: str, body: PilotBody | None = None, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    body = body or PilotBody()
    book = writable_book(ctx, book_id)
    with plan_errors():
        run_id = await illustrations.generate_pilot(book, body.versions, approve=body.approve)
    return _started(book, run_id)


@router.post("/books/{book_id}/illustrations/pilot-ok")
def pilot_ok(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        illustrations.mark_pilot_ok(book)
    return answer(book)


@router.post("/books/{book_id}/illustrations/remaining")
async def remaining(
    book_id: str, body: RemainingBody | None = None, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    body = body or RemainingBody()
    book = writable_book(ctx, book_id)
    with plan_errors():
        run_id = await illustrations.generate_remaining(
            book, body.skip_pilot, body.versions, approve=body.approve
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
        )
    return answer(book)


@router.post("/books/{book_id}/accept-stale")
def accept_stale(book_id: str, body: AcceptBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """"Accept as is" for `illustration/<id>` or `references/<character id>`."""
    book = writable_book(ctx, book_id)
    illustrations.accept_stale(book, body.target)
    return book_payload(book)


@router.post("/books/{book_id}/images/cleanup")
def cleanup(book_id: str, body: CleanupBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Unchosen versions nobody needs. `dry_run` only says what would go (count and size)."""
    book = get_book(ctx, book_id) if body.dry_run else writable_book(ctx, book_id)
    listed = illustrations.cleanup_unused(book, dry_run=True)
    size = {path: _size(book, path) for path in listed}
    if body.dry_run:
        return {"count": len(listed), "bytes": sum(size.values()), "deleted": False}
    gone = illustrations.cleanup_unused(book, dry_run=False)
    return {
        "count": len(gone),
        "bytes": sum(size.get(path, 0) for path in gone),
        "deleted": True,
    }


def _size(book: OpenBook, path: str) -> int:
    try:
        return book.store.path(path).stat().st_size
    except OSError:
        return 0
