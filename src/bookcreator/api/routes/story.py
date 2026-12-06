"""The Story step: premise, outline, story, history and approval."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from bookcreator.api.deps import get_book, get_ctx, service_errors, writable_book
from bookcreator.api.routes.books import book_payload
from bookcreator.context import AppContext
from bookcreator.core.models import StoryDraft, StoryInputs
from bookcreator.services import OpenBook, story

router = APIRouter()


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rev: str


def story_answer(book: OpenBook, **extra: Any) -> dict[str, Any]:
    """What the Story step shows, plus the book (the step list and statuses follow it)."""
    return {**story.story_view(book), **extra, "book": book_payload(book)}


@router.get("/books/{book_id}/story")
def read_story(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return story_answer(get_book(ctx, book_id))


@router.get("/books/{book_id}/story/revisions")
def story_revisions(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"revisions": story.revisions(get_book(ctx, book_id), "story")}


@router.put("/books/{book_id}/story-inputs")
def save_story_inputs(
    book_id: str, body: StoryInputs, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    spec = book.store.spec.model_copy(deep=True)
    spec.story = body
    book.store.save_spec(spec)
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
