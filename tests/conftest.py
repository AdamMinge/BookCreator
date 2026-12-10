"""Shared test setup."""

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import KeyringLocked, PasswordDeleteError

from bookcreator.engine.runtime import LocalEngine


@pytest.fixture(autouse=True)
def _no_system_ollama(monkeypatch):
    """A test never uses an Ollama that happens to run on this computer (127.0.0.1:11434): an
    engine made without a `system_url` has none. (A batch asks whether the picture checker is
    ready, which would otherwise ask that Ollama, and could check pictures on the real GPU.)"""
    monkeypatch.setitem(LocalEngine.__init__.__kwdefaults__, "system_url", None)


class MemoryKeyring(KeyringBackend):
    """The system keyring of a test: a dict. With `refuses`, every call fails as a locked one does."""

    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.kept: dict[tuple[str, str], str] = {}
        self.refuses = False

    def _check(self) -> None:
        if self.refuses:
            raise KeyringLocked("the keyring is locked")

    def get_password(self, service, username):
        self._check()
        return self.kept.get((service, username))

    def set_password(self, service, username, password):
        self._check()
        self.kept[(service, username)] = password

    def delete_password(self, service, username):
        self._check()
        if self.kept.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


@pytest.fixture(autouse=True)
def system_keyring():
    """A test never reads or changes this computer's real keyring."""
    before = keyring.get_keyring()
    fake = MemoryKeyring()
    keyring.set_keyring(fake)
    yield fake
    keyring.set_keyring(before)


PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


@pytest.fixture
def proxy_env(monkeypatch):
    """Call it to give the environment an HTTP proxy, as an author's may have: a closed port on
    this computer (a request sent to it fails), with no NO_PROXY. Returns the proxy's URL."""

    def on() -> str:
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]  # closed once the socket is: nothing listens there
        proxy = f"http://127.0.0.1:{port}"
        for name in PROXY_VARS:
            monkeypatch.setenv(name, proxy)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        return proxy

    return on


@pytest.fixture
def behind_a_proxy(proxy_env):
    """The environment names an HTTP proxy that does not work (see `proxy_env`)."""
    return proxy_env()
