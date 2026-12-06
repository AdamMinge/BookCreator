"""Fingerprints and staleness: what is fresh, stale or accepted-as-is, and where the book stands.

A fingerprint is a hash of only the inputs that affect a result. Staleness is fingerprint
inequality, so changing an earlier input never deletes anything: dependent items are just marked
stale and the user decides. "Accept as is" records the current fingerprint, which keeps a stale
item usable until its inputs change again.

Illustration candidates carry the fingerprint they were generated from in
`metadata["fingerprint"]` (`Candidate.fingerprint` is the hash of the image bytes, used by export).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from bookcreator.core.models import Accepted, BookSpec, Character, PagePlan, StylePreset
from bookcreator.core.store import BookError, BookStore, sha256_file

PROMPT_VERSION = 1

Status = Literal["missing", "fresh", "stale", "accepted"]

_REFERENCES_PREFIX = "references/"
_ILLUSTRATION_PREFIX = "illustration/"


def fingerprint(obj: Any) -> str:
    """SHA-256 of the canonical JSON of `obj` (sorted keys, compact, unescaped unicode)."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def style_image_fields(style: StylePreset) -> dict:
    """The parts of a style that change how images look (not its name, sample or version)."""
    return {
        "prompt": style.prompt,
        "avoid": style.avoid,
        "palette": list(style.palette),
        "local": style.local,
        "openai_prompt": style.openai_prompt,
    }


# ------------------------------------------------------------------------ lookups


def _character(store: BookStore, character_id: str) -> Character | None:
    return next((c for c in store.spec.characters if c.id == character_id), None)


def _current_plan(store: BookStore) -> PagePlan | None:
    plan = store.load_revision("plan")
    if plan is not None and not isinstance(plan, PagePlan):
        raise BookError("The current page plan is not a page plan")
    return plan


def _photo_hash(store: BookStore, rel: str) -> str:
    try:
        return sha256_file(store.path(rel))
    except (OSError, BookError):
        return "missing"


def _local_quality(spec: BookSpec) -> dict:
    """The local quality setting, as an input of a local book's pictures.

    Left out for OpenAI books (it does nothing there) and for the default "balanced" (what
    every local picture was made with before the setting existed), so switching providers or
    opening an older book stales nothing; any other quality changes a local picture."""
    generation = spec.generation
    if generation.image_provider != "local" or generation.local_quality == "balanced":
        return {}
    value: dict = {"preset": generation.local_quality}
    if generation.local_quality == "custom":
        value.update(
            steps=generation.local_steps,
            size=generation.local_size,
            ref_size=generation.local_ref_size,
        )
    return {"quality": value}


def photo_paths_used(spec: BookSpec, character: Character) -> list[str]:
    """The photos that really go into a character's pictures: all of them for a local engine
    (they stay on this computer), only those of a character who allows it for OpenAI.

    The one rule for both the prompts (what is attached) and the fingerprints (what counts)."""
    if spec.generation.image_provider == "local" or character.use_photos_with_openai:
        return list(character.photos)
    return []


# ------------------------------------------------------------------ fingerprints


def _reference_inputs(store: BookStore, character_id: str) -> dict:
    character = _character(store, character_id)
    if character is None:
        raise BookError(f"No character {character_id!r} in this book")
    photos = photo_paths_used(store.spec, character)
    return {
        "description": character.description,
        "kind": character.kind,
        "outfits": character.outfits,
        "default_outfit": character.default_outfit,  # the references show this outfit
        # only photos that are really used count, and so does the fact that they are used
        "photos_used": bool(photos),
        "photos": sorted(_photo_hash(store, rel) for rel in photos),
        "style": style_image_fields(store.spec.style),
        **_local_quality(store.spec),
    }


def reference_inputs_fingerprint(store: BookStore, character_id: str) -> str:
    """Inputs of a character's reference images; stored in `ReferenceSet` when approved."""
    return fingerprint(_reference_inputs(store, character_id))


def reference_input_parts(store: BookStore, character_id: str) -> dict[str, str]:
    """One hash per input of the references (kept in `ReferenceSet.inputs` to explain staleness)."""
    return {key: fingerprint(value) for key, value in _reference_inputs(store, character_id).items()}


