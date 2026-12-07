"""Sharing the one graphics card between the local AI engine and the picture worker.

The card cannot hold both a checker (or story) model and the picture model, so each side lets go
before the other starts: before the picture worker's first request of a batch, the engine
unloads every model (`before_pictures`); before an engine request, an idle picture worker is
released (`before_engine_request`).
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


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
