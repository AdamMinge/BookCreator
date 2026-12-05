"""Pick the story-text provider: explicit choice > env > saved settings > whatever is available."""
import os
import shutil

from bookcreator.settings import load_settings
from bookcreator.text.base import TextBackend

PROVIDERS = ("anthropic", "openai", "codex", "ollama")


def available_providers() -> list[str]:
    """Providers that look usable right now (ollama is never auto-detected)."""
    found = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        found.append("anthropic")
    if os.environ.get("OPENAI_API_KEY"):
        found.append("openai")
    if shutil.which("codex"):
        found.append("codex")
    return found


def make_text_backend(provider: str | None = None, model: str | None = None) -> TextBackend:
    saved = load_settings()
    provider = provider or os.environ.get("BOOKCREATOR_TEXT_PROVIDER") or saved.text_provider
    if provider and provider == saved.text_provider:
        model = model or saved.text_model
    if not provider:
        found = available_providers()
        if not found:
            raise RuntimeError(
                "no story provider is set up. Choose one:\n"
                "  anthropic - export ANTHROPIC_API_KEY=...\n"
                "  openai    - export OPENAI_API_KEY=...\n"
                "  codex     - install Codex CLI and log in (no API key needed)\n"
                "  ollama    - run a local model, then use --provider ollama --model <name>")
        provider = found[0]
    if provider == "anthropic":
        from bookcreator.text.claude import ClaudeTextBackend
        return ClaudeTextBackend(model) if model else ClaudeTextBackend()
    if provider == "openai":
        from bookcreator.text.openai import OpenAITextBackend
        return OpenAITextBackend(model) if model else OpenAITextBackend()
    if provider == "codex":
        from bookcreator.text.codex import CodexCliBackend
        return CodexCliBackend(model)
    if provider == "ollama":
        from bookcreator.text.ollama import OllamaTextBackend
        if not model:
            raise ValueError("ollama needs a model name, e.g. --model llama3.1")
        return OllamaTextBackend(model)
    raise ValueError(f"unknown provider '{provider}' (choose from: {', '.join(PROVIDERS)})")
