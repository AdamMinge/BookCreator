"""Shared test setup."""

import pytest

from bookcreator.engine.runtime import LocalEngine


@pytest.fixture(autouse=True)
def _no_system_ollama(monkeypatch):
    """A test never uses an Ollama that happens to run on this computer (127.0.0.1:11434): an
    engine made without a `system_url` has none. (A batch asks whether the picture checker is
    ready, which would otherwise ask that Ollama, and could check pictures on the real GPU.)"""
    monkeypatch.setitem(LocalEngine.__init__.__kwdefaults__, "system_url", None)
