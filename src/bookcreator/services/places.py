"""Places and things: their cards and "Use in scenes", on top of the generic subject seams.

A place (Grandma's garden) or a thing (a red bike) has one look: the author makes designs in the
book's style (from the description, plus photos when they may be used), chooses one and approves
it. What any subject goes through (photo intake, designs, approval, deletion) lives in `photos`
and `subjects`; the functions here that use it are the place routes' entry points, which refuse
an id that is not a place or thing (a character goes through the character routes).

"Use in scenes" lists every picture of the plan, the ones that seem to mention the item first,
and changes which pictures show it in one validated plan revision (`set_item_scenes`).
"""

from __future__ import annotations

import re
from typing import Any

from bookcreator.core.models import Place
from bookcreator.core.store import BookError
from bookcreator.core.subjects import find_place, replace_subject, usages, with_subject
from bookcreator.services import NotFound, OpenBook, locked, photos, subjects
from bookcreator.services import plan as plan_service
from bookcreator.services.illustrations import reading_order, scene_name

NAME_MAX = 80
DESCRIPTION_MAX = 600

# What a card edits. Photos are added and removed through `add_photo` and `remove_photo`.
PLACE_FIELDS = ("name", "kind", "description")


def _checked(fields: dict[str, Any]) -> dict[str, Any]:
    """`fields` with the name trimmed; refuses an empty name and the over-long texts (a long
    description makes the scene prompts too long for the local engine)."""
    fields = dict(fields)
    if "name" in fields:
        fields["name"] = str(fields["name"]).strip()
        if not fields["name"]:
            raise BookError("A place or thing needs a name")
        if len(fields["name"]) > NAME_MAX:
            raise BookError(f"A name can have at most {NAME_MAX} characters")
    if len(str(fields.get("description", ""))) > DESCRIPTION_MAX:
        raise BookError(f"A description can have at most {DESCRIPTION_MAX} characters")
    return fields


# ------------------------------------------------------------------ the cards


@locked
def create_place(book: OpenBook, fields: dict[str, Any]) -> Place:
    """Add a place or thing. The id comes from the name (never typed by the author), and is free
    of every character, place and thing, and of anything a deleted one left behind."""
    book.store.require_writable()
    unknown = set(fields) - set(PLACE_FIELDS)
    if unknown:
        raise BookError(f"A new place or thing cannot set {', '.join(sorted(unknown))}")
    if "name" not in fields:
        raise BookError("A place or thing needs a name")
    fields = _checked(fields)
    place = Place.model_validate({**fields, "id": subjects.new_id(book.store, fields["name"], "place")})
    book.store.save_spec(with_subject(book.store.spec, place))
    return place


@locked
def update_place(book: OpenBook, place_id: str, fields: dict[str, Any]) -> Place:
    """Change a card. Changing what it looks like (description, kind, the photos in use) makes
    its look stale, and so the pictures that use it (the staleness rules notice; nothing is
    deleted)."""
    book.store.require_writable()
    old = find_place(book.store.spec, place_id)
    unknown = set(fields) - set(PLACE_FIELDS)
    if unknown:
        raise BookError(f"A place or thing has no {', '.join(sorted(unknown))} to change here")
    place = Place.model_validate({**old.model_dump(), **_checked(fields)})
    book.store.save_spec(replace_subject(book.store.spec, place))
    return place


@locked
def delete_place(book: OpenBook, place_id: str, *, from_story: bool = False, everywhere: bool = False) -> None:
    """Remove a place or thing and clear its state (`subjects.delete_subject`). Its images stay
    in the folder; a beat, panel or picture that uses it blocks the removal (`subjects.InUse`).

    Beat places come only from the story writer, and the Story step has no way to edit them. So
    with `from_story` (the author said "Remove it from the story too"), a place that only story
    beats name is first taken out of those beats: one story revision that drops this id and
    changes no text. A picture the author ticked it for (or any other use) still blocks, with
    the same refusal as without the option, and nothing is changed. With `everywhere` it is taken
    out of the pictures as well (`subjects.delete_everywhere`). Refused while the story or the
    pages are being made, like every other writer of them."""
    store = book.store
    store.require_writable()
    place = find_place(store.spec, place_id)
    if everywhere:
        subjects.delete_everywhere(book, place_id)
        return
    if from_story:
        plan_service.require_no_live_run(book, "story")
        plan_service.require_no_live_run(book, "plan")
        where = usages(store, place_id)
        if where and all(w.startswith("beat ") for w in where):
            draft = store.current_story()
            assert draft is not None  # a beat names it
            draft = draft.model_copy(deep=True)
            for beat in draft.beats:
                beat.places = [p for p in beat.places if p != place_id]
            subjects.require_no_live_run(book, place)  # before anything is changed
            store.save_revision("story", draft)
    subjects.delete_subject(book, place_id)


