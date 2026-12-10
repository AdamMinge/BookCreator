"""Turn a premise into an outline, a story script and a page plan with an LLM.

Every step asks for JSON and checks the answer. A rejected answer is sent back with the reason
(`ask_json`), so the model can fix it. Prompts are plain text kept in this module.

Rules the prompts state: story text is in the book's language; `action`, `location` and
illustration descriptions are always English; only declared character ids are used; artwork has
no text; covers, title page and dedication are not content pages.

The writer is told the book's genre and readers (`story.genres`). The outline has a shape (a want,
an obstacle, stakes, turning points, setups that pay off, a character who changes). The story is
written a few beats at a time (`CHUNK_BEATS`), so each request stays small enough for a local
model; each beat has a length in words that its page or panel can hold (`word_targets`). The
pages, their panels and the beats each panel shows are decided in code (`group_beats`); the model
describes the pictures a few pages at a time (`PLAN_CHUNK_PAGES`), then the covers.
"""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import ValidationError

from bookcreator.core.models import (
    TEXT_ONLY,
    TEXT_TEMPLATES,
    Beat,
    BookSpec,
    Bubble,
    CastMember,
    Character,
    ComicSettings,
    Illustration,
    Line,
    Outline,
    Page,
    PagePlan,
    Panel,
    Setup,
    StoryDraft,
    TemplateId,
)
from bookcreator.core.store import BookError
from bookcreator.core.validate import story_problems, subject_problems, validate_plan
from bookcreator.images.budget import reference_budget
from bookcreator.images.engine_options import declared_capabilities
from bookcreator.images.prompts import species_of, what_it_is
from bookcreator.render.geometry import COMIC_CAPTION_BAND, IMAGE_BESIDE_FRACTION, STACKED
from bookcreator.story.capacity import (
    BUBBLE_ASPECT,
    BUBBLE_SHARE,
    MAX_BUBBLE_WORDS,
    WORD_CHARS,
    language_code,
    page_word_capacity,
    panel_bubble_budget,
    panel_shape,
    word_chars,
)
from bookcreator.story.genres import audience, audience_band, author_role, genre_label, story_guide
from bookcreator.text.base import BadAnswer, TextBackend, TextError, checkpoint

T = TypeVar("T")
log = logging.getLogger(__name__)

MAX_FEEDBACK_ERRORS = 12


class PlanningError(Exception):
    """The model could not produce a valid answer. The message says what was wrong with the last one."""


# ------------------------------------------------------------------------ ask_json


def _extract_json(reply: str) -> object:
    """The JSON value in a reply: the whole reply, a fenced block, or the first object in the text."""
    text = reply.strip()
    candidates = [text]
    candidates += [m.group(1).strip() for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S)]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        return value
    raise ValueError("the reply holds no JSON object; answer with one JSON object and nothing else")


def _describe(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for e in exc.errors()[:MAX_FEEDBACK_ERRORS]:
            where = ".".join(str(p) for p in e["loc"])
            parts.append(f"{where}: {e['msg']}" if where else e["msg"])
        return "; ".join(parts)
    return str(exc) or type(exc).__name__


def ask_json(
    llm: TextBackend,
    system: str,
    prompt: str,
    parse: Callable[[object], T],
    attempts: int = 3,
    rescue: Callable[[object], T] | None = None,
) -> T:
    """Ask for JSON and `parse` it. A rejected answer is retried with the reason appended.

    `parse` raises (ValueError, ValidationError, KeyError, TypeError) for an answer it rejects.
    An answer the backend could not use (`BadAnswer`: the model looped until the engine stopped
    it) is rejected the same way; any other `TextError` ends the asking. When the last answer is
    rejected, `rescue` (if given) may still make something of it: it raises as `parse` does when
    it cannot, and the reason `parse` gave is reported. Raises `PlanningError` after the last
    attempt.

    Before every try the run's stop checkpoint is asked (`text.base.checkpoint`), so a run that
    was cancelled meanwhile sends no further request to the engine.
    """
    asked = prompt
    last = "no answer"
    for attempt in range(attempts):
        checkpoint()
        data: object = None
        try:
            reply = llm.complete(system, asked)
        except BadAnswer as exc:
            last = str(exc)
        else:
            try:
                data = _extract_json(reply)
                return parse(data)
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                last = _describe(exc)
        if rescue is not None and data is not None and attempt == attempts - 1:
            try:
                return rescue(data)
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        asked = (
            f"{prompt}\n\nYour previous answer was rejected: {last}\n"
            "Answer again with the complete corrected JSON, and nothing else."
        )
    raise PlanningError(f"The model's answer was not usable after {attempts} tries: {last}")


# ---------------------------------------------------------------- shared prompt text

_RULES = """\
Rules that always apply:
- Write the story text (title, summaries, narration and dialogue) in the book's language, given below.
- Write every `action`, `location`, `continuity` note and illustration `description` in English, whatever the book's language.
- Wherever an id of a character, place or thing is asked for, use only the declared ids listed below, exactly as spelled. Never invent an id.
- Artwork contains no text: no words, letters, signs, captions or speech bubbles drawn into any picture.
- The cover, title page, dedication and end page are not content pages.
- Answer with one JSON object and nothing else."""


_LANGUAGE_NAMES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "cs": "Czech", "sk": "Slovak",
    "uk": "Ukrainian", "ru": "Russian", "sv": "Swedish", "da": "Danish", "no": "Norwegian",
    "nb": "Norwegian", "fi": "Finnish", "hu": "Hungarian", "ro": "Romanian", "el": "Greek",
    "tr": "Turkish", "ar": "Arabic", "he": "Hebrew", "hi": "Hindi", "ja": "Japanese",
    "ko": "Korean", "zh": "Chinese", "vi": "Vietnamese", "id": "Indonesian",
}  # fmt: skip


def _language_name(spec: BookSpec) -> str:
    """The language by name and code, e.g. "Polish (pl)"; just the code when the name is unknown."""
    code = spec.language
    name = _LANGUAGE_NAMES.get(language_code(code))
    return f"{name} ({code})" if name else code


# What a real animal says, by its kind (`images.prompts.species_of`); any other kind is told
# only that it makes its own sounds.
_ANIMAL_SOUNDS = {
    "dog": "barks, whines, growls", "cat": "meows, purrs, hisses", "horse": "neighs, snorts, whinnies",
    "cow": "moos, snorts", "pig": "grunts, squeals", "sheep": "bleats", "goat": "bleats",
    "duck": "quacks", "chicken": "clucks, crows, squawks", "owl": "hoots", "mouse": "squeaks",
    "wolf": "howls, growls", "bear": "growls, roars", "lion": "roars, growls", "frog": "croaks",
    "bird": "chirps, tweets", "donkey": "brays", "parrot": "squawks, whistles",
}  # fmt: skip


def _real_animal(c: Character) -> bool:
    return c.kind == "animal" and c.animal_body == "real"


def _species(c: Character) -> str | None:
    """The kind of a real animal ("dog"), from what its `looks` say it is, else its description;
    None when neither names a kind the app knows."""
    for looks in (c.looks, c.description):
        if looks.strip():
            kind = species_of(what_it_is(c.model_copy(update={"looks": looks})))
            if kind:
                return kind
    return None


def _animal_sounds(c: Character) -> str:
    """What a real animal may say: "a real dog: makes only dog sounds (for example barks,
    whines, growls), never words; shows feelings through its body"."""
    kind = _species(c) or "animal"
    examples = _ANIMAL_SOUNDS.get(kind)
    sounds = f"{kind} sounds (for example {examples})" if examples else f"{kind} sounds"
    return f"a real {kind}: makes only {sounds}, never words; shows feelings through its body"


def _voice(c: Character, note: str = "") -> str:
    """How a character talks, for the writer: a real animal, its sounds and body only; anyone
    else, the outline's note for them when there is one, else their own way, from their
    personality and role."""
    if _real_animal(c):  # never a note: a real animal does not talk, whatever an outline says
        return "voice: its own sounds and body language only"
    if note:
        return f"voice: {note}"
    sources = [f"personality: {c.personality}" if c.personality else "", f"role: {c.role}" if c.role else ""]
    known = "; ".join(x for x in sources if x)
    if not known:
        return "voice: their own way of talking, different from the others"
    return f"voice: their own way of talking, from who they are ({known}): word choice, sentence length and rhythm"


def _characters_block(spec: BookSpec, voices: dict[str, str] | None = None) -> str:
    """The declared characters, one per line; with `voices` (the outline's notes by character id,
    possibly none), each also says how they talk (`_voice`)."""
    if not spec.characters:
        return "Declared characters: none."
    lines = ["Declared characters (use these ids only):"]
    for c in spec.characters:
        outfits = ", ".join(f"{k}: {v}" if v else k for k, v in c.outfits.items())
        parts = [f"- id `{c.id}`: {c.name}, {c.kind}"]
        if c.role:
            parts.append(f"role: {c.role}")
        if c.description:
            parts.append(f"looks: {c.description}")
        if c.looks:
            parts.append(f"drawn as: {c.looks}")
        if c.kind == "animal":
            parts.append(
                f"body: a real animal (drawn, posed and moving as that animal); {_animal_sounds(c)}"
                if c.animal_body == "real"
                else "body: a storybook animal (walks upright, talks and has hands)"
            )
        if c.personality:
            parts.append(f"personality: {c.personality}")
        parts.append(f"outfits (id: description): {outfits}; default outfit `{c.default_outfit}`")
        if voices is not None:
            parts.append(_voice(c, voices.get(c.id, "")))
        lines.append("; ".join(parts))
    return "\n".join(lines)


def _places_block(spec: BookSpec) -> str:
    """The declared places and things, to use by id; empty when the book has none."""
    if not spec.places:
        return ""
    lines = ["Declared places and things (use these ids only; never invent one):"]
    for p in spec.places:
        parts = [f"- id `{p.id}`: {p.name}, {p.kind}"]
        if p.description:
            parts.append(f"looks: {p.description}")
        lines.append("; ".join(parts))
    return "\n".join(lines)


def _with(*blocks: str) -> str:
    """The prompt blocks that are not empty, one blank line between them."""
    return "\n\n".join(block for block in blocks if block)


def _comic(spec: BookSpec) -> ComicSettings:
    return spec.format.comic or ComicSettings()


def _rtl(spec: BookSpec) -> bool:
    return _comic(spec).reading == "rtl" if spec.format.kind == "comic" else False


def _book_block(spec: BookSpec) -> str:
    story = spec.story
    age = f"{spec.age_range[0]}-{spec.age_range[1]}" if spec.age_range else "not given"
    rows = [
        f"Working title: {spec.title}",
        f"Book language: {_language_name(spec)}",
        f"Audience: {spec.audience or 'not given'}; age range: {age}; written for {audience(spec).readers}",
        f"Format: {spec.format.name} (kind: {spec.format.kind})",
        f"Content pages: exactly {spec.content_pages} (a `spread` template counts as 2 pages)",
        f"Premise: {story.premise or 'not given; invent something fitting the audience'}",
        f"Genre: {genre_label(story.genre) or 'not given'}",
        f"Tone: {story.tone or 'not given'}",
        f"Themes: {', '.join(story.themes) or 'none given'}",
        f"Must include: {'; '.join(story.must_include) or 'nothing in particular'}",
        f"Avoid: {'; '.join(story.avoid) or 'nothing in particular'}",
    ]
    if spec.format.kind == "comic":
        c = _comic(spec)
        rows.append(f"Comic: {c.panels_min} to {c.panels_max} panels per page")
    return "\n".join(rows)


def _system(role: str) -> str:
    return f"You are {role}, working in a book-making app that produces illustrated books.\n\n{_RULES}"


def _author(spec: BookSpec, doing: str) -> str:
    """The writer's role by genre and readers, and what they are doing: "an author of horror for
    adults, planning a comic"."""
    kind = "comic" if spec.format.kind == "comic" else "picture book"
    readers = audience(spec)
    return f"{author_role(spec.story.genre, readers.darkness, readers.readers)}, {doing} a {kind}"


def _guide(spec: BookSpec) -> str:
    """The genre and audience guide, with its heading."""
    readers = audience(spec)
    return "How this book should read:\n" + story_guide(spec.story.genre, readers.band, readers.darkness, readers.ages)


def _natural_language(spec: BookSpec) -> str:
    return (
        f"Write natural, idiomatic {_language_name(spec)}, as a good native author would: "
        "never text that sounds translated."
    )


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


# --------------------------------------------------------------------- shared checks


def _id_errors(label: str, ids: list[str]) -> list[str]:
    seen, errors = set(), []
    for i in ids:
        if i in seen:
            errors.append(f"duplicate {label} id {i}")
        seen.add(i)
    return errors


def _reject(errors: list[str]) -> None:
    if errors:
        raise ValueError("; ".join(errors[:MAX_FEEDBACK_ERRORS]))


