"""Update a book from the preset it was made from.

A book keeps its own copy of its art style and format (`BookSpec.style`, `BookSpec.format`);
changing or deleting the preset never touches that copy. "Update from preset" is the author's
one way to take the preset's current version, and it says first what that would make out of
date: the same dry-run-then-apply as a template change in Layout. The answer to a dry run and
to the real update has the same shape, so what the author was shown is what happened.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from bookcreator.core.models import FormatPreset, PagePlan, StylePreset
from bookcreator.core.staleness import illustration_status, references_status
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.services import Conflict, OpenBook, locked
from bookcreator.services.illustrations import scene_name

Kind = Literal["style", "format"]
USABLE = ("fresh", "accepted")


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict) and value:
        out: dict[str, Any] = {}
        for key, inner in value.items():
            out.update(_flatten(inner, f"{prefix}.{key}" if prefix else key))
        return out
    return {prefix: value}


def changed_fields(old: BaseModel, new: BaseModel) -> list[str]:
    """The dotted names of what differs between two presets ("prompt", "typography.body_pt")."""
    before, after = _flatten(old.model_dump(mode="json")), _flatten(new.model_dump(mode="json"))
    return [key for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key)]


def _preset(book: OpenBook, kind: Kind, preset_id: str) -> StylePreset | FormatPreset | None:
    presets = (
        list_styles(book.ctx.presets_dir) if kind == "style" else list_formats(book.ctx.presets_dir)
    )
    return next((p for p in presets if p.id == preset_id), None)


def _usable(book: OpenBook) -> tuple[set[str], set[str]]:
    """The characters whose references, and the illustrations whose chosen picture, can be used now."""
    store = book.store
    characters = {c.id for c in store.spec.characters if references_status(store, c.id) in USABLE}
    plan = store.load_revision("plan")
    pictures = (
        {i.id for i in plan.illustrations if illustration_status(store, i.id) in USABLE}
        if isinstance(plan, PagePlan)
        else set()
    )
    return characters, pictures


def _blocked(book: OpenBook, kind: Kind, preset: StylePreset | FormatPreset) -> str | None:
    """Why the book cannot take this preset, or None. Only a format can be refused."""
    if kind != "format":
        return None
    assert isinstance(preset, FormatPreset)
    spec = book.store.spec
    if preset.kind != spec.format.kind:
        mine = "a picture book" if spec.format.kind == "picture_book" else "a comic"
        theirs = "a picture book" if preset.kind == "picture_book" else "a comic"
        return (
            f"This book is {mine} and the preset is {theirs}, so the book cannot switch to it. "
            "Make a new book to use it."
        )
    if spec.page_size not in preset.page_sizes:
        return (
            f"The page size {spec.page_size!r} is not in the preset any more, so the book would "
            "have no page size. Put it back in the preset, or choose another preset."
        )
    plan = book.store.load_revision("plan")
    if isinstance(plan, PagePlan):
        for number, page in enumerate(plan.pages, 1):
            if page.template not in preset.templates:
                return (
                    f"Page {number} uses the template {page.template}, which the preset no longer "
                    "offers. Change that page's template first, or put the template back in the preset."
                )
    return None


@locked
def update_from_preset(
    book: OpenBook, kind: Kind, dry_run: bool = True
) -> dict[str, Any]:
    """What updating the book's `kind` from its preset would change and make out of date; with
    `dry_run` False, also do it. Raises `Conflict` for a real update that cannot be done."""
    store = book.store
    current = store.spec.style if kind == "style" else store.spec.format
    preset = _preset(book, kind, current.id)
    answer: dict[str, Any] = {
        "kind": kind,
        "preset_id": current.id,
        "preset_name": preset.name if preset is not None else current.name,
        "exists": preset is not None,
        "differs": False,
        "changes": [],
        "blocked": None,
        "applied": False,
        "stale": {"characters": [], "illustrations": []},
    }
    if preset is None:
        if not dry_run:
            raise Conflict(
                "preset_missing",
                f"The preset {current.id!r} no longer exists. The book keeps its own copy of it.",
            )
        return answer
    answer["differs"] = preset != current
    answer["changes"] = changed_fields(current, preset)
    answer["blocked"] = _blocked(book, kind, preset)
    if not answer["differs"]:
        return answer

    old_spec = store.spec
    new_spec = old_spec.model_copy(update={kind: preset})
    before_characters, before_pictures = _usable(book)
    store.spec = new_spec  # looked at under the new copy, then put back (or saved) below
    try:
        after_characters, after_pictures = _usable(book)
    finally:
        store.spec = old_spec
    plan = store.load_revision("plan")
    names = {c.id: c.name for c in old_spec.characters}
    answer["stale"] = {
        "characters": [
            {"id": cid, "name": names.get(cid, cid)}
            for cid in names
            if cid in before_characters and cid not in after_characters
        ],
        "illustrations": [
            {"id": i.id, "name": scene_name(plan, i)}
            for i in (plan.illustrations if isinstance(plan, PagePlan) else [])
            if i.id in before_pictures and i.id not in after_pictures
        ],
    }
    if dry_run:
        return answer
    if answer["blocked"]:
        raise Conflict("cannot_update", answer["blocked"])
    if book.has_active_jobs():
        raise Conflict(
            "jobs_running",
            "Pictures are being made from this book right now. Pause or cancel them, then update.",
        )
    store.save_spec(new_spec)
    answer["applied"] = True
    return answer
