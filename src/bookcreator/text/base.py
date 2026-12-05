"""What every story-text backend looks like, and how its failures are reported."""

from __future__ import annotations

import re
from typing import Protocol


class TextError(Exception):
    """A text backend could not answer. The message is for the user and never holds an API key."""


class TextBackend(Protocol):
    def complete(self, system: str, user: str) -> str: ...


# Provider keys start like this ("sk-", "sk-proj-", "sk-ant-"); providers sometimes echo part of one.
# The lookbehind keeps ordinary words that end in "sk" ("risk-free", "task-force") intact.
_KEY_LIKE = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_*\-]+")


def scrub(message: str, *keys: str | None) -> str:
    """Remove the given keys, and anything that looks like a provider key, from `message`."""
    for key in keys:
        if key:
            message = message.replace(key, "***")
    return _KEY_LIKE.sub("***", message)
