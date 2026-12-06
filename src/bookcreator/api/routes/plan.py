"""The Pages step: the page plan, its history and approval, and the page operations.

A plan change that breaks a rule answers 422 with `{"detail": [{"loc", "msg", "page_id"}]}`, one
item per `validate_plan` message. `page_id` names the page the message is about (`null` for the
plan as a whole) and `loc` is `["body", "pages", <page_id>]` or `["body", "plan"]`, so the UI can
show each message at its page. Nothing is saved when it answers 422.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from bookcreator.api.deps import FieldErrors, get_book, get_ctx, service_errors, writable_book
from bookcreator.api.routes.books import book_payload
from bookcreator.api.routes.story import RevisionBody
from bookcreator.context import AppContext
from bookcreator.core.models import PagePlan, TemplateId
from bookcreator.services import OpenBook, plan, story

router = APIRouter()


class MoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str
    to_index: int


class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: TemplateId


class SplitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at: int | None = None


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str
    with_page_id: str


@contextmanager
def plan_errors() -> Iterator[None]:
    """409 and 404 from the services, and a refused plan as per-page 422 errors."""
    try:
        with service_errors():
            yield
    except plan.PlanInvalid as exc:
        raise FieldErrors(
            [
                {
                    "loc": ["body", "pages", p["page_id"]] if p["page_id"] else ["body", "plan"],
                    "msg": p["message"],
                    "page_id": p["page_id"],
                }
                for p in exc.problems
            ]
        ) from None


def plan_answer(book: OpenBook) -> dict[str, Any]:
    return {**story.plan_view(book), "book": book_payload(book)}


@router.get("/books/{book_id}/plan")
def read_plan(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return plan_answer(get_book(ctx, book_id))


@router.get("/books/{book_id}/plan/revisions")
def plan_revisions(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"revisions": story.revisions(get_book(ctx, book_id), "plan")}


@router.post("/books/{book_id}/plan/generate")
async def generate_plan(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        return {"run_id": await story.generate_plan(book)}


@router.put("/books/{book_id}/plan")
def edit_plan(book_id: str, body: PagePlan, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.replace_plan(book, body)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/restore")
def restore_plan(book_id: str, body: RevisionBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        story.restore(book, "plan", body.rev)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/approve")
def approve_plan(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.approve_plan(book)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/pages/move")
def move_page(book_id: str, body: MoveBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.move_page(book, body.page_id, body.to_index)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/pages/merge")
def merge_pages(book_id: str, body: MergeBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.merge_pages(book, body.page_id, body.with_page_id)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/pages/{page_id}/template")
def change_template(
    book_id: str, page_id: str, body: TemplateBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.set_template(book, page_id, body.template)
    return plan_answer(book)


@router.post("/books/{book_id}/plan/pages/{page_id}/split")
def split_page(
    book_id: str, page_id: str, body: SplitBody | None = None, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        plan.split_page(book, page_id, body.at if body else None)
    return plan_answer(book)
