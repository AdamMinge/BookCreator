"""The picture checker: ask a local vision model who is in a made picture, and judge the answer.

The model (`MODELS["checker"]`, run by the local AI engine) only lists what it sees: every person
and animal, each with its type, species and three yes/no flags (prompt v2 of the Task 1 spike,
`docs/superpowers/notes/2026-12-07-checker-spike.md`). The app compares that list with the
picture's cast by fixed rules (`judge`, spec section 4); there is no judgment in the model:

- people: as many as the human characters (an animal character drawn like a person is that
  animal, not a person);
- each animal character: an animal of its species is there; a second one is a duplicate; for a
  real animal, it wears no clothes and has no human face (whether it is on four legs is asked
  but not judged: the model reads a sitting dog as not on four legs);
- other animals (a robin, deer in the background) are allowed; "other" figures are counted only;
- each "other" character (a robot, a fairy) accounts for one figure no other character does, a
  person first (the model sees a fairy as a person), and is not judged;
- an unreadable answer is "unsure" (counted as passed, with a note); a cut-off one (the model
  looped) is judged on the figures it wrote whole, where only "looks like a person" fails and a
  missing or extra figure makes it "unsure".

Kinds of animal come from prompts.py's table: "dog" matches "golden retriever dog", "bear" a
"brown bear cub", "bird" a robin.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
from PIL import Image

from bookcreator.core.models import BookSpec, Character, Illustration
from bookcreator.engine import local_http
from bookcreator.images.base import GenerationError
from bookcreator.images.prompts import same_species, species_of, what_it_is

if TYPE_CHECKING:
    from bookcreator.engine.runtime import LocalEngine

log = logging.getLogger(__name__)

CheckStatus = Literal["passed", "failed", "unsure"]

# Prompt v2 of the Task 1 spike, word for word: the model is not told the cast, it reports what
# is drawn. ("looks" and "where" make it describe each figure and walk through the picture before
# it classifies; they are not judged.)
CHECK_PROMPT = """You check an illustration from a children's picture book. Pictures made by a \
computer often have mistakes: an animal drawn with a human body (standing upright in clothes), a \
person drawn with an animal's head or body, or the same character drawn twice. Report what is \
really drawn, not what the story should show.

List every person and every animal you can see, including small, partly hidden and background \
ones, from left to right. Count each figure once; a figure that is half person, half animal is \
one figure.

For each figure give:
- "looks": a few words on what it looks like (for example "dog with a human body in a hoodie \
and jeans", "woman with glasses", "small bird on a branch").
- "where": where it is (for example "left foreground", "middle background").
- "type": "person" for a human being; "animal" for an animal, also when the animal is drawn \
like a person (an animal head on a human body, or an animal standing upright in clothes); \
"other" for anything else (a robot, a dragon, a ghost).
- "species": for an animal, its kind in one or two words (for example "dog", "squirrel", \
"deer", "robin"); for a person, "human".
- "on_four_legs": true if the animal stands, walks, sits or lies like a real four-legged \
animal; false if it stands, walks or sits upright like a person, or has a human body.
- "wears_clothes": true if it wears clothes such as a hoodie, jacket, vest, trousers, dress or \
shoes. Collars, harnesses and leashes are not clothes.
- "human_face": true if the face is a human face or has human features; false for a normal \
animal face.

