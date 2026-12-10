"""Characters: their cards, outfits and views, on top of the generic subject seams.

The flow (spec, "Identity flow"): designs are generated from the description (plus photos, only if
the character allows it), the author picks one as the canonical look, the face, body and
three-quarter views are generated from that one image, the author picks a view for each, and
approving copies the four chosen images into an immutable `references/<revision>/` folder.
Everything a job makes is a candidate; nothing here ever picks one for the author.

What any subject goes through (photo intake, designs, approval, deletion) lives in `photos` and
`subjects`; the functions here that use it are the character routes' entry points, which refuse
an id that is not a character. Packages (export and import) live in `packages`.
"""

from __future__ import annotations

from typing import Any

from bookcreator.core.models import Character, Target
from bookcreator.core.store import BookError
from bookcreator.core.subjects import find_character, replace_subject, with_subject
from bookcreator.images import prompts
from bookcreator.jobs.queue import ImageWork, JobError
from bookcreator.services import Conflict, OpenBook, locked, photos, subjects
from bookcreator.services.precheck import check_requests_async
from bookcreator.text.base import TextError

REFERENCE_ROLES = subjects.REQUIRED_ROLES["character"]
VIEW_ROLES = tuple(role for role in REFERENCE_ROLES if role != "canonical")

# What a card edits. `photos` may only shrink (a photo is added through `add_photo`).
CHARACTER_FIELDS = (
    "name",
    "kind",
    "role",
    "description",
    "looks",
    "animal_body",
    "personality",
    "outfits",
    "default_outfit",
)


def _replace_character(book: OpenBook, character: Character) -> None:
    book.store.save_spec(replace_subject(book.store.spec, character))


# ------------------------------------------------------------------ the cards


@locked
def create_character(book: OpenBook, fields: dict[str, Any]) -> Character:
    """Add a character. The id comes from the name (never typed by the author)."""
    book.store.require_writable()
    unknown = set(fields) - set(CHARACTER_FIELDS)
    if unknown:
        raise BookError(f"A new character cannot set {', '.join(sorted(unknown))}")
    name = str(fields.get("name", "")).strip()
    if not name:
        raise BookError("A character needs a name")
    character_id = subjects.new_id(book.store, name, "character")
    character = Character.model_validate({**fields, "name": name, "id": character_id})
    book.store.save_spec(with_subject(book.store.spec, character))
    return character


@locked
def update_character(book: OpenBook, character_id: str, fields: dict[str, Any]) -> Character:
    """Change a card. Editing what a character looks like makes its references stale (the
    staleness rules notice; nothing is deleted)."""
    book.store.require_writable()
    old = find_character(book.store.spec, character_id)
    if fields.get("id", character_id) != character_id:
        raise BookError("A character's id cannot be changed")
    unknown = set(fields) - set(CHARACTER_FIELDS) - {"id", "photos"}
    if unknown:
        raise BookError(f"A character has no {', '.join(sorted(unknown))}")
    if "name" in fields and not str(fields["name"]).strip():
        raise BookError("A character needs a name")
    kept = fields.get("photos", old.photos)
    if not isinstance(kept, list) or any(p not in old.photos for p in kept):
        raise BookError("photos can only be removed here; add a photo to include a new one")
    merged = {**old.model_dump(), **{k: v for k, v in fields.items() if k != "id"}}
    merged["photos"] = kept
    character = Character.model_validate(merged)
    _replace_character(book, character)
    return character


@locked
def delete_character(book: OpenBook, character_id: str, *, everywhere: bool = False) -> None:
    """Remove a character from the book and clear its state (`subjects.delete_subject`). Its
    images stay in the folder; a beat or picture that uses it blocks the removal, unless it is to
    be taken out of them too (`everywhere`, `subjects.delete_everywhere`)."""
    find_character(book.store.spec, character_id)
    (subjects.delete_everywhere if everywhere else subjects.delete_subject)(book, character_id)


def add_photo(book: OpenBook, character_id: str, filename: str, data: bytes) -> str:
    """Copy a photo into the book for this character (`photos.intake_photo`: decoded and cleaned
    before the write lock is taken). Returns its book-relative path."""
    find_character(book.store.spec, character_id)
    return photos.intake_photo(book, character_id, filename, data)


