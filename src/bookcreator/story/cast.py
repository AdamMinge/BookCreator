"""Who and what matters in a finished story: the characters, places and things its pictures must
draw the same way again and again.

The story is written first and may bring in anyone (`story.planner`). This module then reads it
and makes cards: first a list of who and what is in it, with the beats each is in; then, a few at
a time, what each looks like. What is kept is decided in code, not by the model: a character on
two beats or more, or one who speaks a line (a line needs its speaker); a place or thing on two
beats or more; and never more than `MAX_CHARACTERS` and `MAX_PLACES`.

The cards are information only. No picture is made here, and nothing is saved: the Story service
adds the cards to the book (`services.story_cast`). The author's own characters are completed, never
changed: only a field they left empty is filled.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from bookcreator.core.models import Beat, BookSpec, Character, Outline, Place
from bookcreator.story.planner import (
    PlanningError,
    _as_id,
    _character_names,
    _language_name,
    _list,
    _nobody,
    _obj,
    ask_json,
    checks_language,
)
from bookcreator.text.base import TextBackend, TextError

log = logging.getLogger(__name__)

MAX_CHARACTERS = 6  # new characters a story may bring into the book
MAX_PLACES = 5  # and new places and things
MIN_BEATS = 2  # who or what is on fewer beats is drawn from the picture's description alone
CARDS_AT_ONCE = 3  # cards asked for in one request
STORY_WORDS = 4000  # the most words of the story a request carries; a longer one is shortened evenly
LOOKS_MAX, TEXT_MAX, NAME_MAX = 400, 300, 80

_SYSTEM = (
    "You are the art director of an illustrated book. You read the finished story and note who and what the "
    "pictures must draw the same way on every page. Answer with one JSON object and nothing else."
)


@dataclass
class FoundCast:
    """What was read out of a story. The ids are free in the book the story was read for;
    `character_beats` and `place_beats` say on which beats each new one is. `filled` holds, by
    character id, the fields of the author's own characters that were empty."""

    characters: list[Character] = field(default_factory=list)
    places: list[Place] = field(default_factory=list)
    character_beats: dict[str, list[str]] = field(default_factory=dict)
    place_beats: dict[str, list[str]] = field(default_factory=dict)
    filled: dict[str, dict[str, Any]] = field(default_factory=dict)
    failed: bool = False  # the story could not be read: only the speakers of its lines have cards


@dataclass
class _Seen:
    """Someone or something the story has, before it has a card."""

    id: str
    name: str
    kind: str
    beats: list[str]


# ------------------------------------------------------------------- the prompts


def _story_block(spec: BookSpec, outline: Outline, beats: list[Beat]) -> str:
    """The book and its whole story, beat by beat; the same text opens every request of a run."""
    total = sum(len(b.narration.split()) for b in beats)
    most = STORY_WORDS // max(len(beats), 1) if total > STORY_WORDS else None
    names = {c.id: c.name for c in spec.characters}
    rows = []
    for beat in beats:
        words = beat.narration.split()
        text = " ".join(words if most is None else words[:most])
        spoken = " ".join(f"{names.get(x.speaker, x.speaker)}: {x.text}" for x in beat.lines)
        where = f" [{beat.location}]" if beat.location else ""
        rows.append(f"{beat.id}{where}: {' '.join(x for x in (text, spoken) if x)}\n  In the picture: {beat.action}")
    facts = "\n".join(f"- {fact}" for fact in outline.continuity)
    return "\n\n".join(
        x
        for x in (
            f'The book "{spec.title}", in {_language_name(spec)}, for {spec.audience or "children"}.',
            f"Facts the author keeps:\n{facts}" if facts else "",
            "The story, beat by beat:\n" + "\n".join(rows),
        )
        if x
    )


def _known_block(spec: BookSpec) -> str:
    rows = [f"- {c.name} ({c.kind})" for c in spec.characters] + [f"- {p.name} ({p.kind})" for p in spec.places]
    return "Already in the book's list (do not list them again):\n" + "\n".join(rows) if rows else ""