def _obj(data: object, what: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{what} must be a JSON object")
    return data


def _list(data: object, what: str) -> list:
    if not isinstance(data, list):
        raise ValueError(f"{what} must be a JSON list")
    return data


def _cast(spec: BookSpec, raw: object, where: str) -> list[CastMember]:
    """Cast entries as `{"character_id", "outfit"?}` (or a bare id); a missing outfit is the default."""
    by_id = {c.id: c for c in spec.characters}
    members = []
    for entry in _list(raw, f"{where}.cast"):
        if isinstance(entry, str):
            entry = {"character_id": entry}
        entry = _obj(entry, f"{where}.cast entry")
        char_id = entry.get("character_id")
        char = by_id.get(char_id)
        outfit = entry.get("outfit") or (char.default_outfit if char else "everyday")
        members.append(CastMember(character_id=char_id, outfit=outfit))
    return members


def _place_ids(raw: object, where: str) -> list[str]:
    """Place and thing ids as a list of strings, each once, in the order given. Whether they are
    declared is `validate.subject_problems`' business."""
    ids = _list(raw, f"{where}.places")
    if not all(isinstance(i, str) for i in ids):
        raise ValueError(f"{where}.places must be a list of place or thing ids")
    return list(dict.fromkeys(ids))


def suggest_missing_characters(spec: BookSpec, draft: StoryDraft) -> list[str]:
    """Speaker and cast ids the story uses that the book does not declare, in order of appearance."""
    declared = {c.id for c in spec.characters}
    missing: list[str] = []
    for beat in draft.beats:
        used = [line.speaker for line in beat.lines] + [m.character_id for m in beat.cast]
        for char_id in used:
            if char_id not in declared and char_id not in missing:
                missing.append(char_id)
    return missing


# ---------------------------------------------------------------------------- outline


SUBPLOT_PAGES = 16  # a picture book of this many content pages or more gets a subplot
SUBPLOT_COMIC_BEATS = 30  # and so does a comic of about this many beats or more


COMIC_BEATS_PER_PAGE = 2.5  # a comic outline is asked for about this many beats a page


def _comic_beat_range(spec: BookSpec) -> tuple[int, int]:
    c = _comic(spec)
    return spec.content_pages * c.panels_min, spec.content_pages * c.panels_max


def comic_beat_target(spec: BookSpec) -> int:
    """The beats a comic outline is asked for: about `COMIC_BEATS_PER_PAGE` a page, within the
    format's range (one beat per panel, from the fewest panels a page may have to the most).
    A model left to pick in the range picked its ends (the story model spike)."""
    low, high = _comic_beat_range(spec)
    return min(max(round(spec.content_pages * COMIC_BEATS_PER_PAGE), low), high)


def _outline_size(spec: BookSpec) -> str:
    if spec.format.kind == "comic":
        low, high = _comic_beat_range(spec)
        return f"about {comic_beat_target(spec)} beats (between {low} and {high}; about one beat per panel)"
    pages = spec.content_pages
    return f"about {pages} beats (at least {pages}; about one beat per page)"


def _outline_count_error(spec: BookSpec, count: int) -> str | None:
    """Why an outline of `count` beats cannot be laid out, or None: a comic's beats must fit its
    panels (`_comic_beat_range`), and each picture-book page needs a beat of its own (more beats
    than pages is fine: consecutive beats share a page)."""
    if spec.format.kind == "comic":
        low, high = _comic_beat_range(spec)
        if not low <= count <= high:
            return f"the outline has {count} beats; write between {low} and {high}"
        return None
    if count < spec.content_pages:
        return f"the outline has {count} beats; write at least {spec.content_pages}, one for each page"
    return None


def _wants_subplot(spec: BookSpec) -> bool:
    """A longer book has room for a subplot: 16 content pages or more, or a comic of about 30
    beats or more (the beats its outline is asked for)."""
    if spec.format.kind == "comic":
        return comic_beat_target(spec) >= SUBPLOT_COMIC_BEATS
    return spec.content_pages >= SUBPLOT_PAGES


def _example_beats(spec: BookSpec) -> tuple[str, str, str]:
    """Beat ids for the examples in the outline prompt (a turn, a setup, its payoff), taken from
    the early three quarters of the fewest beats the outline should have, so an id a model copies
    from the example is one its outline has."""
    fewest = _comic_beat_range(spec)[0] if spec.format.kind == "comic" else spec.content_pages
    last = max(2, fewest * 3 // 4)
    return f"b{max(2, last // 2)}", f"b{1 if last < 4 else 2}", f"b{last}"


def _outline_body(raw: object) -> dict:
    """The outline answer with only the fields an outline has; `premise_line` and `arc` as text,
    whatever shape a model gave them (a smaller model adds keys or gives a list as one string)."""
    body = {k: v for k, v in _obj(raw, "the answer").items() if k in Outline.model_fields}
    premise = body.get("premise_line")
    body["premise_line"] = premise.strip() if isinstance(premise, str) else ""
    arc = body.get("arc")
    arc = [arc] if isinstance(arc, str) else arc if isinstance(arc, list) else []
    body["arc"] = [x.strip() for x in arc if isinstance(x, str) and x.strip()]
    body["setups"] = body.get("setups") if isinstance(body.get("setups"), list) else []
    return body


def _talking_ids(spec: BookSpec) -> list[str]:
    """The declared characters who talk, in the book's order: all but the real animals."""
    return [c.id for c in spec.characters if not _real_animal(c)]


def _usable_voices(raw: object, character_ids: list[str]) -> dict[str, str]:
    """The voice notes of `character_ids` (the characters who talk), by id, in that order; a note
    for any other id, or that is not text, is dropped quietly (they only guide the writer)."""
    notes = raw if isinstance(raw, dict) else {}
    out = {}
    for char_id in character_ids:
        note = notes.get(char_id)
        if isinstance(note, str) and note.strip():
            out[char_id] = " ".join(note.split())
    return out


_TURN_ID = re.compile(r"\(\s*([a-z0-9][a-z0-9-]*)\s*\)")


def arc_turns(outline: Outline) -> dict[str, str]:
    """beat id -> what happens there, for each arc entry that names a beat of the outline in
    brackets ("Turn (b4): Ola falls" -> {"b4": "Ola falls"}), whatever its label says (a model
    may translate "Turn"); the first bracket that holds a beat id counts, and what happens is the
    text after it and its colon."""
    beat_ids = {b.id for b in outline.beats}
    out: dict[str, str] = {}
    for entry in outline.arc:
        match = next((m for m in _TURN_ID.finditer(entry) if m.group(1) in beat_ids), None)
        if match and match.group(1) not in out:
            what = entry[match.end() :].strip().lstrip(":").strip()
            out[match.group(1)] = what or entry
    return out


def _usable_setups(raw: list, beat_ids: list[str]) -> list[Setup]:
    """The setups that plant something at a beat of the outline and pay it off at a later one;
    the others are dropped quietly (they only guide the writer)."""
    order = {beat_id: i for i, beat_id in enumerate(beat_ids)}
    out = []
    for entry in raw:
        try:
            setup = Setup.model_validate(entry)
        except ValidationError:
            continue
        where, when = order.get(setup.setup_beat), order.get(setup.payoff_beat)
        if where is not None and when is not None and where < when and setup.what.strip():
            out.append(setup)
    return out


def _who_is_in_it(spec: BookSpec) -> str:
    """Who the story is about, for the outline: the declared characters, and others it brings in."""
    if not spec.characters:
        return (
            "No character is declared: invent the ones this story needs. Give each a name and a nature of "
            "their own, and keep them few: one or two main characters, and one to three others at most."
        )
    return (
        "The declared characters are the main characters of this story. It may bring in others when it needs "
        "them (a friend, a grandparent, a lost creature): give each a name, and keep them few."
    )


def generate_outline(spec: BookSpec, llm: TextBackend) -> Outline:
    """The story's shape and its beats: a title suggestion, a premise line, the arc, setups that
    pay off, ordered beats and continuity notes.

    The title is only a suggestion; the book's own title is never changed here.
    """
    system = _system(_author(spec, "planning"))
    turn, plant, payoff = _example_beats(spec)
    subplot = (
        ', then "Subplot: ..." (a second thread with its own small want, woven through the middle '
        "and tied up before the end)"
        if _wants_subplot(spec)
        else ""
    )
    labels = "Want, Obstacle, Stakes, Turn, Change" + (", Subplot" if subplot else "")
    talking = _talking_ids(spec)
    voices_row = voices_shape = ""
    if talking:
        voices_row = (
            "\n- `voices`: for each id below, a few words on how that character talks, not what they "
            "are: sentence length, favourite words or habits, what they avoid saying, how they react under "
            "stress. Each different."
        )
        voices_shape = ',\n "voices": {' + ", ".join(f'"{char_id}": "..."' for char_id in talking) + "}"
    prompt = f"""\
Plan the outline of this book.

{_book_block(spec)}

{_guide(spec)}

{_characters_block(spec)}

Give the story a real shape, written with respect for its readers and never naive:
- `premise_line`: one sentence: who wants what, what stands in their way, and what is at stake.
- `arc`: short entries in this order: "Want: ..." (what the main character wants), "Obstacle: ..." (what stands in the way), "Stakes: ..." (what is lost if they fail), 3 to 5 turning points as "Turn ({turn}): ..." (each with the id of the beat where it happens; one of them is a low point), "Change: ..." (how a character has changed by the end){subplot}.
- `setups`: 1 to 3 things planted early that pay off later, each {{"setup_beat": "{plant}", "payoff_beat": "{payoff}", "what": "..."}} (the ids of your own beats; the payoff comes after the setup).
- `beats`: write {_outline_size(spec)}. Each beat is one moment of the story, in order; together they carry the arc: the want and the stakes early, each turn at its beat, the setups planted and paid off, the change at the end.{voices_row}
{_who_is_in_it(spec)}
Honour "must include" and "avoid". Write the premise line, the arc, the setups and the beat summaries in the book's language. Keep the arc's labels ({labels}) in English, exactly as shown, whatever the book's language; write what follows each label in the book's language.
`continuity` lists facts that must stay the same across the book (places, objects, who owns what,
time of day, weather), in English. Name every character there who is not declared above: who they
are and what they look like, in a few words.

Answer with this JSON shape:
{{"title_suggestion": "...", "premise_line": "...", "arc": ["Want: ...", "Obstacle: ...", "Stakes: ...", "Turn ({turn}): ...", "Change: ..."],
 "setups": [{{"setup_beat": "{plant}", "payoff_beat": "{payoff}", "what": "..."}}]{voices_shape},
 "beats": [{{"id": "b1", "summary": "..."}}], "continuity": ["..."]}}
Beat ids are lowercase letters, digits and hyphens (b1, b2, ...) and unique."""

    def parse(data: object) -> Outline:
        body = _outline_body(data)
        setups = body.pop("setups")
        body["voices"] = _usable_voices(body.get("voices"), talking)
        outline = Outline.model_validate(body)
        if not outline.beats:
            raise ValueError("the outline needs at least one beat")
        _reject(_id_errors("outline beat", [b.id for b in outline.beats]))
        _reject([e for e in [_outline_count_error(spec, len(outline.beats))] if e])
        return outline.model_copy(update={"setups": _usable_setups(setups, [b.id for b in outline.beats])})

    return ask_json(llm, system, prompt, parse)


# ------------------------------------------------------------------------------ story


@dataclass
class StoryResult:
    """A story script, and who is in it that the book does not declare: `others`, their names by
    beat, and `speakers`, the name behind each undeclared speaker id of the lines. `story.cast`
    makes cards of those who matter.
    `unchecked_language_parts`: the parts the language pass had to keep as written (`check_language`)."""

    draft: StoryDraft
    others: dict[str, list[str]] = field(default_factory=dict)
    speakers: dict[str, str] = field(default_factory=dict)
    unchecked_language_parts: int = 0


# ---------------------------------------------------------------- length targets

CHUNK_BEATS = 4  # beats written in one request of a picture book
# and of one with more text on a page: a small model writes long pages short when it has several
TEXT_CHUNK_BEATS = {"short": CHUNK_BEATS, "medium": 2, "long": 1}
# and of a comic, whose beats carry more dialogue: in parts of two, Qwen3.5 hit the comic's word
# targets in 10 of 12 beats against 4 of 12, with fuller conversations (the follow-up experiments)
COMIC_CHUNK_BEATS = 2
TARGET_LOW, TARGET_HIGH = 0.6, 0.9  # a picture-book beat's range, as shares of the words its text box holds
# A comic beat's range, as shares of its panel's ceiling: every model in the story model spike
# wrote about 28 words a beat against 40-59, and those lines read well.
COMIC_TARGET_LOW, COMIC_TARGET_HIGH = 0.4, 0.8
YOUNGEST_SHARE = 0.6  # the youngest readers ("2-4") get this share of the picture-book range
SHORT_SHARE = 0.7  # a beat under this share of its low target is sent back
# A sentence, about, by language (the range is also given in sentences): Polish sentences are
# shorter in words than English ones; any other language takes the default.
SENTENCE_WORDS = {"en": 13, "pl": 9}
DEFAULT_SENTENCE_WORDS = 11
MIN_PAGE_WORDS = 15  # the least a picture-book page with a text box is asked for
# A line of dialogue on a picture-book page starts a new paragraph with the speaker's name: it
# costs about this many words of room. The range assumes a page may carry this many lines
# (a flat allowance: before the story is written nobody knows which pages are conversations);
# the check after writing counts the lines the beat really has.
LINE_BREAK_WORDS = 3
DIALOGUE_LINES = 4


def chunk_beats(spec: BookSpec) -> int:
    """How many beats one request writes."""
    return COMIC_CHUNK_BEATS if spec.format.kind == "comic" else TEXT_CHUNK_BEATS[spec.page_text]


def sentence_words(language: str) -> int:
    """The words of a sentence, about, in `language` (a code such as "pl" or "en-GB")."""
    return SENTENCE_WORDS.get(language_code(language), DEFAULT_SENTENCE_WORDS)


# The page a picture-book page of each text setting is written for; "short" takes the format's own.
TEXT_PAGE: dict[str, TemplateId] = {"medium": "half_image_text", "long": "small_image_text"}
TEXT_PAGE_FACTOR = 1.5  # a page without a picture is asked for this much more than one with


def _text_template(spec: BookSpec) -> str | None:
    """The picture-book template the targets are for: the one of the book's text setting
    (`TEXT_PAGE`), else the format's first one (the one the page planner is shown first, so the
    most used), else None."""
    if spec.page_text in TEXT_PAGE:
        return TEXT_PAGE[spec.page_text]
    templates = [t for t in spec.format.templates if not t.startswith("comic_") and t != TEXT_ONLY]
    return templates[0] if templates else None


def has_picture(spec: BookSpec, page_index: int, page: list[list[str]]) -> bool:
    """Whether a page of an automatic plan (0-based, with the beats its panels show) gets a
    picture: every page of a comic, every `pictures_every`-th page of a picture book from the
    first on, and any page without words."""
    if spec.format.kind == "comic" or not any(page):
        return True
    return page_index % spec.pictures_every == 0


AVERAGE_BUBBLE_WORDS = 15  # a comic beat is aimed at bubbles of this many English words on average


def _average_bubble_words(spec: BookSpec) -> int:
    """`AVERAGE_BUBBLE_WORDS` in the book's language: a bubble holds fewer of its longer words."""
    return round(AVERAGE_BUBBLE_WORDS * WORD_CHARS["en"] / word_chars(spec.language))


CAPTION_WORDS = 15  # a comic beat's short caption, in English words, on top of its full bubbles


def _caption_words(spec: BookSpec) -> int:
    """`CAPTION_WORDS` in the book's language, as `_average_bubble_words`."""
    return round(CAPTION_WORDS * WORD_CHARS["en"] / word_chars(spec.language))


@dataclass(frozen=True)
class ComicBudget:
    """What one comic beat may hold: its panel's bubbles, the most words one bubble holds (never
    over `MAX_BUBBLE_WORDS`), and the most words in all: its bubbles at `AVERAGE_BUBBLE_WORDS`
    each (fewer of a language with longer words), capped by what the panel holds."""

    template: str
    bubbles: int
    bubble_words: int
    ceiling: int


def comic_budget(spec: BookSpec, beats: int) -> ComicBudget | None:
    """The budget of a comic beat, for a story of `beats` beats: one beat per panel, on the pages
    `group_beats` makes of them. The smallest panel of those pages decides, so no beat is asked
    for more than its panel holds. None for a book that has no comic page to put them on."""
    if spec.format.kind != "comic":
        return None
    try:
        groups = group_beats(spec, [f"b{i}" for i in range(1, max(beats, 1) + 1)])
    except PlanningError:
        return None
    panels = []
    average = _average_bubble_words(spec)
    for template in sorted({f"comic_{len(page)}" for page in groups}):
        for index in range(int(template.split("_")[1])):
            bubbles, words = panel_bubble_budget(spec, template, index)
            ceiling = min(bubbles * average, page_word_capacity(spec, template, index))
            panels.append(ComicBudget(template, bubbles, words, ceiling))
    return min(panels, key=lambda p: (p.ceiling, p.bubbles))


def _limits(spec: BookSpec, outline: Outline) -> dict[str, tuple[int, int, int]]:
    """beat id -> (low, high, capacity) for the beats of `outline` (`_limits_for`)."""
    return _limits_for(spec, [b.id for b in outline.beats])


def _limits_for(spec: BookSpec, ids: list[str]) -> dict[str, tuple[int, int, int]]:
    """beat id -> (low, high, capacity) for a story of the beats `ids`, in order: the range a
    beat is asked for and the most it may hold.

    A picture-book beat has its page's text box, shared with the other beats `group_beats` puts
    on that page: the range is 60-90% of its share less the dialogue allowance, never under
    `MIN_PAGE_WORDS` on a page with a text box (but never more than the beat's share holds), and 0
    on a page without one; for the youngest readers it is `YOUNGEST_SHARE` of that. The text box is
    that of the book's text setting (`_text_template`); with "medium" and "long" a page may still
    grow into the roomiest one. A beat on a page without a picture (`has_picture`) is asked for
    `TEXT_PAGE_FACTOR` times as much, within 90% of its page. A comic beat has its panel's ceiling (`comic_budget`)
    and 40-80% of it, its high end never over what its bubbles hold when full plus a short caption
    (`CAPTION_WORDS`), its low end below its high one."""
    if spec.format.kind == "comic":
        budget = comic_budget(spec, len(ids))
        if budget is None:
            return {i: (0, 0, 0) for i in ids}
        ceiling = budget.ceiling
        # never more than its bubbles hold when full, and a short caption
        high = min(round(ceiling * COMIC_TARGET_HIGH), budget.bubbles * budget.bubble_words + _caption_words(spec))
        low = min(round(ceiling * COMIC_TARGET_LOW), max(high - 1, 0))  # below the high one
        return {i: (low, high, ceiling) for i in ids}
    template = _text_template(spec)
    page = page_word_capacity(spec, template) if template else 0
    if page == 0:
        return {i: (0, 0, 0) for i in ids}
    most_room = max(page, page_word_capacity(spec, "small_image_text")) if spec.page_text in TEXT_PAGE else page
    text_room = page_word_capacity(spec, TEXT_ONLY)
    sharing: dict[str, int] = {}
    alone: set[str] = set()  # the beats on pages without a picture
    try:
        for index, group in enumerate(group_beats(spec, ids)):
            sharing |= {i: len(panel) for panel in group for i in panel}
            if not has_picture(spec, index, group):
                alone |= {i for panel in group for i in panel}
    except PlanningError:  # a format the pages cannot be planned in: the average share
        pass
    average = max(1.0, len(ids) / max(spec.content_pages, 1))
    youngest = audience_band(spec) == "2-4"
    out = {}
    for i in ids:
        share = sharing.get(i, average)
        capacity = page / share
        room = max(0.0, capacity - DIALOGUE_LINES * LINE_BREAK_WORDS)
        most = math.floor(capacity)  # never more than its share of the page holds, `MIN_PAGE_WORDS` included
        high = min(max(MIN_PAGE_WORDS, round(room * TARGET_HIGH)), most)
        low = min(max(MIN_PAGE_WORDS, round(room * TARGET_LOW)), high)
        if youngest:
            low, high = round(low * YOUNGEST_SHARE), round(high * YOUNGEST_SHARE)
        capacity = most_room / share
        if i in alone:
            capacity = text_room / share
            high = min(round(high * TEXT_PAGE_FACTOR), round(capacity * TARGET_HIGH))
            low = min(round(low * TEXT_PAGE_FACTOR), high)
        out[i] = (low, high, round(capacity))
    return out


def word_targets(spec: BookSpec, outline: Outline) -> dict[str, tuple[int, int]]:
    """beat id -> (low, high): the words, narration and dialogue together, each beat is asked for."""
    return {beat_id: (low, high) for beat_id, (low, high, _cap) in _limits(spec, outline).items()}


def _words(beat: Beat) -> int:
    return len(beat.narration.split()) + sum(len(line.text.split()) for line in beat.lines)


# What a comic beat sent back for being short is asked to add, on top of the numbers: the numbers
# alone barely moved the second answers (the story model spike's rerun). Never more lines than its panel's bubbles (`comic_budget`)
COMIC_SHORT_ADDITIONS = "add 1–2 lines (at most {bubbles} in all), or make a reply longer"


def _room(spec: BookSpec, beat: Beat, capacity: int) -> int:
    """The words a beat may hold: its page's or panel's capacity, on a picture-book page less
    the room each of its lines takes."""
    return capacity if spec.format.kind == "comic" else capacity - LINE_BREAK_WORDS * len(beat.lines)


def _length_misses(spec: BookSpec, beats: list[Beat], limits: dict[str, tuple[int, int, int]]) -> list[str]:
    """The beats to send back: over what their page or panel holds (on a picture-book page, less the
    room each of its lines takes); and in a comic, those under `SHORT_SHARE` of their low target
    (a picture book's short pages are made longer one by one, `_lengthened`), and each line longer than `MAX_BUBBLE_WORDS`, the most any speech bubble holds."""
    budget = comic_budget(spec, len(limits))
    more = COMIC_SHORT_ADDITIONS.format(bubbles=budget.bubbles) if budget else ""
    misses = []
    for beat in beats:
        low, high, capacity = limits[beat.id]
        words = _words(beat)
        if budget is not None and low and words < low * SHORT_SHARE:
            misses.append(f"beat {beat.id} is {words} words; aim for {low}–{high}: {more}")
        elif capacity and words > _room(spec, beat, capacity):
            misses.append(f"beat {beat.id} is {words} words; aim for {low}–{high}")
        if budget is not None:
            for line in beat.lines:
                if (count := len(line.text.split())) > MAX_BUBBLE_WORDS:
                    misses.append(
                        f"beat {beat.id} has a line of {count} words, more than a speech bubble holds "
                        f"(at most {budget.bubble_words}): split it into shorter lines"
                    )
    return misses


# ------------------------------------------------------------------- story writing


# How a speech looks in a printed book, for the languages the app knows best.
_DIALOGUE = {
    "en": "“Come on,” said Max.",
    "pl": "— Chodź — powiedział Max.",
    "de": "„Komm“, sagte Max.",
    "es": "—Vamos —dijo Max.",
    "fr": "— Viens, dit Max.",
}


def _dialogue_example(spec: BookSpec) -> str:
    example = _DIALOGUE.get(language_code(spec.language))
    return f" (like this: {example})" if example else ""


def _format_note(spec: BookSpec, outline: Outline) -> str:
    if spec.format.kind != "comic":
        return (
            "This is a picture book, and `narration` is all the text of its page: real story prose, as it is "
            "printed in a published book and read aloud. Tell the scene as it unfolds: what the characters do, "
            "see, hear and feel, and what they say. Where they talk, write the conversation inside `narration`: "
            "a real exchange with questions, answers and reactions, each speech in a paragraph of its own, "
            f"punctuated as {_language_name(spec)} books punctuate dialogue{_dialogue_example(spec)}. "
            "Never write a speaker's name with a colon, as in a play. Start a new paragraph with a line break "
            "(\\n in the JSON)."
        )
    budget = comic_budget(spec, len(outline.beats))
    bubbles, words = (budget.bubbles, budget.bubble_words) if budget else (4, MAX_BUBBLE_WORDS)
    caption = (
        "This is a comic: the story is told mostly through what the characters say. `narration` is "
        "only a short caption, for a jump in time or place or a character's inner voice ('' when "
        "none is needed). "
    )
    if bubbles < 2:
        return caption + (
            "A panel holds one speech bubble: give each beat at most one line, the moment's most "
            f"telling words, in its speaker's own voice. A speech bubble holds at most {words} words."
        )
    many = f"usually 2 to {bubbles}; " if bubbles > 2 else ""
    return caption + (
        "When the moment is a conversation, write a conversation of several "
        f"`lines` ({many}a panel holds at most {bubbles} speech bubbles): "
        "turn-taking, questions and answers, short and long lines mixed, interruptions with \"—\", "
        f"reactions. A speech bubble holds at most {words} words: split a longer speech into "
        "several lines." + _fewest_lines(spec, bubbles)
    )


FEWEST_LINES = 3  # a comic beat where two who can speak meet asks for this many lines, at least


def _fewest_comic_lines(spec: BookSpec, bubbles: int) -> int | None:
    """The lines a comic beat where two characters who can speak meet is asked for, at least:
    `FEWEST_LINES`, never more than its panel's bubbles; None for a book with fewer than two
    characters who can speak (real animals cannot), or a panel of one bubble."""
    if len(_talking_ids(spec)) < 2 or bubbles < 2:
        return None
    return min(FEWEST_LINES, bubbles)


def _fewest_lines(spec: BookSpec, bubbles: int) -> str:
    """The comic rule for a beat where two characters who can speak meet (`_fewest_comic_lines`);
    nothing when it does not apply."""
    fewest = _fewest_comic_lines(spec, bubbles)
    if fewest is None:
        return ""
    return (
        f"\nWhen two or more characters who can speak are in a beat's cast, write at least {fewest} lines "
        "for that beat. Real animals cannot speak and do not count. A beat with one character in its cast "
        "may have fewer."
    )


def _shape_block(outline: Outline) -> str:
    """The outline's premise line, arc, setups and continuity; empty parts are left out."""
    rows = []
    if outline.premise_line:
        rows.append(f"Premise line: {outline.premise_line}")
    if outline.arc:
        rows.append("Arc:\n" + "\n".join(f"- {entry}" for entry in outline.arc))
    if outline.setups:
        rows.append(
            "Setups and payoffs:\n"
            + "\n".join(f"- planted at {s.setup_beat}, paid off at {s.payoff_beat}: {s.what}" for s in outline.setups)
        )
    if outline.continuity:
        rows.append("Continuity (keep these the same):\n" + "\n".join(f"- {fact}" for fact in outline.continuity))
    if not rows:
        return ""
    return "The story's shape:\n" + "\n".join(rows)


def _beat_text(beat: Beat) -> str:
    """A written beat in full, as the next request sees it."""
    rows = [f"Narration: {beat.narration}" if beat.narration else "Narration: (none)"]
    rows += [f"{line.speaker}: {line.text}" for line in beat.lines]
    return "\n".join(rows)


EXCERPT_WORDS = 25


def _excerpt(beat: Beat) -> str:
    """A taste of what a written beat says, so later parts keep its names, objects and promises:
    the first sentence of its narration, else its first line, cut to `EXCERPT_WORDS` words."""
    if beat.narration.strip():
        text = re.split(r"(?<=[.!?…])\s+", beat.narration.strip(), maxsplit=1)[0]
    elif beat.lines:
        text = f"{beat.lines[0].speaker}: {beat.lines[0].text.strip()}"
    else:
        return ""
    words = text.split()
    return " ".join(words[:EXCERPT_WORDS]) + (" …" if len(words) > EXCERPT_WORDS else "")


def _so_far_row(beat: Beat, summary: str, last: bool) -> str:
    """A written beat in "the story so far": its summary, and (except for the last beat, which is
    shown in full) how its text begins."""
    row = f"- {beat.id}: {summary}"
    excerpt = "" if last else _excerpt(beat)
    return f"{row}\n  Written: {excerpt}" if excerpt else row


def _count(low: int, high: int, unit: str) -> str:
    """"4–5 sentences", or "2 sentences" when both ends are the same."""
    return f"{low}–{high} {unit}" if low < high else f"{low} {unit}"


def _target(
    limits: dict[str, tuple[int, int, int]],
    beat_id: str,
    budget: ComicBudget | None,
    sentence_words: int = SENTENCE_WORDS["en"],
) -> str:
    """A beat's length as the writer is asked for it: "about 4–5 sentences (44–67 words)" for a
    picture-book page (`sentence_words` a sentence: `SENTENCE_WORDS` of the book's language),
    "1–4 lines, about 26–53 words in total" for a comic panel of `budget` (never more lines than
    its bubbles; the least a conversation has is the format note's rule, `_fewest_lines`), or
    "no text"."""
    low, high, capacity = limits[beat_id]
    if not capacity:
        return "no text"
    words = _count(low, high, "words")
    if budget is not None:
        most = max(budget.bubbles, 1)
        return f"{_count(1, most, 'lines' if most > 1 else 'line')}, about {words} in total"
    most = max(1, high // sentence_words)  # never more sentences than `high` words hold
    fewest = min(max(1, math.ceil(low / sentence_words)), most)
    return f"about {_count(fewest, most, 'sentences' if most > 1 else 'sentence')} ({words})"


# Each beat's outline summary is shown under this label: without it the writer copied the
# summaries into the narration (the story model spike); with it, half as often.
SCENE_LABEL = "What happens (do not copy these words; write the scene: what they see, do, say and feel)"
WORDLESS_LABEL = "What happens"  # a beat with no text is not asked to write the scene
NO_META_RULE = "Never mention beats, ids or the outline in the text."


def _chunk_prompt(
    spec: BookSpec,
    outline: Outline,
    chunk: list[str],
    part: int,
    parts: int,
    written: list[Beat],
    limits: dict[str, tuple[int, int, int]],
    others: dict[str, list[str]] | None = None,
) -> str:
    summaries = {b.id: b.summary for b in outline.beats}
    later = outline.beats[len(written) + len(chunk) :]
    comic = spec.format.kind == "comic"
    so_far = ""
    if written:
        so_far = (
            "The story so far, in short (what each beat was about, and how its text begins):\n"
            + "\n".join(_so_far_row(b, summaries.get(b.id, ""), b is written[-1]) for b in written)
            + f"\n\nThe last beat written ({written[-1].id}), in full:\n{_beat_text(written[-1])}"
        )
    to_come = ""
    if later:
        to_come = "Still to come after this part:\n" + "\n".join(f"- {b.id}: {b.summary}" for b in later)
    budget = comic_budget(spec, len(outline.beats)) if comic else None
    turns = arc_turns(outline)
    per_sentence = sentence_words(spec.language)
    now = "\n".join(
        f"- {beat_id}, {_target(limits, beat_id, budget, per_sentence)}.\n"
        f"  {SCENE_LABEL if limits[beat_id][2] else WORDLESS_LABEL}: {summaries[beat_id]}"
        + (f" (a turning point: {turns[beat_id]})" if beat_id in turns else "")
        for beat_id in chunk
    )
    animals = _animal_rule(spec)
    declared = bool(spec.places)
    places_line = (
        "\n- `places`: the declared places and things visible in the picture, by id (`[]` if none); "
        "use only the ids listed above, never invent one"
        if declared
        else ""
    )
    places_shape = ', "places": ["..."]' if declared else ""
    if part == 1:
        start = "This part opens the story."
    else:
        start = f"Pick up exactly where {written[-1].id} left off."
    narration = "the narrator's text in the book's language ('' if none)"
    lines = lines_shape = speaker_rule = ""
    if comic:
        lines = (
            '\n- `lines`: spoken dialogue, each {"speaker": <the declared id, or anyone else\'s name>, '
            '"text": <in the book\'s language>}'
        )
        lines_shape = ', "lines": [{"speaker": "...", "text": "..."}]'
        speaker_rule = (
            "\nA line's speaker must be in the beat's `cast` or `others`. A voice from outside the scene (a phone, "
            "a shout from another room) is narration, not a line."
        )
    else:
        narration = "the whole text of the page in the book's language, dialogue included"
    return f"""\
Write part {part} of {parts} of the story script for this book: the beats under "Write these beats now".

{_with(_book_block(spec), _guide(spec), _characters_block(spec, voices=outline.voices), _places_block(spec))}

{_with(_shape_block(outline), so_far, _met_so_far(others), to_come)}

Write these beats now, each with its length{' (narration and dialogue together)' if comic else ''}:
{now}

{start} {_format_note(spec, outline)}
{_natural_language(spec)}
{NO_META_RULE}
When a character speaks, they sound like their `voice` line above: their own voice, the way real people talk. Show feelings through what the characters do and say.{animals}
{_others_rule(spec)}
For each beat give:
- `narration`: {narration}{lines}
- `action`: what is visibly happening, in English
- `location`: where it happens, in English
- `time`: day, night, dusk or dawn
- `cast`: the declared characters visible in the picture, each {{"character_id": <declared id>, "outfit": <that character's outfit id>}}
- `others`: the names of any other people, animals or creatures in the scene, as the narration calls them, each always spelled the same ([] if none){places_line}{speaker_rule}

Answer with this JSON shape, with exactly the beats {json.dumps(chunk)} in this order:
{{"beats": [{{"id": "{chunk[0]}", "narration": "..."{lines_shape},
 "action": "...", "location": "...", "time": "day", "cast": [{{"character_id": "...", "outfit": "..."}}], "others": ["..."]{places_shape}}}]}}"""


def _animal_rule(spec: BookSpec) -> str:
    """What a real animal may say, when the book has one."""
    real = [c.name for c in spec.characters if _real_animal(c)]
    if not real:
        return ""
    if spec.format.kind == "comic":
        return (
            "\nReal animals have no spoken words: a real animal's `lines`, if any, are only its own sounds, "
            "written as the book's language writes them; it shows what it feels through its body. "
            "Storybook animals may talk."
        )
    names = " and ".join(real)
    return (
        f"\n{names} cannot talk: a real animal says no words in this book, so no speech is ever {names}'s, and nobody "
        f'writes that {names} "said", "asked" or "added" something. Real animals make only their own sounds, written '
        "as the book's language writes them, and answer with what they do: a wagging tail, a tug at a sleeve. "
        "Storybook animals may talk."
    )


def _others_rule(spec: BookSpec) -> str:
    """Who else may be in the story."""
    if not spec.characters:
        return "The characters are those of the outline. Keep each one's name, nature and looks the same throughout."
    return (
        "Others from the outline (a friend, a grandparent, a creature) may act and talk too. Keep each one's name, "
        "nature and looks the same throughout, and bring in nobody the outline does not need."
    )


def _met_so_far(others: dict[str, list[str]] | None) -> str:
    """The characters who are not declared, with the beats they were in."""
    met: dict[str, list[str]] = {}
    for beat_id, names in (others or {}).items():
        for name in names:
            met.setdefault(name, []).append(beat_id)
    if not met:
        return ""
    return "Others met so far (keep their names): " + "; ".join(f"{name} ({', '.join(ids)})" for name, ids in met.items())


def _length_feedback(prompt: str, misses: list[str], beats: list[Beat]) -> str:
    """The chunk's prompt again, with what was too short or too long and the answer it was in."""
    answer = json.dumps(
        {"beats": [b.model_dump(mode="json", include={"id", "narration", "lines"}) for b in beats]},
        ensure_ascii=False,
    )
    return (
        f"{prompt}\n\nYour previous answer had beats of the wrong length: {'; '.join(misses)}.\n"
        f"Its text was: {answer}\n"
        "Write these beats again at the length asked, keeping what happens (a short beat gets more "
        "detail, dialogue and feeling; a long one is tightened). Answer with the complete JSON, and nothing else."
    )


def _part_name(part: int, parts: int, chunk: list[str]) -> str:
    """A part of the story by its number and its beats: "part 3 of 4 (b9–b12)"."""
    beats = chunk[0] if len(chunk) == 1 else f"{chunk[0]}–{chunk[-1]}"
    return f"part {part} of {parts} ({beats})"


LENGTHEN_BELOW = 0.9  # a picture-book page under this share of its low target is made longer
LENGTHEN_TRIES = 2  # requests that ask for a longer page, each from the longest one so far


def _longer_prompt(spec: BookSpec, outline: Outline, beats: list[Beat], at: int, low: int, high: int) -> str:
    """Ask for one page of a picture book again, longer, with the pages around it."""
    beat = beats[at]
    summaries = {b.id: b.summary for b in outline.beats}
    ids = [b.id for b in outline.beats]
    after = ids[ids.index(beat.id) + 1 :][:1]
    before = f"The page before it ends like this:\n{beats[at - 1].narration.strip()[-400:]}" if at else ""
    then = f"The page after it will tell this (leave it for that page): {summaries[after[0]]}" if after else ""
    missing = max(1, round((low - _words(beat)) / sentence_words(spec.language)))
    return f"""\
Make one page of this picture book longer.

{_with(_book_block(spec), _characters_block(spec, voices=outline.voices))}

{_with(f"What happens on the page: {summaries.get(beat.id, '')}", before, then)}

The page as it is, {_words(beat)} words:
{beat.narration}

It must have {low} to {high} words, so it needs at least {_plural(missing, 'more sentence')}. Write the whole page again: keep what \
happens and what is good in it, and tell the same scene more fully. Let the characters talk more, answer and react; \
show small actions, what they see, hear, smell and feel, what makes this moment funny, tense or tender. Add no new \
event, no moral and no summary, and never say the same thing twice.
{_natural_language(spec)}{_animal_rule(spec)}
Keep dialogue inside the text, each speech in a paragraph of its own (\\n in the JSON){_dialogue_example(spec)}.

Answer with this JSON shape and nothing else:
{{"narration": "..."}}"""


def _lengthened(
    spec: BookSpec,
    outline: Outline,
    beats: list[Beat],
    at: int,
    limits: dict[str, tuple[int, int, int]],
    llm: TextBackend,
) -> Beat:
    """The page `beats[at]` of a picture book, made longer when it is shorter than it was asked to
    be: at most `LENGTHEN_TRIES` requests, each from the longest page so far. An answer that is
    not longer, does not fit its page or fails the content checks is not used, and a request
    that fails ends the trying: the page it has is always good enough to keep."""
    beat = beats[at]
    low, high, capacity = limits[beat.id]
    system = _system(_author(spec, "writing"))
    ids = [b.id for b in outline.beats]
    for _ in range(LENGTHEN_TRIES):
        if not low or _words(beat) >= low * LENGTHEN_BELOW:
            break
        current = beat

        def parse(data: object) -> Beat:
            text = _obj(data, "the answer").get("narration")
            if not isinstance(text, str):
                raise ValueError("`narration` must be the text of the page")
            longer = current.model_copy(update={"narration": _prose(text)})
            if _words(longer) <= _words(current):
                raise ValueError(f"the page is {_words(longer)} words, not longer than it was; write {low} to {high} words")
            if _words(longer) > _room(spec, longer, capacity):
                raise ValueError(f"the page is {_words(longer)} words, more than it holds; write {low} to {high} words")
            _reject(_content_problems(spec, [longer], ids))
            return longer

        try:
            beat = ask_json(llm, system, _longer_prompt(spec, outline, [*beats[:at], beat], at, low, high), parse, attempts=2)
        except (PlanningError, TextError) as exc:
            log.info("The page of %s stays at %d words: %s", beat.id, _words(beat), exc)
            break
    return beat


@dataclass
class _WrittenPart:
    """The beats of one answer, and the undeclared characters in them (as in `StoryResult`)."""

    beats: list[Beat]
    others: dict[str, list[str]]
    speakers: dict[str, str]


def write_story_with_others(
    spec: BookSpec,
    outline: Outline,
    llm: TextBackend,
    progress: Callable[[int, int], None] | None = None,
) -> StoryResult:
    """The story script, written `chunk_beats` beats at a time, in order, and who else is in it.

    Each request carries the book, its genre and audience guide, the characters and how they
    talk, the outline's shape, the story so far in short and the last written beat in full. A
    chunk that breaks a rule (ids, cast, speakers in the picture, places, a mention of a beat or
    its id, dialogue outside a picture book's prose, a narrator with lines, an English animal
    sound in a book not in English: `_content_problems`) is re-asked by `ask_json`, alone; a last
    try whose only faults are those of the content checks is kept, without the lines of a
    narrator. Characters the book does not declare may act and speak: they are named in the
    result, and `story.cast` decides who of them becomes a character of the book.

    A chunk whose beats miss their length (`_length_misses`) is sent back once with what was
    wrong; its second answer is kept whatever its length, and if that request fails the first
    answer is kept. Then each page of a picture book that is still short is made longer on its own
    (`_lengthened`): the length never blocks the story. A chunk with no usable answer fails the
    story, naming the part and its beats ("Part 3 of 4 (b9–b12): ..."). `progress(part, parts)`
    is called before each chunk."""
    system = _system(_author(spec, "writing"))
    ids = [b.id for b in outline.beats]
    size = chunk_beats(spec)
    chunks = [ids[i : i + size] for i in range(0, len(ids), size)]
    limits = _limits(spec, outline)
    written: list[Beat] = []
    others: dict[str, list[str]] = {}
    speakers: dict[str, str] = {}

    def parse_for(wanted: list[str], last_try: bool = False) -> Callable[[object], _WrittenPart]:
        def parse(data: object) -> _WrittenPart:
            body = _obj(data, "the answer")
            part = _WrittenPart([], {}, {})
            for raw in _list(body.get("beats"), "beats"):
                beat, names, spoken = _story_beat(spec, raw)
                part.beats.append(beat)
                part.speakers |= spoken
                if names:
                    part.others[beat.id] = names
            got = [b.id for b in part.beats]
            if got != wanted:
                raise ValueError(f"the beats must have exactly the ids {wanted} in this order, got {got}")
            if last_try:
                part.beats = [_without_narrators(b) for b in part.beats]
                part.speakers = {k: v for k, v in part.speakers.items() if not _nobody(v)}
            errors = [
                problem
                for b in part.beats
                for problem in subject_problems(spec, f"beat {b.id}", cast=b.cast, places=b.places)
            ]
            errors += _speakers_outside_the_cast(spec, part.beats)
            if not last_try:
                errors += _narrators(part.beats, part.speakers) + _content_problems(spec, part.beats, ids)
                errors += _dialogue_outside_prose(spec, part.beats)
            _reject(errors)
            return part

        return parse

    for number, chunk in enumerate(chunks, start=1):
        if progress is not None:
            progress(number, len(chunks))
        prompt = _chunk_prompt(spec, outline, chunk, number, len(chunks), written, limits, others)
        part = _asking_for(
            _part_name(number, len(chunks), chunk),
            lambda: ask_json(llm, system, prompt, parse_for(chunk), rescue=parse_for(chunk, last_try=True)),
        )
        misses = _length_misses(spec, part.beats, limits)
        if misses:
            if progress is not None:
                progress(number, len(chunks))  # a checkpoint too: a stopped run asks nothing more
            try:
                part = ask_json(llm, system, _length_feedback(prompt, misses, part.beats), parse_for(chunk), attempts=2)
            except (PlanningError, TextError):
                pass  # the first answer is valid: keep it
        written += part.beats
        others |= part.others
        speakers |= part.speakers
        if spec.format.kind != "comic":
            for at in range(len(written) - len(part.beats), len(written)):
                written[at] = _lengthened(spec, outline, written, at, limits, llm)
    return StoryResult(draft=StoryDraft(outline=outline, beats=written), others=others, speakers=speakers)


def _character_names(spec: BookSpec) -> dict[str, str]:
    """A declared character's id, by its id or its name in any case ("max", "Max", "MAX")."""
    names = {c.name.strip().casefold(): c.id for c in spec.characters if c.name.strip()}
    return names | {c.id.casefold(): c.id for c in spec.characters}


def _by_id(names: dict[str, str], value: object) -> object:
    """`value` as a declared character's id when it names one (`_character_names`), else as it is."""
    return names.get(value.strip().casefold(), value) if isinstance(value, str) else value


def _prose(text: str) -> str:
    """A narration as it is kept: each paragraph on a line of its own, without blank lines."""
    return "\n".join(row for line in text.replace("\r", "").split("\n") if (row := " ".join(line.split())))


def _story_beat(spec: BookSpec, raw: object) -> tuple[Beat, list[str], dict[str, str]]:
    """A beat as the writer gave it, the names of the undeclared characters in it, and the name of
    each undeclared speaker by the id its lines have. A character may be named where its id belongs;
    an undeclared one in `cast` is one of the others; a line without words is dropped."""
    entry = dict(_obj(raw, "a beat"))
    where = f"beat {entry.get('id')}"
    names = _character_names(spec)
    known = set(names.values())
    others: dict[str, str] = {}  # by id, so that "Mr. Harlow" and `mr-harlow` are one

    def other(name: object) -> str | None:
        """Note an undeclared character by name; its id, or None for what is no name."""
        char_id = _as_id(name) if isinstance(name, str) else ""
        if not char_id:
            return None
        shown = name.strip()  # type: ignore[union-attr]
        if shown == char_id:  # an id made of the name: `grandma-rose` -> "Grandma Rose"
            shown = " ".join(w.capitalize() for w in shown.split("-"))
        others.setdefault(char_id, shown)
        return char_id

    cast = []
    for m in _list(entry.get("cast") or [], f"{where}.cast"):
        char_id = _by_id(names, m.get("character_id") if isinstance(m, dict) else m)
        if char_id in known:
            cast.append({**m, "character_id": char_id} if isinstance(m, dict) else char_id)
        else:
            other(char_id)
    for name in _list(entry.get("others") or [], f"{where}.others"):
        name = name.get("name") if isinstance(name, dict) else name
        if isinstance(name, str) and _by_id(names, name) not in known:
            other(name)
    speakers: dict[str, str] = {}
    lines = []
    for raw_line in _list(entry.get("lines") or [], f"{where}.lines"):
        line = _obj(raw_line, f"{where}: a line")
        text, speaker = line.get("text"), _by_id(names, line.get("speaker"))
        if not isinstance(text, str) or not text.strip():
            continue
        if speaker not in known:
            name = speaker
            speaker = other(speaker)
            if speaker is None:
                raise ValueError(f"{where}: a line needs its `speaker`")
            if speaker in {p.id for p in spec.places}:  # an id of its own: the place keeps its own
                speaker = f"{speaker[:60]}-who"
            speakers[speaker] = others[_as_id(str(name))]
        lines.append(Line(speaker=speaker, text=text.strip()))
    entry["cast"] = _cast(spec, cast, where)
    entry["lines"] = lines
    if isinstance(entry.get("narration"), str):
        entry["narration"] = _prose(entry["narration"])
    if "places" in entry:
        entry["places"] = _place_ids(entry["places"], where)
    entry = {k: v for k, v in entry.items() if k in Beat.model_fields}
    beat = Beat.model_validate(entry)
    if not beat.action.strip():
        raise ValueError(f"beat {beat.id} needs an `action` in English")
    return beat, [name for name in others.values() if not _nobody(name)], speakers


def _as_id(name: str) -> str:
    """A name as a character id: "Mr. Harlow" -> "mr-harlow", "Żółw" -> "zolw"; "" when nothing is left."""
    plain = unicodedata.normalize("NFKD", name.replace("ł", "l").replace("Ł", "L"))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:64].strip("-")


# Speakers who are no character: a narrator, or everyone at once ("Narrator/Narrador", "Wszyscy").
_NOT_CHARACTERS = frozenset(
    "narrator narrators narration narrador narradora narrateur narratrice erzähler erzählerin "
    "narratore all everyone everybody both together chorus crowd wszyscy razem chór tłum todos "
    "todas tous toutes alle tutti".split()
)
_NOT_CHARACTER_IDS = frozenset(_as_id(name) for name in _NOT_CHARACTERS)


def _nobody(name: str) -> bool:
    """True for a name that is no character (`_NOT_CHARACTERS`), as a name or as an id."""
    words = re.findall(r"\w+", name.casefold())
    return bool(words) and all(w in _NOT_CHARACTERS or w in _NOT_CHARACTER_IDS for w in words)


def _narrators(beats: list[Beat], speakers: dict[str, str]) -> list[str]:
    """The lines given to a narrator or to everyone at once."""
    return [
        f"beat {beat.id}: {speakers[line.speaker]} is no character; put what is said in the narration, "
        "or give the line to one character"
        for beat in beats
        for line in beat.lines
        if line.speaker in speakers and _nobody(speakers[line.speaker])
    ]


def _without_narrators(beat: Beat) -> Beat:
    return beat.model_copy(update={"lines": [x for x in beat.lines if not _nobody(x.speaker)]})


def _dialogue_outside_prose(spec: BookSpec, beats: list[Beat]) -> list[str]:
    """A picture-book page whose dialogue is in `lines`: its text is prose, dialogue included."""
    if spec.format.kind == "comic":
        return []
    return [
        f"beat {beat.id}: write the dialogue inside `narration`, as a printed story does, and leave `lines` out"
        for beat in beats
        if beat.lines
    ]


def _speakers_outside_the_cast(spec: BookSpec, beats: list[Beat]) -> list[str]:
    """A line spoken by a declared character who is not in its beat's cast: someone talking who
    is not in the picture. Checked only when the story is written, so stories (and plans) made
    before this rule stay valid; an undeclared speaker is `story_problems`' business."""
    declared = {c.id for c in spec.characters}
    errors = []
    for beat in beats:
        cast = {m.character_id for m in beat.cast}
        for speaker in dict.fromkeys(line.speaker for line in beat.lines):
            if speaker in declared and speaker not in cast:
                errors.append(
                    f"beat {beat.id}: {speaker} speaks but is not in the beat's cast; add {speaker} to `cast`, "
                    "or tell what they say in the narration"
                )
    return errors


def write_story(spec: BookSpec, outline: Outline, llm: TextBackend) -> StoryDraft:
    """The story script: one beat per outline beat (`write_story_with_others`)."""
    return write_story_with_others(spec, outline, llm).draft


# ----------------------------------------------------------------- the text checks in code

# A planning word in the story text (the story model spike: "w beatcie b3"): "beat" in any form
# next to a beat number, in any language ("beat b3", "beatcie b3", "Beat 4"), and in a book not in
# English the forms of the loan word on their own ("beat", "beatcie"). English "beat" is a word.
_BEAT_NEAR_ID = re.compile(r"\bbeat\w*\s+b?\d+\b", re.IGNORECASE)
_BEAT_LOAN = re.compile(r"\b(?:beat|beatu|beatcie|beatem|beaty|beatach|beatów|beats)\b", re.IGNORECASE)
# English animal sounds, which a real animal in a book in another language must not make.
_ENGLISH_SOUNDS = re.compile(r"\b(?:woof|bark|growl|grumble|meow|purr|whine)\w*", re.IGNORECASE)
# In prose nobody can tell whose sound it is, so only those that are no word of another language.
_ENGLISH_SOUNDS_IN_PROSE = re.compile(r"\b(?:woof|meow)\w*", re.IGNORECASE)


def _texts(beat: Beat) -> list[str]:
    return [beat.narration, *(line.text for line in beat.lines)]


def _quoted(words: list[str]) -> str:
    return ", ".join(f'"{w}"' for w in dict.fromkeys(words))


def _name_starts(spec: BookSpec) -> tuple[str, ...]:
    """How the declared characters', places' and things' names and ids begin, in lower case: a
    word that starts so is a name, never a planning word ("Beata", "Beatki"). A name of four
    letters or more counts without its last letter, so its other forms count too ("Beaty")."""
    starts = set()
    for subject in [*spec.characters, *spec.places]:
        for name in [subject.id, subject.name, *subject.name.split()]:
            name = name.strip().casefold()
            if len(name) >= 2:
                starts.add(name[:-1] if len(name) >= 4 else name)
    return tuple(sorted(starts))


def _meta_mentions(spec: BookSpec, beats: list[Beat], beat_ids: list[str]) -> list[str]:
    """A beat whose narration or lines mention a beat of the story: one of its ids that names a
    beat by number (`beat_ids`, as written: "b3"), a beat word next to a number, or (in a book not
    in English) the loan word. A word that starts like a declared name is never one (`_name_starts`)."""
    numbered = sorted((i for i in beat_ids if any(ch.isdigit() for ch in i)), key=len, reverse=True)
    patterns = [_BEAT_NEAR_ID]
    if numbered:
        patterns.append(re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, numbered)) + r")(?![\w-])"))
    if checks_language(spec):
        patterns.append(_BEAT_LOAN)
    names = _name_starts(spec)
    errors = []
    for beat in beats:
        found = [
            m.group()
            for text in _texts(beat)
            for pattern in patterns
            for m in pattern.finditer(text)
            if not m.group().casefold().startswith(names)
        ]
        if found:
            errors.append(f"beat {beat.id}: the text mentions {_quoted(found)}. {NO_META_RULE}")
    return errors