def remove_photo(book: OpenBook, character_id: str, rel: str) -> None:
    """Take one photo off a character's card (`photos.remove_photo`): only that photo goes."""
    find_character(book.store.spec, character_id)
    photos.remove_photo(book, character_id, rel)


LOOKS_LIMIT = 400  # characters kept of what the model writes

_LOOKS_SYSTEM = "You help an illustrator of children's picture books. Answer with the description only."
_LOOKS_ASK = (
    "Write one or two English sentences that tell an illustrator how to draw this character: "
    "what it is (for an animal: its species and breed), build, colours, hair or fur, and "
    "distinctive features. No personality, no story, no clothes unless they are part of the body."
)


def write_looks(book: OpenBook, character_id: str) -> str:
    """Ask the book's text provider for the character's "drawn as" line: a short English
    description for the picture model, made from the card. Nothing is saved; the author may
    edit it and the card saves it. A provider that fails, or answers nothing, is a `TextError`."""
    character = find_character(book.store.spec, character_id)
    outfit = character.outfits.get(character.default_outfit, "")
    lines = [
        _LOOKS_ASK,
        "",
        f"Name: {character.name}",
        f"Kind: {character.kind}",
    ]
    if character.kind == "animal":
        body = "a real animal" if character.animal_body == "real" else "a storybook animal"
        lines.append(f"Animal body: {body}")
    lines.append(f"Description: {character.description or '(none)'}")
    lines.append(f"Default outfit: {outfit or '(none)'}")
    backend = book.ctx.text_factory(book.store.spec)
    plain = getattr(backend, "plain_text", None)  # the local story model answers JSON otherwise
    if callable(plain):
        backend = plain()
    try:
        reply = backend.complete(_LOOKS_SYSTEM, "\n".join(lines)).strip()
    finally:
        release = getattr(backend, "release", None)  # the story model lets go of the graphics card
        if callable(release):
            release()
    if not reply:
        raise TextError("The text provider sent no description. Try again, or write the line yourself.")
    return reply[:LOOKS_LIMIT].strip()


# ----------------------------------------------------------------- the flow


@locked
def select_candidate(book: OpenBook, target: str, candidate_id: str) -> None:
    """Choose one of the candidates of `target` (a design, a view or a picture)."""
    book.store.select(target, candidate_id)


@locked
def undo_selection(book: OpenBook, target: str | None = None) -> None:
    """Undo the latest choice of `target`, or of the whole book without one."""
    book.store.undo_selection(target)


async def generate_designs(book: OpenBook, character_id: str, count: int | None = None) -> str:
    """Queue `count` design candidates of a character (`subjects.generate_designs`)."""
    book.require_queue()
    find_character(book.store.spec, character_id)
    return await subjects.generate_designs(book, character_id, count)


async def generate_views(
    book: OpenBook,
    character_id: str,
    canonical_candidate_id: str,
    roles: list[str] | None = None,
) -> str:
    """Queue the views of one chosen design, and record that design as the canonical look.

    Each view is made from the canonical image alone (never from another view)."""
    queue = book.require_queue()
    character = find_character(book.store.spec, character_id)
    spec, store = book.store.spec, book.store
    wanted = list(dict.fromkeys(roles)) if roles else list(VIEW_ROLES)
    unknown = [role for role in wanted if role not in VIEW_ROLES]
    if unknown:
        raise BookError(f"Unknown view {unknown[0]!r}; the views are {', '.join(VIEW_ROLES)}")
    requests = {
        role: prompts.view_request(spec, store, character_id, canonical_candidate_id, role)
        for role in wanted
    }
    await check_requests_async(
        book, [(f"{character.name}, {role.replace('_', ' ')} view", r) for role, r in requests.items()]
    )
    items = []
    for role, request in requests.items():
        items.append(
            ImageWork(
                Target(kind="view", id=character_id, role=role),
                request,
                request.options["fingerprint"],
                f"{character.name}: {role.replace('_', ' ')} view",
            )
        )
    try:
        run_id = await queue.submit_images(
            f"Views of {character.name}", items, target=subjects.run_target(character)
        )
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc
    select_candidate(book, f"design/{character_id}", canonical_candidate_id)  # recorded once the run is queued
    return run_id


def approve_references(book: OpenBook, character_id: str) -> str:
    """Approve the chosen canonical image and the three chosen views (`subjects.approve`).
    Returns the new revision."""
    find_character(book.store.spec, character_id)
    return subjects.approve(book, character_id)
