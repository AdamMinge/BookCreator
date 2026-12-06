"""The Layout step: crop, bubbles, text and template changes on the pages.

Every change answers with the plan view (`plan`, `problems`, `revision`, `approval`, ...) and the
book, like the Pages step. A change that breaks a plan rule answers 422 with per-page items
(`plan_errors`) and saves nothing.

Text is not part of the panel body: page text is rebuilt from the story's beats whenever the
story is saved, so it is edited through the beats (`.../text`) and lands in the story first.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator

from bookcreator.api.deps import get_book, get_ctx, writable_book
from bookcreator.api.routes.books import book_payload
from bookcreator.api.routes.plan import plan_errors
from bookcreator.context import AppContext
from bookcreator.core.models import Bubble, Crop, Line, TemplateId
from bookcreator.services import OpenBook, layout

router = APIRouter()


class PanelBody(BaseModel):
    """A panel's crop and bubbles. Text is refused (`extra="forbid"`): see the module note."""

    model_config = ConfigDict(extra="forbid")
    crop: Crop | None = None
    bubbles: list[Bubble] | None = None

    @model_validator(mode="after")
    def _something(self) -> PanelBody:
        if self.crop is None and self.bubbles is None:
            raise ValueError("Send a crop or bubbles to change")
        return self


class BeatBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    narration: str = Field(max_length=20000)
    lines: list[Line] = Field(default_factory=list, max_length=100)


class TextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    beats: list[BeatBody] = Field(min_length=1, max_length=50)


class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template: TemplateId
    # Ask what the change would do (which pictures go out of date) without making it.
    dry_run: bool = False


def layout_answer(book: OpenBook, **extra: Any) -> dict[str, Any]:
    """The whole layout view, whatever was changed: the screen takes its numbers and labels from it."""
    return {**layout.layout_view(book), **extra, "book": book_payload(book)}


@router.get("/books/{book_id}/layout")
def read_layout(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return layout_answer(get_book(ctx, book_id))


@router.put("/books/{book_id}/layout/panels/{panel_id}")
def edit_panel(book_id: str, panel_id: str, body: PanelBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        layout.edit_panel(book, panel_id, body.crop, body.bubbles)
    return layout_answer(book)


@router.put("/books/{book_id}/layout/panels/{panel_id}/text")
def edit_text(book_id: str, panel_id: str, body: TextBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = writable_book(ctx, book_id)
    with plan_errors():
        layout.edit_text(book, panel_id, [layout.BeatText(b.id, b.narration, b.lines) for b in body.beats])
    return layout_answer(book)


@router.put("/books/{book_id}/layout/pages/{page_id}/template")
def change_template(
    book_id: str, page_id: str, body: TemplateBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Change a page's template. `stales` lists the pictures that go out of date because their
    shape changes; with `dry_run` nothing is changed and it is only what would happen."""
    book = writable_book(ctx, book_id)
    with plan_errors():
        stales = layout.change_template(book, page_id, body.template, body.dry_run)
    return layout_answer(book, stales=stales, dry_run=body.dry_run)