def add_photo(book: OpenBook, place_id: str, filename: str, data: bytes) -> str:
    """Copy a photo into the book for this place or thing (`photos.intake_photo`: decoded,
    turned upright and stripped of EXIF and GPS before the write lock is taken)."""
    find_place(book.store.spec, place_id)
    return photos.intake_photo(book, place_id, filename, data)


def remove_photo(book: OpenBook, place_id: str, rel: str) -> None:
    """Take one photo off the card (`photos.remove_photo`): only that photo goes."""
    find_place(book.store.spec, place_id)
    photos.remove_photo(book, place_id, rel)


# ------------------------------------------------------------------- the look


async def generate_designs(book: OpenBook, place_id: str, count: int | None = None) -> str:
    """Queue `count` looks (`subjects.generate_designs`, run target "place:<id>"). Returns the
    run id."""
    book.require_queue()
    find_place(book.store.spec, place_id)
    return await subjects.generate_designs(book, place_id, count)


def approve(book: OpenBook, place_id: str) -> str:
    """Approve the chosen look (`subjects.approve`). Returns the new revision."""
    find_place(book.store.spec, place_id)
    return subjects.approve(book, place_id)


# ------------------------------------------------------------- use in scenes


def mentions(name: str, text: str) -> bool:
    """True when `text` names the item: its whole name, or one of the words of its name with 4
    letters or more, as whole words and in any case ("Grandma's garden": "garden" counts, "s"
    does not)."""
    wanted = [name.strip(), *(word for word in re.findall(r"[^\W\d_]+", name) if len(word) >= 4)]
    return any(re.search(rf"\b{re.escape(word)}\b", text, re.I) for word in wanted if word)


def item_scenes(book: OpenBook, place_id: str) -> list[dict[str, Any]]:
    """Every picture of the current plan, for "Use in scenes": `{illustration_id, label, uses,
    mentions}`. `mentions` when the picture's description or the location of one of its beats
    names the item (a suggestion only; it never ticks anything). The pictures that mention it
    come first, then the others, each in reading order. Empty without a plan."""
    store = book.store
    place = find_place(store.spec, place_id)
    plan = store.current_plan()
    if plan is None:
        return []
    story = store.current_story()
    beats = {beat.id: beat for beat in story.beats} if story is not None else {}
    locations: dict[str, list[str]] = {}
    for page in plan.pages:
        for panel in page.panels:
            if panel.illustration_id is None:
                continue
            locations.setdefault(panel.illustration_id, []).extend(
                beats[beat_id].location for beat_id in panel.beat_ids if beat_id in beats
            )
    rows = [
        {
            "illustration_id": illustration.id,
            "label": scene_name(plan, illustration),
            "uses": place_id in illustration.places,
            "mentions": mentions(
                place.name, "\n".join([illustration.description, *locations.get(illustration.id, [])])
            ),
        }
        for illustration in reading_order(plan)
    ]
    return sorted(rows, key=lambda row: not row["mentions"])  # stable: reading order within each


@locked
def set_item_scenes(book: OpenBook, place_id: str, illustration_ids: list[str]) -> None:
    """Show the item in exactly these pictures of the current plan: added at the end of each new
    picture's list, taken out of the others. One plan revision through the plan's validated save
    (`plan.save_plan`), none when nothing changes; only the pictures whose list changed differ,
    so only they go stale."""
    store = book.store
    store.require_writable()
    find_place(store.spec, place_id)
    plan_service.require_no_live_run(book, "plan")
    current = book.require_plan()
    known = {illustration.id for illustration in current.illustrations}
    unknown = [i for i in dict.fromkeys(illustration_ids) if i not in known]
    if unknown:
        raise NotFound(f"No picture {unknown[0]!r} in the page plan")
    wanted = set(illustration_ids)
    plan = current.model_copy(deep=True)
    for illustration in plan.illustrations:
        if illustration.id in wanted and place_id not in illustration.places:
            illustration.places.append(place_id)
        elif illustration.id not in wanted and place_id in illustration.places:
            illustration.places = [p for p in illustration.places if p != place_id]
    plan_service.save_plan(book, plan, current)
