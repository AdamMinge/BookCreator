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


def _quality_value(quality: Any, steps: Any = None, size: Any = None, ref_size: Any = None) -> dict:
    value: dict = {"preset": quality}
    if quality == "custom":
        value.update(steps=steps, size=size, ref_size=ref_size)
    return value


def local_quality(spec: BookSpec) -> dict | None:
    """The local quality setting a local book's pictures are made with; None for other books."""
    generation = spec.generation
    if generation.image_provider != "local":
        return None
    return _quality_value(
        generation.local_quality,
        generation.local_steps,
        generation.local_size,
        generation.local_ref_size,
    )


def recorded_quality(metadata: dict) -> dict | None:
    """The local quality a picture was made with (the queue keeps `options["local"]` with it);
    None for a picture another provider made."""
    made_with = metadata.get("local")
    if isinstance(made_with, dict):
        return _quality_value(
            made_with.get("quality"),
            made_with.get("steps"),
            made_with.get("size"),
            made_with.get("ref_size"),
        )
    if metadata.get("provider") == "local":  # made before the setting was kept
        return _quality_value("balanced")
    return None


def photo_paths_used(spec: BookSpec, character: Character, provider: str | None = None) -> list[str]:
    """The photos that really go into a character's pictures: all of them for a local engine
    (they stay on this computer), only those of a character who allows it for OpenAI.

    `provider` is the one the pictures are made (or were made) under; None is the current one.
    The one rule for both the prompts (what is attached) and the fingerprints (what counts)."""
    if provider is None:
        provider = spec.generation.image_provider
    if provider == "local" or character.use_photos_with_openai:
        return list(character.photos)
    return []


def known_provider(value: Any) -> Literal["openai", "local"] | None:
    """`value` if it names an image provider a book can use (a test's fake provider does not)."""
    return value if value in ("openai", "local") else None


def recorded_provider(store: BookStore, character_id: str) -> Literal["openai", "local"] | None:
    """The provider a character's approved references were made under: the one kept with them,
    else the one in the metadata of the chosen design they came from. None when neither is
    known (the current provider is then the best guess)."""
    references = store.state.references.get(character_id)
    if references is None:
        return None
    if references.provider is not None:
        return references.provider
    canonical = references.hashes.get("canonical")
    for candidate in store.candidates(f"design/{character_id}"):
        if candidate.fingerprint == canonical:
            return known_provider(candidate.metadata.get("provider"))
    return None


# ------------------------------------------------------------------ fingerprints


def _reference_inputs(store: BookStore, character_id: str, provider: str | None = None) -> dict:
    character = _character(store, character_id)
    if character is None:
        raise BookError(f"No character {character_id!r} in this book")
    photos = photo_paths_used(store.spec, character, provider)
    return {
        "description": character.description,
        "kind": character.kind,
        "outfits": character.outfits,
        "default_outfit": character.default_outfit,  # the references show this outfit
        # only photos that are really used count, and so does the fact that they are used
        "photos_used": bool(photos),
        "photos": sorted(_photo_hash(store, rel) for rel in photos),
        "style": style_image_fields(store.spec.style),
    }


def reference_inputs_fingerprint(
    store: BookStore, character_id: str, provider: str | None = None
) -> str:
    """Inputs of a character's reference images; stored in `ReferenceSet` when approved.

    `provider` is the one the images are made under; None is the current one (new designs)."""
    return fingerprint(_reference_inputs(store, character_id, provider))


def reference_input_parts(
    store: BookStore, character_id: str, provider: str | None = None
) -> dict[str, str]:
    """One hash per input of the references (kept in `ReferenceSet.inputs` to explain staleness)."""
    inputs = _reference_inputs(store, character_id, provider)
    return {key: fingerprint(value) for key, value in inputs.items()}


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
            _photo_hash(store, rel)
            for rel in photo_paths_used(store.spec, character, recorded_provider(store, character_id))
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
    }


