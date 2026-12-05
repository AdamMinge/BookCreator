"""API keys. Precedence: environment variable, then the OS keyring, then this session's memory.

Keys never go into any file this app writes, any log line, any exception message or any repr.
The only persistent store is the OS keyring (service "bookcreator"); without a working keyring a
key can still be kept for the session (in memory only).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Literal

import keyring
import keyring.backends.fail
import keyring.backends.null
import keyring.errors

log = logging.getLogger(__name__)

SERVICE = "bookcreator"
SECRET_ENV = {"openai_api_key": "OPENAI_API_KEY", "anthropic_api_key": "ANTHROPIC_API_KEY"}

Source = Literal["env", "keyring", "session"]

# Keys shorter than this are too short to show any of them safely.
_MIN_LENGTH_FOR_HINT = 8


class SecretStoreUnavailable(Exception):
    """The OS keyring cannot store keys here; the key can be kept for this session instead."""


@dataclass(frozen=True)
class SecretInfo:
    source: Source
    hint: str  # the last 4 characters of the key ("" for a very short one)


def _info(source: Source, value: str) -> SecretInfo:
    hint = value[-4:] if len(value) >= _MIN_LENGTH_FOR_HINT else ""
    return SecretInfo(source=source, hint=hint)


class Secrets:
    def __init__(self) -> None:
        self._session: dict[str, str] = {}

    def __repr__(self) -> str:
        return "Secrets(...)"

    @staticmethod
    def _check(name: str) -> None:
        if name not in SECRET_ENV:
            raise ValueError(f"Unknown secret {name!r}")

    def keyring_available(self) -> bool:
        backend = keyring.get_keyring()
        return not isinstance(backend, keyring.backends.fail.Keyring | keyring.backends.null.Keyring)

    def _from_keyring(self, name: str) -> str | None:
        if not self.keyring_available():
            return None
        try:
            return keyring.get_password(SERVICE, name) or None
        except keyring.errors.KeyringError as exc:
            # The message is the backend's; it cannot contain a key we were never given.
            log.warning("Cannot read %s from the keyring: %s", name, type(exc).__name__)
            return None

    def _resolve(self, name: str) -> tuple[Source, str] | None:
        self._check(name)
        env_value = os.environ.get(SECRET_ENV[name], "").strip()
        if env_value:
            return "env", env_value
        stored = self._from_keyring(name)
        if stored:
            return "keyring", stored
        if name in self._session:
            return "session", self._session[name]
        return None

    def get(self, name: str) -> str | None:
        found = self._resolve(name)
        return found[1] if found else None

    def info(self, name: str) -> SecretInfo | None:
        found = self._resolve(name)
        return _info(*found) if found else None

    def set(self, name: str, value: str, persist: bool) -> SecretInfo:
        """Store a key. Returns the info of the stored copy (the environment may still win)."""
        self._check(name)
        value = value.strip()
        if not value:
            raise ValueError("The key is empty")
        if not persist:
            self._session[name] = value
            return _info("session", value)
        if not self.keyring_available():
            raise SecretStoreUnavailable(
                "No system keyring is available. The key can be kept for this session only."
            )
        try:
            keyring.set_password(SERVICE, name, value)
        except keyring.errors.KeyringError as exc:
            # Drop the original: it is the backend's text, which we do not control.
            raise SecretStoreUnavailable(
                f"The system keyring refused to store the key ({type(exc).__name__}). "
                "The key can be kept for this session only."
            ) from None
        self._session.pop(name, None)
        return _info("keyring", value)

    def delete(self, name: str) -> None:
        """Forget the stored and session copies. An environment variable is not ours to unset."""
        self._check(name)
        self._session.pop(name, None)
        if not self.keyring_available():
            return
        try:
            keyring.delete_password(SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass  # nothing was stored
        except keyring.errors.KeyringError as exc:
            log.warning("Cannot delete %s from the keyring: %s", name, type(exc).__name__)