def _content_problems(spec: BookSpec, beats: list[Beat], beat_ids: list[str]) -> list[str]:
    """What the code checks find in the text: mentions of beats (`_meta_mentions`) and English
    animal sounds (`_english_sounds`). A part sent back for them is kept as it is on its last try."""
    return _meta_mentions(spec, beats, beat_ids) + _english_sounds(spec, beats)


def checks_language(spec: BookSpec) -> bool:
    """Whether the book's text gets the language pass and the English-sound check: any book not in English."""
    return language_code(spec.language) != "en"


def _english_sounds(spec: BookSpec, beats: list[Beat]) -> list[str]:
    """In a book not in English, a real animal's line that holds an English sound ("woof"), or a
    narration with one in a book that has a real animal."""
    if not checks_language(spec):
        return []
    animals = {c.id for c in spec.characters if _real_animal(c)}
    errors = []
    for beat in beats:
        told = [m.group() for m in _ENGLISH_SOUNDS_IN_PROSE.finditer(beat.narration)] if animals else []
        if told:
            errors.append(
                f"beat {beat.id}: {_quoted(told)} is English: write an animal's sounds as {_language_name(spec)} writes them"
            )
        for line in beat.lines:
            found = [m.group() for m in _ENGLISH_SOUNDS.finditer(line.text)] if line.speaker in animals else []
            if found:
                errors.append(
                    f"beat {beat.id}: {line.speaker} is a real animal, and {_quoted(found)} is English: "
                    f"write its sounds as {_language_name(spec)} writes them"
                )
    return errors


