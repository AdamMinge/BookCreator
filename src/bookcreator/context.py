"""The application context: everything the API needs, built once at startup.

Backends are created per book by factories, so a book's own settings pick the provider and model.
Until the text and image backends exist the default factories raise `BackendNotConfigured`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bookcreator.core.models import BookSpec
from bookcreator.core.store import BookStore
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, default_config_dir, load_prefs
from bookcreator.settings.secrets import Secrets

# What a text backend and an image provider look like is decided where they are written.
BackendFactory = Callable[[BookSpec, Secrets], Any]


class BackendNotConfigured(RuntimeError):
    """A text or image backend was asked for before one was set up."""


def _no_text_backend(spec: BookSpec, secrets: Secrets) -> Any:
    raise BackendNotConfigured("No text backend is configured yet.")


def _no_image_provider(spec: BookSpec, secrets: Secrets) -> Any:
    raise BackendNotConfigured("No image provider is configured yet.")


@dataclass
class AppContext:
    config_dir: Path
    prefs: Preferences
    secrets: Secrets
    library: Library
    presets_dir: Path
    text_factory: BackendFactory = _no_text_backend
    image_factory: BackendFactory = _no_image_provider
    open_books: dict[str, BookStore] = field(default_factory=dict)


def default_context(config_dir: Path | None = None) -> AppContext:
    """The context for the real app. Reads preferences but writes nothing."""
    config_dir = Path(config_dir) if config_dir is not None else default_config_dir()
    return AppContext(
        config_dir=config_dir,
        prefs=load_prefs(config_dir),
        secrets=Secrets(),
        library=Library(config_dir),
        presets_dir=config_dir / "presets",
    )
