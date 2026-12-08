"""The image provider contract that the job queue, the character flow and illustration batches use.

A request carries every reference image the picture needs, labeled by character and role. A
provider must never drop one silently: it sends them all or raises `GenerationError`.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

Operation = Literal["design", "view", "scene", "cover"]
ErrorKind = Literal["auth", "invalid", "transient", "unknown"]


class GenerationError(Exception):
    """An image could not be made. `message` is for the user.

    kind: "auth" (access refused), "invalid" (this request cannot work as it is), "transient"
    (safe to retry), "unknown" (the request may have completed; do not retry automatically).
    """

    def __init__(self, message: str, kind: ErrorKind = "unknown") -> None:
        super().__init__(message)
        self.message = message
        self.kind: ErrorKind = kind


@dataclass(frozen=True)
class Reference:
    """A reference image: an absolute file path, its SHA-256, and what it shows."""

    path: str
    sha256: str
    character_id: str
    role: str


@dataclass
class ImageRequest:
    """One image to make. `options` must stay JSON-serializable (it crosses to the GPU worker).

    `options["fingerprint"]` is the generation-input fingerprint the result is stored under;
    `options["kinds"]` lists the kinds of the characters present (never a place or a thing), for
    `Capabilities.check`; `options["places"]` holds the ids of the places and things in a scene.
    """

    operation: Operation
    prompt: str
    avoid: str
    references: list[Reference]
    width: int
    height: int
    seed: int | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImageRequest:
        data = dict(data)
        data["references"] = [Reference(**r) for r in data.get("references", [])]
        return cls(**data)


@dataclass
class ImageResult:
    png: bytes
    width: int
    height: int
    provider: str
    model: str
    settings: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    seed: int | None = None


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_scene_roles() -> dict[str, tuple[str, ...]]:
    return {"character": ("face", "body", "three_quarter"), "item": ("canonical",)}


@dataclass
class Capabilities:
    """What a provider can do. `sizes` is None when any size works.

    `scene_roles` says which approved reference images of each kind of subject go into a scene
    ("character": a character's views; "item": a place or a thing's one design). `light_roles` is
    the shorter set of a character's views for a picture that asks for light references. The
    defaults are every view of a character and a place's one design, so a provider that does not
    care (a test's fake) gets them.
    """

    max_references: int
    kinds: set[str]
    sizes: list[tuple[int, int]] | None
    seeds: bool
    scene_roles: dict[str, tuple[str, ...]] = field(default_factory=_default_scene_roles)
    light_roles: tuple[str, ...] = ("body",)

    def check(self, request: ImageRequest, kinds: list[str]) -> None:
        """Raise `GenerationError(kind="invalid")` if the provider cannot honor `request`.

        `kinds` are the kinds of the characters in the picture. Checked: too many references, an
        unsupported character kind, and a reference file that is missing or changed since approval.
        """
        count = len(request.references)
        if count > self.max_references:
            raise GenerationError(
                f"This picture needs {count} reference images but the image engine takes at most "
                f"{self.max_references}. Take a character, place or thing out of this picture, or "
                "use one image per character for it.",
                "invalid",
            )
        unsupported = sorted(set(kinds) - self.kinds)
        if unsupported:
            raise GenerationError(
                f"The image engine cannot draw characters of kind {', '.join(unsupported)}. "
                f"It supports: {', '.join(sorted(self.kinds))}. Choose another image engine.",
                "invalid",
            )
        for ref in request.references:
            who = f"{ref.character_id} ({ref.role})"
            path = Path(ref.path)
            if not path.is_file():
                raise GenerationError(
                    f"The reference image for {who} is missing ({path.name}). "
                    "Approve the character's reference images again.",
                    "invalid",
                )
            try:
                actual = _file_sha256(path)
            except OSError as exc:
                raise GenerationError(
                    f"The reference image for {who} cannot be read: {os.strerror(exc.errno or 0)}.",
                    "invalid",
                ) from None
            if actual != ref.sha256:
                raise GenerationError(
                    f"The reference image for {who} changed after it was approved ({path.name}). "
                    "Approve the character's reference images again.",
                    "invalid",
                )


class ImageProvider(Protocol):
    name: str
    capabilities: Capabilities

    def generate(self, request: ImageRequest) -> ImageResult: ...

    def release(self) -> None: ...
