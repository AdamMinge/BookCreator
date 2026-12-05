"""Pydantic models for the files stored in a book folder."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Position = Literal["left", "center", "right"]


class DialogLine(BaseModel):
    speaker: str
    text: str


class SceneCharacter(BaseModel):
    name: str
    position: Position


class SceneImage(BaseModel):
    setting: str
    action: str
    characters: list[SceneCharacter]
    seed: int | None = None

    @model_validator(mode="after")
    def _check_characters(self) -> "SceneImage":
        n = len(self.characters)
        if not 1 <= n <= 3:
            raise ValueError(f"a scene needs 1-3 characters, got {n}")
        positions = [c.position for c in self.characters]
        if len(set(positions)) != n:
            raise ValueError(f"characters must have distinct positions, got {positions}")
        return self


class Scene(BaseModel):
    id: int
    narration: str
    dialog: list[DialogLine] = Field(default_factory=list)
    image: SceneImage


class CharacterSpec(BaseModel):
    name: str
    description: str
    outfit: str
    approved_preview: str | None = None


class BookConfig(BaseModel):
    title: str
    language: str = "en"
    page_size: Literal["square21", "a5"] = "square21"
    style: str = "picture-book"
    layout: Literal["picture-book"] = "picture-book"
