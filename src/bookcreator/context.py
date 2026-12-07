"""The application context: everything the API needs, built once at startup.

Backends are created per book by factories, so a book's own settings pick the provider and model.
The image factory never returns OpenAI for a local book: a local book gets the local engine, or an
error saying what is missing.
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
from bookcreator.engine import checker_ready
from bookcreator.engine.gpu import GpuLease
from bookcreator.engine.runtime import LocalEngine
from bookcreator.images.local_setup import ModelDownload
from bookcreator.jobs.queue import FINISH_TIMEOUT
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import MODELS_DIR, Preferences, default_config_dir, load_prefs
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


def _image_provider(spec: BookSpec, secrets: Secrets, models_dir: Path | None = None) -> Any:
    generation = spec.generation
    if generation.image_provider == "openai":
        from bookcreator.images.openai import OpenAIImageProvider

        return OpenAIImageProvider(
            secrets.get("openai_api_key") or "",
            generation.openai_model,
            generation.openai_quality,
        )
    # The local GPU engine, or GenerationError("invalid") naming what is missing. Never OpenAI.
    from bookcreator.images.local import default_models_dir, make_provider

    return make_provider(spec, models_dir or default_models_dir())


def _no_publish(book_id: str | None, event: dict) -> None:
    """Where events go until an API server is listening (nobody)."""


@dataclass
class AppContext:
    config_dir: Path
    prefs: Preferences
    secrets: Secrets
    library: Library
    presets_dir: Path
    # None: the real backends (`default_text_backend`), the local one on this context's engine.
    text_factory: BackendFactory = None  # type: ignore[assignment]
    # None: the real providers (`default_image_provider`), with this context's model folder.
    image_factory: BackendFactory = None  # type: ignore[assignment]
    # True when the fake providers are in use (the UI then shows a banner).
    fake_providers: bool = False
    # Open books by spec id. Hold `books_lock` while checking and changing the dict.
    open_books: dict[str, OpenBook] = field(default_factory=dict)
    books_lock: threading.RLock = field(default_factory=threading.RLock)
    # Set by the API server to push an event to the UI; safe to call from any thread.
    publish: Callable[[str | None, dict], None] = _no_publish
    # The local model download (one per app; only the Download button starts it).
    local_download: ModelDownload = None  # type: ignore[assignment]
    # The local AI engine (Ollama, run by the app; only the Install button installs it).
    engine: LocalEngine = None  # type: ignore[assignment]
    # Makes the picture checker of a batch (None: the real one, on this context's engine). Only
    # called when pictures are to be checked (`picture_checker`).
    checker_factory: Callable[[], Any] = None  # type: ignore[assignment]
    # The one owner of the graphics card in the app: a book's pictures and checks, or a story.
    gpu: GpuLease = field(default_factory=GpuLease)
    # False when `text_factory` writes a "local" book's text without the engine (the e2e server's
    # fake writer): the Story step then does not ask for the engine and a story model.
    local_text_needs_engine: bool = True

    def __post_init__(self) -> None:
        if self.text_factory is None:
            self.text_factory = self.default_text_backend
        if self.image_factory is None:
            self.image_factory = self.default_image_provider
        if self.local_download is None:
            self.local_download = ModelDownload(publish=lambda event: self.publish(None, event))
        if self.engine is None:
            self.engine = LocalEngine(
                lambda: Path(self.prefs.cache_dir).expanduser(),
                publish=lambda event: self.publish(None, event),
            )
        if self.checker_factory is None:
            self.checker_factory = self.default_checker

    @property
    def models_dir(self) -> Path:
        """Where downloaded local models live: the `models` folder of the cache folder."""
        return Path(self.prefs.cache_dir).expanduser() / MODELS_DIR

    def default_text_backend(self, spec: BookSpec, secrets: Secrets) -> Any:
        """The real text backend for a book (its own settings choose which). A "local" book gets
        the story model chosen in Settings, in this context's engine; it takes the graphics card
        (`gpu`) before its first request (`engine.gpu.StoryCard`)."""
        from bookcreator.engine.gpu import StoryCard

        return make_text_backend(
            spec.generation,
            secrets,
            engine=self.engine,
            story_model=self.prefs.story_model,
            gpu=StoryCard(self),
            language=spec.language,
        )

    def default_image_provider(self, spec: BookSpec, secrets: Secrets) -> Any:
        """The real image provider for a book (its own settings choose which)."""
        return _image_provider(spec, secrets, self.models_dir)

    def default_checker(self) -> Any:
        """The real picture checker, on this context's local AI engine."""
        from bookcreator.images.checker import PictureChecker

        return PictureChecker(self.engine)

    def checks_pictures(self) -> bool:
        """A batch that starts now has its new pictures checked: "Check pictures" is on in
        Settings, and the local AI engine and its checker model are there."""
        if not self.prefs.check_pictures:
            return False
        try:
            return checker_ready(self)
        except Exception:
            log.warning("Cannot tell whether the picture checker is ready", exc_info=True)
            return False

    def picture_checker(self) -> Any | None:
        """The picture checker for a batch that starts now, or None when its pictures are not
        checked (`checks_pictures`). Each book's job queue asks once per batch."""
        return self.checker_factory() if self.checks_pictures() else None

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
        """Close every open book (releasing its lock), stop a model download (it resumes next
        time) and stop the local AI engine. Safe to call more than once."""
        self.local_download.cancel()
        with self.books_lock:
            books = list(self.open_books.values())
            self.open_books.clear()
        for book in books:
            book.close()
        try:
            self.engine.close()
        except Exception:
            log.warning("Stopping the local AI engine failed", exc_info=True)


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
        log.warning(
            "%s=1: using FAKE providers for text and images. Development only: nothing real is "
            "generated.",
            FAKE_PROVIDERS_ENV,
        )
        use_fake_providers(ctx)
    return ctx


def use_fake_providers(ctx: AppContext) -> AppContext:
    """Swap in the fake text and image providers, the fake local AI engine and the fake picture
    checker (no keys, no GPU, no downloads, no cost) and mark the context as in test mode, so that the UI says so and the
    books made in it are marked.

    Development only. The environment switch is read in `default_context` and nowhere else; the
    end-to-end server (`bookcreator.testing.serve`) calls this itself."""
    from bookcreator.testing.fake_providers import (
        FakeLocalEngine,
        fake_checker,
        fake_image_provider,
        fake_text_backend,
    )

    ctx.text_factory = fake_text_backend
    ctx.image_factory = fake_image_provider
    ctx.engine = FakeLocalEngine(publish=lambda event: ctx.publish(None, event))  # type: ignore[assignment]
    checker = fake_checker()  # one for the session: it counts the tries of each picture
    ctx.checker_factory = lambda: checker
    ctx.fake_providers = True
    return ctx
