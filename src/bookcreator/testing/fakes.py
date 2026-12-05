"""Shared fakes. They live in the package (not in tests/) so `bookcreator.testing.serve` can use them."""

from __future__ import annotations


class ScriptExhausted(RuntimeError):
    """The scripted LLM was asked for more replies than it was given."""


class ScriptedLLM:
    """A text backend that answers with the given replies, in order, and records every call."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []  # (system, user) of each call

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if len(self.calls) > len(self.replies):
            raise ScriptExhausted(
                f"ScriptedLLM was called {len(self.calls)} times but only has "
                f"{len(self.replies)} replies"
            )
        return self.replies[len(self.calls) - 1]