def _cast_inputs(store: BookStore, character_id: str, outfit: str) -> dict:
    character = _character(store, character_id)
    if character is None:
        return {"character": character_id, "missing": True}
    references = store.state.references.get(character_id)
    return {
        "character": character_id,
        "description": character.description,
        "outfit": character.outfits.get(outfit),
        # photos shape the references, so a change of the photos in use stales the scenes too
        "photos": sorted(
            _photo_hash(store, rel) for rel in photo_paths_used(store.spec, character)
        ),
        "references": references.hashes if references else None,
    }


def _illustration_inputs(store: BookStore, illustration_id: str) -> dict:
    plan = _current_plan(store)
    illustration = None
    if plan is not None:
        illustration = next((i for i in plan.illustrations if i.id == illustration_id), None)
    if illustration is None:
        raise BookError(f"No illustration {illustration_id!r} in the current page plan")
    return {
        "description": illustration.description,
        "aspect_ratio": illustration.aspect_ratio,
        "cast": [_cast_inputs(store, m.character_id, m.outfit) for m in illustration.cast],
        "style": style_image_fields(store.spec.style),
        "prompt_version": PROMPT_VERSION,
        **_local_quality(store.spec),
    }


def illustration_fingerprint(store: BookStore, illustration_id: str) -> str:
    """Inputs of one illustration. Excludes provider, model and narration on purpose."""
    return fingerprint(_illustration_inputs(store, illustration_id))


def illustration_input_parts(store: BookStore, illustration_id: str) -> dict[str, str]:
    """One hash per input of an illustration (kept with each picture, to explain staleness):
    the description, the shape, the art style, and one for each character in the picture."""
    inputs = _illustration_inputs(store, illustration_id)
    cast = inputs.pop("cast")
    parts = {key: fingerprint(value) for key, value in inputs.items()}
    by_character: dict[str, list] = {}
    for entry in cast:
        by_character.setdefault(entry["character"], []).append(entry)
    for character_id, entries in by_character.items():
        parts[f"cast:{character_id}"] = fingerprint(entries)
    parts["cast"] = fingerprint([e["character"] for e in cast])  # who is in it, and in what order
    return parts


# ---------------------------------------------------------------------- statuses


def _status(
    store: BookStore, key: str, recorded: str | None, current: str, candidate_id: str | None = None
) -> Status:
    if recorded is None:
        return "missing"
    if recorded == current:
        return "fresh"
    accepted = store.state.accepted_stale.get(key)
    if accepted is not None and accepted.fingerprint == current and accepted.candidate_id == candidate_id:
        return "accepted"
    return "stale"


def references_status(store: BookStore, character_id: str) -> Status:
    references = store.state.references.get(character_id)
    if references is None:
        return "missing"
    return _status(
        store,
        f"{_REFERENCES_PREFIX}{character_id}",
        references.fingerprint,
        reference_inputs_fingerprint(store, character_id),
    )


_INPUT_WORDS = {
    "description": "description",
    "kind": "kind",
    "outfits": "outfits",
    "default_outfit": "default outfit",
    "photos": "photos",
    "photos_used": "photo use",
    "style": "art style",
    "quality": "quality setting",
}


def references_stale_reason(store: BookStore, character_id: str) -> str | None:
    """Why the approved references are stale, in words for the author; None unless they are."""
    if references_status(store, character_id) != "stale":
        return None
    approved = store.state.references[character_id].inputs
    current = reference_input_parts(store, character_id)
    # an input only one side has (the quality setting comes and goes) changed as well
    keys = dict.fromkeys([*current, *approved]) if approved else {}
    changed = [_INPUT_WORDS.get(key, key) for key in keys if approved.get(key) != current.get(key)]
    if "photo use" in changed and "photos" in changed:
        changed.remove("photos")  # one clear word for turning photos on or off
    if not changed:  # approved before the inputs were kept, or from candidates made earlier
        return (
            "The chosen pictures were made before the description, outfits, photos or art style "
            "changed."
        )
    names = changed[0] if len(changed) == 1 else ", ".join(changed[:-1]) + f" and {changed[-1]}"
    return f"The {names} changed after these references were approved."


def illustration_status(store: BookStore, illustration_id: str) -> Status:
    key = f"{_ILLUSTRATION_PREFIX}{illustration_id}"
    current = illustration_fingerprint(store, illustration_id)
    selected = store.selected(key)
    if selected is None:
        return "missing"
    # A candidate without a recorded fingerprint can never match, so it reads as stale.
    return _status(store, key, str(selected.metadata.get("fingerprint", "")), current, selected.id)


