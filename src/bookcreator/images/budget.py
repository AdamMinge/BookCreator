"""How many reference images a picture asks of the image engine, and how many the engine takes.

The engine's `Capabilities` says which reference images each kind of subject brings into a
scene, so nothing here (or in the prompts) knows which provider is in use.
"""

from __future__ import annotations

from bookcreator.core.models import Illustration
from bookcreator.images.base import Capabilities


def reference_budget(capabilities: Capabilities, illustration: Illustration) -> tuple[int, int]:
    """(needed, limit): the reference images `illustration` would carry, and the most the engine
    takes. Each distinct character brings its scene roles (the light roles for a picture that
    asks for light references), however often it appears in the cast; each distinct place or
    thing brings its item roles, light or not."""
    light = illustration.reference_detail == "light"
    roles = capabilities.light_roles if light else capabilities.scene_roles["character"]
    characters = {member.character_id for member in illustration.cast}
    items = set(illustration.places)
    needed = len(characters) * len(roles) + len(items) * len(capabilities.scene_roles["item"])
    return needed, capabilities.max_references
