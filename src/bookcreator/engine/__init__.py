"""The local AI engine: an Ollama the app downloads and runs itself, and the models it runs.

`runtime.LocalEngine` installs, starts and stops the engine; `models` holds the fixed list of
models and pulls them; `gpu` hands the graphics card over between the engine and the picture
worker. The context keeps one engine (`ctx.engine`).
"""

from __future__ import annotations

from typing import Any


def checker_ready(ctx: Any) -> bool:
    """The picture checker can run here: the engine is runnable and the checker model is in it.
    (Whether the author wants checks is `ctx.prefs.check_pictures`.)"""
    engine = ctx.engine
    return bool(engine.runnable() and engine.models.installed("checker"))


def story_model_missing(ctx: Any, generation: Any) -> bool:
    """A book whose text is written locally cannot be written here yet: the engine is not
    runnable, or no story model is installed in it. False for a book that names another provider."""
    if generation.text_provider != "local" or not getattr(ctx, "local_text_needs_engine", True):
        return False
    from bookcreator.engine.models import story_models

    engine = ctx.engine
    try:
        return not (engine.runnable() and any(engine.models.installed(m.id) for m in story_models()))
    except Exception:
        return True
