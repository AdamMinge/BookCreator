from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from bookcreator.schemas import Position


@dataclass
class CharacterRef:
    name: str
    face: Image.Image
    position: Position
    appearance: str


@dataclass
class GenerationRequest:
    prompt: str
    negative_prompt: str
    characters: list[CharacterRef]
    width: int
    height: int
    seed: int


class ImageBackend(Protocol):
    def generate(self, req: GenerationRequest) -> Image.Image: ...
