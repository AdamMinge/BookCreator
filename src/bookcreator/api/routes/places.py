"""Places and things: cards, photos, looks, approval, and "Use in scenes".

Choosing a look, undoing a choice, listing the looks and "Accept as is" are the shared routes,
keyed by target: `GET /candidates?target=design/<id>`, `POST /select`, `POST /undo-selection`
and `POST /accept-stale` with `references/<id>`.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bookcreator.api.deps import from_validation_error, get_book, get_ctx, service_errors, writable_book
from bookcreator.api.routes.books import book_payload
from bookcreator.api.routes.characters import DesignsBody, photo_path
from bookcreator.api.routes.plan import plan_errors
from bookcreator.context import AppContext
from bookcreator.services import photos, places

router = APIRouter()


class PlaceFields(BaseModel):
    """What a card edits; every field is optional so that PUT changes only what it names."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=places.NAME_MAX)
    kind: Literal["place", "thing"] | None = None
    description: str | None = Field(default=None, max_length=places.DESCRIPTION_MAX)
    use_photos_with_openai: bool | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True, exclude_none=True)


class NewPlace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=places.NAME_MAX)
    kind: Literal["place", "thing"] = "place"

    def given(self) -> dict[str, Any]:
        return self.model_dump()


class ScenesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    illustration_ids: list[str]


# ------------------------------------------------------------------ the cards


@router.post("/books/{book_id}/places")
def create_place(book_id: str, body: NewPlace, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    try:
        place = places.create_place(book, body.given())
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    return {**book_payload(book), "place_id": place.id}


@router.put("/books/{book_id}/places/{place_id}")
def update_place(
    book_id: str, place_id: str, body: PlaceFields, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    try:
        with service_errors():
            places.update_place(book, place_id, body.given())
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    return book_payload(book)


@router.delete("/books/{book_id}/places/{place_id}")
def delete_place(book_id: str, place_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Remove it; while a beat, panel or picture uses it, a 409 `in_use` that lists `usages`."""
    book = writable_book(ctx, book_id)
    with service_errors():
        places.delete_place(book, place_id)
    return book_payload(book)


@router.post("/books/{book_id}/places/{place_id}/photos")
def add_photo(
    book_id: str, place_id: str, file: UploadFile = File(), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    data = file.file.read(photos.MAX_PHOTO_BYTES + 1)  # never more than the limit in memory
    with service_errors():
        places.add_photo(book, place_id, file.filename or "photo", data)
    return book_payload(book)


@router.delete("/books/{book_id}/places/{place_id}/photos/{name:path}")
def remove_photo(
    book_id: str, place_id: str, name: str, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Take one photo off the card. Only the named photo goes; the others stay."""
    book = writable_book(ctx, book_id)
    rel = photo_path(place_id, name)
    with service_errors():
        places.remove_photo(book, place_id, rel)
    return book_payload(book)


# -------------------------------------------------------------------- the look


@router.post("/books/{book_id}/places/{place_id}/designs")
async def make_designs(
    book_id: str,
    place_id: str,
    body: DesignsBody | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, str]:
    """Make looks: a run with the target `place:<id>`; the looks are the candidates of
    `design/<id>`."""
    book = writable_book(ctx, book_id)
    with service_errors():
        run_id = await places.generate_designs(book, place_id, body.count if body else None)
    return {"run_id": run_id}


@router.post("/books/{book_id}/places/{place_id}/approve")
def approve(book_id: str, place_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        revision = places.approve(book, place_id)
    return {**book_payload(book), "revision": revision}


# ------------------------------------------------------------- use in scenes


@router.get("/books/{book_id}/places/{place_id}/scenes")
def read_scenes(book_id: str, place_id: str, ctx: AppContext = Depends(get_ctx)) -> list[dict[str, Any]]:
    """Every picture of the plan: `[{illustration_id, label, uses, mentions}]`, the ones that
    mention the item first."""
    book = get_book(ctx, book_id)
    with service_errors():
        return places.item_scenes(book, place_id)


@router.put("/books/{book_id}/places/{place_id}/scenes")
def save_scenes(
    book_id: str, place_id: str, body: ScenesBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Show the item in exactly these pictures (one plan revision)."""
    book = writable_book(ctx, book_id)
    with plan_errors():
        places.set_item_scenes(book, place_id, body.illustration_ids)
    return book_payload(book)
