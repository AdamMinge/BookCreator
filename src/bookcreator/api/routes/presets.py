"""Style and format presets: built-ins plus the user's own (which can override a built-in)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel, ConfigDict, ValidationError

from bookcreator.api.deps import (
    ApiError,
    FieldErrors,
    field_error,
    from_validation_error,
    get_book,
    get_ctx,
    service_errors,
    writable_book,
)
from bookcreator.api.routes.books import book_payload
from bookcreator.context import AppContext
from bookcreator.core.models import ID_PATTERN, RETIRED_STYLE_FIELDS, FormatPreset, StylePreset
from bookcreator.presets.loader import (
    BUILTIN_DIR,
    PresetError,
    delete_user_preset,
    list_formats,
    list_styles,
    save_user_format,
    save_user_style,
)
from bookcreator.presets.validate import format_problems, style_problems
from bookcreator.services import preset_update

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


SAMPLES = "samples"
_SAMPLE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(png|jpe?g|webp)$")
_SAMPLE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
_NOT_BUILTIN_EDITABLE = "Built-in presets can be duplicated, not edited"


def _sample_file(ctx: AppContext, name: str) -> Path | None:
    """The sample picture `name`: the author's own `samples/` folder first, then the built-in one."""
    if not _SAMPLE_NAME.fullmatch(name):
        return None
    for folder in (ctx.presets_dir / SAMPLES, BUILTIN_DIR / SAMPLES):
        path = folder / name
        try:
            if path.is_file() and path.resolve().is_relative_to(folder.resolve()):
                return path
        except OSError:
            continue
    return None


def _sample_url(ctx: AppContext, preset: BaseModel) -> str | None:
    """Where the UI gets a style's sample picture, or None (it then shows the palette)."""
    sample = getattr(preset, "sample", None)
    if not sample or not sample.startswith(f"{SAMPLES}/"):
        return None
    name = sample.removeprefix(f"{SAMPLES}/")
    return f"/api/presets/{SAMPLES}/{name}" if _sample_file(ctx, name) else None


def _describe(ctx: AppContext, kind: str, preset: BaseModel) -> dict[str, Any]:
    name = f"{preset.id}.yaml"  # type: ignore[attr-defined]
    described = {
        **preset.model_dump(mode="json"),
        "builtin": (BUILTIN_DIR / _SUBDIR[kind] / name).is_file(),
        "user": (ctx.presets_dir / _SUBDIR[kind] / name).is_file(),
    }
    if kind == "style":
        described["sample_url"] = _sample_url(ctx, preset)
    return described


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
    raw = {k: v for k, v in raw.items() if k not in ("builtin", "user", "sample_url")}  # as listed
    if kind == "style":
        # Retired fields are part of every picture's fingerprint: the stored value is kept (the
        # default for a new preset), whatever the request says, so that updating a book from this
        # preset never makes its pictures out of date for nothing.
        stored = _find(ctx, "style", preset_id)
        kept = stored if isinstance(stored, StylePreset) else None
        for name in RETIRED_STYLE_FIELDS:
            raw[name] = getattr(kept, name) if kept else StylePreset.model_fields[name].default
    try:
        preset = _MODEL[kind].model_validate(raw)
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    if preset.id != preset_id:
        raise field_error("id", msg="The id must match the one in the address")
    builtin = (BUILTIN_DIR / _SUBDIR[kind] / f"{preset_id}.yaml").is_file()
    if builtin and not (ctx.presets_dir / _SUBDIR[kind] / f"{preset_id}.yaml").is_file():
        # only a copy of it (a file the author dropped in the folder is theirs to edit)
        raise ApiError(409, "builtin_preset", _NOT_BUILTIN_EDITABLE)
    problems = style_problems(preset) if isinstance(preset, StylePreset) else format_problems(preset)
    if problems:
        raise FieldErrors(
            [{"loc": ["body", *key.split(".")], "msg": msg} for key, msg in problems.items()]
        )
    try:
        if isinstance(preset, StylePreset):
            save_user_style(ctx.presets_dir, preset)
        else:
            save_user_format(ctx.presets_dir, preset)
    except (PresetError, OSError) as exc:
        raise ApiError(500, "save_failed", f"Cannot save the preset: {exc}") from exc
    return _describe(ctx, kind, preset)