def _list_prompt(spec: BookSpec, story: str, named: list[str]) -> str:
    known = _known_block(spec)
    hint = f"The writer also named: {', '.join(named)}." if named else ""
    naming = "as the story's own text calls it, in its basic form, with a capital letter"
    if checks_language(spec):  # the notes of a beat are in English, its text is not
        naming = (
            f"in {_language_name(spec)}, {naming} (never the English words of the notes in brackets or after "
            '"In the picture")'
        )
    return f"""\
{story}

{known}

List who and what the pictures of this story must draw the same way again and again.
- `characters`: people, animals and creatures who act in the story and are in {MIN_BEATS} beats or more. Not crowds, not \
passers-by, nobody who is only mentioned. {hint}
- `places`: places where {MIN_BEATS} beats or more happen (one entry for a place, not one for each corner of it), and things \
that matter to the story and are seen in {MIN_BEATS} beats or more (a lost lamp, a red bike). Not furniture, weather, food or clothes.
Give each its name {naming}, and the ids of every beat where it is seen.
Someone called by two names is one entry. Leave out whatever is not important: a short list is better.

Answer with this JSON shape:
{{"characters": [{{"name": "...", "kind": "human|animal|other", "beats": ["b1", "b2"]}}],
 "places": [{{"name": "...", "kind": "place|thing", "beats": ["b1", "b2"]}}]}}"""


def _cards_prompt(spec: BookSpec, story: str, wanted: list[dict[str, str]]) -> str:
    language = _language_name(spec)
    rows = "\n".join(
        f"- `{w['id']}`: {w['name']}, {w['kind']}" + (f". The author says: {w['known']}" if w["known"] else "") for w in wanted
    )
    people = any(w["kind"] not in ("place", "thing") for w in wanted)
    things = any(w["kind"] in ("place", "thing") for w in wanted)
    shapes = []
    if people:
        shapes.append(
            '"<character id>": {"description": "...", "looks": "...", "outfit": "...", "role": "...", '
            '"personality": "...", "talks": true}'
        )
    if things:
        shapes.append('"<place or thing id>": {"looks": "..."}')
    character_rules = (
        f"""For a character:
- `looks`: one or two sentences in English for the illustrator. Start with what it is ("A seven-year-old girl with ...", \
"A small golden retriever dog with ..."), then build, face, hair or fur, colours and what makes it easy to recognise. No clothes, no \
personality, no name, no story.
- `outfit`: what they wear all through the story, in English ("" for an animal without clothes)
- `description`: who they are and what they look like, in one or two sentences in {language}
- `role`: their part in the story, in a few words in {language}
- `personality`: in a few words in {language}
- `talks`: whether it speaks words in the story
"""
        if people
        else ""
    )
    place_rules = (
        """For a place or thing:
- `looks`: one or two sentences in English for the illustrator: what it is, its size, colours, materials and the details that \
make it easy to recognise. No people, no story.
"""
        if things
        else ""
    )
    return f"""\
{story}

Describe these for the illustrator, so that they look the same in every picture:
{rows}

{character_rules}{place_rules}Keep to what the story and the author say. Where they say nothing, choose something \
definite that suits the story: one age, one colour, one shape, never "or".

Answer with this JSON shape, with exactly the ids above:
{{"cards": {{{', '.join(shapes)}}}}}"""


# ------------------------------------------------------------------ the answers


def _seen(raw: object, kinds: tuple[str, ...], order: list[str], taken: set[str], known: set[str]) -> list[_Seen]:
    """The usable entries of a list the model gave: named, new, each once, with the story's own beat
    ids in story order. `taken` (ids in use) grows with them."""
    out: list[_Seen] = []
    for entry in _list(raw, "the list"):
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        name = " ".join(entry["name"].split())[:NAME_MAX]
        subject_id = _as_id(name)
        if not subject_id or _nobody(name) or name.casefold() in known or subject_id in known:
            continue
        given = entry.get("beats") if isinstance(entry.get("beats"), list) else []
        beats = [b for b in order if b in given]
        same = next((x for x in out if x.id == subject_id), None)
        if same is not None:
            same.beats = [b for b in order if b in {*same.beats, *beats}]
            continue
        if subject_id in taken:  # a character and a place of one name ("Luna" the cat, Luna Park)
            subject_id = f"{subject_id[:60]}-2"
            if subject_id in taken:
                continue
        taken.add(subject_id)
        kind = entry.get("kind") if entry.get("kind") in kinds else kinds[0]
        out.append(_Seen(subject_id, name, kind, beats))
    return out


