"""Characters: cards, photos, designs, views, approval, packages, and choosing candidates."""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError

from bookcreator.api.deps import (
    ApiError,
    field_error,
    from_validation_error,
    get_book,
    get_ctx,
    service_errors,
    writable_book,
)
from bookcreator.api.routes.books import book_payload
from bookcreator.context import AppContext
from bookcreator.core.models import Candidate, Target
from bookcreator.core.staleness import made_from_current_inputs, reference_inputs_fingerprint
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import find_character
from bookcreator.services import characters

router = APIRouter()

_PACKAGE_SUFFIX = ".bookcreator-character.zip"
_UPLOAD_SLACK = 1024 * 1024  # a zip is a little bigger than what it holds


class CharacterFields(BaseModel):
    """What a character card edits; every field is optional so that PUT changes only what it names."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=100)
    kind: Literal["human", "animal", "other"] | None = None
    role: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    personality: str | None = Field(default=None, max_length=2000)
    outfits: dict[str, str] | None = None
    default_outfit: str | None = None
    use_photos_with_openai: bool | None = None
    photos: list[str] | None = None  # only to remove some; photos are added by upload

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True, exclude_none=True)


class NewCharacter(CharacterFields):
    name: str = Field(min_length=1, max_length=100)
    photos: None = None


class DesignsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: PositiveInt | None = Field(default=None, le=20)


class ViewsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical_candidate_id: str
    roles: list[str] | None = None


class SelectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str
    candidate_id: str


class UndoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: str | None = None  # without one, the latest choice in the book


class ExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder: str = Field(min_length=1)


def _photo_path(character_id: str, name: str) -> str:
    """The book-relative path of the photo file `name` in a character's photo folder.
    `name` is a file name: a separator or a dot-dot in it is a 422."""
    if not name or name in (".", "..") or any(c in name for c in "/\\\0"):
        raise field_error("name", msg="A photo is named by its file name, without any folders")
    return f"characters/{character_id}/photos/{name}"


# ------------------------------------------------------------------ the cards


@router.post("/books/{book_id}/characters")
def create_character(
    book_id: str, body: NewCharacter, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    try:
        character = characters.create_character(book, body.given())
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    return {**book_payload(book), "character_id": character.id}


@router.put("/books/{book_id}/characters/{character_id}")
def update_character(
    book_id: str, character_id: str, body: CharacterFields, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    try:
        with service_errors():
            characters.update_character(book, character_id, body.given())
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    return book_payload(book)


@router.delete("/books/{book_id}/characters/{character_id}")
def delete_character(
    book_id: str, character_id: str, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        characters.delete_character(book, character_id)
    return book_payload(book)


@router.post("/books/{book_id}/characters/{character_id}/photos")
def add_photo(
    book_id: str,
    character_id: str,
    file: UploadFile = File(),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    data = file.file.read(characters.MAX_PHOTO_BYTES + 1)  # never more than the limit in memory
    with service_errors():
        characters.add_photo(book, character_id, file.filename or "photo", data)
    return book_payload(book)


@router.delete("/books/{book_id}/characters/{character_id}/photos/{name:path}")
def remove_photo(
    book_id: str, character_id: str, name: str, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Take one photo off the card. Only the named photo goes; the others stay."""
    book = writable_book(ctx, book_id)
    rel = _photo_path(character_id, name)
    with service_errors():
        characters.remove_photo(book, character_id, rel)
    return book_payload(book)


# -------------------------------------------------------------- the identity flow


@router.post("/books/{book_id}/characters/{character_id}/designs")
async def make_designs(
    book_id: str,
    character_id: str,
    body: DesignsBody | None = None,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, str]:
    book = writable_book(ctx, book_id)
    with service_errors():
        run_id = await characters.generate_designs(book, character_id, body.count if body else None)
    return {"run_id": run_id}


