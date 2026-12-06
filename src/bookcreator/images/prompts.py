"""Turn a book's characters, style and page plan into image requests.

Character consistency is the top priority: a scene request carries every present character's
approved reference images, labeled by character and role in the prompt, and raises `BookError`
instead of leaving any of them out.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from bookcreator.core.models import BookSpec, Character, Illustration, PagePlan
from bookcreator.core.staleness import (
    illustration_fingerprint,
    illustration_input_parts,
    photo_paths_used,
    reference_inputs_fingerprint,
    references_stale_reason,
    references_status,
)
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.images.base import GenerationError, ImageRequest, Reference
from bookcreator.images.local import LOCAL_ROLES
from bookcreator.images.local import local_options as _local_options

NO_TEXT = "Render no text, letters, captions or speech bubbles."
OPENAI_ROLES = ("face", "body", "three_quarter")

_ROLE_LABELS = {
    "face": "face",
    "body": "full body",
    "three_quarter": "three-quarter view",
    "canonical": "approved design",
    "photo": "photo of the real person",
}
_VIEW_BRIEFS = {
    "face": (
        "a close-up head-and-shoulders portrait, face fills most of the frame, facing the viewer"
    ),
    "body": "the whole body standing, seen from the front, head to toe",
    "three_quarter": "the whole body standing, turned three quarters to the side, head to toe",
}
_FIGURE_RULES = (
    "Draw ONE single figure only, with the full outfit visible, on a plain light grey "
    "background, no scenery. No character sheet, no multiple poses, no turnaround, no extra "
    "views, no props."
)


def aspect_size(aspect: float, provider: str, edge: int = 1024) -> tuple[int, int]:
    """The (width, height) to ask `provider` for a picture of width/height `aspect`.

    A local engine gets about `edge`² pixels (its quality setting decides `edge`)."""
    if provider == "openai":
        if aspect >= 1.2:
            return (1536, 1024)
        if aspect <= 1 / 1.2:
            return (1024, 1536)
        return (1024, 1024)
    # Local engines: about edge x edge pixels, multiples of 64, never extreme.
    aspect = min(max(aspect, 0.5), 2.0)
    width = round(math.sqrt(edge * edge * aspect) / 64) * 64
    height = round(width / aspect / 64) * 64
    return (min(max(width, 512), 2048), min(max(height, 512), 2048))


def _size(spec: BookSpec, aspect: float) -> tuple[int, int]:
    provider = _provider(spec)
    if provider == "local":
        return aspect_size(aspect, provider, local_options(spec)["size"])
    return aspect_size(aspect, provider)


def local_options(spec: BookSpec) -> dict:
    """The local engine's options, or `BookError` saying what in the book it cannot use."""
    try:
        return _local_options(spec)
    except GenerationError as exc:
        raise BookError(exc.message) from None


def _engine_options(spec: BookSpec) -> dict:
    """What only the local engine reads: its quality setting and the style's LoRA."""
    return {"local": local_options(spec)} if _provider(spec) == "local" else {}


# --------------------------------------------------------------------- helpers


def _role_label(role: str) -> str:
    return _ROLE_LABELS.get(role, role.replace("_", " "))


def _character(spec: BookSpec, character_id: str) -> Character:
    character = next((c for c in spec.characters if c.id == character_id), None)
    if character is None:
        raise BookError(f"No character {character_id!r} in this book")
    return character


def _outfit_text(character: Character, outfit: str) -> str:
    if outfit not in character.outfits:
        raise BookError(f"{character.name} has no outfit called {outfit!r}")
    return character.outfits[outfit] or outfit


def _style_line(spec: BookSpec, provider: str) -> str:
    style = spec.style
    text = style.prompt.strip()
    if provider == "openai" and style.openai_prompt.strip():
        text = f"{text} {style.openai_prompt.strip()}"
    return f"Art style: {text}" if text else ""


def _reference_line(references: list[Reference]) -> str:
    items = [
        f"Reference image {i}: {ref.character_id} — {_role_label(ref.role)}"
        for i, ref in enumerate(references, 1)
    ]
    return "; ".join(items) + "."


