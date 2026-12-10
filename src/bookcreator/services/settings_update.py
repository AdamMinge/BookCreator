"""Book settings, changed one field at a time.

The form sends only what it changed; the book is read, changed and saved here, under the write
lock, so a character added a moment ago (or a page count set from the Pages step) is never
written over by a copy of the whole book that the browser loaded earlier. Characters, places and
the style have their own routes and are never accepted here.
"""

from __future__ import annotations

from typing import Any

from bookcreator.core.models import BookSpec
from bookcreator.core.store import BookError
from bookcreator.services import OpenBook, locked

# Plain fields of the book.
SCALAR_FIELDS = (
    "title",
    "language",
    "audience",
    "age_range",
    "content_pages",
    "page_text",
    "pictures_every",
    "page_size",
    "dedication",
    "end_text",
)
# Fields kept in the story inputs (`spec.story`) that this form edits too.
STORY_FIELDS = ("genre",)
# Fields that are a group of settings: the keys given are merged into the saved group, the
# others stay as they are. `typography` is the book's copy of the format's text settings.
GROUP_FIELDS = ("typography", "generation")
ALLOWED_FIELDS = (*SCALAR_FIELDS, *STORY_FIELDS, *GROUP_FIELDS)


@locked
def update_settings(book: OpenBook, fields: dict[str, Any]) -> BookSpec:
    """Merge `fields` into the book's settings and save. Returns the saved spec.

    Raises `BookError` for a key that is not a setting, and pydantic's `ValidationError` (whose
    locations are the dotted setting names, such as `generation.design_versions`) for a value the
    book cannot take; in both cases nothing is saved."""
    book.store.require_writable()
    unknown = sorted(set(fields) - set(ALLOWED_FIELDS))
    if unknown:
        raise BookError(f"These are not book settings: {', '.join(unknown)}")
    data = book.store.spec.model_dump()
    for key, value in fields.items():
        if key in GROUP_FIELDS:
            if not isinstance(value, dict):
                raise BookError(f"{key} must be a group of settings")
            group = data["format"]["typography"] if key == "typography" else data["generation"]
            group.update(value)
        elif key in STORY_FIELDS:
            data["story"][key] = value
        else:
            data[key] = value
    spec = BookSpec.model_validate(data)
    book.store.save_spec(spec)  # "changed on disk" and other store errors map to 409 / 400
    return book.store.spec