def _most_seen(found: list[_Seen], most: int, order: list[str]) -> list[_Seen]:
    """Those on `MIN_BEATS` beats or more, at most `most` (the most seen), in order of appearance."""
    kept = sorted((x for x in found if len(x.beats) >= MIN_BEATS), key=lambda x: -len(x.beats))[:most]
    return sorted(kept, key=lambda x: order.index(x.beats[0]))


def _text(raw: dict, key: str, most: int = TEXT_MAX) -> str:
    """A text field of a card: one line, cut at a word within `most` characters."""
    value = raw.get(key)
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if len(text) <= most:
        return text
    return text[:most].rsplit(" ", 1)[0].rstrip(",;: ")


def needs_filling(character: Character) -> bool:
    """An author's character with an empty look: the story can say what they left out. One with a
    photo has its look from the photo."""
    return not character.photos and not (character.description.strip() and character.looks.strip())


def _filled(character: Character, card: dict) -> dict[str, Any]:
    """The empty fields of an author's character that `card` has an answer for."""
    out: dict[str, Any] = {}
    for key, most in (("description", TEXT_MAX), ("looks", LOOKS_MAX), ("role", TEXT_MAX), ("personality", TEXT_MAX)):
        if not getattr(character, key).strip() and (text := _text(card, key, most)):
            out[key] = text
    outfit = _text(card, "outfit")
    if outfit and character.outfits == {character.default_outfit: ""}:
        out["outfits"] = {character.default_outfit: outfit}
    return out


# ---------------------------------------------------------------------- the run


def speaker_cards(spec: BookSpec, beats: list[Beat], speakers: dict[str, str]) -> list[_Seen]:
    """The speakers of the story's lines that the book does not declare: each needs a card."""
    declared = {c.id for c in spec.characters}
    out: dict[str, _Seen] = {}
    for beat in beats:
        for line in beat.lines:
            if line.speaker in declared:
                continue
            name = speakers.get(line.speaker) or " ".join(w.capitalize() for w in line.speaker.split("-"))
            seen = out.setdefault(line.speaker, _Seen(line.speaker, name, "human", []))
            if beat.id not in seen.beats:
                seen.beats.append(beat.id)
    return list(out.values())


