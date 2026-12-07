"""Sharing the one graphics card between the local AI engine and the picture worker.

The card cannot hold both a checker (or story) model and the picture model, so each side lets go
before the other starts: before the picture worker's first request of a batch, the engine
unloads every model (`before_pictures`); before an engine request, an idle picture worker is
released (`before_engine_request`).

A story request (`before_story_request`) also waits while another open book is making pictures:
within one book the job queue already runs a story only when no picture work is out, but each
open book has its own queue.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from bookcreator.text import base as text_run

log = logging.getLogger(__name__)

PICTURES_BUSY = "Pictures are being made on the graphics card. Try again when they are done."


def before_pictures(engine: Any) -> None:
    """Free the card for the picture worker. Does nothing when the engine is not running."""
    try:
        engine.unload_all()
    except Exception:  # the pictures matter more than the hand-off
        log.warning("Could not unload the local AI engine's models", exc_info=True)


def before_engine_request(ctx: Any) -> None:
    """Free the card for the engine: release the picture worker of every book that is idle.
    A book whose pictures are being made keeps its worker (it is not idle)."""
    with ctx.books_lock:
        books = list(ctx.open_books.values())
    for book in books:
        queue = getattr(book, "queue", None)
        if queue is not None and not queue.has_active():
            queue.release_provider()


def _pictures_elsewhere(ctx: Any) -> bool:
    with ctx.books_lock:
        books = list(ctx.open_books.values())
    for book in books:
        queue = getattr(book, "queue", None)
        if queue is not None and queue.making_pictures():
            return True
    return False


def before_story_request(ctx: Any, pause: float = 1.0) -> None:
    """Free the card for a story request: idle picture workers let go of it, and while an open
    book is making pictures the request waits (the run shows "waiting", and a stopped run stops
    waiting: `text.base.checkpoint` raises). Then idle workers are let go of again (a batch that
    just ended). Outside a queued run (nothing shows the wait) it says so with a `TextError`."""
    before_engine_request(ctx)
    if not _pictures_elsewhere(ctx):
        return
    if not text_run.in_run():  # a single request the author waits for (a character's looks)
        raise text_run.TextError(PICTURES_BUSY)
    text_run.waiting(True)
    try:
        while True:
            text_run.checkpoint()
            if pause:
                time.sleep(pause)
            if not _pictures_elsewhere(ctx):
                break
    finally:
        text_run.waiting(False)
    before_engine_request(ctx)
