"""Build the story-text backend a book asks for. Keys come from `Secrets`, never from the environment."""

from __future__ import annotations

import shutil

from bookcreator.core.models import GenerationSettings
from bookcreator.settings.secrets import Secrets
from bookcreator.text.base import TextBackend, TextError

PROVIDERS = ("anthropic", "openai", "codex", "ollama")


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


def make_text_backend(spec_generation: GenerationSettings, secrets: Secrets) -> TextBackend:
    provider, model = spec_generation.text_provider, spec_generation.text_model or None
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