Answer with JSON only, in this shape:
{"figures": [{"looks": "...", "where": "...", "type": "person", "species": "human", \
"on_four_legs": false, "wears_clothes": true, "human_face": true}]}"""

FIGURE_TYPES = ("person", "animal", "other")
# The shape of the answer, given to the engine as `format` (structured output). It holds "looks"
# and "where" too, first, because the prompt asks for them and the grammar would forbid them.
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "figures": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "looks": {"type": "string"},
                    "where": {"type": "string"},
                    "type": {"type": "string", "enum": list(FIGURE_TYPES)},
                    "species": {"type": "string"},
                    "on_four_legs": {"type": "boolean"},
                    "wears_clothes": {"type": "boolean"},
                    "human_face": {"type": "boolean"},
                },
                "required": [
                    "looks", "where", "type", "species", "on_four_legs", "wears_clothes", "human_face",
                ],  # fmt: skip
            },
        }
    },
    "required": ["figures"],
}

MAX_PIXELS = 1024 * 1024  # a larger picture is made smaller first (as in the spike)
# The longest answer (the spike's max_new_tokens): a model that loops (the same tree listed over
# and over) stops there, and its cut-off answer is "unsure", instead of taking half a minute.
MAX_ANSWER_TOKENS = 600
# Ollama's repeat penalty (1.0 is none); see the spike notes, Task 7, for the measured values.
REPEAT_PENALTY = 1.0
KEEP_ALIVE = "5m"  # the checker stays loaded between the checks of a batch
CHECK_TIMEOUT = 300.0  # seconds for one check: a cold first load took 48 s, an answer up to ~20 s
UNREADABLE = "The checker's answer could not be read"
CUT_OFF = "The checker's answer was cut off"


@dataclass(frozen=True)
class Figure:
    """One person or animal the checker saw. A flag is None when its answer was not a yes/no."""

    type: str  # "person" | "animal" | "other"
    species: str
    on_four_legs: bool | None
    wears_clothes: bool | None
    human_face: bool | None


@dataclass(frozen=True)
class CastEntry:
    """A character of the picture, as the rules need it. `species` is what it is, without the
    article ("golden retriever dog", "girl")."""

    name: str
    kind: str  # "human" | "animal" | "other"
    animal_body: str  # "real" | "storybook"
    species: str


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "problems": list(self.problems)}

    @classmethod
    def from_dict(cls, data: Any) -> CheckResult | None:
        """A result from `{"status", "problems"}`, or None when `data` is not one."""
        if not isinstance(data, dict) or data.get("status") not in ("passed", "failed", "unsure"):
            return None
        problems = data.get("problems") or []
        if not isinstance(problems, list):
            return None
        return cls(data["status"], [str(p) for p in problems])


# ------------------------------------------------------------------ the cast


def cast_entries(spec: BookSpec, illustration: Illustration) -> list[CastEntry]:
    """The picture's characters, each once, in the order of its cast. A character with no
    `looks` is read from its description. An id the book no longer has is left out."""
    characters = {c.id: c for c in spec.characters}
    entries: list[CastEntry] = []
    seen: set[str] = set()
    for member in illustration.cast:
        character = characters.get(member.character_id)
        if character is None or character.id in seen:
            continue
        seen.add(character.id)
        entries.append(_entry(character))
    return entries


def _entry(character: Character) -> CastEntry:
    if not character.looks.strip() and character.description.strip():
        character = character.model_copy(update={"looks": character.description})
    what = what_it_is(character)
    return CastEntry(
        name=character.name,
        kind=character.kind,
        animal_body=character.animal_body,
        species=what.partition(" ")[2] or what,
    )


# ------------------------------------------------------------------ species

# The kinds of animal and their other names are prompts.py's table (`species_of`,
# `same_species`): "dog" matches "golden retriever dog", "bear" a "brown bear cub", "bird" a
# robin. These are only for the wording of the problems.
_PLURALS = {"mouse": "mice", "sheep": "sheep", "deer": "deer", "fish": "fish", "goose": "geese"}


def species_matches(figure_species: str, cast_species: str) -> bool:
    """Whether a figure's species names the cast animal's kind (see `prompts.same_species`)."""
    return same_species(figure_species, cast_species)


def _plural(noun: str) -> str:
    if noun in _PLURALS:
        return _PLURALS[noun]
    if noun.endswith(("s", "x", "ch", "sh")):
        return noun + "es"
    if noun.endswith("y") and noun[-2:-1] not in "aeiou":
        return noun[:-1] + "ies"
    return noun + "s"


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# ------------------------------------------------------------------ the answer


def _flag(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no"):
        return False
    return None


def _figure(f: dict[str, Any]) -> Figure:
    return Figure(
        type=f["type"],
        species=str(f.get("species") or "").strip().lower(),
        on_four_legs=_flag(f.get("on_four_legs")),
        wears_clothes=_flag(f.get("wears_clothes")),
        human_face=_flag(f.get("human_face")),
    )


def _whole_figures(text: str) -> list[dict[str, Any]]:
    """The figure objects written whole in a cut-off answer: those of its list of figures, read
    one after another until one breaks off."""
    key = re.search(r'"figures"\s*:\s*\[', text)
    if key:
        at = key.end()
    else:
        stripped = text.find("[")
        if stripped < 0:
            return []
        at = stripped + 1
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    while True:
        while at < len(text) and text[at] in " \t\r\n,":
            at += 1
        try:
            value, at = decoder.raw_decode(text, at)
        except ValueError:
            return found
        if not isinstance(value, dict):
            return found
        found.append(value)


def read_answer(text: str) -> tuple[list[Figure] | None, bool]:
    """(the figures of the checker's answer or None when it cannot be read, whether it was cut
    off).

    Reads the text from the first "{" or "[" to the last "}" or "]" (code fences and words around
    the JSON are ignored), as `{"figures": [...]}` or a bare list, keeping the figures of a known
    type. The species is lower-cased; a flag may be true/false or "yes"/"no", else it is None.

    An answer that does not load (a model that loops is cut off at `MAX_ANSWER_TOKENS`) gives the
    figures written whole before the break, and is cut off; with none, it cannot be read.
    """
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start < 0:
        return None, False
    try:
        if end < start:
            raise ValueError("no end")
        data = json.loads(text[start : end + 1])
    except ValueError:
        whole = [_figure(f) for f in _whole_figures(text[start:]) if f.get("type") in FIGURE_TYPES]
        return (whole, True) if whole else (None, False)
    figures = data.get("figures") if isinstance(data, dict) else data
    if not isinstance(figures, list):
        return None, False
    return [_figure(f) for f in figures if isinstance(f, dict) and f.get("type") in FIGURE_TYPES], False


def parse_answer(text: str) -> list[Figure] | None:
    """The figures of the checker's answer, or None when it cannot be read (see `read_answer`)."""
    return read_answer(text)[0]


