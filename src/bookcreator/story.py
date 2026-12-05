"""Story idea -> outline -> validated scene files, via any TextBackend."""
import json
import re
from typing import Callable

from pydantic import ValidationError

from bookcreator.project import BookProject
from bookcreator.schemas import Scene
from bookcreator.text.base import TextBackend


class StoryError(Exception):
    """Story generation failed in a way the user can act on."""


SYSTEM = ("You write short, warm, simple children's picture-book stories and reply with JSON only, "
          "no commentary. Keep every sentence easy to read aloud to a small child. "
          "Do not describe the characters' hair, eyes, skin or clothes in the narration or dialog: "
          "the pictures show how they look.")

SCENE_SHAPE = """{"scenes": [{
  "id": 1,
  "narration": "one or two short sentences for the page",
  "dialog": [{"speaker": "<character name>", "text": "what they say"}],
  "image": {
    "setting": "short place and light, e.g. quiet forest, soft morning light",
    "action": "ONE short concrete visible action, e.g. two boys kneel and pet a small white cat",
    "characters": [{"name": "<character name>", "position": "left|center|right"}]
  }
}]}"""


def _extract_json(reply: str):
    fenced = re.search(r"```(?:json)?\s*(.*?)```", reply, re.S)
    text = fenced.group(1) if fenced else reply
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise ValueError("reply is not valid JSON (no JSON object found)")
    start = min(starts)
    end = max(text.rfind("}"), text.rfind("]"))
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"reply is not valid JSON: {e}") from e


def _ask(backend: TextBackend, system: str, user: str, parse: Callable, max_attempts: int, what: str):
    prompt, error = user, ""
    for _ in range(max_attempts):
        reply = backend.complete(system, prompt)
        try:
            return parse(_extract_json(reply))
        except (ValueError, ValidationError) as e:
            error = str(e)
            prompt = f"{user}\n\nYour previous reply was rejected: {error}\nReply again with corrected JSON only."
    raise StoryError(f"could not get a valid {what} after {max_attempts} attempts: {error}")


def generate_story(project: BookProject, idea: str, backend: TextBackend, pages: int = 14,
                   force: bool = False, max_attempts: int = 3) -> list[Scene]:
    if project.load_scenes() and not force:
        raise StoryError("this book already has scenes; use --force to replace them")
    names = project.list_characters()
    if not names:
        raise StoryError("add at least one character first (bookcreator character add ...)")
    cfg = project.config
    cast = "\n".join(
        f"- {n}: {c.description}; always wearing {c.outfit}"
        for n, c in ((n, project.load_character(n)) for n in names))
    header = f"Story idea: {idea}\nLanguage of all story text: {cfg.language}\nCharacters:\n{cast}\n"

    def parse_outline(data) -> dict:
        beats = data.get("beats") if isinstance(data, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get("title"), str) or not isinstance(beats, list):
            raise ValueError('expected {"title": str, "beats": [str, ...]}')
        if len(beats) != pages:
            raise ValueError(f"expected exactly {pages} beats, got {len(beats)}")
        return data

    outline = _ask(backend, SYSTEM,
                   f'{header}\nWrite an outline of exactly {pages} story beats (one per page) with a title. '
                   f'Reply as {{"title": "...", "beats": ["...", ...]}}.',
                   parse_outline, max_attempts, "outline")

    def parse_scenes(data) -> list[Scene]:
        items = data.get("scenes") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError('expected {"scenes": [...]}')
        if len(items) != len(outline["beats"]):
            raise ValueError(f"expected exactly {len(outline['beats'])} scenes, got {len(items)}")
        scenes = []
        for i, raw in enumerate(items, 1):
            raw = dict(raw, id=i)
            scene = Scene.model_validate(raw)
            for c in scene.image.characters:
                if c.name not in names:
                    raise ValueError(f"scene {i} uses unknown character '{c.name}'; use only: {', '.join(names)}")
            scenes.append(scene)
        return scenes

    scenes = _ask(backend, SYSTEM,
                  f"{header}\nTitle: {outline['title']}\nBeats:\n"
                  + "\n".join(f"{i}. {b}" for i, b in enumerate(outline["beats"], 1))
                  + f"\n\nTurn each beat into one scene, in order. Use only the characters above (1-3 per scene, "
                    f"distinct positions). Keep image.action short and concrete. "
                    f"Write narration and dialog in the story language, but ALWAYS write image.setting and image.action "
                    f"in English (they are prompts for an English-only image model). Reply in exactly this shape:\n{SCENE_SHAPE}",
                  parse_scenes, max_attempts, "scene list")

    for old in (project.root / "scenes").glob("*.yaml"):
        old.unlink()
    for s in scenes:
        project.save_scene(s)
    project.save_config(cfg.model_copy(update={"title": outline["title"]}))
    return scenes
