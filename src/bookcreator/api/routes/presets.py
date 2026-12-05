"""Style and format presets: built-ins plus the user's own (which can override a built-in)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ValidationError

from bookcreator.api.deps import ApiError, field_error, from_validation_error, get_ctx
from bookcreator.context import AppContext
from bookcreator.core.models import FormatPreset, StylePreset
from bookcreator.presets.loader import (
    BUILTIN_DIR,
    PresetError,
    delete_user_preset,
    list_formats,
    list_styles,
    save_user_format,
    save_user_style,
)

router = APIRouter()

_SUBDIR = {"style": "styles", "format": "formats"}
_MODEL: dict[str, type[StylePreset] | type[FormatPreset]] = {
    "style": StylePreset,
    "format": FormatPreset,
}


def _kind(kind: str) -> str:
    if kind not in _SUBDIR:
        raise ApiError(404, "not_found", f"Unknown preset kind {kind!r}")
    return kind


def _describe(ctx: AppContext, kind: str, preset: BaseModel) -> dict[str, Any]:
    name = f"{preset.id}.yaml"  # type: ignore[attr-defined]
    return {
        **preset.model_dump(mode="json"),
        "builtin": (BUILTIN_DIR / _SUBDIR[kind] / name).is_file(),
        "user": (ctx.presets_dir / _SUBDIR[kind] / name).is_file(),
    }


@router.get("/presets")
def list_presets(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {
        "styles": [_describe(ctx, "style", p) for p in list_styles(ctx.presets_dir)],
        "formats": [_describe(ctx, "format", p) for p in list_formats(ctx.presets_dir)],
    }


@router.put("/presets/{kind}/{preset_id}")
def put_preset(
    kind: str,
    preset_id: str,
    raw: dict[str, Any] = Body(),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    """Save a user preset (a preset with a built-in's id overrides it)."""
    _kind(kind)
    raw = {k: v for k, v in raw.items() if k not in ("builtin", "user")}  # as listed
    try:
        preset = _MODEL[kind].model_validate(raw)
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    if preset.id != preset_id:
        raise field_error("id", msg="The id must match the one in the address")
    try:
        if isinstance(preset, StylePreset):
            save_user_style(ctx.presets_dir, preset)
        else:
            save_user_format(ctx.presets_dir, preset)
    except (PresetError, OSError) as exc:
        raise ApiError(500, "save_failed", f"Cannot save the preset: {exc}") from exc
    return _describe(ctx, kind, preset)


@router.delete("/presets/{kind}/{preset_id}")
def delete_preset(
    kind: str, preset_id: str, ctx: AppContext = Depends(get_ctx)
) -> dict[str, bool]:
    """Delete a user preset, or a user override (the built-in shows again)."""
    _kind(kind)
    user_file = ctx.presets_dir / _SUBDIR[kind] / f"{preset_id}.yaml"
    builtin = (BUILTIN_DIR / _SUBDIR[kind] / f"{preset_id}.yaml").is_file()
    if not user_file.is_file():
        if builtin:
            raise ApiError(409, "builtin_preset", f"{preset_id} is built in and cannot be deleted")
        raise ApiError(404, "not_found", f"No user {kind} preset {preset_id!r}")
    try:
        delete_user_preset(ctx.presets_dir, kind, preset_id)
    except PresetError as exc:
        raise ApiError(400, "invalid_preset", str(exc)) from exc
    except OSError as exc:
        raise ApiError(500, "delete_failed", f"Cannot delete the preset: {exc.strerror}") from exc
    return {"ok": True}


def open_in_file_manager(folder: Path) -> None:
    """Show a folder in the system file manager (returns without waiting for it)."""
    if sys.platform.startswith("win"):
        os.startfile(folder)  # type: ignore[attr-defined]  # noqa: S606
    else:
        subprocess.Popen(
            ["open" if sys.platform == "darwin" else "xdg-open", str(folder)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


@router.post("/presets/open-folder")
def open_presets_folder(ctx: AppContext = Depends(get_ctx)) -> dict[str, str]:
    try:
        ctx.presets_dir.mkdir(parents=True, exist_ok=True)
        open_in_file_manager(ctx.presets_dir)
    except OSError as exc:
        raise ApiError(500, "cannot_open", f"Cannot open the folder: {exc.strerror}") from exc
    return {"path": str(ctx.presets_dir)}