# ------------------------------------------------------------------ the rules


def _looks_like_a_person(figure: Figure) -> bool:
    """A real animal drawn like a person: typed a person, in clothes, or with a human face.
    `on_four_legs` is asked (it makes the model look at the body) but not judged: the model
    reads a sitting or lying dog as not on four legs."""
    return figure.type == "person" or figure.wears_clothes is True or figure.human_face is True


def judge(figures: list[Figure] | None, cast: list[CastEntry], *, cut_off: bool = False) -> CheckResult:
    """Compare what the checker saw with the picture's cast (see the module's rules). Each
    problem is a plain sentence: "1 extra person", "Ruby is missing", "Ruby looks like a person",
    "A second dog (Ruby appears twice?)".

    `cut_off`: the figures are those written whole before the answer broke off (the model
    looped), so the figures after the break are unknown and the loop may repeat one. Only "looks
    like a person" fails then; a missing or extra figure makes the check "unsure"."""
    if figures is None:
        return CheckResult("unsure", [UNREADABLE])
    counts: list[str] = []  # missing and extra figures
    looks: list[str] = []  # animal characters drawn like people
    claimed: set[int] = set()  # figures that are a character, whatever their type

    # Animal characters of a known kind, grouped by kind (two dogs in the cast share them).
    groups: dict[str, list[CastEntry]] = {}
    generic: list[CastEntry] = []
    for entry in cast:
        if entry.kind != "animal":
            continue
        kind = species_of(entry.species)
        if kind is None:
            generic.append(entry)
        else:
            groups.setdefault(kind, []).append(entry)
    animal_counts: list[str] = []
    for kind, members in groups.items():
        found = [i for i, f in enumerate(figures) if species_matches(f.species, members[0].species)]
        claimed.update(found)
        missing_or_extra, like_people = _group_problems(kind, members, [figures[i] for i in found])
        animal_counts += missing_or_extra
        looks += like_people
    for entry in generic:  # any animal will do; one each
        free = next((i for i, f in enumerate(figures) if f.type == "animal" and i not in claimed), None)
        if free is None:
            animal_counts.append(f"{entry.name} is missing")
        else:
            claimed.add(free)
    # An "other" character (a robot, a fairy) is counted, not judged: it is one figure that no
    # other character accounts for, a person beyond the human characters first (the model sees a
    # fairy as a person), else an animal or "other" figure.
    humans = [entry.name for entry in cast if entry.kind == "human"]
    people = sum(1 for i, f in enumerate(figures) if f.type == "person" and i not in claimed)
    for entry in cast:
        if entry.kind != "other":
            continue
        if people > len(humans):
            people -= 1
            continue
        free = next((i for i, f in enumerate(figures) if f.type != "person" and i not in claimed), None)
        if free is not None:
            claimed.add(free)

    if people > len(humans):
        extra = people - len(humans)
        counts.append(f"{extra} extra {'person' if extra == 1 else 'people'}")
    elif people < len(humans):
        if people == 0:
            counts += [f"{name} is missing" for name in humans]
        else:
            missing = len(humans) - people
            counts.append(f"{missing} of {_and(humans)} {'is' if missing == 1 else 'are'} missing")
    counts += animal_counts
    if cut_off:
        if looks:
            return CheckResult("failed", list(dict.fromkeys(looks)))
        if counts:
            return CheckResult("unsure", [CUT_OFF])
        return CheckResult("passed", [])
    problems = list(dict.fromkeys(counts + looks))
    return CheckResult("failed" if problems else "passed", problems)