@router.post("/books/{book_id}/characters/{character_id}/views")
async def make_views(
    book_id: str, character_id: str, body: ViewsBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        run_id = await characters.generate_views(
            book, character_id, body.canonical_candidate_id, body.roles
        )
    return {"run_id": run_id, **book_payload(book)}


@router.post("/books/{book_id}/characters/{character_id}/approve")
def approve(book_id: str, character_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        revision = characters.approve_references(book, character_id)
    return {**book_payload(book), "revision": revision}


# ----------------------------------------------------------------- candidates


def _is_stale(store: BookStore, candidate: Candidate) -> bool:
    """True when what the candidate was made from has changed since."""
    target = Target.parse(candidate.target)
    try:
        if target.kind == "illustration":
            return not made_from_current_inputs(store, target.id, candidate.metadata)
        current = reference_inputs_fingerprint(store, target.id)
    except BookError:
        return False  # the character or picture it belonged to is gone
    return candidate.metadata.get("fingerprint") != current


def _made_from(candidate: Candidate, designs: dict[str, str]) -> str | None:
    refs = [r.get("sha256") for r in candidate.metadata.get("references", [])]
    return designs.get(refs[0]) if len(refs) == 1 else None


@router.get("/books/{book_id}/candidates")
def list_candidates(
    book_id: str, target: str = Query(min_length=1), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    store = get_book(ctx, book_id).store
    found = store.candidates(target)  # a bad target is a 400
    chosen = store.selected(target)
    parsed = Target.parse(target)
    designs: dict[str, str] = {}
    if parsed.kind == "view":  # which design each view was made from
        designs = {c.fingerprint: c.id for c in store.candidates(f"design/{parsed.id}")}
    return {
        "target": target,
        "selected": chosen.id if chosen else None,
        "candidates": [
            {
                "id": c.id,
                "path": c.path,
                "created_at": c.created_at,
                "provider": c.metadata.get("provider"),
                "model": c.metadata.get("model"),
                "stale": _is_stale(store, c),
                **(
                    {"from_design": _made_from(c, designs)} if parsed.kind == "view" else {}
                ),
            }
            for c in found
        ],
    }


@router.post("/books/{book_id}/select")
def select(book_id: str, body: SelectBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    characters.select_candidate(book, body.target, body.candidate_id)
    return book_payload(book)


@router.post("/books/{book_id}/undo-selection")
def undo_selection(
    book_id: str, body: UndoBody | None = None, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Undo the latest choice of `target` (what an Undo button names), or of the whole book."""
    book = writable_book(ctx, book_id)
    characters.undo_selection(book, body.target if body else None)
    return book_payload(book)


# ------------------------------------------------------------------- packages


@router.post("/books/{book_id}/characters/import")
def import_character(
    book_id: str, file: UploadFile = File(), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    limit = characters.MAX_PACKAGE_BYTES + _UPLOAD_SLACK
    with tempfile.TemporaryDirectory() as scratch:
        upload = Path(scratch) / "package.zip"
        with open(upload, "wb") as out:
            shutil.copyfileobj(file.file, out, 1 << 20)
            if out.tell() > limit:
                raise ApiError(413, "too_large", "That package is more than 50 MB, so it was not imported.")
        character_id = characters.import_character(book, upload)
    return {**book_payload(book), "character_id": character_id}


@router.get("/books/{book_id}/characters/{character_id}/export")
def export_download(
    book_id: str, character_id: str, ctx: AppContext = Depends(get_ctx)
) -> FileResponse:
    """The character as a zip, for a browser to save."""
    book = get_book(ctx, book_id)
    with service_errors():
        find_character(book.store.spec, character_id)
    scratch = tempfile.mkdtemp(prefix="bookcreator-export-")
    package = Path(scratch) / f"{character_id}{_PACKAGE_SUFFIX}"
    try:
        characters.export_character(book, character_id, package)
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return FileResponse(
        package,
        media_type="application/zip",
        filename=package.name,
        background=BackgroundTask(shutil.rmtree, scratch, ignore_errors=True),
    )


@router.post("/books/{book_id}/characters/{character_id}/export")
def export_to_folder(
    book_id: str, character_id: str, body: ExportBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, str]:
    """Save the package in a folder (the desktop app's way, after its folder picker)."""
    book = get_book(ctx, book_id)
    with service_errors():
        find_character(book.store.spec, character_id)
    folder = Path(body.folder).expanduser()
    if not folder.is_dir():
        raise ApiError(400, "invalid_folder", f"{folder} is not a folder")
    stem = re.sub(r"[^a-z0-9-]", "", character_id)
    n = 1
    while (target := folder / f"{stem}{'' if n == 1 else f'-{n}'}{_PACKAGE_SUFFIX}").exists():
        n += 1  # never overwrite a file that is already there
    try:
        characters.export_character(book, character_id, target)
    except OSError as exc:
        raise ApiError(500, "cannot_export", f"Cannot write {target}: {exc.strerror}") from exc
    return {"path": str(target)}
