"""Turn a premise into an outline, a story script and a page plan with an LLM.

Every step asks for JSON and checks the answer. A rejected answer is sent back with the reason
(`ask_json`), so the model can fix it. Prompts are plain text kept in this module.

Rules the prompts state: story text is in the book's language; `action`, `location` and
illustration descriptions are always English; only declared character ids are used; artwork has
no text; covers, title page and dedication are not content pages.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from pydantic import ValidationError

from bookcreator.core.models import (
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
    StoryDraft,
)
from bookcreator.core.validate import story_problems, validate_plan
from bookcreator.images.prompts import what_it_is
from bookcreator.text.base import TextBackend

T = TypeVar("T")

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
) -> T:
    """Ask for JSON and `parse` it. A rejected answer is retried with the reason appended.

    `parse` raises (ValueError, ValidationError, KeyError, TypeError) for an answer it rejects.
    Raises `PlanningError` after the last attempt.
    """
    asked = prompt
    last = "no answer"
    for _ in range(attempts):
        reply = llm.complete(system, asked)
        try:
            return parse(_extract_json(reply))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            last = _describe(exc)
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
- Use only the declared character ids listed below, exactly as spelled. Never invent a character id; if the story needs someone new, propose them in `new_characters` and leave them out of the story.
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
    name = _LANGUAGE_NAMES.get(code.lower().split("-")[0].split("_")[0])
    return f"{name} ({code})" if name else code


def _characters_block(spec: BookSpec) -> str:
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
                "body: a real animal (drawn, posed and moving as that animal)"
                if c.animal_body == "real"
                else "body: a storybook animal (walks upright, talks and has hands)"
            )
        if c.personality:
            parts.append(f"personality: {c.personality}")
        parts.append(f"outfits (id: description): {outfits}; default outfit `{c.default_outfit}`")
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
        f"Audience: {spec.audience or 'not given'}; age range: {age}",
        f"Format: {spec.format.name} (kind: {spec.format.kind})",
        f"Content pages: exactly {spec.content_pages} (a `spread` template counts as 2 pages)",
        f"Premise: {story.premise or 'not given; invent something fitting the audience'}",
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
    return f"You are {role} for a book-making app that produces illustrated books.\n\n{_RULES}"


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


def _outline_size(spec: BookSpec) -> str:
    if spec.format.kind == "comic":
        c = _comic(spec)
        low, high = spec.content_pages * c.panels_min, spec.content_pages * c.panels_max
        return f"between {low} and {high} beats (about one beat per panel)"
    return f"about {spec.content_pages} beats (about one beat per page)"


def generate_outline(spec: BookSpec, llm: TextBackend) -> Outline:
    """The story's shape: a title suggestion, ordered beats and continuity notes.

    The title is only a suggestion; the book's own title is never changed here.
    """
    system = _system("a children's and comics story editor")
    prompt = f"""\
Plan the outline of this book.

{_book_block(spec)}

{_characters_block(spec)}

Write {_outline_size(spec)}. Each beat is one moment of the story, in order: a beginning, a
middle with a problem or surprise, and a satisfying end. Honour "must include" and "avoid".
`continuity` lists facts that must stay the same across the book (places, objects, who owns what,
time of day, weather), in English.

Answer with this JSON shape:
{{"title_suggestion": "...", "beats": [{{"id": "b1", "summary": "..."}}], "continuity": ["..."]}}
Beat ids are lowercase letters, digits and hyphens (b1, b2, ...) and unique."""

    def parse(data: object) -> Outline:
        outline = Outline.model_validate(_obj(data, "the answer"))
        if not outline.beats:
            raise ValueError("the outline needs at least one beat")
        _reject(_id_errors("outline beat", [b.id for b in outline.beats]))
        return outline

    return ask_json(llm, system, prompt, parse)


# ------------------------------------------------------------------------------ story


@dataclass
class StoryResult:
    """A story script plus characters the model proposed; the proposals are never added to the book."""

    draft: StoryDraft
    suggested_characters: list[Character] = field(default_factory=list)


def _suggested(spec: BookSpec, raw: object) -> list[Character]:
    """Valid, new proposals from `new_characters`; anything unusable is dropped quietly."""
    declared = {c.id for c in spec.characters}
    out: list[Character] = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        try:
            char = Character.model_validate(
                {k: v for k, v in entry.items() if k in ("id", "name", "kind", "role", "description", "personality")}
            )
        except ValidationError:
            continue
        if char.id not in declared and all(char.id != c.id for c in out):
            out.append(char)
    return out


def write_story_with_suggestions(spec: BookSpec, outline: Outline, llm: TextBackend) -> StoryResult:
    system = _system("a picture-book and comic author")
    outline_json = _dump(outline.model_dump())
    format_note = (
        "This is a comic: keep narration to short caption lines and let the characters talk in `lines`."
        if spec.format.kind == "comic"
        else "This is a picture book: `narration` is the text read aloud; use `lines` sparingly."
    )
    declared = bool(spec.places)
    places_line = (
        "\n- `places`: the declared places and things visible in the picture, by id (`[]` if none); "
        "use only the ids listed above, never invent one"
        if declared
        else ""
    )
    places_shape = ', "places": ["..."]' if declared else ""
    prompt = f"""\
