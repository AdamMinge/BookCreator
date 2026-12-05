"""Deterministic stand-in for tests: no GPU, no models."""
from PIL import Image

from bookcreator.backends.base import GenerationRequest


class FakeImageBackend:
    def __init__(self, fail_on: set[int] | None = None):
        self.calls: list[GenerationRequest] = []
        self.fail_on = fail_on or set()

    def generate(self, req: GenerationRequest) -> Image.Image:
        self.calls.append(req)
        if req.seed in self.fail_on:
            raise RuntimeError(f"fake failure for seed {req.seed}")
        shade = req.seed % 200 + 30
        return Image.new("RGB", (req.width, req.height), (shade, shade, 200))
