"""Build the story-text backend a book asks for. Keys come from `Secrets`, never from the environment.

"local" (the default) is a story model in the app's local AI engine (`text.local`)."""

from __future__ import annotations

import shutil
from typing import Any

from bookcreator.core.models import GenerationSettings
from bookcreator.settings.secrets import Secrets
from bookcreator.text.base import TextBackend, TextError

PROVIDERS = ("local", "anthropic", "openai", "codex", "ollama")


def available_text_providers(secrets: Secrets) -> list[str]:
    """Providers that look usable now, in the order anthropic, openai, codex.

    Ollama is never auto-detected: it needs a model name, so the user picks it.
    """
    found = []
    if secrets.get("anthropic_api_key"):
        found.append("anthropic")
    if secrets.get("openai_api_key"):
        found.append("openai")
    if shutil.which("codex"):
        found.append("codex")
    return found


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
    secrets: Secrets,
    *,
    engine: Any = None,
    story_model: str | None = None,
    gpu: Any = None,
    language: str | None = None,
) -> TextBackend:
    """The backend for the book's `text_provider`. "local" needs the app's `engine` (with the
    story model chosen in Settings, `story_model`), takes the graphics card through `gpu`
    (`engine.gpu.StoryCard`) and sizes its context for the book's `language`."""
    provider, model = spec_generation.text_provider, spec_generation.text_model or None
    if provider == "local":
        return _local_backend(spec_generation, engine, story_model, gpu, language)
    if provider == "anthropic":
        from bookcreator.text.anthropic import DEFAULT_MODEL, AnthropicTextBackend

        key = secrets.get("anthropic_api_key")
        if not key:
            raise TextError("No Anthropic API key. Add one in Settings, or pick another provider.")
        return AnthropicTextBackend(key, model or DEFAULT_MODEL)
    if provider == "openai":
        from bookcreator.text.openai import DEFAULT_MODEL, OpenAITextBackend

        key = secrets.get("openai_api_key")
        if not key:
            raise TextError("No OpenAI API key. Add one in Settings, or pick another provider.")
        return OpenAITextBackend(key, model or DEFAULT_MODEL)
    if provider == "codex":
        from bookcreator.text.codex import CodexCliBackend

        return CodexCliBackend(model)
    if provider == "ollama":
        from bookcreator.text.ollama import OllamaTextBackend

        if not model:
            raise TextError("Ollama needs a model name, for example llama3.1. Set it in Settings.")
        return OllamaTextBackend(model)
    raise TextError(f"Unknown text provider {provider!r} (choose from: {', '.join(PROVIDERS)}).")