Write the story script for this book from its outline.

{_with(_book_block(spec), _characters_block(spec), _places_block(spec))}

Outline:
{outline_json}

Write exactly one story beat for each outline beat: the same ids, in the same order. {format_note}
For each beat give:
- `narration`: the narrator's text in the book's language ('' if none)
- `lines`: spoken dialogue, each {{"speaker": <declared character id>, "text": <in the book's language>}}
- `action`: what is visibly happening, in English
- `location`: where it happens, in English
- `time`: day, night, dusk or dawn
- `cast`: the characters visible in the picture, each {{"character_id": <declared id>, "outfit": <that character's outfit id>}}{places_line}
A line's speaker must be in the beat's cast. A voice from outside the scene (a phone, a shout from another room) is narration, not a line.

Answer with this JSON shape:
{{"beats": [{{"id": "b1", "narration": "...", "lines": [{{"speaker": "...", "text": "..."}}],
 "action": "...", "location": "...", "time": "day", "cast": [{{"character_id": "...", "outfit": "..."}}]{places_shape}}}],
 "new_characters": [{{"id": "...", "name": "...", "kind": "human|animal|other", "description": "in English"}}]}}
`new_characters` is optional and only for characters you wish the author would add; never use them in `beats`."""
    wanted = [b.id for b in outline.beats]

    def parse(data: object) -> StoryResult:
        body = _obj(data, "the answer")
        beats = [_story_beat(spec, b) for b in _list(body.get("beats"), "beats")]
        ids = [b.id for b in beats]
        if ids != wanted:
            raise ValueError(f"the beats must have exactly the outline's ids in order {wanted}, got {ids}")
        _reject(story_problems(spec, beats) + _speakers_outside_the_cast(spec, beats))
        return StoryResult(
            draft=StoryDraft(outline=outline, beats=beats),
            suggested_characters=_suggested(spec, body.get("new_characters")),
        )

    return ask_json(llm, system, prompt, parse)


def _story_beat(spec: BookSpec, raw: object) -> Beat:
    entry = dict(_obj(raw, "a beat"))
    entry["cast"] = _cast(spec, entry.get("cast", []), f"beat {entry.get('id')}")
    entry["lines"] = [Line.model_validate(x) for x in _list(entry.get("lines", []), "lines")]
    if "places" in entry:
        entry["places"] = _place_ids(entry["places"], f"beat {entry.get('id')}")
    entry = {k: v for k, v in entry.items() if k in Beat.model_fields}
    beat = Beat.model_validate(entry)
    if not beat.action.strip():
        raise ValueError(f"beat {beat.id} needs an `action` in English")
    return beat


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
    """The story script: one beat per outline beat (see `write_story_with_suggestions` for new characters)."""
    return write_story_with_suggestions(spec, outline, llm).draft


# ------------------------------------------------------------------------------ pages

# Template geometry, as fractions of the page, used only to give each picture a sensible shape.
# The renderer decides the real layout; the aspect ratio guides the image provider.
_TEMPLATE_HELP = {
    "image_above_text": "one picture above the text",
    "image_beside_text": "one picture beside the text",
    "full_page_caption": "one picture filling the page with a caption over it",
    "spread": "one picture across two facing pages (counts as 2 content pages)",
    "comic_1": "a comic page with 1 panel",
    "comic_2": "a comic page with 2 stacked panels",
    "comic_3": "a comic page with 3 panels: one wide on top, two below",
    "comic_4": "a comic page with 4 panels in a 2 x 2 grid",
}

BUBBLE_W, BUBBLE_H = 0.44, 0.2
BUBBLE_LEFT_X, BUBBLE_RIGHT_X = 0.04, 0.52
BUBBLE_TOP, BUBBLE_ROW = 0.04, 0.22
# A caption box takes the top of a panel (`render.geometry.COMIC_CAPTION_BAND`); the first bubbles go below it.
BUBBLE_TOP_UNDER_CAPTION = 0.22


def _aspect(template: str, index: int, width: float, height: float) -> float:
    if template == "image_above_text":
        ratio = width / (height * 0.62)
    elif template == "image_beside_text":
        ratio = (width * 0.55) / height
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
    """What a panel says: the narrations of its beats joined by a space, and their lines in order.

    The one place this is decided: the planner uses it when it makes a plan, and the Story step
    uses it to keep an existing plan's text in step with the story.

    A comic beat may span several panels (the action does), but its words are shown once: pass the
    set of beat ids already shown by earlier panels, in reading order. The beats of this panel
    that are not in it give their text, and are added to it; the others show only the picture."""
    used = [beats[i] for i in beat_ids if i in beats and (shown is None or i not in shown)]
    if shown is not None:
        shown.update(b.id for b in used)
    return " ".join(b.narration for b in used if b.narration), [line for b in used for line in b.lines]


def panel_aspect(spec: BookSpec, template: str, index: int) -> float:
    """The shape of the picture in panel `index` (0-based) of a page with `template`."""
    width, height = spec.format.page_sizes[spec.page_size]
    return _aspect(template, index, width, height)


def default_bubbles(panel_id: str, lines: list[Line], caption: bool = False, rtl: bool = False) -> list[Bubble]:
    """Conservative first positions: top area (below the caption box when the panel has narration),
    alternating sides (the first speaker on the right in a book read right to left), tail toward
    the panel centre."""
    top = BUBBLE_TOP_UNDER_CAPTION if caption else BUBBLE_TOP
    bubbles = []
    for i in range(len(lines)):
        right = (i % 2 == 1) != rtl
        x = BUBBLE_RIGHT_X if right else BUBBLE_LEFT_X
        y = min(top + (i // 2) * BUBBLE_ROW, 1 - BUBBLE_H)
        bubbles.append(
            Bubble(id=f"bubble-{i + 1}", line_index=i, x=x, y=y, w=BUBBLE_W, h=BUBBLE_H,
                   tail_x=0.5, tail_y=0.5)
        )
    return bubbles


def reconcile_bubbles(
    panel_id: str, bubbles: list[Bubble], lines: list[Line], caption: bool = False, rtl: bool = False
) -> list[Bubble]:
    """One bubble per line, keeping the ones the author has: a bubble whose line is still there
    stays where it is, a bubble for a line that is gone is dropped, and a line without a bubble
    gets a first-guess one (with an id no other bubble of the panel has)."""
    by_line: dict[int, Bubble] = {}
    for bubble in bubbles:
        if 0 <= bubble.line_index < len(lines):
            by_line.setdefault(bubble.line_index, bubble)
    guesses = default_bubbles(panel_id, lines, caption, rtl)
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


def _page_help(spec: BookSpec) -> str:
    rows = [f"- `{t}`: {_TEMPLATE_HELP[t]}" for t in spec.format.templates]
    if spec.format.kind == "comic":
        c = _comic(spec)
        rule = (
            f"Every page is a comic page: `comic_N` has exactly N panels, and N must be between "
            f"{c.panels_min} and {c.panels_max}."
        )
    else:
        rule = "Every page has exactly 1 panel."
    return "Allowed templates:\n" + "\n".join(rows) + "\n" + rule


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


def _name_example(spec: BookSpec) -> str:
    """How to name a character with what it is: the book's first animal ("Zo the cat"), else a
    made-up one."""
    animal = next((c for c in spec.characters if c.kind == "animal"), None)
    if animal is None:
        return "Ruby the dog"
    return f"{animal.name} the {what_it_is(animal).rsplit(' ', 1)[-1]}"


def plan_pages(spec: BookSpec, draft: StoryDraft, llm: TextBackend) -> PagePlan:
    """Group beats into pages and panels, describe every picture, and add the cover (and back cover).

    The answer is checked with `validate_plan`, so a plan that breaks a rule is sent back. Panel text
    comes from the story's beats. Comic panels get one first-guess bubble per line.
    """
    problems = story_problems(spec, draft.beats)
    if problems:
        raise PlanningError(
            "The story uses characters, outfits, places or things the book does not declare, so it cannot be laid "
            "out until they are added or the story is changed: " + "; ".join(problems[:MAX_FEEDBACK_ERRORS])
        )
    width, height = spec.format.page_sizes[spec.page_size]
    back = spec.format.front_matter.back_cover
    places_note = (
        " `places` lists the declared places and things visible, by id (never invent one); "
        "leave `places` out to use those of the panel's beats."
        if spec.places
        else ""
    )
    system = _system("a picture-book and comic page designer")
    # the cover and back cover are told like a picture: they may name places too
    cover_shape = '{"description": "...", "cast": []' + (', "places": []' if spec.places else '') + '}'
    prompt = f"""\
Plan the pages of this book from its finished story script.

{_with(_book_block(spec), _characters_block(spec), _places_block(spec))}

{_page_help(spec)}

Story beats, in order:
{_dump([_beat_summary(b) for b in draft.beats])}

Make exactly {spec.content_pages} content pages (a `spread` counts as 2; covers are extra and not counted).
Every beat must appear in exactly one panel, in story order. A panel lists the beat ids it shows;
a panel may show several consecutive beats. Each panel gets one picture.
For each picture write `description` in English: the setting, the action, the mood and the
composition; never ask for any text in the picture.
Name each character with what it is on first mention ("{_name_example(spec)}"), give each visible character a pose that suits its body (a real animal moves like that animal), and state the place, time of day, weather and light, kept the same as the previous picture unless the story moves on.
`cast` lists who is visible, each {{"character_id": <declared id>, "outfit": <outfit id>}}; everyone who speaks in the panel is in it.
Leave `cast` out to use the cast of the panel's beats.{places_note}
Also describe the front cover{' and the back cover' if back else ''} the same way.

Answer with this JSON shape:
{{"pages": [{{"template": "{spec.format.templates[0]}", "panels": [{{"beats": ["b1"],
 "illustration": {{"description": "...", "cast": [{{"character_id": "...", "outfit": "..."}}]{', "places": ["..."]' if spec.places else ''}}}}}]}}],
 "cover": {cover_shape}{f', "back_cover": {cover_shape}' if back else ''}}}"""

    beats = {b.id: b for b in draft.beats}

    def parse(data: object) -> PagePlan:
        body = _obj(data, "the answer")
        pages: list[Page] = []
        illustrations: list[Illustration] = []
        shown: set[str] | None = set() if spec.format.kind == "comic" else None  # beats whose words are on a panel
        for p, raw_page in enumerate(_list(body.get("pages"), "pages"), start=1):
            page_in = _obj(raw_page, f"page {p}")
            template = page_in.get("template")
            panels: list[Panel] = []
            for q, raw_panel in enumerate(_list(page_in.get("panels"), f"page {p} panels"), start=1):
                panel_in = _obj(raw_panel, f"panel {p}.{q}")
                beat_ids = _list(panel_in.get("beats"), f"panel {p}.{q} beats")
                used = [beats[i] for i in beat_ids if i in beats]
                default_cast: list[CastMember] = []
                for beat in used:
                    for m in beat.cast:
                        if all(m.character_id != d.character_id for d in default_cast):
                            default_cast.append(m)
                # the places of the panel's beats, in order of first appearance
                default_places = list(dict.fromkeys(place for beat in used for place in beat.places))
                description, cast, places = _illustration(
                    spec, panel_in.get("illustration"), f"panel {p}.{q}", default_cast, default_places)
                narration, lines = panel_text(beats, beat_ids, shown)
                cast = _with_speakers(spec, cast, lines)
                panel_id = f"panel-{p}-{q}"
                illustration_id = f"ill-{p}-{q}"
                illustrations.append(Illustration(
                    id=illustration_id, description=description, cast=cast, places=places,
                    aspect_ratio=_aspect(str(template), q - 1, width, height)))
                panels.append(Panel(
                    id=panel_id, beat_ids=beat_ids, illustration_id=illustration_id,
                    narration=narration, lines=lines,
                    bubbles=default_bubbles(panel_id, lines, bool(narration), _rtl(spec)) if spec.format.kind == "comic" else []))
            pages.append(Page(id=f"page-{p}", template=template, panels=panels))
        for kind, key, ill_id in [("cover", "cover", "cover")] + ([("back_cover", "back_cover", "back-cover")] if back else []):
            description, cast, places = _illustration(spec, body.get(key), key.replace("_", " "), [], [])
            illustrations.append(Illustration(
                id=ill_id, kind=kind, description=description, cast=cast, places=places,
                aspect_ratio=round(width / height, 3)))
        plan = PagePlan(pages=pages, illustrations=illustrations)
        _reject(validate_plan(spec, draft, plan))
        return plan

    return ask_json(llm, system, prompt, parse)
