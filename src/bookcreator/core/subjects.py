"""The subjects of a book: what it is about and draws again and again, found by id.

A book's subjects are its characters and its places and things. They share the same seams: one
id space (`subject_ids`), one lookup (`find_subject`), one type switch (`subject_type`), and one
answer to "where is it used?" (`usages`). Code that works on any subject (photos, designs,
approval, reference staleness) goes through these and never reads `spec.characters` or
`spec.places` itself.

A missing one is a `NotFound`, which the API shows as 404. `NotFound` lives here, in the core, so
that the core (fingerprints, prompts) can raise it without importing the services;
`bookcreator.services` re-exports it.
"""

from __future__ import annotations

from typing import Literal, Protocol

from bookcreator.core.models import Beat, BookSpec, Character, Illustration, PagePlan, Panel, Place
from bookcreator.core.store import BookError, BookStore

# Every concrete subject model.
AnySubject = Character | Place
# What kind of subject it is, as runs and approvals know it ("character:<id>", "place:<id>"). Not
# to be confused with `Character.kind` (human, animal, other) or `Place.kind` (place, thing):
# "place" covers places and things alike.
SubjectType = Literal["character", "place"]


class Subject(Protocol):
    """What every subject has: what the generic seams (photos, designs, approval) read."""

    @property
    def id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def description(self) -> str: ...
    @property
    def photos(self) -> list[str]: ...
    @property
    def use_photos_with_openai(self) -> bool: ...  # read by staleness only, for old pictures


class NotFound(Exception):
    """Something the request names is not in the book (HTTP 404)."""


class SubjectNotFound(NotFound, BookError):
    """No such subject. Still a `BookError`, so that code that always treated a missing
    subject as a problem with the book keeps working."""


class CharacterNotFound(SubjectNotFound):
    """No such character."""


class PlaceNotFound(SubjectNotFound):
    """No such place or thing."""


def all_subjects(spec: BookSpec) -> list[AnySubject]:
    """Every subject of the book: the characters, then the places and things."""
    return [*spec.characters, *spec.places]


def subject_ids(spec: BookSpec) -> list[str]:
    """The ids of every subject, in one id space: no two subjects of a book share an id."""
    return [subject.id for subject in all_subjects(spec)]


def find_subject(spec: BookSpec, subject_id: str) -> AnySubject:
    """The subject with this id, or `SubjectNotFound`."""
    found = next((s for s in all_subjects(spec) if s.id == subject_id), None)
    if found is None:
        raise SubjectNotFound(f"No character, place or thing {subject_id!r} in this book")
    return found


def find_character(spec: BookSpec, character_id: str) -> Character:
    """The character with this id, or `CharacterNotFound`."""
    found = next((c for c in spec.characters if c.id == character_id), None)
    if found is None:
        raise CharacterNotFound(f"No character {character_id!r} in this book")
    return found


def find_place(spec: BookSpec, place_id: str) -> Place:
    """The place or thing with this id, or `PlaceNotFound`."""
    found = next((p for p in spec.places if p.id == place_id), None)
    if found is None:
        raise PlaceNotFound(f"No place or thing {place_id!r} in this book")
    return found


def subject_type(subject: AnySubject) -> SubjectType:
    """Which kind of subject this is: "character", or "place" for a place or a thing."""
    if isinstance(subject, Character):
        return "character"
    if isinstance(subject, Place):
        return "place"
    raise TypeError(f"Not a subject: {type(subject).__name__}")


def with_subject(spec: BookSpec, subject: AnySubject) -> BookSpec:
    """A copy of `spec` with the new `subject` added at the end of its type's list."""
    spec = spec.model_copy(deep=True)
    match subject:
        case Character():
            spec.characters.append(subject)
        case Place():
            spec.places.append(subject)
    return spec


def replace_subject(spec: BookSpec, subject: AnySubject) -> BookSpec:
    """A copy of `spec` with `subject` in place of the one with its id."""
    spec = spec.model_copy(deep=True)
    match subject:
        case Character():
            spec.characters = [subject if c.id == subject.id else c for c in spec.characters]
        case Place():
            spec.places = [subject if p.id == subject.id else p for p in spec.places]
    return spec


def without_subject(spec: BookSpec, subject_id: str) -> BookSpec:
    """A copy of `spec` without the subject `subject_id` (whatever its type)."""
    spec = spec.model_copy(deep=True)
    spec.characters = [c for c in spec.characters if c.id != subject_id]
    spec.places = [p for p in spec.places if p.id != subject_id]
    return spec


# ------------------------------------------------------------------------- usages


def _in_picture(illustration: Illustration) -> set[str]:
    """The subjects a picture shows: its cast, and its places and things."""
    return {member.character_id for member in illustration.cast} | set(illustration.places)


def _in_panel(panel: Panel) -> set[str]:
    """The subjects a panel's words name: who speaks its lines."""
    return {line.speaker for line in panel.lines}


def _in_beat(beat: Beat) -> set[str]:
    """The subjects a story beat names: who speaks, who is in it, and its places and things."""
    return (
        {line.speaker for line in beat.lines}
        | {member.character_id for member in beat.cast}
        | set(beat.places)
    )


def pictures_with(plan: PagePlan | None, subject_id: str) -> list[str]:
    """The ids of the pictures of `plan` that show a subject, in plan order."""
    if plan is None:
        return []
    return [i.id for i in plan.illustrations if subject_id in _in_picture(i)]


def usages(store: BookStore, subject_id: str) -> list[str]:
    """Where the current story and page plan use a subject, in words: "picture ill-2-1",
    "panel pn3", "beat b3". Pictures first, then the panels whose lines it speaks, then beats,
    each in order. Empty when nothing uses it."""
    plan = store.current_plan()
    found = [f"picture {i}" for i in pictures_with(plan, subject_id)]
    for page in plan.pages if plan is not None else []:
        found += [f"panel {panel.id}" for panel in page.panels if subject_id in _in_panel(panel)]
    story = store.current_story()
    for beat in story.beats if story is not None else []:
        if subject_id in _in_beat(beat):
            found.append(f"beat {beat.id}")
    return found
