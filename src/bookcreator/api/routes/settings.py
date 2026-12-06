"""Preferences, API keys, connection tests and the cache."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ValidationError, field_validator

from bookcreator.api.deps import ApiError, from_validation_error, get_ctx
from bookcreator.context import AppContext, BackendNotConfigured
from bookcreator.settings.prefs import MODELS_DIR, Preferences, new_book_spec, save_prefs
from bookcreator.settings.secrets import SECRET_ENV, SecretStoreUnavailable

log = logging.getLogger(__name__)
router = APIRouter()

# The only folders the app creates inside the cache dir. The cache dir is a user setting that
# may point at a folder with other things in it, so nothing else there is ever touched.
THUMBNAILS_DIR = "thumbnails"


# --------------------------------------------------------------------- settings


@router.get("/settings")
def get_settings(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.prefs.model_dump(mode="json")


@router.put("/settings")
def put_settings(
    changes: dict[str, Any] = Body(), ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Change some preferences (or all). They only seed books created afterwards."""
    try:
        prefs = Preferences.model_validate({**ctx.prefs.model_dump(), **changes})
    except ValidationError as exc:
        raise from_validation_error(exc) from None
    try:
        save_prefs(ctx.config_dir, prefs)
    except OSError as exc:
        raise ApiError(500, "save_failed", f"Cannot save the settings: {exc.strerror}") from exc
    ctx.prefs = prefs
    return prefs.model_dump(mode="json")


# ---------------------------------------------------------------------- secrets


class SecretBody(BaseModel):
    value: str
    persist: bool = False

    @field_validator("value")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The key is empty")
        return value


def _known(name: str) -> str:
    if name not in SECRET_ENV:
        raise ApiError(404, "not_found", f"Unknown secret {name!r}")
    return name


def _describe(ctx: AppContext, name: str) -> dict[str, Any]:
    """Where the key comes from and its last characters. Never the key."""
    info = ctx.secrets.info(name)
    return {"source": info.source, "hint": info.hint} if info else {"source": None, "hint": ""}


@router.get("/secrets")
def list_secrets(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {
        "keyring_available": ctx.secrets.keyring_available(),
        "secrets": {name: _describe(ctx, name) for name in SECRET_ENV},
    }


@router.put("/secrets/{name}")
def put_secret(
    name: str, body: SecretBody, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    _known(name)
    try:
        ctx.secrets.set(name, body.value, body.persist)
    except SecretStoreUnavailable as exc:
        raise ApiError(409, "no_keyring", str(exc)) from None
    return _describe(ctx, name)


@router.delete("/secrets/{name}")
def delete_secret(name: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    _known(name)
    ctx.secrets.delete(name)
    return _describe(ctx, name)  # an environment variable is still reported


# -------------------------------------------------------------- connection tests


def _scrub(ctx: AppContext, message: str) -> str:
    """Never let a provider's error text carry one of our keys back to the UI."""
    for name in SECRET_ENV:
        value = ctx.secrets.get(name)
        if value:
            message = message.replace(value, "***")
    return message


def _check_call(backend: Any) -> Any:
    check = getattr(backend, "check", None)
    if not callable(check):
        raise NotImplementedError("This provider cannot be tested yet.")
    return check()


def _check(
    ctx: AppContext,
    factory: Callable[[Any, Any], Any],
    what: str,
    probe: Callable[[Any], Any] = _check_call,
) -> dict[str, Any]:
    """Build the backend from the saved settings and `probe` it.

    The default probe calls the backend's `check()`, which must only prove authentication and
    model access with a call that costs nothing (e.g. listing models), never generate anything,
    and raise if it fails.
    """
    try:
        spec = new_book_spec(
            ctx.prefs,
            "Connection test",
            ctx.prefs.default_format,
            ctx.prefs.default_style,
            ctx.presets_dir,
            secrets=ctx.secrets,
        )
        backend = factory(spec, ctx.secrets)
        try:
            result = probe(backend)
        finally:
            release = getattr(backend, "release", None)
            if callable(release):
                release()
    except BackendNotConfigured:
        return {"ok": False, "message": f"The {what} provider is not configured yet."}
    except Exception as exc:  # a provider can fail in any way; the UI shows the text
        log.info("Connection test failed: %s", type(exc).__name__)
        return {"ok": False, "message": _scrub(ctx, str(exc) or type(exc).__name__)}
    return {"ok": True, "message": _scrub(ctx, str(result)) if result else "Connected."}


def _text_probe(backend: Any) -> Any:
    """One tiny prompt (this route only runs when the user clicks "Test")."""
    check = getattr(backend, "check", None)
    if callable(check):
        return check()
    backend.complete("You are a connection test.", "Reply with the single word: ok")
    return None


@router.post("/settings/test-text")
def test_text(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return _check(ctx, ctx.text_factory, "text", _text_probe)


@router.post("/settings/test-images")
def test_images(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return _check(ctx, ctx.image_factory, "image")


# ------------------------------------------------------------------------ cache


class ClearCacheBody(BaseModel):
    models: bool = False


def _unsafe_cache_dir(ctx: AppContext, cache: Path) -> str | None:
    """Why `cache` must not be emptied (it holds, or is, something that is not a cache)."""
    protected = [Path(ctx.prefs.books_dir).expanduser().resolve(), ctx.config_dir.resolve()]
    protected += [*ctx.library.paths(), *(b.store.root.resolve() for b in ctx.open_books.values())]
    if cache == Path(cache.anchor) or cache == Path.home().resolve():
        return "The cache folder is a root or home folder"
    for path in protected:
        if cache == path or cache in path.parents or path in cache.parents:
            return f"The cache folder overlaps {path}"
    return None


@router.post("/settings/clear-cache")
def clear_cache(
    body: ClearCacheBody | None = None, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    """Delete the app's thumbnails (and downloaded models if asked) from the cache folder.

    Only those named subfolders go; other files and folders there, and books, are never touched.
    """
    owned = [THUMBNAILS_DIR, *([MODELS_DIR] if body and body.models else [])]
    if body and body.models and ctx.local_download.status()["state"] == "running":
        raise ApiError(
            409, "downloading", "The model is downloading. Cancel the download before deleting models."
        )
    cache = Path(ctx.prefs.cache_dir).expanduser().resolve()
    reason = _unsafe_cache_dir(ctx, cache)
    if reason:
        raise ApiError(409, "unsafe_cache_dir", f"{reason}, so it was not cleared.")
    removed = 0
    for name in owned:
        child = cache / name
        try:
            if child.is_symlink() or child.is_file():
                child.unlink()  # a link is removed, never followed
            elif child.is_dir():
                shutil.rmtree(child)
            else:
                continue
        except OSError as exc:
            message = f"Cannot remove {name}: {exc.strerror}"
            raise ApiError(500, "clear_failed", message) from exc
        removed += 1
    return {"removed": removed}