def illustration_stale_reason(store: BookStore, illustration_id: str) -> str | None:
    """Why the chosen picture is stale, in words for the author; None unless it is."""
    if illustration_status(store, illustration_id) != "stale":
        return None
    selected = store.selected(f"{_ILLUSTRATION_PREFIX}{illustration_id}")
    made_from = selected.metadata.get("fingerprint_parts") if selected else None
    if not isinstance(made_from, dict):  # made before the inputs were kept
        return "This picture was made before the scene, its characters or the art style changed."
    current = illustration_input_parts(store, illustration_id)
    names = {c.id: c.name for c in store.spec.characters}
    changed: list[str] = []
    for key in dict.fromkeys([*current, *made_from]):
        if current.get(key) == made_from.get(key):
            continue
        if key == "description":
            changed.append("scene description")
        elif key == "aspect_ratio":
            changed.append("picture shape")
        elif key == "style":
            changed.append("art style")
        elif key == "quality":
            changed.append("quality setting")
        elif key.startswith("cast:"):
            if key in current and key in made_from:  # the same character, changed
                who = key.removeprefix("cast:")
                changed.append(f"look of {names.get(who, who)}")
            else:
                changed.append("characters in the scene")
        elif key == "cast":
            changed.append("characters in the scene")
    if not changed:
        return "This picture was made before the scene, its characters or the art style changed."
    changed = list(dict.fromkeys(changed))
    text = changed[0] if len(changed) == 1 else ", ".join(changed[:-1]) + f" and {changed[-1]}"
    return f"The {text} changed after this picture was made."


def accept_stale(store: BookStore, target_key: str) -> None:
    """Keep a stale item usable ("accept as is") until its inputs change again.

    A picture is accepted as it is now: only the chosen candidate, under today's inputs."""
    candidate_id = None
    if target_key.startswith(_REFERENCES_PREFIX):
        character_id = target_key[len(_REFERENCES_PREFIX) :]
        if _character(store, character_id) is None:
            raise BookError(f"No character {character_id!r} in this book")
        if references_status(store, character_id) == "missing":
            raise BookError(f"{character_id} has no approved references to accept")
        current = reference_inputs_fingerprint(store, character_id)
    elif target_key.startswith(_ILLUSTRATION_PREFIX):
        illustration_id = target_key[len(_ILLUSTRATION_PREFIX) :]
        if illustration_status(store, illustration_id) == "missing":
            raise BookError(f"Illustration {illustration_id} has no chosen image to accept")
        current = illustration_fingerprint(store, illustration_id)
        candidate_id = store.selected(target_key).id  # type: ignore[union-attr]
    else:
        raise BookError(f"Cannot accept {target_key!r} as is")
    store.state.accepted_stale[target_key] = Accepted(fingerprint=current, candidate_id=candidate_id)
    store.save_state()


def forget_acceptance(store: BookStore, target_key: str) -> None:
    """Clear "accept as is" (making new versions of a picture ends it)."""
    if store.state.accepted_stale.pop(target_key, None) is not None:
        store.save_state()


# ---------------------------------------------------------------------- progress


def _story_written(store: BookStore) -> bool:
    """A story with beats; an outline alone is only the first half of the Story step."""
    draft = store.load_revision("story")
    return draft is not None and bool(draft.beats)


def book_progress(store: BookStore) -> dict:
    """Where the book stands: the next unfinished step and a one-line label for it."""
    characters = store.spec.characters
    ref_statuses = [references_status(store, c.id) for c in characters]
    plan = _current_plan(store)
    ill_statuses = [illustration_status(store, i.id) for i in plan.illustrations] if plan else []

    usable = ("fresh", "accepted")
    chars_ready = sum(s in usable for s in ref_statuses)
    chosen = sum(s in usable for s in ill_statuses)
    stale = sum(s == "stale" for s in ref_statuses + ill_statuses)

    if not characters or chars_ready < len(characters):
        step, done, total = "characters", chars_ready, len(characters)
        label = f"Characters {done}/{total} ready" if characters else "Add your characters"
    elif not _story_written(store):
        step, done, total, label = "story", 0, 1, "Write the story"
    elif plan is None:
        step, done, total, label = "pages", 0, 1, "Plan the pages"
    elif chosen < len(ill_statuses):
        step, done, total = "illustrations", chosen, len(ill_statuses)
        label = f"Illustrations {done}/{total} chosen"
    else:
        # Nothing in the store records unfinished layout, so a complete book is ready to export.
        step, done, total, label = "export", chosen, len(ill_statuses), "Ready to export"

    return {"step": step, "chosen": done, "total": total, "stale": stale, "label": label}
