"""The OpenAI API key: save it, remove it, and say whether there is one. It is never sent back."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from bookcreator.api.deps import ApiError, field_error, get_ctx
from bookcreator.context import AppContext
from bookcreator.settings.openai_key import KeyStoreError

router = APIRouter()


class KeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    value: str


@router.get("/openai-key")
def read_key(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.openai_key.status()


@router.put("/openai-key")
def save_key(body: KeyBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    try:
        ctx.openai_key.set(body.value)
    except ValueError as exc:
        raise field_error("value", msg=str(exc)) from None
    return ctx.openai_key.status()


@router.delete("/openai-key")
def remove_key(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    try:
        ctx.openai_key.delete()
    except KeyStoreError as exc:
        raise ApiError(409, "keyring", str(exc)) from None
    return ctx.openai_key.status()
