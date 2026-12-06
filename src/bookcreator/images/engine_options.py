"""What only a local image engine reads from a request: its quality setting and the style's LoRA.

Kept out of `prompts` so that the prompts never import a particular engine.
"""

from __future__ import annotations

from bookcreator.core.models import BookSpec
from bookcreator.core.store import BookError
from bookcreator.images.base import GenerationError
from bookcreator.images.local import local_options as _local_options


def local_options(spec: BookSpec) -> dict:
    """The local engine's options, or `BookError` saying what in the book it cannot use."""
    try:
        return _local_options(spec)
    except GenerationError as exc:
        raise BookError(exc.message) from None


def engine_options(spec: BookSpec) -> dict:
    """The options a request carries for the book's image provider (empty unless it is local)."""
    return {"local": local_options(spec)} if spec.generation.image_provider == "local" else {}