def find_cast(
    spec: BookSpec,
    outline: Outline,
    beats: list[Beat],
    llm: TextBackend,
    others: dict[str, list[str]] | None = None,
    speakers: dict[str, str] | None = None,
    fill: set[str] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> FoundCast:
    """Read the story `beats` of `spec` and make cards of who and what matters.

    `others` (names by beat) and `speakers` (name by speaker id) are what the writer said of the
    characters the book does not declare (`planner.StoryResult`). `fill` are the author's
    characters that may be completed (those without pictures); None: all that need it. Never
    fails: when the list cannot be read, only the speakers of lines get (empty) cards and `failed`
    is set; a card that cannot be written is left empty for the author. `progress(part, parts)` is
    called before each request; the number of parts is known only once the list is read."""
    order = [b.id for b in beats]
    result = FoundCast()
    taken = {c.id for c in spec.characters} | {p.id for p in spec.places}
    known = set(_character_names(spec)) | {p.name.strip().casefold() for p in spec.places} | {p.id for p in spec.places}
    talking = speaker_cards(spec, beats, speakers or {})
    taken |= {x.id for x in talking}
    known |= {x.id for x in talking} | {x.name.casefold() for x in talking}
    story = _story_block(spec, outline, beats)
    named = list(dict.fromkeys(name for names in (others or {}).values() for name in names))

    def read(data: object) -> tuple[list[_Seen], list[_Seen]]:
        body = _obj(data, "the answer")
        used = set(taken)
        people = _seen(body.get("characters") or [], ("human", "animal", "other"), order, used, known)
        # a speaker the list names too: its kind and its beats are the list's
        again = _seen(body.get("characters") or [], ("human", "animal", "other"), order, set(), known - speaking)
        for seen in talking:
            same = next((x for x in again if seen.id == x.id or seen.name.casefold() == x.name.casefold()), None)
            if same is not None:
                seen.kind = same.kind
                seen.beats = [b for b in order if b in {*seen.beats, *same.beats}]
        return people, _seen(body.get("places") or [], ("place", "thing"), order, used, known)

    speaking = {x.id for x in talking} | {x.name.casefold() for x in talking}
    if progress is not None:
        progress(1, 2)
    try:
        people, places = ask_json(llm, _SYSTEM, _list_prompt(spec, story, named), read)
    except (PlanningError, TextError) as exc:
        log.warning("The characters and places could not be read out of the story: %s", exc)
        result.failed = True
        people, places = [], []
    for seen in people:  # the writer said who is in each beat: the list may have missed some
        writer = {b for b, names in (others or {}).items() if any(_as_id(n) == seen.id for n in names)}
        seen.beats = [b for b in order if b in {*seen.beats, *writer}]
    room = max(0, MAX_CHARACTERS - len(talking))
    kept = [*talking, *_most_seen(people, room, order)]
    if not kept and not spec.characters and people:  # a story must be about someone
        kept = [max(people, key=lambda x: len(x.beats))]
    kept_places = _most_seen(places, MAX_PLACES, order)

    cards: dict[str, dict] = {}
    if not result.failed:
        own = [c for c in spec.characters if needs_filling(c) and (fill is None or c.id in fill)]
        wanted = [
            {"id": c.id, "name": c.name, "kind": c.kind, "known": "; ".join(x for x in (c.description, c.looks, c.role) if x)}
            for c in own
        ] + [{"id": x.id, "name": x.name, "kind": x.kind, "known": ""} for x in [*kept, *kept_places]]
        cards = _ask_cards(spec, story, wanted, llm, progress)
        for character in own:
            if filled := _filled(character, cards.get(character.id, {})):
                result.filled[character.id] = filled

    for seen in kept:
        card = cards.get(seen.id, {})
        result.characters.append(
            Character(
                id=seen.id,
                name=seen.name,
                kind=seen.kind,
                role=_text(card, "role"),
                description=_text(card, "description"),
                looks=_text(card, "looks", LOOKS_MAX),
                animal_body="storybook" if seen.kind == "animal" and card.get("talks") is True else "real",
                personality=_text(card, "personality"),
                outfits={"everyday": _text(card, "outfit")},
            )
        )
        result.character_beats[seen.id] = seen.beats
    for seen in kept_places:
        looks = _text(cards.get(seen.id, {}), "looks", LOOKS_MAX)
        result.places.append(Place(id=seen.id, name=seen.name, kind=seen.kind, description=looks))
        result.place_beats[seen.id] = seen.beats
    return result


def _ask_cards(
    spec: BookSpec,
    story: str,
    wanted: list[dict[str, str]],
    llm: TextBackend,
    progress: Callable[[int, int], None] | None,
) -> dict[str, dict]:
    """What each of `wanted` looks like, by id, asked for `CARDS_AT_ONCE` at a time. A request with no
    usable answer leaves its cards out."""
    groups = [wanted[i : i + CARDS_AT_ONCE] for i in range(0, len(wanted), CARDS_AT_ONCE)]
    cards: dict[str, dict] = {}
    for number, group in enumerate(groups, start=2):
        if progress is not None:
            progress(number, len(groups) + 1)
        ids = [w["id"] for w in group]

        def read(data: object, ids: list[str] = ids) -> dict[str, dict]:
            body = _obj(data, "the answer")
            given = _obj(body.get("cards", body), "cards")
            missing = [i for i in ids if not (isinstance(given.get(i), dict) and _text(given[i], "looks", LOOKS_MAX))]
            if missing:
                raise ValueError(f"`cards` must have an entry with its `looks` for {', '.join(missing)}")
            return {i: given[i] for i in ids}

        try:
            cards |= ask_json(llm, _SYSTEM, _cards_prompt(spec, story, group), read)
        except (PlanningError, TextError) as exc:
            log.warning("No description for %s: %s", ", ".join(ids), exc)
    return cards
