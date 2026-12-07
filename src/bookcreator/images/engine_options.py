"""What only a local image engine reads from a request: its quality setting and the style's LoRA.

Kept out of `prompts` so that the prompts never import a particular engine.
"""

from __future__ import annotations

from bookcreator.core.models import BookSpec
from bookcreator.core.store import BookError
from bookcreator.images.base import Capabilities, GenerationError
from bookcreator.images.local import local_capabilities, quality_settings
from bookcreator.images.local import local_options as _local_options
from bookcreator.images.openai import OpenAIImageProvider


def local_options(spec: BookSpec) -> dict:
    """The local engine's options, or `BookError` saying what in the book it cannot use."""
    try:
        return _local_options(spec)
    except GenerationError as exc:
        raise BookError(exc.message) from None


def engine_options(spec: BookSpec) -> dict:
    """The options a request carries for the book's image provider (empty unless it is local)."""
    return {"local": local_options(spec)} if spec.generation.image_provider == "local" else {}


def declared_capabilities(spec: BookSpec) -> Capabilities:
    """What the book's chosen image engine takes by its settings alone, without making the
    engine (so it needs no key and no installed model): for counting the reference images a
    picture would carry when the engine itself cannot be asked."""
    generation = spec.generation
    if generation.image_provider != "local":
        return OpenAIImageProvider.capabilities
    try:
        return local_capabilities(generation.local_engine, quality_settings(generation)["ref_size"])
    except GenerationError:  # an engine this version does not have: the default one's numbers
        return local_capabilities("", quality_settings(generation)["ref_size"])
