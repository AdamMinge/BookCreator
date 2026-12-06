"""The local GPU engine's setup: readiness, and the model download (progress comes as events).

GET  /local/readiness        packages, GPU, model files, the download's state and size
POST /local/download         {size_bytes}: start (or resume) the download the author confirmed
POST /local/download/cancel  stop it; what is downloaded stays and reads "partial"
GET  /local/download         the download's state

Progress is published as `{"type": "local_download", state, done, total, message}` events.
Nothing here ever starts a download by itself, and nothing here touches a book.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from bookcreator.api.deps import ApiError, get_ctx
from bookcreator.context import AppContext
from bookcreator.images import local
from bookcreator.images.local_setup import DownloadError, readiness

router = APIRouter()


@router.get("/local/readiness")
async def get_readiness(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    result = await asyncio.to_thread(readiness, ctx.models_dir)
    result["download"] = ctx.local_download.status()
    return result


class DownloadBody(BaseModel):
    # The size the author saw and confirmed; a different size is not what they agreed to.
    size_bytes: int


@router.get("/local/download")
def download_status(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.local_download.status()


@router.post("/local/download", status_code=202)
def start_download(body: DownloadBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    if body.size_bytes != local.model_bytes():
        raise ApiError(
            409,
            "size_changed",
            "The download is not the size that was shown. Check readiness again before starting.",
        )
    missing = [m for m in local.missing_dependencies() if m == "huggingface_hub"]
    if missing:
        raise ApiError(409, "missing_deps", local.deps_message(missing))
    if local.model_status(ctx.models_dir) == "ready":
        raise ApiError(409, "already_downloaded", "The model is already downloaded.")
    try:
        ctx.local_download.start(ctx.models_dir)
    except DownloadError as exc:
        raise ApiError(409, "downloading", str(exc)) from None
    return ctx.local_download.status()


@router.post("/local/download/cancel")
def cancel_download(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    ctx.local_download.cancel()
    return ctx.local_download.status()
