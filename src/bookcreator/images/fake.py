"""A deterministic image provider for tests and the end-to-end server. Never used by the real app."""

from __future__ import annotations

import hashlib
import io
import threading
import time

from PIL import Image

from bookcreator.images.base import Capabilities, GenerationError, ImageRequest, ImageResult


class FakeImageProvider:
    """Draws a flat PNG whose color comes from the prompt (and seed), and records every request.

    `fail` maps a 1-based call number to the error that call raises (every call is counted,
    including failed ones). It does not run `Capabilities.check`: callers pre-check themselves.
    """

    name = "fake"
    model = "fake-image"
    capabilities = Capabilities(16, {"human", "animal", "other"}, None, True)

    def __init__(self, delay: float = 0.0, fail: dict[int, GenerationError] | None = None) -> None:
        self.delay = delay
        self.fail = dict(fail or {})
        self.requests: list[ImageRequest] = []
        self.released = 0
        self._lock = threading.Lock()

    @property
    def calls(self) -> int:
        return len(self.requests)

    def generate(self, request: ImageRequest) -> ImageResult:
        with self._lock:
            self.requests.append(request)
            number = len(self.requests)
        if self.delay:
            time.sleep(self.delay)
        error = self.fail.get(number)
        if error is not None:
            raise error
        digest = hashlib.sha256(f"{request.prompt}|{request.seed}".encode()).digest()
        out = io.BytesIO()
        Image.new("RGB", (request.width, request.height), tuple(digest[:3])).save(out, "PNG")
        return ImageResult(
            png=out.getvalue(),
            width=request.width,
            height=request.height,
            provider=self.name,
            model=self.model,
            settings={
                "operation": request.operation,
                "reference_count": len(request.references),
                "references": [f"{r.character_id}:{r.role}" for r in request.references],
            },
            usage={},
            request_id=f"fake-{number}",
            seed=request.seed,
        )

    def release(self) -> None:
        self.released += 1
