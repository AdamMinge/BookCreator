"""Sharing the one graphics card between the local AI engine and the picture worker.

The card holds one of them at a time: the picture model (FLUX.2 klein, up to ~7.6 GB in a batch),
the picture checker or the story model. `GpuLease` is its one owner for the whole app (every
open book has its own job queue, so a queue's own gates cannot keep two books apart):

- a book's job queue holds it while its picture worker or its checker is loaded (a batch, its
  checks and remakes: one owner, so a batch never waits on itself), and lets it go when it lets
  go of them;
- a story model holds it from its first request until the run that uses it ends and has
  unloaded it (`StoryCard`, given to `text.local.LocalTextBackend`).

Whoever waits for it says what holds it (`waiting("pictures")`: "Waiting for the pictures to
finish"; `waiting("story")`: "Waiting for the story to finish") and can be stopped while it waits. Before a story model takes
it, every book's idle picture worker lets go of the card, even in a book that runs an export.
The other side's model is gone by the time the card changes hands: a queue releases its worker
and checker before it lets go, and a story run unloads its model first. `before_pictures`
(the engine unloads everything before a picture batch) stays as a safety net.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from bookcreator.text import base as text_run

log = logging.getLogger(__name__)

PICTURES_BUSY = "Pictures are being made on the graphics card. Try again when they are done."
STORY_BUSY = "A story is being written on the graphics card. Try again when it is done."
_POLL = 0.2  # seconds between two looks of a waiter (it is also woken when the card is let go)


class GpuLease:
    """The one owner of the graphics card. An owner is any object (compared by identity); it
    holds the card until it lets go, and taking it again while it holds it is a no-op."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._owner: object | None = None
        self._kind: str | None = None

    def holder_kind(self) -> str | None:
        """What holds the card now: "pictures", "story", or None."""
        with self._cond:
            return self._kind

    def held_by(self, owner: object) -> bool:
        with self._cond:
            return self._owner is owner

    def try_acquire(self, owner: object, kind: str) -> bool:
        with self._cond:
            if self._owner is None:
                self._owner, self._kind = owner, kind
            return self._owner is owner

    def acquire(
        self,
        owner: object,
        kind: str,
        *,
        check: Callable[[], None] | None = None,
        waiting: Callable[[str | None], None] | None = None,
        while_waiting: Callable[[], None] | None = None,
        poll: float = _POLL,
    ) -> None:
        """Take the card, waiting while another owner has it. While it waits, `waiting(holder)`
        says what holds the card ("pictures" or "story"), when the wait starts and whenever the
        holder changes, and `waiting(None)` at the end; before every look `check()` (it raises to
        give up) and `while_waiting()` are called."""
        if self.try_acquire(owner, kind):
            return
        shown: str | None = None
        try:
            while True:
                with self._cond:
                    holder = self._kind if self._owner is not owner else None
                if waiting is not None and holder is not None and holder != shown:
                    shown = holder
                    waiting(holder)
                if check is not None:
                    check()
                if while_waiting is not None:
                    while_waiting()
                with self._cond:
                    if self._owner is not None and self._owner is not owner:
                        self._cond.wait(poll)
                    if self._owner is None:
                        self._owner, self._kind = owner, kind
                    if self._owner is owner:
                        return
        finally:
            if waiting is not None and shown is not None:
                waiting(None)

    def release(self, owner: object) -> None:
        """Let go of the card if `owner` holds it."""
        with self._cond:
            if self._owner is owner:
                self._owner = self._kind = None
                self._cond.notify_all()


def before_pictures(engine: Any) -> None:
    """Free the card for the picture worker. Does nothing when the engine is not running."""
    try:
        engine.unload_all()
    except Exception:  # the pictures matter more than the hand-off
        log.warning("Could not unload the local AI engine's models", exc_info=True)


def release_idle_pictures(ctx: Any) -> None:
    """Every book whose pictures are not being made lets go of its picture worker and checker
    (and of the card), also while it runs other work such as an export. Each release waits until
    its model has left the card."""
    with ctx.books_lock:
        books = list(ctx.open_books.values())
    for book in books:
        queue = getattr(book, "queue", None)
        if queue is not None:
            try:
                queue.release_idle_gpu()
            except Exception:
                log.warning("Could not free a book's picture worker", exc_info=True)


class StoryCard:
    """The card as a story model takes it (`LocalTextBackend(gpu=...)`): `take(owner)` before
    a request, `holds(owner)`, `give_back(owner)` once the model is unloaded."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    @property
    def _lease(self) -> GpuLease:
        return self._ctx.gpu

    def holds(self, owner: object) -> bool:
        return self._lease.held_by(owner)

    def take(self, owner: object) -> None:
        """Take the card for a story model. Idle picture workers let go of it first. While a
        picture batch (or another story) has it, a queued run waits and shows it; a single
        request outside a run (a character's looks) is refused with a `TextError` instead."""
        lease = self._lease
        if lease.held_by(owner):
            return
        release_idle_pictures(self._ctx)
        if lease.try_acquire(owner, "story"):
            return
        if not text_run.in_run():
            busy = STORY_BUSY if lease.holder_kind() == "story" else PICTURES_BUSY
            raise text_run.TextError(busy)
        lease.acquire(
            owner,
            "story",
            check=text_run.checkpoint,
            waiting=text_run.waiting,
            while_waiting=lambda: release_idle_pictures(self._ctx),
        )

    def give_back(self, owner: object) -> None:
        self._lease.release(owner)