def _finish(lines: list[str], spec: BookSpec, provider: str) -> str:
    """Join the prompt lines; OpenAI has no negative prompt, so the style's avoid goes inline."""
    avoid = spec.style.avoid.strip()
    if provider == "openai" and avoid:
        lines = [*lines, f"Avoid: {avoid}"]
    return "\n".join([line for line in lines if line] + [NO_TEXT])


def _reference(store: BookStore, rel: str, character: Character, role: str) -> Reference:
    try:
        path = store.path(rel)
        return Reference(str(path), sha256_file(path), character.id, role)
    except (OSError, BookError):
        raise BookError(
            f"The {_role_label(role)} image of {character.name} ({rel}) is missing from the book."
        ) from None


def _provider(spec: BookSpec) -> str:
    return spec.generation.image_provider


# --------------------------------------------------------------------- designs


def design_request(spec: BookSpec, store: BookStore, character_id: str) -> ImageRequest:
    """One full-figure design of a character, optionally guided by their photos."""
    provider = _provider(spec)
    character = _character(spec, character_id)
    photos = [
        _reference(store, rel, character, "photo") for rel in photo_paths_used(spec, character)
    ]
    width, height = _size(spec, 2 / 3)

    lines = [
        _style_line(spec, provider),
        f"Character design of {character.name} ({character.kind})"
        + (f": {character.description}" if character.description else ""),
        f"Outfit ({character.default_outfit}): {_outfit_text(character, character.default_outfit)}",
        _FIGURE_RULES,
    ]
    if photos:
        lines += [
            _reference_line(photos),
            "Use the photos only to capture the real face, hair and build; do not copy their "
            "background, clothes or pose.",
        ]
    return ImageRequest(
        operation="design",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=photos,
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": reference_inputs_fingerprint(store, character_id),
            "kinds": [character.kind],
            "character_id": character_id,
            "outfit": character.default_outfit,
            **_engine_options(spec),
        },
    )


def view_request(
    spec: BookSpec, store: BookStore, character_id: str, canonical_candidate_id: str, role: str
) -> ImageRequest:
    """One reference view (face, body, ...) of the approved design; the design is the only reference."""
    provider = _provider(spec)
    character = _character(spec, character_id)
    canonical = next(
        (c for c in store.candidates(f"design/{character_id}") if c.id == canonical_candidate_id),
        None,
    )
    if canonical is None:
        raise BookError(f"No design {canonical_candidate_id} for {character.name}")
    reference = _reference(store, canonical.path, character, "canonical")
    brief = _VIEW_BRIEFS.get(role, f"the {_role_label(role)} view")
    width, height = _size(spec, 1.0 if role == "face" else 2 / 3)

    lines = [
        _style_line(spec, provider),
        _reference_line([reference]),
        f"Draw {character.name} ({character.kind}): {brief}. It must be exactly the character in "
        "Reference image 1: same face, hair, body, colours and outfit.",
        f"Outfit ({character.default_outfit}): {_outfit_text(character, character.default_outfit)}",
        "Draw ONE single figure only, on a plain light grey background, no scenery; no "
        "character sheet, no multiple poses, no props.",
    ]
    return ImageRequest(
        operation="view",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=[reference],
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": reference_inputs_fingerprint(store, character_id),
            "kinds": [character.kind],
            "character_id": character_id,
            "role": role,
            "canonical": canonical_candidate_id,
            **_engine_options(spec),
        },
    )


# ---------------------------------------------------------------------- scenes


def _illustration(store: BookStore, illustration_id: str) -> Illustration:
    plan = store.load_revision("plan")
    if not isinstance(plan, PagePlan):
        raise BookError("This book has no page plan yet")
    found = next((i for i in plan.illustrations if i.id == illustration_id), None)
    if found is None:
        raise BookError(f"No illustration {illustration_id!r} in the current page plan")
    return found


