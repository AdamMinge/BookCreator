"""Build the story-text backend of a book: a story model in the app's local AI engine
(`text.local`), or OpenAI (`text.openai`) when the book's `story_writer` says so."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from bookcreator.core.models import GenerationSettings
from bookcreator.text.base import TextBackend, TextError


def story_model_for(engine: Any, book_model: str | None, chosen: str | None) -> Any:
    """The story model a book's text is written with: the book's own `text_model` when it names
    an installed story model, else the one chosen in Settings when installed, else any installed
    story model. None when no story model is installed."""
    from bookcreator.engine.models import MODELS, is_story_model, story_models

    wanted = [m for m in (book_model, chosen) if is_story_model(m)] + [m.id for m in story_models()]
    for model_id in dict.fromkeys(wanted):
        if engine.models.installed(model_id):
            return MODELS[model_id]
    return None


def _local_backend(
    spec_generation: GenerationSettings,
    engine: Any,
    story_model: str | None,
    gpu: Any,
    language: str | None,
) -> TextBackend:
    from bookcreator.text.local import INSTALL, LocalTextBackend

    if engine is None or not engine.runnable():
        raise TextError(INSTALL)
    model = story_model_for(engine, spec_generation.text_model, story_model)
    if model is None:
        raise TextError(f"No story model is installed. {INSTALL}")
    return LocalTextBackend(engine, model, gpu=gpu, language=language)


def make_text_backend(
    spec_generation: GenerationSettings,
    *,
    engine: Any = None,
    story_model: str | None = None,
    gpu: Any = None,
    language: str | None = None,
    openai_key: Callable[[], str | None] = lambda: None,
    openai_model: str = "",
) -> TextBackend:
    """The book's backend. For a book OpenAI writes: `openai_model` with the author's key
    (`openai_key` is called for such a book only). For any other: the story model of the app's `engine` (the book's own `text_model`
    when it names an installed one, else the one chosen in Settings, `story_model`). It takes the
    graphics card through `gpu` (`engine.gpu.StoryCard`) and sizes its context for the book's
    `language`."""
    if spec_generation.story_writer == "openai":
        from bookcreator.text.openai import ADD_KEY, OpenAITextBackend

        key = openai_key()
        if not key:
            raise TextError(ADD_KEY)
        return OpenAITextBackend(key, openai_model)
    return _local_backend(spec_generation, engine, story_model, gpu, language)
