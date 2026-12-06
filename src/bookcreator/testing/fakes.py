"""Shared fakes. They live in the package (not in tests/) so `bookcreator.testing.serve` can use them."""

from __future__ import annotations

import hashlib
import itertools
import os
import time
from pathlib import Path
from typing import Any

from bookcreator.images.base import GenerationError
from bookcreator.images.fake import FakeImageProvider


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


class SlowFakeEngine:
    """A GPU worker engine for tests (`bookcreator.testing.fakes:SlowFakeEngine`).

    Request options steer it: `fake_delay` (seconds to wait), `fake_crash` (the worker process
    dies mid-request) and `fake_error` (raise a `GenerationError` of that kind).
    """

    def __init__(self) -> None:
        self.released = False

    def generate(self, request: dict[str, Any], staging: Path) -> dict[str, Any]:
        from PIL import Image

        options = request.get("options") or {}
        delay = float(options.get("fake_delay") or 0)
        if delay:
            time.sleep(delay)
        if options.get("fake_crash"):
            os._exit(3)
        if options.get("fake_error"):
            raise GenerationError("The fake engine refused this request", options["fake_error"])
        digest = hashlib.sha256(f"{request['prompt']}|{request.get('seed')}".encode()).digest()
        Image.new("RGB", (request["width"], request["height"]), tuple(digest[:3])).save(
            staging, "PNG"
        )
        return {"model": "slow-fake", "settings": {"delay": delay}, "seed": request.get("seed")}

    def release(self) -> None:
        self.released = True


class VaryingImageProvider(FakeImageProvider):
    """A fake image provider whose every call draws a different picture (it numbers the seed),
    so that candidates made from the same prompt can be told apart."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._numbers = itertools.count(1)

    def generate(self, request: Any) -> Any:
        request.seed = next(self._numbers)
        return super().generate(request)