# ----------------------------------------------------------------- the language pass

LANGUAGE_CHUNK_BEATS = 4  # beats the language pass rereads in one request
LANGUAGE_TEXT_CHUNK_BEATS = 2  # and of a book with more text on its pages
LANGUAGE_LENGTH_SHARE = 0.15  # a part's words may change this much, at most
LANGUAGE_BEAT_SHARE = 0.2  # and each beat's, so that no beat grows past its page or panel
LANGUAGE_BEAT_WORDS = 2  # though a tiny beat may always change by this many words


def _cast_list(spec: BookSpec) -> str:
    """Who is in the book, for the editor: names, what they are, and how a real animal sounds."""
    rows = []
    for c in spec.characters:
        parts = [f"- `{c.id}`: {c.name}, {c.kind}"]
        if c.description:
            parts.append(c.description)
        if _real_animal(c):
            parts.append(_animal_sounds(c))
        rows.append("; ".join(parts))
    return "Characters:\n" + "\n".join(rows) if rows else ""


def _language_prompt(spec: BookSpec, chunk: list[Beat], part: int, parts: int) -> str:
    language = _language_name(spec)
    name = language.split(" (")[0]
    kind = "comic" if spec.format.kind == "comic" else "picture book"
    animals = (
        f"\n- a real animal's lines as its own sounds only, written as {name} writes them: never words, "
        "and never English sounds such as \"woof\" or \"meow\";"
        if any(_real_animal(c) for c in spec.characters)
        else ""
    )
    shown = {"beats": [b.model_dump(mode="json", include={"id", "narration", "lines"}) for b in chunk]}
    return f"""\
Check the language of part {part} of {parts} of this book's story: {len(chunk)} beats of a {kind} in {language}, \
written for {audience(spec).readers}, as JSON.

{_cast_list(spec)}

Fix the {name} in each beat's `narration` and in every line's `text`: grammar, spelling, case and \
gender agreement, words that do not exist in {name}, calques from English, and unnatural or nonsensical \
phrasing. Write natural, idiomatic {name}, as a good native author would.
{NO_META_RULE} Remove any such mention.

Keep:
- the meaning, what happens, the names and the speakers;
- the same beats, with the same number of lines in each beat, in the same order, with the same speakers;
- the paragraphs: each stays a paragraph of its own (\\n in the JSON), and dialogue keeps its form;
- about the same length: within 15% of the words;{animals}
- the tone: do not add morals, lessons or explanations of feelings.
A beat that needs no change is given back as it is.

Answer with this JSON shape and nothing else:
{{"beats": [{{"id": "...", "narration": "...", "lines": [{{"speaker": "...", "text": "..."}}]}}]}}

The beats:
{json.dumps(shown, ensure_ascii=False, indent=1)}"""


