"""Services that work on an open book. Each open book is an `OpenBook`."""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from bookcreator.core.models import PagePlan, StoryDraft
from bookcreator.core.store import BookStore
from bookcreator.core.subjects import NotFound
from bookcreator.engine.gpu import before_pictures
from bookcreator.jobs.queue import FINISH_TIMEOUT, JobQueue

if TYPE_CHECKING:
    from bookcreator.context import AppContext


class Conflict(Exception):
    """The request is fine but this book cannot do it now (HTTP 409): a stable `code` and a message,
    and `details` the answer carries next to them (e.g. `{"usages": [...]}`)."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})


__all__ = ["Conflict", "NotFound", "OpenBook", "locked"]  # NotFound: what the request names is not there (404)


class _ContextEvents:
    """Publishes through `ctx.publish`, looked up at publish time (the server sets it later)."""

    def __init__(self, ctx: AppContext):
        self._ctx = ctx

    def publish(self, book_id: str | None, event: dict[str, Any]) -> None:
        self._ctx.publish(book_id, event)


@dataclass
class OpenBook:
    store: BookStore
    ctx: AppContext
    queue: JobQueue | None = None
    # Held around every read-modify-write of the story and the page plan, so that two edits (a
    # crop and a text, a story edit and a plan landing) never write over each other. Re-entrant,
    # because the operations call each other. Never held while calling a provider or waiting for
    # the queue: only for the short read, change and save of the files.
    write_lock: threading.RLock = field(default_factory=threading.RLock)

    @classmethod
    def open(cls, store: BookStore, ctx: AppContext) -> OpenBook:
        """Wrap an opened store and, for a writable book, attach its job queue (reconciled)."""
        book = cls(store, ctx)
        if not store.read_only:
            book.queue = JobQueue(
                store,
                # Read at run time, so a changed book setting or preference applies next run.
                lambda: ctx.image_factory(store.spec),
                _ContextEvents(ctx),
                limit=lambda: store.spec.generation.max_requests_per_run,
                # one picture at a time: the local engine has one graphics card (and is `serial`)
                concurrency=1,
                # The local AI engine lets go of the graphics card before the picture worker.
                before_local_gpu=lambda: before_pictures(ctx.engine),
                # Whether a batch's new pictures are checked (the setting, read at its start).
                checker_factory=ctx.picture_checker,
                # The app's one graphics card: a story (of any book) and these pictures take turns.
                gpu=ctx.gpu,
            )
            book.queue.reconcile_now()
        return book

    def require_queue(self) -> JobQueue:
        """The job queue, for work that starts a run. A read-only book is refused with the one
        read-only message (`BookError`); a book without a queue is a `Conflict`."""
        self.store.require_writable()
        if self.queue is None:
            raise Conflict("no_queue", "This book cannot run jobs right now.")
        return self.queue

    def require_plan(self, message: str = "Plan the pages first.") -> PagePlan:
        """The current page plan, or `Conflict("no_plan", message)`."""
        plan = self.store.current_plan()
        if plan is None:
            raise Conflict("no_plan", message)
        return plan

    def require_story(self, message: str = "Write the story first.") -> StoryDraft:
        """The current story draft, or `Conflict("no_story", message)`."""
        draft = self.store.current_story()
        if draft is None:
            raise Conflict("no_story", message)
        return draft

    def has_active_jobs(self) -> bool:
        """True while a job of this book is running or waiting (paused work is not active)."""
        return self.queue is not None and self.queue.has_active()

    def stop_jobs(self, mode: Literal["finish", "cancel"], timeout: float = FINISH_TIMEOUT) -> None:
        """Stop this book's jobs for quitting: "finish" blocks until the current item is done
        (the rest stays resumable; `timeout=0` only stops, see `wait_jobs`); "cancel" drops
        pending work and returns at once."""
        if self.queue is not None:
            self.queue.stop(mode, timeout)

    def wait_jobs(self, timeout: float) -> bool:
        """After `stop_jobs("finish", timeout=0)`: wait for the item in flight. False on timeout."""
        return self.queue is None or self.queue.wait_stopped(timeout)

    def close(self) -> None:
        """Release the book: stop the queue, free its provider (and GPU worker), unlock."""
        if self.queue is not None:
            self.queue.close()
        self.store.close()


def locked[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Run a service function (its first argument is the `OpenBook`) under the book's write lock."""

    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        with args[0].write_lock:  # type: ignore[attr-defined]
            return fn(*args, **kwargs)

    return run
