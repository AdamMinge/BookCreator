"""The Story step: premise, outline, story, history and approval; and whether the story model
that writes the book's text is installed (`/story-model`)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from bookcreator.api.deps import get_book, get_ctx, service_errors, writable_book
from bookcreator.api.routes.books import GENRE_MAX, book_payload
from bookcreator.context import AppContext
from bookcreator.core.models import StoryDraft, StoryInputs
from bookcreator.engine import story_model_missing
from bookcreator.services import OpenBook, story

router = APIRouter()


class StoryInputsBody(StoryInputs):
    """The story inputs as sent: a genre the author typed is at most `GENRE_MAX` characters."""

    genre: str = Field(default="", max_length=GENRE_MAX)


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rev: str


def story_answer(book: OpenBook, **extra: Any) -> dict[str, Any]:
    """What the Story step shows, plus the book (the step list and statuses follow it)."""
    return {**story.story_view(book), **extra, "book": book_payload(book)}


@router.get("/books/{book_id}/story")
def read_story(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return story_answer(get_book(ctx, book_id))


@router.get("/books/{book_id}/story-model")
def read_story_model(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, bool]:
    """Whether the book's text can be written here (the Characters step's "Write from
    description" asks): `story_model_missing` as the Story step has it."""
    book = get_book(ctx, book_id)
    return {"story_model_missing": story_model_missing(ctx, book.store.spec.generation)}


@router.get("/books/{book_id}/story/revisions")
def story_revisions(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"revisions": story.revisions(get_book(ctx, book_id), "story")}


@router.put("/books/{book_id}/story-inputs")
def save_story_inputs(
    book_id: str, body: StoryInputsBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    # as the book's own model; only what was sent is "set", so a missing genre is kept
    story.update_story_inputs(book, StoryInputs(**body.model_dump(exclude_unset=True)))
    return book_payload(book)


@router.post("/books/{book_id}/story/outline")
async def make_outline(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    book = writable_book(ctx, book_id)
    with service_errors():
        return {"run_id": await story.generate_outline(book)}


@router.post("/books/{book_id}/story/write")
async def write_story(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    book = writable_book(ctx, book_id)
    with service_errors():
        return {"run_id": await story.write_story(book)}


@router.post("/books/{book_id}/story/cast")
async def find_cast(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    """Read the characters, places and things that matter out of the story again."""
    book = writable_book(ctx, book_id)
    with service_errors():
        return {"run_id": await story.find_cast(book)}


@router.put("/books/{book_id}/story")
def edit_story(book_id: str, body: StoryDraft, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        story.update_story(book, body)
    return story_answer(book)


@router.post("/books/{book_id}/story/restore")
def restore_story(book_id: str, body: RevisionBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        story.restore(book, "story", body.rev)
    return story_answer(book)


@router.post("/books/{book_id}/story/approve")
def approve_story(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with service_errors():
        story.approve_story(book)
    return story_answer(book)