def _fixed_part(
    spec: BookSpec, chunk: list[Beat], limits: dict[str, tuple[int, int, int]], beat_ids: list[str]
) -> Callable[[object], list[Beat]]:
    """Parses the language pass's answer for `chunk`: the same beats with their text fixed. It is
    refused unless it has the same ids and the same speakers in each beat (so the same number of
    lines), and each beat keeps its text where it had some, stays within
    `LANGUAGE_BEAT_SHARE` of its words (or `LANGUAGE_BEAT_WORDS`, for a tiny beat) and within
    what its page or panel holds (`limits`; never less than it had), the part stays within
    `LANGUAGE_LENGTH_SHARE` of its words, and the text passes the content checks."""
    wanted = [b.id for b in chunk]
    names = _character_names(spec)

    def parse(data: object) -> list[Beat]:
        raw = _list(_obj(data, "the answer").get("beats"), "beats")
        got = [b.get("id") if isinstance(b, dict) else None for b in raw]
        if got != wanted:
            raise ValueError(f"the beats must have exactly the ids {wanted} in this order, got {got}")
        fixed, errors = [], []
        for old, new in zip(chunk, raw):
            narration = new.get("narration") or ""
            lines = _list(new.get("lines") or [], f"beat {old.id}.lines")
            speakers = [_by_id(names, x.get("speaker")) if isinstance(x, dict) else None for x in lines]
            keep = [x.speaker for x in old.lines]
            if speakers != keep:
                raise ValueError(f"beat {old.id}: keep its {len(keep)} lines with the speakers {keep} in this order")
            texts = [x.get("text") for x in lines]
            if not isinstance(narration, str) or not all(isinstance(t, str) for t in texts):
                raise ValueError(f"beat {old.id}: `narration` and every line's `text` are text")
            beat = old.model_copy(
                update={
                    "narration": _prose(narration),
                    "lines": [x.model_copy(update={"text": t.strip()}) for x, t in zip(old.lines, texts)],
                }
            )
            fixed.append(beat)
            emptied = [a for a, b in zip(_texts(old), _texts(beat)) if a.strip() and not b]
            if emptied:
                errors.append(f"beat {old.id}: keep its narration and every line: none may be empty")
            rows = len(old.narration.splitlines())
            if rows > 2 and len(beat.narration.splitlines()) < rows / 2:
                errors.append(f"beat {old.id}: keep its {rows} paragraphs, each starting with a line break")
            before, after = _words(old), _words(beat)
            if abs(after - before) > max(LANGUAGE_BEAT_SHARE * before, LANGUAGE_BEAT_WORDS):
                errors.append(f"beat {old.id} is {after} words; keep it within 20% of its {before} words")
            capacity = limits.get(old.id, (0, 0, 0))[2]
            room = _room(spec, beat, capacity)
            if capacity and after > max(room, before):
                where = "panel" if spec.format.kind == "comic" else "page"
                errors.append(f"beat {old.id} is {after} words, more than its {where} holds ({room})")
        _reject(errors)
        before, after = sum(_words(b) for b in chunk), sum(_words(b) for b in fixed)
        if abs(after - before) > LANGUAGE_LENGTH_SHARE * before:
            raise ValueError(f"the text is {after} words; keep it within 15% of its {before} words")
        _reject(_content_problems(spec, fixed, beat_ids))
        return fixed

    return parse


