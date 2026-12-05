"""Per-user settings (not per-book): which story provider to use. Stored in ~/.config/bookcreator/settings.yaml."""
import os
from pathlib import Path

import yaml
from pydantic import BaseModel


class Settings(BaseModel):
    text_provider: str | None = None  # anthropic | openai | codex | ollama
    text_model: str | None = None


def config_dir() -> Path:
    override = os.environ.get("BOOKCREATOR_CONFIG_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "bookcreator"


def load_settings() -> Settings:
    path = config_dir() / "settings.yaml"
    if not path.is_file():
        return Settings()
    try:
        return Settings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (yaml.YAMLError, ValueError):
        return Settings()  # a broken settings file must never block making a book


def save_settings(settings: Settings) -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "settings.yaml").write_text(yaml.safe_dump(settings.model_dump(), sort_keys=False), encoding="utf-8")
