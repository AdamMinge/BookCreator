"""The application context: everything the API needs, built once at startup.

Backends are created per book by factories, so a book's own settings pick the provider and model.
The image factory never returns OpenAI for a local book.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from bookcreator.core.models import BookSpec
from bookcreator.images.base import GenerationError
from bookcreator.jobs.queue import FINISH_TIMEOUT
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, default_config_dir, load_prefs
from bookcreator.settings.secrets import Secrets
from bookcreator.text.factory import make_text_backend

if TYPE_CHECKING:
    from bookcreator.services import OpenBook

log = logging.getLogger(__name__)

# Development only: "1" swaps in fake text and image providers (no keys, no GPU, no cost) so the
# whole app can be walked through. Read here, in `default_context`, and nowhere else.
FAKE_PROVIDERS_ENV = "BOOKCREATOR_FAKE_PROVIDERS"

# What a text backend and an image provider look like is decided where they are written.
BackendFactory = Callable[[BookSpec, Secrets], Any]


class BackendNotConfigured(RuntimeError):
    """A text or image backend was asked for before one was set up."""


def _text_backend(spec: BookSpec, secrets: Secrets) -> Any:
    return make_text_backend(spec.generation, secrets)


def _image_provider(spec: BookSpec, secrets: Secrets) -> Any:
    generation = spec.generation
    if generation.image_provider == "openai":
        from bookcreator.images.openai import OpenAIImageProvider

        return OpenAIImageProvider(
            secrets.get("openai_api_key") or "",
            generation.openai_model,
            generation.openai_quality,
        )
    # Task 17 replaces this with the local GPU engine. Never fall back to OpenAI for a local book.
    raise GenerationError("Local image engine is not installed yet.", "invalid")


def _no_publish(book_id: str | None, event: dict) -> None:
    """Where events go until an API server is listening (nobody)."""


@dataclass
class AppContext:
    config_dir: Path
    prefs: Preferences
    secrets: Secrets
    library: Library
    presets_dir: Path
    text_factory: BackendFactory = _text_backend
    image_factory: BackendFactory = _image_provider
    # True when the fake providers are in use (the UI then shows a banner).
    fake_providers: bool = False
    # Open books by spec id. Hold `books_lock` while checking and changing the dict.
    open_books: dict[str, OpenBook] = field(default_factory=dict)
    books_lock: threading.RLock = field(default_factory=threading.RLock)
    # Set by the API server to push an event to the UI; safe to call from any thread.
    publish: Callable[[str | None, dict], None] = _no_publish

    def has_active_jobs(self) -> bool:
        with self.books_lock:
            return any(book.has_active_jobs() for book in self.open_books.values())

    def stop_jobs(
        self, mode: Literal["finish", "cancel"], timeout: float = FINISH_TIMEOUT
    ) -> None:
        """Stop the running work of every open book before the app quits.

        "finish" lets each book's current item complete and returns when they have (or after
        `timeout`, one deadline for all books); "cancel" stops at once and keeps what is done.
        Every book is stopped before any is waited for, so none starts new (paid) work while
        another finishes. Can take a while: never call it from the GUI thread.
        """
        with self.books_lock:
            books = list(self.open_books.values())
        for book in books:
            book.stop_jobs(mode, timeout=0)
        if mode != "finish":
            return
        deadline = time.monotonic() + timeout
        for book in books:
            book.wait_jobs(max(0.0, deadline - time.monotonic()))

    def shutdown(self) -> None:
        """Close every open book (releasing its lock). Safe to call more than once."""
        with self.books_lock:
            books = list(self.open_books.values())
            self.open_books.clear()
        for book in books:
            book.close()


def default_context(config_dir: Path | None = None) -> AppContext:
    """The context for the real app. Reads preferences but writes nothing."""
    config_dir = Path(config_dir) if config_dir is not None else default_config_dir()
    ctx = AppContext(
        config_dir=config_dir,
        prefs=load_prefs(config_dir),
        secrets=Secrets(),
        library=Library(config_dir),
        presets_dir=config_dir / "presets",
    )
    if os.environ.get(FAKE_PROVIDERS_ENV) == "1":
        from bookcreator.testing.fake_providers import fake_image_provider, fake_text_backend

        log.warning(
            "%s=1: using FAKE providers for text and images. Development only: nothing real is "
            "generated.",
            FAKE_PROVIDERS_ENV,
        )
        ctx.text_factory = fake_text_backend
        ctx.image_factory = fake_image_provider
        ctx.fake_providers = True
    return ctx
