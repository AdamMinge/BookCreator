"""Turn a scene plus character specs into a backend-neutral GenerationRequest."""
from PIL import Image

from bookcreator.backends.base import CharacterRef, GenerationRequest
from bookcreator.schemas import CharacterSpec, Position, Scene

STYLE_TRIGGER = "studghib"
STYLE_SUFFIX = ("simple flat colors, soft shapes, minimal detail, clean children's picture book "
                "illustration, gentle pastel palette, 2d hand-drawn anime film cel, flat shading, "
                "soft painted background, big simple eyes, no skin texture")
NEGATIVE_PROMPT = ("photo, photorealistic, 3d render, realistic, detailed texture, deformed, text, "
                   "watermark, dark, harsh outlines, realistic skin, pores, photographic lighting, "
                   "3d, detailed face, wrinkles")
_ORDER: list[Position] = ["left", "center", "right"]


def region_boxes(positions: list[Position], width: int, height: int) -> list[tuple[int, int, int, int]]:
    """One (left, top, right, bottom) box per input position, same order as the input.

    1 character gets the full frame, 2 get halves, 3 get thirds; slots are handed out left to right.
    """
    n = len(positions)
    slots = [(i * width // n, 0, (i + 1) * width // n, height) for i in range(n)]
    ranked = sorted(range(n), key=lambda i: _ORDER.index(positions[i]))
    boxes: list[tuple[int, int, int, int]] = [slots[0]] * n
    for slot, i in zip(slots, ranked):
        boxes[i] = slot
    return boxes


def build_request(scene: Scene, specs: dict[str, CharacterSpec], faces: dict[str, Image.Image],
                  size: tuple[int, int], seed: int) -> GenerationRequest:
    chars = []
    parts = [STYLE_TRIGGER, scene.image.setting, scene.image.action]
    for c in scene.image.characters:
        spec = specs[c.name]
        appearance = f"{spec.description}, {spec.outfit}"
        parts.append(f"{c.name} on the {c.position}: {appearance}")
        chars.append(CharacterRef(name=c.name, face=faces[c.name], position=c.position, appearance=appearance))
    parts.append(STYLE_SUFFIX)
    return GenerationRequest(
        prompt=", ".join(parts), negative_prompt=NEGATIVE_PROMPT, characters=chars,
        width=size[0], height=size[1], seed=scene.image.seed if scene.image.seed is not None else seed)
