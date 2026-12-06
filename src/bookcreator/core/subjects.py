"""Finding the things a book is about by id.

Task by task this grows (places, things); today a book has characters only. A missing one is a
`NotFound`, which the API shows as 404. `NotFound` lives here, in the core, so that the core
(fingerprints, prompts) can raise it without importing the services; `bookcreator.services`
re-exports it.
"""

from __future__ import annotations

from bookcreator.core.models import BookSpec, Character
from bookcreator.core.store import BookError


class NotFound(Exception):
    """Something the request names is not in the book (HTTP 404)."""


class CharacterNotFound(NotFound, BookError):
    """No such character. Still a `BookError`, so that code that always treated a missing
    character as a problem with the book keeps working."""


def find_character(spec: BookSpec, character_id: str) -> Character:
    """The character with this id, or `CharacterNotFound`."""
    found = next((c for c in spec.characters if c.id == character_id), None)
    if found is None:
        raise CharacterNotFound(f"No character {character_id!r} in this book")
    return found
