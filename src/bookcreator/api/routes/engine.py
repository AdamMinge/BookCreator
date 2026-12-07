"""The local AI engine (an Ollama the app runs) and its models.

GET    /engine                the engine's state, its download size and the models
POST   /engine/install        download and unpack the pinned engine (in the background)
DELETE /engine/install        stop an install (nothing of it is kept)
POST   /engine/models/{id}    download a model into the engine (in the background)
DELETE /engine/models/{id}    remove the model (refused while it downloads)
DELETE /engine/models/{id}/pull   stop the model's download (what is downloaded is kept;
                                  nothing happens when no download runs: never removes it)

Progress comes as `{"type": "engine", ...}` and `{"type": "engine_model", "model": id, ...}`
events. Nothing here installs or downloads anything by itself.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends

from bookcreator.api.deps import ApiError, get_ctx
from bookcreator.context import AppContext
from bookcreator.engine.models import MODELS
from bookcreator.engine.runtime import ENGINE_BYTES, ENGINE_VERSION, EngineError

router = APIRouter()


def _view(ctx: AppContext) -> dict[str, Any]:
    return {
        **ctx.engine.status(),
        "version": ENGINE_VERSION,
        "download_bytes": ENGINE_BYTES,
        "models": ctx.engine.models.list(),
    }


def _model(model_id: str) -> str:
    if model_id not in MODELS:
        raise ApiError(404, "not_found", f"No engine model {model_id!r}.")
    return model_id


@router.get("/engine")
async def get_engine(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return await asyncio.to_thread(_view, ctx)


@router.post("/engine/install", status_code=202)
def install_engine(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    try:
        ctx.engine.install()
    except EngineError as exc:
        raise ApiError(409, "engine_busy", str(exc)) from None
    return _view(ctx)


@router.delete("/engine/install")
def cancel_engine_install(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    ctx.engine.cancel_install()
    return _view(ctx)


@router.post("/engine/models/{model_id}", status_code=202)
def pull_model(model_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    _model(model_id)
    try:
        ctx.engine.models.pull(model_id)
    except EngineError as exc:
        raise ApiError(409, "engine_not_ready", str(exc)) from None
    return _view(ctx)


@router.delete("/engine/models/{model_id}/pull")
def cancel_model_pull(model_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Stop the download. A separate route from Remove: "Cancel download" pressed just after
    the download finished must not delete the model."""
    _model(model_id)
    ctx.engine.models.cancel(model_id)
    return _view(ctx)


@router.delete("/engine/models/{model_id}")
def remove_model(model_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    _model(model_id)
    try:
        ctx.engine.models.remove(model_id)
    except EngineError as exc:
        raise ApiError(409, "engine_not_ready", str(exc)) from None
    return _view(ctx)
