"""The cards the app makes from a finished story, in the book: adding them, and tidying up after
them when the story is written again.

`story.cast` reads a story and proposes cards; here they become characters, places and things of
the book, and the story's beats say who and what is in each. The draft remembers the cards as the
app made them (`StoryDraft.found_characters`, `found_places`). A card in the book that still reads
so, and has no pictures, is the app's: a new story is written without it, and it goes when nothing
uses it any more. As soon as the author changes a card, gives it a photo or makes a look for it, it is
theirs and stays.
"""

from __future__ import annotations

from bookcreator.core.models import BookSpec, CastMember, Character, PagePlan, Place, StoryDraft
from bookcreator.core.store import BookStore
from bookcreator.core.subjects import (
    AnySubject,
    all_subjects,
    replace_subject,
    subject_type,
    usages,
    with_subject,
    without_subject,
)
from bookcreator.images.budget import reference_budget
from bookcreator.images.engine_options import declared_capabilities
from bookcreator.services import Conflict, OpenBook, subjects
from bookcreator.story.cast import FoundCast


def has_pictures(store: BookStore, subject_id: str) -> bool:
    """Whether a look of this subject was ever made, chosen or approved."""
    return subjects.has_leftovers(store, subject_id) or any(
        c.target == f"design/{subject_id}" or c.target.startswith(f"view/{subject_id}/")
        for c in store.all_candidates()
    )


def untouched(store: BookStore, draft: StoryDraft | None) -> list[AnySubject]:
    """The cards of the book that the app made and the author has not touched."""
    if draft is None:
        return []
    made = {card.id: card for card in (*draft.found_characters, *draft.found_places)}
    return [s for s in all_subjects(store.spec) if made.get(s.id) == s and not has_pictures(store, s.id)]


def authors_spec(store: BookStore) -> BookSpec:
    """The book as the author set it up, without the cards made from the current story: what a new
    outline or story is written from. A copy."""
    spec = store.spec.model_copy(deep=True)
    for card in untouched(store, store.current_story()):
        spec = without_subject(spec, card.id)
    return spec


def _placed(book: OpenBook, spec: BookSpec, card: AnySubject, mine: set[str]) -> tuple[BookSpec, str, AnySubject | None]:
    """`spec` with `card` in it, the id it has there, and the card as added (None when the author
    has made one of that name meanwhile: theirs is used). `mine` are the ids of the app's own
    untouched cards, which a new card of the same id replaces."""
    kind = subject_type(card)
    name = card.name.strip().casefold()
    for other in all_subjects(spec):
        if subject_type(other) == kind and (other.id == card.id or other.name.strip().casefold() == name):
            if other.id not in mine:
                return spec, other.id, None
            card = card.model_copy(update={"id": other.id})
            return replace_subject(spec, card), other.id, card
    taken = {s.id for s in all_subjects(spec)}
    wanted, n = subjects.free_id(book.store, card.id), 1
    while wanted in taken:
        n += 1
        wanted = subjects.free_id(book.store, f"{card.id[:60]}-{n}")
    card = card.model_copy(update={"id": wanted})
    return with_subject(spec, card), wanted, card