def _approved_references(
    store: BookStore, character: Character, roles: Sequence[str]
) -> list[Reference]:
    status = references_status(store, character.id)
    if status == "missing":
        raise BookError(
            f"{character.name} ({character.id}) has no approved reference images yet. "
            "Approve this character's references before making pictures with them."
        )
    if status == "stale":
        reason = references_stale_reason(store, character.id)
        raise BookError(
            f"The reference images of {character.name} ({character.id}) are out of date: {reason} "
            "Approve them again, or accept them as they are, before making pictures with them."
        )
    approved = store.state.references[character.id]
    absent = [role for role in roles if role not in approved.files or role not in approved.hashes]
    if absent:
        raise BookError(
            f"{character.name} ({character.id}) has no approved {', '.join(absent)} reference "
            "image. Approve this character's references again."
        )
    references = []
    for role in roles:
        reference = _reference(store, approved.files[role], character, role)
        if reference.sha256 != approved.hashes[role]:
            raise BookError(
                f"The {_role_label(role)} reference image of {character.name} ({character.id}) "
                "changed after it was approved. Approve this character's references again."
            )
        references.append(reference)
    return references


def scene_request(
    spec: BookSpec,
    store: BookStore,
    illustration_id: str,
    *,
    roles: Sequence[str] | None = None,
) -> ImageRequest:
    """A scene or cover with every cast member's approved references attached, labeled in order.

    OpenAI always gets face, body and three_quarter. A local engine gets `roles` if given, else
    `LOCAL_ROLES` (the canonical design and the face). Raises `BookError` naming a character whose
    references are missing, stale or incomplete; nothing is ever left out silently.
    """
    provider = _provider(spec)
    illustration = _illustration(store, illustration_id)

    members = []
    for member in illustration.cast:
        character = _character(spec, member.character_id)
        members.append((character, _outfit_text(character, member.outfit), member.outfit))

    references: list[Reference] = []
    described: list[str] = []
    changes: set[str] = set()  # characters wearing something other than their default outfit
    done: set[str] = set()
    for character, outfit_text, outfit in members:
        # The references show the default outfit, so any other outfit is a change of clothes.
        changed = outfit != character.default_outfit
        if changed:
            changes.add(character.id)
        wearing = (
            f"Wearing ({outfit}), a change of clothes from the reference images"
            if changed
            else f"Wearing ({outfit})"
        )
        described.append(
            f"- {character.id} ({character.name}, {character.kind}): {character.description}. "
            f"{wearing}: {outfit_text}"
        )
        if character.id in done:
            continue
        done.add(character.id)
        wanted = OPENAI_ROLES if provider == "openai" else (roles or LOCAL_ROLES)
        references += _approved_references(store, character, wanted)

    if illustration.kind == "cover":
        framing = "A picture-book cover illustration with a clear focal point"
    elif illustration.kind == "back_cover":
        framing = "A calm back-cover illustration with open space"
    else:
        framing = "A picture-book scene"
    lines = [_style_line(spec, provider), f"{framing}: {illustration.description}"]
    if described:
        lines += ["Characters in this picture:", *described, _reference_line(references)]
        if changes:
            lines.append(
                "Each character must have the same face, body and identity as in its own "
                "reference images. A character marked as a change of clothes wears exactly the "
                "clothes described, not the clothes in the references; every other character "
                "keeps the outfit shown in its references. Never mix up or swap characters."
            )
        else:
            lines.append(
                "Each character must look exactly like its own reference images: same face, "
                "hair, body shape, colours and outfit. Never mix up or swap characters."
            )
    width, height = _size(spec, illustration.aspect_ratio)
    return ImageRequest(
        operation="scene" if illustration.kind == "scene" else "cover",
        prompt=_finish(lines, spec, provider),
        avoid=spec.style.avoid,
        references=references,
        width=width,
        height=height,
        seed=None,
        options={
            "fingerprint": illustration_fingerprint(store, illustration_id),
            "fingerprint_parts": illustration_input_parts(store, illustration_id),
            "kinds": sorted({c.kind for c, _, _ in members}),
            "illustration_id": illustration_id,
            "characters": [c.id for c, _, _ in members],
            **_engine_options(spec),
        },
    )
