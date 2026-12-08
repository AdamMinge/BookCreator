"""What every story-text backend looks like, and how its failures are reported."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol


class TextError(Exception):
    """A text backend could not answer. The message is for the user."""


class BadAnswer(TextError):
    """The model gave an answer that cannot be used (it repeated itself until the engine stopped
    it); asking again may work. The planner's `ask_json` treats it as an answer that is not JSON."""


class TextBackend(Protocol):
    def complete(self, system: str, user: str) -> str: ...


# ------------------------------------------------------------------ the run a request belongs to


def _nothing(*args: object) -> None:
    return None


@dataclass
class RunHooks:
    """What the job queue lets a text run's requests do, wherever they are made (the planner,
    a backend): `checkpoint()` raises when the run must stop (cancelled, paused, the app quits);
    `written(words)` shows how many words of the answer are written; `waiting(holder)` shows
    that the request waits for the graphics card and what holds it ("pictures" or "story";
    None when the wait is over)."""

    checkpoint: Callable[[], None] = _nothing
    written: Callable[[int], None] = _nothing
    waiting: Callable[[str | None], None] = _nothing


_HOOKS: ContextVar[RunHooks | None] = ContextVar("bookcreator_text_run", default=None)


@contextmanager
def run_hooks(hooks: RunHooks) -> Iterator[None]:
    """The text work run inside this block reports to `hooks` (the queue sets it per run)."""
    token = _HOOKS.set(hooks)
    try:
        yield
    finally:
        _HOOKS.reset(token)


def in_run() -> bool:
    """True inside a queued text run (`run_hooks`)."""
    return _HOOKS.get() is not None


def checkpoint() -> None:
    """Where a request may stop: raises if its run was stopped. Nothing outside a run."""
    hooks = _HOOKS.get()
    if hooks is not None:
        hooks.checkpoint()


def written(words: int) -> None:
    hooks = _HOOKS.get()
    if hooks is not None:
        hooks.written(words)


def waiting(holder: str | None) -> None:
    hooks = _HOOKS.get()
    if hooks is not None:
        hooks.waiting(holder)