def _find(ctx: AppContext, kind: str, preset_id: str) -> StylePreset | FormatPreset | None:
    presets = list_styles(ctx.presets_dir) if kind == "style" else list_formats(ctx.presets_dir)
    return next((p for p in presets if p.id == preset_id), None)


def _free_id(ctx: AppContext, kind: str, base: str) -> str:
    taken = {p.id for p in (list_styles(ctx.presets_dir) if kind == "style" else list_formats(ctx.presets_dir))}
    n = 1
    while True:
        suffix = "-copy" if n == 1 else f"-copy-{n}"
        candidate = base[: 64 - len(suffix)].rstrip("-") + suffix
        if candidate not in taken and re.fullmatch(ID_PATTERN, candidate):
            return candidate
        n += 1


@router.post("/presets/{kind}/{preset_id}/duplicate")
def duplicate_preset(kind: str, preset_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Copy a preset (a built-in or the author's own) into a new user preset with a free id."""
    _kind(kind)
    source = _find(ctx, kind, preset_id)
    if source is None:
        raise ApiError(404, "not_found", f"No {kind} preset {preset_id!r}")
    copy = source.model_copy(update={"id": _free_id(ctx, kind, source.id), "name": f"{source.name} copy"})
    try:
        if isinstance(copy, StylePreset):
            save_user_style(ctx.presets_dir, copy)
        else:
            save_user_format(ctx.presets_dir, copy)  # type: ignore[arg-type]
    except (PresetError, OSError) as exc:
        raise ApiError(500, "save_failed", f"Cannot save the preset: {exc}") from exc
    return _describe(ctx, kind, copy)


@router.get("/presets/samples/{name}")
def sample_picture(name: str, ctx: AppContext = Depends(get_ctx)) -> FileResponse:
    """The sample picture of a style: a real PNG, JPEG or WebP from a samples folder, nothing else."""
    path = _sample_file(ctx, name)
    if path is None:
        raise ApiError(404, "not_found", "No such sample picture.")
    try:
        with Image.open(path) as img:
            media_type = _SAMPLE_TYPES.get(img.format or "")
    except (OSError, ValueError, Image.DecompressionBombError):
        media_type = None
    if media_type is None:
        raise ApiError(400, "invalid_path", "That file cannot be shown.")
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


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


# ------------------------------------------------------------- a book's own copy of a preset


class PresetUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["style", "format"]
    dry_run: bool  # said every time: a changing call is never an accident of a default
    # From the dry run the author looked at; required to change anything (see `update_token`).
    token: str | None = None


@router.get("/books/{book_id}/preset-update/{kind}")
def preset_update_status(
    book_id: str, kind: Literal["style", "format"], ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Is the book's copy of its preset the preset's current version, and what would updating do?"""
    book = get_book(ctx, book_id)
    with service_errors():
        return preset_update.update_from_preset(book, kind, dry_run=True)


@router.post("/books/{book_id}/preset-update")
def update_from_preset(
    book_id: str, body: PresetUpdateBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """"Update from preset": take the preset's current version into this book. Nothing else ever
    does. With `dry_run` it only says what would change and which items would go out of date."""
    book = get_book(ctx, book_id) if body.dry_run else writable_book(ctx, book_id)
    if not body.dry_run and not body.token:
        raise field_error("token", msg="Look at what would change first: a real update needs the token of a dry run")
    with service_errors():
        answer = preset_update.update_from_preset(book, body.kind, body.dry_run, body.token)
    return {**answer, "book": book_payload(book)}