def add_found(book: OpenBook, draft: StoryDraft, found: FoundCast) -> StoryDraft:
    """Put the found cards into the book and into the beats of `draft`, and complete the author's
    own characters where they left a field empty (never one with a photo or pictures). Returns the
    draft to save; the book's settings are saved here. The caller holds the write lock."""
    store = book.store
    before = store.current_story()
    old = {card.id: card for card in untouched(store, before)}
    spec = store.spec.model_copy(deep=True)
    ids: dict[str, str] = {}
    added: list[AnySubject] = []
    for card in (*found.characters, *found.places):
        spec, ids[card.id], new = _placed(book, spec, card, set(old) - {c.id for c in added})
        if new is not None:
            added.append(new)
    for character in spec.characters:
        fields = found.filled.get(character.id, {})
        if not fields or character.photos or has_pictures(store, character.id):
            continue
        empty = {k: v for k, v in fields.items() if k != "outfits" and not getattr(character, k).strip()}
        if "outfits" in fields and character.outfits == {character.default_outfit: ""}:
            empty["outfits"] = fields["outfits"]
        spec = replace_subject(spec, character.model_copy(update=empty))

    outfits = {c.id: c.default_outfit for c in spec.characters}
    draft = draft.model_copy(deep=True)
    for beat in draft.beats:
        for line in beat.lines:
            line.speaker = ids.get(line.speaker, line.speaker)
        for found_id, beats in found.character_beats.items():
            char_id = ids[found_id]
            if beat.id in beats and all(m.character_id != char_id for m in beat.cast):
                beat.cast.append(CastMember(character_id=char_id, outfit=outfits[char_id]))
        for found_id, beats in found.place_beats.items():
            if beat.id in beats and ids[found_id] not in beat.places:
                beat.places.append(ids[found_id])
    replaced = {card.id for card in added}
    made = [card for card_id, card in old.items() if card_id not in replaced] + added
    draft.found_characters = [c for c in made if isinstance(c, Character)]
    draft.found_places = [p for p in made if isinstance(p, Place)]
    draft.cast_not_found = found.failed
    if spec != store.spec:
        store.save_spec(spec)
    return draft


def drop_unused(book: OpenBook) -> list[str]:
    """Take the app's own untouched cards that neither the story nor the pages use any more out of
    the book. Returns their ids. Only for a written story: an outline uses nobody yet."""
    store = book.store
    draft = store.current_story()
    if draft is None or not draft.beats:
        return []
    gone = []
    for card in untouched(store, draft):
        if usages(store, card.id):
            continue
        try:
            subjects.require_no_live_run(book, card)
        except Conflict:
            continue
        gone.append(card.id)
    if gone:
        spec = store.spec
        for card_id in gone:
            spec = without_subject(spec, card_id)
        store.save_spec(spec)
    return gone


def bring_back(book: OpenBook, draft: StoryDraft) -> None:
    """The cards an earlier story was found to need and uses, that have left the book since: added
    again as they were made, for a story that is made current again."""
    store = book.store
    spec = store.spec
    used = {x.speaker for b in draft.beats for x in b.lines} | {m.character_id for b in draft.beats for m in b.cast}
    used |= {place for b in draft.beats for place in b.places}
    here = {s.id for s in all_subjects(spec)}
    for card in (*draft.found_characters, *draft.found_places):
        if card.id in used and card.id not in here:
            spec = with_subject(spec, card)
            here.add(card.id)
    if spec != store.spec:
        store.save_spec(spec)


def show_in_unmade_pictures(book: OpenBook, plan: PagePlan, draft: StoryDraft, found_ids: set[str]) -> PagePlan:
    """`plan` with the newly found subjects in the pictures of their beats, for pictures that were
    not made yet (a made one would go out of date) and only while the engine has room for them."""
    beats = {b.id: b for b in draft.beats}
    capabilities = declared_capabilities(book.store.spec)
    plan = plan.model_copy(deep=True)
    pictures = {i.id: i for i in plan.illustrations}
    for page in plan.pages:
        for panel in page.panels:
            picture = pictures.get(panel.illustration_id) if panel.illustration_id else None
            if picture is None or book.store.candidates(f"illustration/{picture.id}"):
                continue
            shown = [beats[i] for i in panel.beat_ids if i in beats]
            for member in (m for b in shown for m in b.cast):
                if member.character_id in found_ids and all(m.character_id != member.character_id for m in picture.cast):
                    picture.cast.append(member.model_copy())
                    if _over(capabilities, picture):
                        picture.cast.pop()
            for place in (p for b in shown for p in b.places):
                if place in found_ids and place not in picture.places:
                    picture.places.append(place)
                    if _over(capabilities, picture):
                        picture.places.pop()
    return plan


def _over(capabilities, picture) -> bool:
    needed, limit = reference_budget(capabilities, picture)
    return needed > limit