def illustration_fingerprint(store: BookStore, illustration_id: str) -> str:
    """Inputs of one illustration. Excludes provider, model and narration on purpose.

    The local quality setting is not in it either: it counts only between a picture the local
    engine made and a local book (see `illustration_keys`), so switching providers stales
    nothing."""
    return fingerprint(_illustration_inputs(store, illustration_id))


def illustration_keys(
    store: BookStore, illustration_id: str, metadata: dict, current: str | None = None
) -> tuple[str, str]:
    """(made from, now) for one picture of an illustration: equal when it is up to date.

    Both are the illustration fingerprint, unless the picture was made locally at another
    quality than a local book now asks for: then each side also carries its quality."""
    if current is None:
        current = illustration_fingerprint(store, illustration_id)
    recorded = str(metadata.get("fingerprint", ""))  # none recorded never matches
    then, now = recorded_quality(metadata), local_quality(store.spec)
    if then is not None and now is not None and then != now:
        return fingerprint([recorded, then]), fingerprint([current, now])
    return recorded, current


def made_from_current_inputs(
    store: BookStore, illustration_id: str, metadata: dict, current: str | None = None
) -> bool:
    """True when a picture (chosen or not) was made from what the illustration is now."""
    recorded, now = illustration_keys(store, illustration_id, metadata, current)
    return recorded == now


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
    recorded = references.fingerprint
    # judged as it was made: a switch of image provider changes nothing about these references
    current = reference_inputs_fingerprint(store, character_id, recorded_provider(store, character_id))
    if recorded != current and _approved_before_quality_left(store, character_id):
        recorded = current
    return _status(store, f"{_REFERENCES_PREFIX}{character_id}", recorded, current)


def _approved_before_quality_left(store: BookStore, character_id: str) -> bool:
    """An approval from the first local build, which counted the quality setting in the
    references: fresh when every other input is what it is now."""
    inputs = dict(store.state.references[character_id].inputs)
    if inputs.pop("quality", None) is None:
        return False
    return inputs == reference_input_parts(store, character_id, recorded_provider(store, character_id))


_INPUT_WORDS = {
    "description": "description",
    "kind": "kind",
    "outfits": "outfits",
    "default_outfit": "default outfit",
    "photos": "photos",
    "photos_used": "photo use",
    "style": "art style",
}


def references_stale_reason(store: BookStore, character_id: str) -> str | None:
    """Why the approved references are stale, in words for the author; None unless they are."""
    if references_status(store, character_id) != "stale":
        return None
    approved = store.state.references[character_id].inputs
    current = reference_input_parts(store, character_id, recorded_provider(store, character_id))
    # only inputs both sides have: an older approval simply lacks the ones added since
    changed = [
        _INPUT_WORDS.get(key, key)
        for key in current
        if key in approved and approved[key] != current[key]
    ]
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
    recorded, now = illustration_keys(store, illustration_id, selected.metadata, current)
    return _status(store, key, recorded, now, selected.id)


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
    then, now = recorded_quality(selected.metadata), local_quality(store.spec)  # type: ignore[union-attr]
    if then is not None and now is not None and then != now:
        changed.append("quality setting")
    for key in dict.fromkeys([*current, *made_from]):
        if current.get(key) == made_from.get(key):
            continue
        if key == "description":
            changed.append("scene description")
        elif key == "aspect_ratio":
            changed.append("picture shape")
        elif key == "style":
            changed.append("art style")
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
        current = reference_inputs_fingerprint(
            store, character_id, recorded_provider(store, character_id)
        )
    elif target_key.startswith(_ILLUSTRATION_PREFIX):
        illustration_id = target_key[len(_ILLUSTRATION_PREFIX) :]
        if illustration_status(store, illustration_id) == "missing":
            raise BookError(f"Illustration {illustration_id} has no chosen image to accept")
        selected = store.selected(target_key)
        assert selected is not None
        current = illustration_keys(store, illustration_id, selected.metadata)[1]
        candidate_id = selected.id
    else:
        raise BookError(f"Cannot accept {target_key!r} as is")
    store.state.accepted_stale[target_key] = Accepted(fingerprint=current, candidate_id=candidate_id)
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
