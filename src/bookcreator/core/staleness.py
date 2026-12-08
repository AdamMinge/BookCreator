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
from typing import Any, Literal, get_args

from bookcreator.core.models import Accepted, BookSpec, RecordedProvider, StylePreset
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import AnySubject, Subject, find_subject

PROMPT_VERSION = 1

Status = Literal["missing", "fresh", "stale", "accepted"]

_REFERENCES_PREFIX = "references/"
_ILLUSTRATION_PREFIX = "illustration/"


def fingerprint(obj: Any) -> str:
    """SHA-256 of the canonical JSON of `obj` (sorted keys, compact, unescaped unicode)."""
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def style_image_fields(style: StylePreset) -> dict:
    """The parts of a style that change how images look (not its name, sample or version).

    `openai_prompt` is the wording an older BookCreator added for OpenAI: no picture is made with
    it now, but it stays in, so that a book that set it keeps its fingerprints."""
    return {
        "prompt": style.prompt,
        "avoid": style.avoid,
        "palette": list(style.palette),
        "local": style.local,
        "openai_prompt": style.openai_prompt,
    }


# ------------------------------------------------------------------------ lookups


def _quality_value(quality: Any, steps: Any = None, size: Any = None, ref_size: Any = None) -> dict:
    value: dict = {"preset": quality}
    if quality == "custom":
        value.update(steps=steps, size=size, ref_size=ref_size)
    return value


def local_quality(spec: BookSpec) -> dict | None:
    """The local quality setting the book's pictures are made with (every book is local now; a
    book that named another provider loads as local)."""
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


def photo_paths_used(spec: BookSpec, subject: Subject, provider: str | None = None) -> list[str]:
    """The photos that really go into a subject's pictures: all of them for the local engine
    (they stay on this computer). A picture an older BookCreator made with OpenAI used them only
    when the subject allowed it (`use_photos_with_openai`), and is judged so.

    `provider` is the one the pictures are made (or were made) under; None is the current one
    (local). The one rule for both the prompts (what is attached) and the fingerprints."""
    if provider is None:
        provider = spec.generation.image_provider
    if provider == "local" or subject.use_photos_with_openai:
        return list(subject.photos)
    return []


def known_provider(value: Any) -> RecordedProvider | None:
    """`value` if it names an image provider a book's pictures were made under (a test's fake
    provider does not)."""
    return value if value in get_args(RecordedProvider) else None


def made_with(spec: BookSpec, metadata: dict) -> str:
    """The image provider a candidate (a design or a view) was made under: the one it records,
    else the current one (local; a test's fake provider records none a book can use). The one
    rule for judging a candidate (`StalenessView.candidate_is_stale`) and approving it
    (`services.subjects.approve`)."""
    return known_provider(metadata.get("provider")) or spec.generation.image_provider


def recorded_provider(store: BookStore, character_id: str) -> RecordedProvider | None:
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


# ------------------------------------------------- fingerprints, statuses, progress
#
# The work is done by `StalenessView`, which shares the plan and the photo hashes between its
# answers. These functions answer one question with a fresh view; code that asks many (a page of
# statuses) builds one view and asks that.


def _view(store: BookStore):
    from bookcreator.core.staleness_view import StalenessView  # it imports this module's helpers

    return StalenessView(store)


def reference_inputs(store: BookStore, subject: AnySubject, provider: str | None = None) -> dict:
    """What a subject's reference images are made from, by the subject's type (a character's
    dict is what it always was, so its fingerprints do not change). `provider`: see
    `reference_inputs_fingerprint`."""
    return _view(store).reference_inputs(subject, provider)


def _reference_inputs(store: BookStore, subject_id: str, provider: str | None = None) -> dict:
    return _view(store)._reference_inputs(subject_id, provider)


def reference_inputs_fingerprint(
    store: BookStore, character_id: str, provider: str | None = None
) -> str:
    """Inputs of a character's reference images; stored in `ReferenceSet` when approved.

    `provider` is the one the images are made under; None: the one the approved references were
    made under (`recorded_provider`), else the current one. New designs pass the current one."""
    return _view(store).reference_inputs_fingerprint(character_id, provider)


def reference_input_parts(
    store: BookStore, character_id: str, provider: str | None = None
) -> dict[str, str]:
    """One hash per input of the references (kept in `ReferenceSet.inputs` to explain staleness)."""
    return _view(store).reference_input_parts(character_id, provider)


def illustration_fingerprint(store: BookStore, illustration_id: str) -> str:
    """Inputs of one illustration. Excludes provider, model and narration on purpose.

    The local quality setting is not in it either: it counts only between a picture the local
    engine made and a local book (see `illustration_keys`), so switching providers stales
    nothing."""
    return _view(store).illustration_fingerprint(illustration_id)


def illustration_keys(
    store: BookStore, illustration_id: str, metadata: dict, current: str | None = None
) -> tuple[str, str]:
    """(made from, now) for one picture of an illustration: equal when it is up to date.

    Both are the illustration fingerprint, unless the picture was made locally at another
    quality than a local book now asks for: then each side also carries its quality."""
    return _view(store).illustration_keys(illustration_id, metadata, current)


def made_from_current_inputs(
    store: BookStore, illustration_id: str, metadata: dict, current: str | None = None
) -> bool:
    """True when a picture (chosen or not) was made from what the illustration is now."""
    return _view(store).made_from_current_inputs(illustration_id, metadata, current)


def illustration_input_parts(store: BookStore, illustration_id: str) -> dict[str, str]:
    """One hash per input of an illustration (kept with each picture, to explain staleness)."""
    return _view(store).illustration_input_parts(illustration_id)


def references_status(store: BookStore, character_id: str) -> Status:
    return _view(store).references_status(character_id)


def references_stale_reason(store: BookStore, character_id: str) -> str | None:
    """Why the approved references are stale, in words for the author; None unless they are."""
    return _view(store).references_stale_reason(character_id)


def illustration_status(store: BookStore, illustration_id: str) -> Status:
    return _view(store).illustration_status(illustration_id)


def illustration_stale_reason(store: BookStore, illustration_id: str) -> str | None:
    """Why the chosen picture is stale, in words for the author; None unless it is."""
    return _view(store).illustration_stale_reason(illustration_id)


def book_progress(store: BookStore) -> dict:
    """Where the book stands: the next unfinished step and a one-line label for it."""
    return _view(store).progress()


def _accepted(store: BookStore, target_key: str) -> Accepted:
    """What accepting `target_key` as is records; raises (and records nothing) when it cannot be."""
    candidate_id = None
    if target_key.startswith(_REFERENCES_PREFIX):
        subject_id = target_key[len(_REFERENCES_PREFIX) :]
        find_subject(store.spec, subject_id)
        if references_status(store, subject_id) == "missing":
            raise BookError(f"{subject_id} has no approved references to accept")
        current = reference_inputs_fingerprint(
            store, subject_id, recorded_provider(store, subject_id)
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
    return Accepted(fingerprint=current, candidate_id=candidate_id)


def accept_stale(store: BookStore, target_key: str) -> None:
    """Keep a stale item usable ("accept as is") until its inputs change again.

    A picture is accepted as it is now: only the chosen candidate, under today's inputs."""
    accept_stale_many(store, [target_key])


def accept_stale_many(store: BookStore, target_keys: list[str]) -> None:
    """Accept every target as is, or none: each is checked before any is recorded. Accepting one
    changes no input of another, so what is recorded for each is what accepting it alone would."""
    accepted = {key: _accepted(store, key) for key in target_keys}
    store.state.accepted_stale.update(accepted)
    store.save_state()