def _group_problems(kind: str, members: list[CastEntry], found: list[Figure]) -> tuple[list[str], list[str]]:
    """(missing and extra figures, drawn like a person) for the figures of one kind of animal
    against the characters of that kind."""
    names = [m.name for m in members]
    if not found:
        return [f"{name} is missing" for name in names], []
    counts: list[str] = []
    if len(found) < len(members):
        missing = len(members) - len(found)
        counts.append(f"{missing} of {_and(names)} {'is' if missing == 1 else 'are'} missing")
    extra = len(found) - len(members)
    if extra > 0 and len(members) == 1:
        counts.append(
            f"A second {kind} ({names[0]} appears twice?)"
            if extra == 1
            else f"{extra} more {_plural(kind)} ({names[0]} appears {extra + 1} times?)"
        )
    elif extra > 0:
        counts.append(f"{extra} extra {kind if extra == 1 else _plural(kind)}")
    # A real animal must look like one; with storybook ones of the same kind, the figures cannot
    # be told apart, so only an all-real group is held to it.
    looks: list[str] = []
    if all(m.animal_body == "real" for m in members) and any(_looks_like_a_person(f) for f in found):
        looks.append(
            f"{names[0]} looks like a person" if len(members) == 1 else f"One of {_and(names)} looks like a person"
        )
    return counts, looks


# ------------------------------------------------------------------ the engine client


def _picture(png_path: Path) -> str:
    """The picture as base64, made smaller first if it has more than `MAX_PIXELS`."""
    try:
        data = Path(png_path).read_bytes()
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            if width * height > MAX_PIXELS:
                scale = math.sqrt(MAX_PIXELS / (width * height))
                size = (max(1, int(width * scale)), max(1, int(height * scale)))
                buffer = io.BytesIO()
                image.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(buffer, "PNG")
                data = buffer.getvalue()
    except (OSError, ValueError) as exc:
        raise GenerationError(f"The picture to check could not be read ({type(exc).__name__}).", "invalid") from None
    return base64.b64encode(data).decode("ascii")


class PictureChecker:
    """Checks made pictures with the checker model in the local AI engine (which it starts when
    needed). It keeps the model loaded between checks for `KEEP_ALIVE`; `release` lets go of it
    at once, so the picture model can have the graphics card."""

    def __init__(
        self,
        engine: LocalEngine,
        *,
        timeout: float = CHECK_TIMEOUT,
        repeat_penalty: float = REPEAT_PENALTY,
    ) -> None:
        from bookcreator.engine.models import MODELS

        self._engine = engine
        self.repeat_penalty = repeat_penalty
        self.model = MODELS["checker"].tag
        self.timeout = timeout

    def check(self, png_path: Path, cast: list[CastEntry], *, illustration_id: str | None = None) -> CheckResult:
        """Ask the checker who is in the picture and judge the answer against `cast`.

        Raises `GenerationError` ("unknown") when the engine cannot run or cannot be reached or
        answers with an error; an answer that cannot be read is "unsure". (`illustration_id` is
        for the fake checker of test mode; this one does not need it.)"""
        from bookcreator.engine.runtime import EngineError

        image = _picture(png_path)
        try:
            base_url = self._engine.ensure_running()
        except EngineError as exc:
            raise GenerationError(str(exc), "unknown") from None
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": CHECK_PROMPT, "images": [image]}],
            "format": ANSWER_SCHEMA,
            "stream": False,
            "options": {
                "temperature": 0,
                "num_predict": MAX_ANSWER_TOKENS,
                "repeat_penalty": self.repeat_penalty,
            },
            "keep_alive": KEEP_ALIVE,
        }
        try:
            with local_http.client(timeout=httpx.Timeout(self.timeout, connect=10.0)) as client:
                response = client.post(f"{base_url}/api/chat", json=body)
        except httpx.HTTPError as exc:
            raise GenerationError(
                f"The picture checker could not be reached ({type(exc).__name__}).", "unknown"
            ) from None
        if response.status_code != 200:
            error = _error(response)
            raise GenerationError(
                f"The picture checker failed (the engine answered {response.status_code}"
                f"{': ' + error if error else ''}).",
                "unknown",
            )
        try:
            content = response.json()["message"]["content"]
        except (ValueError, KeyError, TypeError):
            content = None
        figures, cut_off = read_answer(content) if isinstance(content, str) else (None, False)
        if figures is None or cut_off:
            log.warning("The picture checker's answer could not be read whole: %.300r", content)
        return judge(figures, cast, cut_off=cut_off)

    def release(self) -> None:
        """Unload the checker model (`keep_alive: 0`) and wait until it has left the graphics
        card (the picture model loads next). Does nothing when the engine is not running; never
        raises."""
        url = self._engine.running_url()
        if url is None:
            return
        try:
            with local_http.client(timeout=30.0) as client:
                client.post(f"{url}/api/generate", json={"model": self.model, "keep_alive": 0})
        except httpx.HTTPError:
            log.warning("Could not unload the picture checker", exc_info=True)
            return
        self._engine.wait_unloaded(self.model)


def _error(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return ""
    return str(error)[:200] if error else ""
