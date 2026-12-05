"""Image provider contracts, deliberately independent of Qt and Torch."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from bookcreator.core.models import Model, Unit, ImageSettings, LocalSettings, OpenAISettings
from bookcreator.core.store import file_hash


class GenerationError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, uncertain: bool = False):
        super().__init__(message)
        self.retryable, self.uncertain = retryable, uncertain


class Reference(Model):
    path: str
    character_id: str = ""
    purpose: str = "canonical"
    sha256: str = ""
    x: Unit = 0.5


class ImageRequest(Model):
    operation: Literal["design", "reference", "scene", "cover"] = "scene"
    prompt: str
    negative: str = "letters, watermark, captions, speech bubbles"
    provider: Literal["local", "openai"] = "local"
    references: list[Reference] = Field(default_factory=list)
    character_kinds: list[str] = Field(default_factory=list)
    width: int = Field(default=1024, ge=256, le=4096)
    height: int = Field(default=1024, ge=256, le=4096)
    seed: int | None = None
    options: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str = ""


@dataclass
class ImageResult:
    image: bytes
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Capabilities:
    provider: str
    max_references: int
    kinds: tuple[str, ...]

    @classmethod
    def for_provider(cls, provider: str):
        if provider == "local":
            return cls(provider, 3, ("human",))
        if provider == "openai":
            return cls(provider, 16, ("human", "animal", "fantasy"))
        raise GenerationError("Unknown image provider")

    def validate(self, request: ImageRequest) -> None:
        if len(request.references) > self.max_references:
            raise GenerationError(f"{self.provider} supports at most {self.max_references} references per request")
        if any(k not in self.kinds for k in request.character_kinds):
            raise GenerationError("Local identity support currently requires human characters; choose OpenAI for this cast")
        for ref in request.references:
            path = Path(ref.path)
            if not path.is_file():
                raise GenerationError(f"Missing approved reference for {ref.character_id or 'character'}")
            if ref.sha256 and file_hash(path) != ref.sha256:
                raise GenerationError("A reference changed after this request was planned. Generate a new request.")
        if self.provider == "local":
            LocalSettings.model_validate(request.options)
        else:
            options = OpenAISettings.model_validate(request.options)
            if not options.model.startswith(("gpt-image-2", "gpt-image-1.5", "gpt-image-1-mini")):
                raise GenerationError("Choose a supported GPT Image model in Settings")
            if (request.width, request.height) not in {(1024, 1024), (1536, 1024), (1024, 1536)}:
                raise GenerationError("Use a supported standard image size")


def dimensions(aspect: float, provider: str) -> tuple[int, int]:
    if provider == "openai":
        return (1536, 1024) if aspect > 1.15 else (1024, 1536) if aspect < .85 else (1024, 1024)
    buckets = [(1024, 1024), (1216, 832), (1344, 768), (1536, 640), (832, 1216), (768, 1344)]
    return min(buckets, key=lambda pair: abs(pair[0] / pair[1] - aspect))


def make_image_provider(options: ImageSettings, api_key: str | None = None):
    if options.provider == "openai":
        from bookcreator.providers.openai_images import OpenAIImages
        return OpenAIImages(api_key)
    from bookcreator.providers.local_images import LocalImages
    return LocalImages()
