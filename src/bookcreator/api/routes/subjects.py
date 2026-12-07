"""What the routes of every kind of subject (characters, places and things) share."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from bookcreator.api.deps import field_error


class DesignsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: PositiveInt | None = Field(default=None, le=20)


def photo_path(subject_id: str, name: str) -> str:
    """The book-relative path of the photo file `name` in a subject's photo folder (every
    subject's files live under `characters/<id>/`, v1). `name` is a file name: a separator or a
    dot-dot in it is a 422."""
    if not name or name in (".", "..") or any(c in name for c in "/\\\0"):
        raise field_error("name", msg="A photo is named by its file name, without any folders")
    return f"characters/{subject_id}/photos/{name}"
