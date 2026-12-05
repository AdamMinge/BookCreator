"""Services that work on an open book. Each open book is an `OpenBook`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from bookcreator.core.store import BookStore

if TYPE_CHECKING:
    from bookcreator.context import AppContext

# Replaced by the real `JobQueue` type when the job queue is written.
JobQueue = Any


@dataclass
class OpenBook:
    store: BookStore
    ctx: AppContext
    queue: JobQueue | None = None

    def has_active_jobs(self) -> bool:
        """True while a job of this book is running or waiting. The queue will answer this."""
        return False  # no job queue exists yet; this asks `self.queue` once it does

    def stop_jobs(self, mode: Literal["finish", "cancel"]) -> None:
        """Stop this book's jobs for quitting: "finish" waits for the current item, "cancel" does not.

        Nothing to stop until the job queue exists; it fills this in.
        """

    def close(self) -> None:
        """Release the book. The job queue's own shutdown is added here with the queue."""
        self.store.close()
