"""The author's OpenAI API key, for stories written by OpenAI (`text.openai`).

It is kept in the system keyring. Where there is no working keyring it is kept in memory, until
the app closes. It is never in a file this app writes, a log line, an error message or a repr, and
the API only says whether there is one, where, and its last 4 characters.

`keyring` is imported only when the key is asked for: an app that writes its stories locally
never touches the keyring.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Literal

log = logging.getLogger(__name__)

SERVICE = "bookcreator"
NAME = "openai_api_key"
MAX_LENGTH = 512
_MIN_LENGTH_FOR_HINT = 12  # a shorter key is too short to show any of it

Where = Literal["keyring", "session"]


class KeyStoreError(Exception):
    """The keyring would not do it. The message is for the user."""


class OpenAIKey:
    def __init__(self, memory_only: bool = False) -> None:
        """`memory_only`: never use the keyring (test mode)."""
        self._memory_only = memory_only
        self._lock = threading.RLock()
        # the key as last saved or read: the keyring is asked once, not at every look at a book
        self._value: str | None = None
        self._where: Where | None = None

    def __repr__(self) -> str:
        return "OpenAIKey(...)"

    def get(self) -> str | None:
        with self._lock:
            if self._value is None and not self._memory_only:
                try:
                    import keyring

                    found = keyring.get_password(SERVICE, NAME)
                except Exception as exc:  # each system's keyring fails in its own way
                    log.warning("Cannot read the OpenAI key from the keyring: %s", type(exc).__name__)
                    found = None
                if found:
                    self._value, self._where = found, "keyring"
            return self._value

    def status(self) -> dict[str, Any]:
        with self._lock:
            value = self.get()
            hint = value[-4:] if value and len(value) >= _MIN_LENGTH_FOR_HINT else ""
            return {"saved": value is not None, "where": self._where, "hint": hint}

    def set(self, value: str) -> None:
        """Keep the key (without the spaces around it): in the keyring, or in memory when the
        keyring does not take it. ValueError for what cannot be a key."""
        value = value.strip()
        if not value:
            raise ValueError("Enter your OpenAI API key.")
        if len(value) > MAX_LENGTH or not value.isascii() or not value.isprintable() or " " in value:
            raise ValueError("This does not look like an API key. Copy it again from OpenAI.")
        with self._lock:
            where: Where = "session"
            if not self._memory_only:
                try:
                    import keyring

                    keyring.set_password(SERVICE, NAME, value)
                    if keyring.get_password(SERVICE, NAME) == value:  # the "null" keyring keeps nothing
                        where = "keyring"
                except Exception as exc:
                    log.warning("Cannot keep the OpenAI key in the keyring: %s", type(exc).__name__)
            self._value, self._where = value, where

    def delete(self) -> None:
        """Forget the key. `KeyStoreError` when the keyring still has it."""
        with self._lock:
            if not self._memory_only:
                try:
                    import keyring

                    if keyring.get_password(SERVICE, NAME) is not None:
                        keyring.delete_password(SERVICE, NAME)
                except Exception as exc:
                    log.warning("Cannot remove the OpenAI key from the keyring: %s", type(exc).__name__)
                    if self._where != "session":
                        raise KeyStoreError(
                            "The system keyring did not remove the key. Unlock the keyring, then try again."
                        ) from None
            self._value = self._where = None