@dataclass
class CheckedText:
    """The story's beats after the language pass, and how many parts kept their text unchecked
    (the request failed, or no answer was usable)."""

    beats: list[Beat]
    unchecked: int = 0


def check_language(
    spec: BookSpec,
    beats: list[Beat],
    llm: TextBackend,
    progress: Callable[[int, int], None] | None = None,
) -> CheckedText:
    """The story's text with its language fixed by the story model, for a book not in English
    (`checks_language`); an English book's beats are returned as they are, with no request.

    The beats are reread `LANGUAGE_CHUNK_BEATS` at a time. Only their narration and lines change,
    and a part is kept only when its answer passes `_fixed_part` (the ids, speakers and lines of
    each beat, each beat's length and room, the part's length, the content checks). Else, and
    when the request fails (after `ask_json`'s own tries), the part stays as it was written: this
    pass never fails the story. Such a part is logged and counted (`CheckedText.unchecked`). A part
    with no words is not sent. `progress(part, parts)` is called before each part, so a stopped
    run asks nothing more."""
    if not checks_language(spec):
        return CheckedText(beats)
    system = (
        f"You are a careful native {_language_name(spec).split(' (')[0]} editor, working in a book-making app "
        "that produces illustrated books. Answer with one JSON object and nothing else."
    )
    ids = [b.id for b in beats]
    limits = _limits_for(spec, ids)
    size = LANGUAGE_TEXT_CHUNK_BEATS if spec.format.kind != "comic" and spec.page_text in TEXT_PAGE else LANGUAGE_CHUNK_BEATS
    chunks = [beats[i : i + size] for i in range(0, len(beats), size)]
    out: list[Beat] = []
    unchecked = 0
    for part, chunk in enumerate(chunks, start=1):
        if progress is not None:
            progress(part, len(chunks))
        if not sum(_words(b) for b in chunk):
            out += chunk
            continue
        prompt = _language_prompt(spec, chunk, part, len(chunks))
        try:
            out += ask_json(llm, system, prompt, _fixed_part(spec, chunk, limits, ids))
        except (PlanningError, TextError) as exc:
            log.warning("The language check of part %d of %d kept as written: %s", part, len(chunks), exc)
            unchecked += 1
            out += chunk  # the part as it was written
    return CheckedText(out, unchecked)


# ------------------------------------------------------------------------------ pages

# Template geometry, as fractions of the page, used only to give each picture a sensible shape.
# The renderer decides the real layout; the aspect ratio guides the image provider.
_TEMPLATE_HELP = {
    "image_above_text": "one picture above the text",
    "image_beside_text": "one picture beside the text",
    "full_page_caption": "one picture filling the page with a caption over it",
    "spread": "one picture across two facing pages (counts as 2 content pages)",
    "half_image_text": "one picture on the top half, a paragraph or two below",
    "small_image_text": "one wide, low picture on top, a longer text below",
    "comic_1": "a comic page with 1 panel",
    "comic_2": "a comic page with 2 stacked panels",
    "comic_3": "a comic page with 3 panels: one wide on top, two below",
    "comic_4": "a comic page with 4 panels in a 2 x 2 grid",
}

BUBBLE_W, BUBBLE_H = 0.44, 0.2  # the usual bubble: as many as three take it
BUBBLE_SIDE = 0.04  # the two columns: this far from the left and the right edge
BUBBLE_TOP = 0.04  # the first row
BUBBLE_GAP = 0.02  # between two rows
BUBBLE_BOTTOM = 1 - BUBBLE_TOP  # the last row ends above this
# A caption box takes the top of a panel (`render.geometry.COMIC_CAPTION_BAND`); the first bubbles go below it.
BUBBLE_TOP_UNDER_CAPTION = 0.22
# What all the bubbles of a panel may cover together, of the panel (as `story.capacity` assumes
# when it gives a panel its bubble budget): the picture must show.
BUBBLES_AREA = BUBBLE_SHARE * (1 - COMIC_CAPTION_BAND)
TAIL_BELOW = 0.06  # a tail points this far under the conversation, at the middle of the panel


def _aspect(template: str, index: int, width: float, height: float) -> float:
    if template in STACKED:
        ratio = width / (height * STACKED[template])
    elif template == "image_beside_text":
        ratio = (width * IMAGE_BESIDE_FRACTION) / height
    elif template == "spread":
        ratio = 2 * width / height
    elif template == "comic_2" or (template == "comic_3" and index == 0):
        ratio = width / (height / 2)
    elif template == "comic_3":
        ratio = (width / 2) / (height / 2)
    else:  # full_page_caption, comic_1, comic_4 (a quarter page has the page's shape)
        ratio = width / height
    return round(ratio, 3)


def panel_text(
    beats: dict[str, Beat], beat_ids: list[str], shown: set[str] | None = None
) -> tuple[str, list[Line]]:
    """What a panel says: the narrations of its beats and their lines in order. Narrations that are
    one paragraph each are joined by a space; as soon as one has paragraphs, each starts its own.

    The one place this is decided: the planner uses it when it makes a plan, and the Story step
    uses it to keep an existing plan's text in step with the story.

    A comic beat may span several panels (the action does), but its words are shown once: pass the
    set of beat ids already shown by earlier panels, in reading order. The beats of this panel
    that are not in it give their text, and are added to it; the others show only the picture."""
    used = [beats[i] for i in beat_ids if i in beats and (shown is None or i not in shown)]
    if shown is not None:
        shown.update(b.id for b in used)
    texts = [b.narration for b in used if b.narration]
    joint = "\n" if any("\n" in text for text in texts) else " "
    return joint.join(texts), [line for b in used for line in b.lines]


def scene_of_beats(illustration_id: str, beats: list[Beat]) -> Illustration:
    """A picture of these beats without asking the model: what they say happens, where and when,
    with their cast and places. For a page that gets a picture the plan did not have; its shape
    is the page's business."""
    actions = [b.action.strip().rstrip(".") for b in beats if b.action.strip()]
    where = next((b.location.strip() for b in beats if b.location.strip()), "")
    setting = ", ".join(x for x in (where, beats[0].time if beats else "") if x)
    description = ". ".join(actions) or "A quiet moment of the story"
    cast: dict[str, CastMember] = {}
    for beat in beats:
        for member in beat.cast:
            cast.setdefault(member.character_id, member.model_copy())
    return Illustration(
        id=illustration_id,
        description=f"{description}. Setting: {setting}." if setting else f"{description}.",
        cast=list(cast.values()),
        places=list(dict.fromkeys(place for b in beats for place in b.places)),
        aspect_ratio=1.0,
    )


def panel_aspect(spec: BookSpec, template: str, index: int) -> float:
    """The shape of the picture in panel `index` (0-based) of a page with `template`."""
    width, height = spec.format.page_sizes[spec.page_size]
    return _aspect(template, index, width, height)


def _down(value: float) -> float:
    """`value` rounded down to 4 decimals (so a size never grows past the room it was given)."""
    return math.floor(value * 10_000 + 1e-6) / 10_000


def bubble_size(count: int, aspect: float | None = None) -> tuple[float, float]:
    """`(w, h)` of each of `count` first-guess bubbles in a panel of shape `aspect` (width over
    height; None when it is not known), in panel units.

    Up to three bubbles take the usual size. More share `BUBBLES_AREA` evenly, so each is smaller
    than the last: about twice as wide as tall on the page (`BUBBLE_ASPECT`, as the bubble budget
    assumes) when the panel's shape is known, else as wide as the usual one. Never wider or taller
    than the usual one, so two still fit side by side."""
    each = BUBBLES_AREA / max(count, 1)
    if each >= BUBBLE_W * BUBBLE_H:
        return BUBBLE_W, BUBBLE_H
    width = BUBBLE_W if aspect is None else min(BUBBLE_W, math.sqrt(BUBBLE_ASPECT * each / aspect))
    return _down(width), _down(min(BUBBLE_H, each / width))


def default_bubbles(
    panel_id: str, lines: list[Line], caption: bool = False, rtl: bool = False, aspect: float | None = None
) -> list[Bubble]:
    """First positions for the bubbles of a conversation: one per line, in reading order.

    The bubbles go in rows of two from the top of the panel (below the caption box when the panel
    has narration): left then right, row after row, so the speakers take turns on either side and
    a reader meets the lines in the order they are spoken. A book read right to left mirrors it:
    the first bubble of a row is on the right. The more lines, the smaller the bubbles
    (`bubble_size`, for a panel of shape `aspect`); when even that leaves too many rows for the
    panel, the rows get lower still, so every line is placed inside the panel and no bubble covers
    another (the fit check reports the words that no longer fit). The tails point under the
    conversation, at the middle of the panel."""
    count = len(lines)
    if count == 0:
        return []
    top = BUBBLE_TOP_UNDER_CAPTION if caption else BUBBLE_TOP
    w, h = bubble_size(count, aspect)
    rows = (count + 1) // 2
    gap = BUBBLE_GAP
    room = BUBBLE_BOTTOM - top
    if rows * h + (rows - 1) * gap > room:  # a long conversation: lower rows, smaller gaps
        scale = room / (rows * h + (rows - 1) * gap)
        h, gap = _down(h * scale), _down(gap * scale)
    left, right = BUBBLE_SIDE, round(1 - BUBBLE_SIDE - w, 4)
    bottom = top + rows * h + (rows - 1) * gap
    tail_y = round(min(1.0, max(0.5, bottom + TAIL_BELOW)), 4)
    bubbles = []
    for i in range(count):
        on_right = (i % 2 == 1) != rtl
        bubbles.append(
            Bubble(id=f"bubble-{i + 1}", line_index=i, x=right if on_right else left,
                   y=round(top + (i // 2) * (h + gap), 4), w=w, h=h, tail_x=0.5, tail_y=tail_y)
        )
    return bubbles


def reconcile_bubbles(
    panel_id: str,
    bubbles: list[Bubble],
    lines: list[Line],
    caption: bool = False,
    rtl: bool = False,
    aspect: float | None = None,
) -> list[Bubble]:
    """One bubble per line, keeping the ones the author has: a bubble whose line is still there
    stays where it is, a bubble for a line that is gone is dropped, and a line without a bubble
    gets a first-guess one (with an id no other bubble of the panel has)."""
    by_line: dict[int, Bubble] = {}
    for bubble in bubbles:
        if 0 <= bubble.line_index < len(lines):
            by_line.setdefault(bubble.line_index, bubble)
    guesses = default_bubbles(panel_id, lines, caption, rtl, aspect)
    taken = {b.id for b in by_line.values()}
    out = []
    for index in range(len(lines)):
        bubble = by_line.get(index)
        if bubble is None:
            bubble = guesses[index]
            n = index + 1
            while bubble.id in taken:
                n += 1
                bubble = bubble.model_copy(update={"id": f"bubble-{n}"})
            taken.add(bubble.id)
        out.append(bubble)
    return out


def _beat_summary(beat: Beat) -> dict:
    summary = {
        "id": beat.id,
        "narration": beat.narration,
        "lines": [f"{line.speaker}: {line.text}" for line in beat.lines],
        "action": beat.action,
        "location": beat.location,
        "time": beat.time,
        "cast": [f"{m.character_id} ({m.outfit})" for m in beat.cast],
    }
    if beat.places:  # only when there are some: a story without places reads as it always did
        summary["places"] = list(beat.places)
    return summary


def _illustration(
    spec: BookSpec,
    raw: object,
    where: str,
    default_cast: list[CastMember],
    default_places: list[str],
) -> tuple[str, list[CastMember], list[str]]:
    """A picture's description, cast and places. Its own `cast` and `places` win, an empty list
    included; left out, they are those of the beats it shows."""
    entry = _obj(raw, f"{where} illustration")
    description = entry.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ValueError(f"{where} needs an illustration `description` in English")
    cast = _cast(spec, entry["cast"], where) if "cast" in entry else default_cast
    places = _place_ids(entry["places"], where) if "places" in entry else default_places
    return description.strip(), cast, places


def _with_speakers(spec: BookSpec, cast: list[CastMember], lines: list[Line]) -> list[CastMember]:
    """`cast` with every declared speaker of `lines` who is missing added, in their default
    outfit: whoever talks in a panel is in its picture."""
    by_id = {c.id: c for c in spec.characters}
    out = list(cast)
    for speaker in dict.fromkeys(line.speaker for line in lines):
        char = by_id.get(speaker)
        if char is not None and all(m.character_id != speaker for m in out):
            out.append(CastMember(character_id=speaker, outfit=char.default_outfit))
    return out


def within_references(spec: BookSpec, picture: Illustration) -> Illustration:
    """`picture` asking the engine for no more reference images than it takes, as far as that goes:
    places and things are left to the description (the last named first, but one stays while it
    can), then the characters bring fewer views each, then the last place goes too. More characters
    than the engine takes stay: whom to leave out is the author's choice."""
    capabilities = declared_capabilities(spec)

    def over() -> bool:
        needed, limit = reference_budget(capabilities, picture)
        return needed > limit

    picture = picture.model_copy(update={"places": list(picture.places)})
    while over() and len(picture.places) > 1:
        picture.places.pop()
    if over():
        light = picture.model_copy(update={"reference_detail": "light"})
        if reference_budget(capabilities, light)[0] < reference_budget(capabilities, picture)[0]:
            picture = light
    while over() and picture.places:
        picture.places.pop()
    return picture


def _name_example(spec: BookSpec) -> str:
    """How to name a character with what it is: the book's first animal ("Zo the cat"), else a
    made-up one."""
    animal = next((c for c in spec.characters if c.kind == "animal"), None)
    if animal is None:
        return "Ruby the dog"
    return f"{animal.name} the {what_it_is(animal).rsplit(' ', 1)[-1]}"


def panel_bubble_shape(spec: BookSpec, template: str, index: int) -> float | None:
    """The shape of panel `index` of a comic page, for its first-guess bubbles; None when the
    template is not one the comic renderer draws (a plan with one is refused or reported)."""
    try:
        return panel_shape(spec, template, index)
    except (BookError, IndexError, ValueError):
        return None


def _first_bubbles(
    spec: BookSpec, template: str, index: int, panel_id: str, lines: list[Line], caption: bool
) -> list[Bubble]:
    """The first-guess bubbles of a new panel: none outside a comic."""
    if spec.format.kind != "comic":
        return []
    return default_bubbles(panel_id, lines, caption, _rtl(spec), panel_bubble_shape(spec, template, index))


# ------------------------------------------------------------- pages grouped in code

PLAN_CHUNK_PAGES = 4  # pages whose pictures one request of the page plan describes


def _page_templates(spec: BookSpec) -> dict[int, list[str]]:
    """Panel count -> the format's templates for a page of that many panels, in the format's
    order: comic pages within the format's panel range, or a picture-book page of one picture.
    Never a spread: an automatic plan makes none (the author may still choose one). A picture
    book's pages with more text are not the format's business (`_page_options`)."""
    comic = spec.format.kind == "comic"
    c = _comic(spec)
    out: dict[int, list[str]] = {}
    for template in spec.format.templates:
        if template in ("spread", TEXT_ONLY) or template.startswith("comic_") != comic:
            continue
        count = int(template.split("_")[1]) if comic else 1
        if comic and not c.panels_min <= count <= c.panels_max:
            continue
        out.setdefault(count, []).append(template)
    return out


def _runs(items: list[str], parts: int) -> list[list[str]]:
    """`items` in order, cut into `parts` runs of consecutive items as even as possible. With
    fewer items than parts, an item fills several runs in a row."""
    n = len(items)
    if n >= parts:
        return [items[i * n // parts : (i + 1) * n // parts] for i in range(parts)]
    return [[items[i * n // parts]] for i in range(parts)]


def _panel_counts(total: int, pages: int, counts: list[int]) -> list[int]:
    """Panels on each page: about `total` in all, each page one of `counts` (sorted), as even as
    possible: the two counts either side of the average, the fuller pages spread through the book."""
    average = total / pages
    low = max((c for c in counts if c <= average), default=counts[0])
    high = min((c for c in counts if c >= average), default=counts[-1])
    if low == high:
        return [low] * pages
    fuller = min(max(round((total - pages * low) / (high - low)), 0), pages)
    return [high if (i + 1) * fuller // pages > i * fuller // pages else low for i in range(pages)]


def group_beats(spec: BookSpec, beat_ids: list[str]) -> list[list[list[str]]]:
    """Pages -> panels -> the beat ids each panel shows, in story order: decided here, not by
    the model (no local model kept a comic's page count).

    There are exactly `content_pages` pages and no spreads. A picture-book page has one picture
    and one beat, or consecutive beats when there are more beats than pages; with fewer beats
    than pages, the pages left over are wordless pictures (a panel of no beat), spread evenly
    between the beats (never before the first; the last beat is on the last page). A comic page has
    between `panels_min` and `panels_max` panels (counts the format has a template for), as
    evenly as possible, one beat to a panel: a panel shows consecutive beats when there are more
    beats than the pages hold, and a beat fills consecutive panels when there are fewer (its
    words go on the first). Raises `PlanningError` when the beats cannot be laid out."""
    pages = spec.content_pages
    ids = list(beat_ids)
    templates = _page_templates(spec)
    if not ids:
        raise PlanningError("The story has no beats to lay out.")
    if spec.format.kind != "comic":
        if 1 not in templates and spec.page_text not in TEXT_PAGE:
            raise PlanningError(
                "This format has no page template for one picture, so its pages cannot be planned automatically."
            )
        if len(ids) < pages:  # beat i on page ⌈i·pages/n⌉: the first and the last page show a beat
            out: list[list[list[str]]] = [[[]] for _ in range(pages)]
            for i, beat_id in enumerate(ids):
                out[-(-i * pages // len(ids))] = [[beat_id]]
            return out
        return [[run] for run in _runs(ids, pages)]
    counts = sorted(templates)
    if not counts:
        c = _comic(spec)
        raise PlanningError(
            f"This comic format has no page template with {c.panels_min} to {c.panels_max} panels, "
            "so its pages cannot be planned automatically."
        )
    total = min(max(len(ids), pages * counts[0]), pages * counts[-1])
    per_page = _panel_counts(total, pages, counts)
    panels = _runs(ids, sum(per_page))
    out, start = [], 0
    for count in per_page:  # (a comic beat may fill several panels, so no panel is wordless)
        out.append(panels[start : start + count])
        start += count
    return out


# ------------------------------------------------------------------ the page plan


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _page_options(spec: BookSpec, page: list[list[str]], beats: dict[str, Beat]) -> list[str]:
    """The templates a page with pictures may take: those for its panel count, in the format's
    order; for a picture-book page, only those whose text box holds its words (its beats' words,
    and the room each line of dialogue takes).

    A page with more words than the format's own templates hold, and every page of a book with
    more text (`TEXT_PAGE`), is not the model's choice: it takes the largest picture over a text
    box that holds its words, else the roomiest page with a picture."""
    options = _page_templates(spec).get(len(page), [])
    if spec.format.kind == "comic":
        return options
    shown = [beats[i] for panel in page for i in panel if i in beats]
    words = sum(_words(b) + LINE_BREAK_WORDS * (len(b.lines) + b.narration.strip().count("\n")) for b in shown)
    if spec.page_text not in TEXT_PAGE:
        holding = [t for t in options if page_word_capacity(spec, t) >= words]
        if holding:
            return holding
    stacked = [t for t in STACKED if t in options or t in TEXT_TEMPLATES]  # the largest picture first
    return [next((t for t in stacked if page_word_capacity(spec, t) >= words), stacked[-1])]


def _beat_before(groups: list[list[list[str]]], page_index: int, panel_index: int) -> str | None:
    """The last beat shown before panel `panel_index` of page `page_index` (0-based), if any."""
    for p in range(page_index, -1, -1):
        panels = groups[p][:panel_index] if p == page_index else groups[p]
        for panel in reversed(panels):
            if panel:
                return panel[-1]
    return None


def _summary(beat: Beat) -> str:
    return json.dumps(_beat_summary(beat), ensure_ascii=False)


def _pages_listing(
    spec: BookSpec, numbers: list[int], groups: list[list[list[str]]], beats: dict[str, Beat]
) -> tuple[str, bool, bool, list[str]]:
    """The pages of a part with their fixed panels and each panel's beats; whether a panel shows
    a beat again, whether a page is wordless, and the templates offered to the pages that choose."""
    rows: list[str] = []
    again = wordless = False
    offered: list[str] = []
    seen = {beat_id for page in groups[: numbers[0] - 1] for panel in page for beat_id in panel}
    for number in numbers:
        page = groups[number - 1]
        options = _page_options(spec, page, beats)
        head = f"Page {number}: {_plural(len(page), 'panel')}"
        if len(options) > 1:
            rows.append(f"{head}; choose its template: {', '.join(f'`{t}`' for t in options)}")
            offered += [t for t in options if t not in offered]
        else:
            rows.append(f"{head}, template {options[0]} ({_TEMPLATE_HELP.get(options[0], options[0])})")
        for q, panel in enumerate(page, start=1):
            if not panel:
                wordless = True
                before = _beat_before(groups, number - 1, q - 1)
                rows.append(
                    f"- Panel {q} shows no beat: a wordless page, with no words. Its picture shows a quiet moment "
                    f"that continues the beat before it, {before}: {_summary(beats[before])}"
                    if before in beats
                    else f"- Panel {q} shows no beat: a wordless page, with no words."
                )
                continue
            new = [beat_id for beat_id in panel if beat_id not in seen]
            if not new:
                again = True
                rows.append(f"- Panel {q} shows {', '.join(panel)} again (another moment of the same action)")
                continue
            if len(new) == 1:
                rows.append(f"- Panel {q} shows {new[0]}: {_summary(beats[new[0]])}")
            else:
                rows.append(f"- Panel {q} shows {', '.join(new)}:")
                rows += [f"  {beat_id}: {_summary(beats[beat_id])}" for beat_id in new]
            seen.update(new)
        rows += _text_pages_after(spec, number, groups, beats)
    return "\n".join(rows), again, wordless, offered


def _text_pages_after(
    spec: BookSpec, number: int, groups: list[list[list[str]]], beats: dict[str, Beat]
) -> list[str]:
    """What happens on the pages without a picture right after page `number`, so that its picture
    fits what is read beside it."""
    rows = []
    for index in range(number, len(groups)):
        if has_picture(spec, index, groups[index]):
            break
        actions = "; ".join(beats[i].action for panel in groups[index] for i in panel if i in beats)
        rows.append(f"  (Then page {index + 1}, text only, with no picture of its own: {actions})")
    return rows


def _picture_rules(spec: BookSpec, cover: bool = False) -> str:
    """How to write a picture: a panel's (in story order, after the picture before it) or a cover's."""
    what = "each cover" if cover else "each panel's picture"
    rows = [
        f"For {what} write `description` in English: the setting, the action, the mood and the\n"
        "composition; never ask for any text in the picture."
    ]
    if cover:
        rows.append(
            f'Name each character with what it is ("{_name_example(spec)}"), give each visible character a pose '
            "that suits its body (a real animal moves like that animal), and state the place, time of day, "
            "weather and light."
        )
        rows.append('`cast` lists who is visible, each {"character_id": <declared id>, "outfit": <outfit id>}.')
    else:
        rows.append(
            f'Name each character with what it is on first mention ("{_name_example(spec)}"), give each visible '
            "character a pose that suits its body (a real animal moves like that animal), and state the place, "
            "time of day, weather and light, kept the same as the previous picture unless the story moves on."
        )
        rows.append(
            '`cast` lists who is visible, each {"character_id": <declared id>, "outfit": <outfit id>}; '
            "everyone who speaks in the panel is in it."
        )
    return "\n".join(rows)


def _span(numbers: list[int]) -> str:
    """"page 4", "pages 1 to 4", or "pages 1, 3 and 5" when some between them have no picture."""
    first, last = numbers[0], numbers[-1]
    if first == last:
        return f"page {first}"
    if numbers == list(range(first, last + 1)):
        return f"pages {first} to {last}"
    return f"pages {', '.join(str(n) for n in numbers[:-1])} and {last}"


def _plan_part_prompt(
    spec: BookSpec,
    numbers: list[int],
    groups: list[list[list[str]]],
    beats: dict[str, Beat],
    part: int,
    parts: int,
    previous: tuple[int, str] | None,
) -> str:
    listing, again, wordless, offered = _pages_listing(spec, numbers, groups, beats)
    span = _span(numbers)
    first = numbers[0]
    templates = ""
    if offered:
        templates = "Templates, for the pages that choose one (a page lists those whose text box holds its words):\n" + "\n".join(
            f"- `{t}`: {_TEMPLATE_HELP.get(t, t)}" for t in offered
        )
    if previous is None:
        before = "This part opens the book."
    else:
        before = f"The picture just before this part (page {previous[0]}): {previous[1]}"
    places = ', "places": ["..."]' if spec.places else ""
    places_note = (
        " `places` lists the declared places and things visible, by id (never invent one); "
        "leave `places` out to use those of the panel's beats."
        if spec.places
        else ""
    )
    template_key = '"template": "...", ' if offered else ""
    again_note = (
        "\nA panel that shows a beat again shows another moment of its action; its words are on an earlier panel."
        if again
        else ""
    )
    if wordless:
        again_note += (
            "\nA wordless page has no text at all: its picture alone carries the story on, a quiet moment "
            "right after the beat before it (same place, time and light). Leave `cast` out to use that beat's cast."
        )
    return f"""\
Plan part {part} of {parts} of the pages of this book: {span} of {spec.content_pages}.
The pages and their panels are already laid out; describe the picture of every panel.

{_with(_book_block(spec), _characters_block(spec), _places_block(spec))}

{_with(templates, before)}

The pages, and the story beats each panel shows:
{listing}

{_picture_rules(spec)}
Leave `cast` out to use the cast of the panel's beats.{places_note}{again_note}

Answer with this JSON shape, with exactly {_plural(len(numbers), 'page')} ({span}) in order, each with exactly its panels in order:
{{"pages": [{{"page": {first}, {template_key}"panels": [{{"description": "...", "cast": [{{"character_id": "...", "outfit": "..."}}]{places}}}]}}]}}"""


def _covers_prompt(spec: BookSpec, draft: StoryDraft) -> str:
    back = spec.format.front_matter.back_cover
    shape = '{"description": "...", "cast": []' + (', "places": []' if spec.places else "") + "}"
    story = []
    if draft.outline.premise_line:
        story.append(f"Premise line: {draft.outline.premise_line}")
    story += [f"- {b.id}: {b.summary}" for b in draft.outline.beats]
    places_note = " `places` lists the declared places and things visible, by id (never invent one)." if spec.places else ""
    return f"""\
Plan the covers of this book: describe the front cover{' and the back cover' if back else ''}. Its pages are planned already.

{_with(_book_block(spec), _characters_block(spec), _places_block(spec))}

The story in short:
{chr(10).join(story) or '(no outline)'}

{_picture_rules(spec, cover=True)}{places_note}

Answer with this JSON shape:
{{"cover": {shape}{f', "back_cover": {shape}' if back else ''}}}"""


def _asking_for(what: str, ask: Callable[[], T]) -> T:
    """`ask()`, its final failure naming what it was asking for: "Pages 9 to 12: ..."."""
    try:
        return ask()
    except PlanningError as exc:
        message = str(exc)
        raise PlanningError(f"{what[:1].upper()}{what[1:]}: {message[:1].lower()}{message[1:]}") from exc


@dataclass
class _Part:
    """The pages of a part of the plan, their pictures, and the beats whose words are shown so far."""

    pages: list[Page]
    illustrations: list[Illustration]
    shown: set[str] | None


def plan_pages(
    spec: BookSpec,
    draft: StoryDraft,
    llm: TextBackend,
    progress: Callable[[int, int], None] | None = None,
) -> PagePlan:
    """The page plan: the pages and panels and the beats each shows come from `group_beats`; the
    model describes the pictures (and picks a page's template where the format has a choice), in
    parts of `PLAN_CHUNK_PAGES` pages, then the cover (and back cover) in a last small request.

    A page without a picture (`has_picture`) is made in code: only pages with pictures are asked for.
    Each part carries the book, its characters and places, its own beats, and the picture just
    before it (for continuity). A part that breaks a rule (unknown characters, outfits or places,
    the wrong number of pages or panels) is asked again alone, by `ask_json`. Panel text comes
    from the story's beats; whoever speaks in a panel is in its picture; comic panels get one
    first-guess bubble per line, in reading order. The whole plan passes `validate_plan`.
    `progress(part, parts)` is called before each request, the covers included."""
    problems = story_problems(spec, draft.beats)
    if problems:
        raise PlanningError(
            "The story uses characters, outfits, places or things the book does not declare, so it cannot be laid "
            "out until they are added or the story is changed: " + "; ".join(problems[:MAX_FEEDBACK_ERRORS])
        )
    groups = group_beats(spec, [b.id for b in draft.beats])
    beats = {b.id: b for b in draft.beats}
    width, height = spec.format.page_sizes[spec.page_size]
    system = _system("a picture-book and comic page designer")
    numbers = [p for p in range(1, len(groups) + 1) if has_picture(spec, p - 1, groups[p - 1])]
    chunks = [numbers[i : i + PLAN_CHUNK_PAGES] for i in range(0, len(numbers), PLAN_CHUNK_PAGES)]
    parts = len(chunks) + 1  # and the covers

    def parse_part(chunk: list[int], shown_before: set[str] | None) -> Callable[[object], _Part]:
        def parse(data: object) -> _Part:
            raw_pages = _list(_obj(data, "the answer").get("pages"), "pages")
            if len(raw_pages) != len(chunk):
                raise ValueError(
                    f"the answer must have exactly {_plural(len(chunk), 'page')} ({_span(chunk)}), "
                    f"got {len(raw_pages)}"
                )
            numbered = [raw.get("page") if isinstance(raw, dict) else None for raw in raw_pages]
            if any(n is not None and str(n) != str(p) for n, p in zip(numbered, chunk)):
                raise ValueError(f"the pages must be numbered {chunk} in this order, got {numbered}")
            shown = None if shown_before is None else set(shown_before)
            pages: list[Page] = []
            illustrations: list[Illustration] = []
            errors: list[str] = []
            for p, raw_page in zip(chunk, raw_pages):
                group = groups[p - 1]
                page_in = _obj(raw_page, f"page {p}")
                raw_panels = _list(page_in.get("panels"), f"page {p} panels")
                if len(raw_panels) != len(group):
                    raise ValueError(f"page {p} needs exactly {_plural(len(group), 'panel')}, got {len(raw_panels)}")
                options = _page_options(spec, group, beats)
                template = page_in.get("template") if len(options) > 1 else None
                if template is None:
                    template = options[0]
                elif template not in options:
                    errors.append(f"page {p}: template {template} is not one of {', '.join(options)}")
                    template = options[0]
                panels: list[Panel] = []
                for q, (beat_ids, raw_panel) in enumerate(zip(group, raw_panels), start=1):
                    if isinstance(raw_panel, dict) and isinstance(raw_panel.get("illustration"), dict):
                        raw_panel = raw_panel["illustration"]  # the shape of a whole plan, which some models know
                    used = [beats[i] for i in beat_ids]
                    if not used:  # a wordless page continues the beat before it
                        before = _beat_before(groups, p - 1, q - 1)
                        used = [beats[before]] if before in beats else []
                    default_cast: list[CastMember] = []
                    for beat in used:
                        for m in beat.cast:
                            if all(m.character_id != d.character_id for d in default_cast):
                                default_cast.append(m)
                    # the places of the panel's beats, in order of first appearance
                    default_places = list(dict.fromkeys(place for beat in used for place in beat.places))
                    description, cast, places = _illustration(
                        spec, raw_panel, f"panel {p}.{q}", default_cast, default_places)
                    narration, lines = panel_text(beats, beat_ids, shown)
                    cast = _with_speakers(spec, cast, lines)
                    panel_id, illustration_id = f"panel-{p}-{q}", f"ill-{p}-{q}"
                    errors += subject_problems(spec, f"illustration {illustration_id}", cast=cast, places=places)
                    illustrations.append(within_references(spec, Illustration(
                        id=illustration_id, description=description, cast=cast, places=places,
                        aspect_ratio=_aspect(template, q - 1, width, height))))
                    panels.append(Panel(
                        id=panel_id, beat_ids=list(beat_ids), illustration_id=illustration_id,
                        narration=narration, lines=lines,
                        bubbles=_first_bubbles(spec, template, q - 1, panel_id, lines, bool(narration))))
                pages.append(Page(id=f"page-{p}", template=template, panels=panels))
            _reject(errors)
            return _Part(pages, illustrations, shown)

        return parse

    def parse_covers(data: object) -> list[Illustration]:
        body = _obj(data, "the answer")
        keys = [("cover", "cover", "cover")]
        if spec.format.front_matter.back_cover:
            keys.append(("back_cover", "back_cover", "back-cover"))
        out, errors = [], []
        for kind, key, ill_id in keys:
            description, cast, places = _illustration(spec, body.get(key), key.replace("_", " "), [], [])
            errors += subject_problems(spec, f"illustration {ill_id}", cast=cast, places=places)
            out.append(within_references(spec, Illustration(
                id=ill_id, kind=kind, description=description, cast=cast, places=places,
                aspect_ratio=round(width / height, 3))))
        _reject(errors)
        return out

    def text_page(p: int) -> Page:
        beat_ids = [i for panel in groups[p - 1] for i in panel]
        narration, lines = panel_text(beats, beat_ids)
        panel = Panel(id=f"panel-{p}-1", beat_ids=beat_ids, illustration_id=None, narration=narration, lines=lines)
        return Page(id=f"page-{p}", template=TEXT_ONLY, panels=[panel])

    pages: list[Page] = []
    illustrations: list[Illustration] = []
    shown: set[str] | None = set() if spec.format.kind == "comic" else None  # beats whose words are on a panel
    previous: tuple[int, str] | None = None
    for part, chunk in enumerate(chunks, start=1):
        if progress is not None:
            progress(part, parts)  # a checkpoint: a stopped run asks nothing more
        prompt = _plan_part_prompt(spec, chunk, groups, beats, part, parts - 1, previous)
        done = _asking_for(_span(chunk), lambda: ask_json(llm, system, prompt, parse_part(chunk, shown)))
        for page_number, page in zip(chunk, done.pages):
            pages += [page]
            while len(pages) < len(groups) and len(pages) + 1 not in numbers:  # the text pages after it
                pages.append(text_page(len(pages) + 1))
            assert pages[page_number - 1] is page  # in step with the groups
        illustrations += done.illustrations
        shown = done.shown
        previous = (chunk[-1], done.illustrations[-1].description)
    if progress is not None:
        progress(parts, parts)
    illustrations += _asking_for("the covers", lambda: ask_json(llm, system, _covers_prompt(spec, draft), parse_covers))
    plan = PagePlan(pages=pages, illustrations=illustrations)
    errors = validate_plan(spec, draft, plan)
    if errors:  # the parts were each checked: this is a fault of the grouping, not of the model
        raise PlanningError("The planned pages break a rule: " + "; ".join(errors[:MAX_FEEDBACK_ERRORS]))
    return plan
