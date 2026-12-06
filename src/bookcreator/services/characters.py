"""Characters: their cards, photos, the design -> views -> approval flow, and packages.

The flow (spec, "Identity flow"): designs are generated from the description (plus photos, only if
the character allows it), the author picks one as the canonical look, the face, body and
three-quarter views are generated from that one image, the author picks a view for each, and
approving copies the four chosen images into an immutable `references/<revision>/` folder.
Everything a job makes is a candidate; nothing here ever picks one for the author.

A package is a zip that moves an approved character between books. Importing reads an untrusted
file, so nothing is extracted: every entry is checked and decoded in memory first, and only then
is the result written, through the store, as a fresh snapshot owned by this book.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import struct
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from pydantic import ValidationError

from bookcreator.core.models import Character, Target
from bookcreator.core.staleness import (
    fingerprint,
    known_provider,
    reference_input_parts,
    reference_inputs_fingerprint,
)
from bookcreator.core.store import BookError, atomic_write
from bookcreator.core.subjects import find_character
from bookcreator.images import prompts
from bookcreator.jobs.queue import ImageWork, JobError
from bookcreator.services import Conflict, OpenBook, locked
from bookcreator.services.precheck import check_requests_async

VIEW_ROLES = ("face", "body", "three_quarter")
REFERENCE_ROLES = ("canonical", *VIEW_ROLES)

MAX_PACKAGE_BYTES = 50 * 1024 * 1024  # all entries together, uncompressed
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 40_000_000  # a reference or photo bigger than this is refused before it is decoded
PACKAGE_VERSION = 1

# What a card edits. `photos` may only shrink (a photo is added through `add_photo`).
CHARACTER_FIELDS = (
    "name",
    "kind",
    "role",
    "description",
    "personality",
    "outfits",
    "default_outfit",
    "use_photos_with_openai",
)
# What a package says about a character: no photos and no photo opt-in (those stay in their book).
PACKAGE_CHARACTER_FIELDS = frozenset(CHARACTER_FIELDS) - {"use_photos_with_openai"} | {"id"}
PACKAGE_ENTRIES = ("character.json", *(f"references/{role}.png" for role in REFERENCE_ROLES))
_PACKAGE_TOO_BIG = "The package is more than 50 MB when unpacked, so it was not imported."
_NOT_A_PACKAGE = "That file is not a BookCreator character package."
_ZIP_DATE = (2020, 1, 1, 0, 0, 0)  # fixed, so exporting twice gives the same bytes


# --------------------------------------------------------------------- helpers


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def character_target(character_id: str) -> str:
    """The target of a character's picture runs (designs and views): one live run at a time."""
    return f"character:{character_id}"


def _replace_character(book: OpenBook, character: Character) -> None:
    spec = book.store.spec.model_copy(deep=True)
    spec.characters = [character if c.id == character.id else c for c in spec.characters]
    book.store.save_spec(spec)


def _free_id(book: OpenBook, wanted: str) -> str:
    """`wanted`, or `wanted-2`, ... : not a character of this book, not a name in `characters/`
    (a leftover folder or even a link there must never be reused)."""
    taken = {c.id for c in book.store.spec.characters}
    folder = book.store.root / "characters"
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        candidate = wanted[: 64 - len(suffix)].rstrip("-") + suffix
        if candidate not in taken and not os.path.lexists(folder / candidate):
            return candidate
        n += 1


def _decode_image(data: bytes, what: str, formats: tuple[str, ...]) -> tuple[str, Image.Image]:
    """Decode `data` completely (so a broken picture fails here) and return its format and pixels."""
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format or ""
            if fmt not in formats:
                raise BookError(f"{what} must be a {' or '.join(formats)} picture.")
            if img.width * img.height > MAX_PIXELS:
                raise BookError(f"{what} is too large (over {MAX_PIXELS // 1_000_000} megapixels).")
            img.load()
            return fmt, img.copy()
    except BookError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, EOFError):
        raise BookError(f"{what} is not a readable image.") from None


def _clean_encode(pixels: Image.Image, fmt: str) -> bytes:
    """Encode `pixels` afresh in `fmt` with only the picture in it: no EXIF, XMP, text chunks or
    comments (the colour profile is kept). Whatever came with the original file is dropped."""
    icc = pixels.info.get("icc_profile")
    if pixels.mode == "P" and "transparency" in pixels.info:
        pixels = pixels.convert("RGBA")  # keep transparent areas transparent
    if fmt == "JPEG" and pixels.mode not in ("L", "RGB"):
        pixels = pixels.convert("RGB")
    elif fmt != "JPEG" and pixels.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16"):
        pixels = pixels.convert("RGBA" if "A" in pixels.mode else "RGB")
    clean = Image.new(pixels.mode, pixels.size)
    clean.paste(pixels)
    if pixels.mode == "P" and pixels.getpalette():
        clean.putpalette(pixels.getpalette())
    out = io.BytesIO()
    options: dict[str, Any] = {"icc_profile": icc} if icc else {}
    if fmt == "JPEG":
        options.update(quality=95)
    clean.save(out, fmt, **options)
    return out.getvalue()


# ------------------------------------------------------------------ the cards


@locked
def create_character(book: OpenBook, fields: dict[str, Any]) -> Character:
    """Add a character. The id comes from the name (never typed by the author)."""
    book.store.require_writable()
    unknown = set(fields) - set(CHARACTER_FIELDS)
    if unknown:
        raise BookError(f"A new character cannot set {', '.join(sorted(unknown))}")
    name = str(fields.get("name", "")).strip()
    if not name:
        raise BookError("A character needs a name")
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].strip("-") or "character"
    character = Character.model_validate({**fields, "name": name, "id": _free_id(book, base)})
    spec = book.store.spec.model_copy(deep=True)
    spec.characters.append(character)
    book.store.save_spec(spec)
    return character


@locked
def update_character(book: OpenBook, character_id: str, fields: dict[str, Any]) -> Character:
    """Change a card. Editing what a character looks like makes its references stale (the
    staleness rules notice; nothing is deleted)."""
    book.store.require_writable()
    old = find_character(book.store.spec, character_id)
    if fields.get("id", character_id) != character_id:
        raise BookError("A character's id cannot be changed")
    unknown = set(fields) - set(CHARACTER_FIELDS) - {"id", "photos"}
    if unknown:
        raise BookError(f"A character has no {', '.join(sorted(unknown))}")
    if "name" in fields and not str(fields["name"]).strip():
        raise BookError("A character needs a name")
    photos = fields.get("photos", old.photos)
    if not isinstance(photos, list) or any(p not in old.photos for p in photos):
        raise BookError("photos can only be removed here; add a photo to include a new one")
    merged = {**old.model_dump(), **{k: v for k, v in fields.items() if k != "id"}}
    merged["photos"] = photos
    character = Character.model_validate(merged)
    _replace_character(book, character)
    return character


@locked
def delete_character(book: OpenBook, character_id: str) -> None:
    """Remove a character from the book. Its images stay in the folder; a scene or beat that
    uses it blocks the removal."""
    book.store.require_writable()
    find_character(book.store.spec, character_id)
    store = book.store
    story, plan = store.current_story(), store.current_plan()
    for illustration in getattr(plan, "illustrations", []):
        if any(m.character_id == character_id for m in illustration.cast):
            raise BookError(
                f"{character_id} is in the picture {illustration.id}. Take them out of the "
                "pictures before removing them."
            )
    for beat in getattr(story, "beats", []):
        if any(m.character_id == character_id for m in beat.cast):
            raise BookError(
                f"{character_id} is in the story (beat {beat.id}). Take them out of the story "
                "before removing them."
            )
    spec = store.spec.model_copy(deep=True)
    spec.characters = [c for c in spec.characters if c.id != character_id]
    store.save_spec(spec)


@locked
def add_photo(book: OpenBook, character_id: str, filename: str, data: bytes) -> str:
    """Copy a photo into the book for this character. Returns its book-relative path."""
    book.store.require_writable()
    character = find_character(book.store.spec, character_id)
    name = Path(filename or "photo").name or "photo"
    if len(data) > MAX_PHOTO_BYTES:
        raise BookError(f"{name} is too large (the limit is {MAX_PHOTO_BYTES // 2**20} MB).")
    fmt, pixels = _decode_image(data, name, ("PNG", "JPEG", "WEBP"))
    # A photo of a family member carries a camera's EXIF (where, when, who). Neither the book nor
    # OpenAI gets it: the picture is turned upright, then encoded again with nothing else in it,
    # and stored under a neutral name (the original file name can hold a name too).
    clean = _clean_encode(ImageOps.exif_transpose(pixels), fmt)
    suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[fmt]
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / f"photo-{_sha256(clean)[:10]}{suffix}"
        source.write_bytes(clean)
        rel = book.store.import_photo(character_id, source)
    if rel not in character.photos:
        _replace_character(book, character.model_copy(update={"photos": [*character.photos, rel]}))
    return rel


@locked
def remove_photo(book: OpenBook, character_id: str, rel: str) -> None:
    """Take one photo off a character's card. Only that photo goes: whatever else the card
    holds now (a photo added from another window or tab a moment ago) stays. A photo that is not
    on the card is not an error; the picture file itself stays in the book."""
    book.store.require_writable()
    character = find_character(book.store.spec, character_id)
    if rel in character.photos:
        _replace_character(
            book, character.model_copy(update={"photos": [p for p in character.photos if p != rel]})
        )


# ----------------------------------------------------------------- the flow


@locked
def select_candidate(book: OpenBook, target: str, candidate_id: str) -> None:
    """Choose one of the candidates of `target` (a design, a view or a picture)."""
    book.store.select(target, candidate_id)


@locked
def undo_selection(book: OpenBook, target: str | None = None) -> None:
    """Undo the latest choice of `target`, or of the whole book without one."""
    book.store.undo_selection(target)


async def generate_designs(book: OpenBook, character_id: str, count: int | None = None) -> str:
    """Queue `count` design candidates (the book's setting by default). Returns the run id."""
    queue = book.require_queue()
    character = find_character(book.store.spec, character_id)
    spec, store = book.store.spec, book.store
    count = spec.generation.design_versions if count is None else count
    if count < 1:
        raise BookError("Make at least 1 design")
    request = prompts.design_request(spec, store, character_id)
    await check_requests_async(book, [(character.name, request)])
    items = []
    for n in range(1, count + 1):
        items.append(
            ImageWork(
                Target(kind="design", id=character_id),
                request,
                request.options["fingerprint"],
                f"{character.name}: design {n} of {count}",
            )
        )
    try:
        return await queue.submit_images(
            f"Designs for {character.name}", items, target=character_target(character_id)
        )
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc


async def generate_views(
    book: OpenBook,
    character_id: str,
    canonical_candidate_id: str,
    roles: list[str] | None = None,
) -> str:
    """Queue the views of one chosen design, and record that design as the canonical look.

    Each view is made from the canonical image alone (never from another view)."""
    queue = book.require_queue()
    character = find_character(book.store.spec, character_id)
    spec, store = book.store.spec, book.store
    wanted = list(dict.fromkeys(roles)) if roles else list(VIEW_ROLES)
    unknown = [role for role in wanted if role not in VIEW_ROLES]
    if unknown:
        raise BookError(f"Unknown view {unknown[0]!r}; the views are {', '.join(VIEW_ROLES)}")
    requests = {
        role: prompts.view_request(spec, store, character_id, canonical_candidate_id, role)
        for role in wanted
    }
    await check_requests_async(
        book, [(f"{character.name}, {role.replace('_', ' ')} view", r) for role, r in requests.items()]
    )
    items = []
    for role, request in requests.items():
        items.append(
            ImageWork(
                Target(kind="view", id=character_id, role=role),
                request,
                request.options["fingerprint"],
                f"{character.name}: {role.replace('_', ' ')} view",
            )
        )
    try:
        run_id = await queue.submit_images(
            f"Views of {character.name}", items, target=character_target(character_id)
        )
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc
    select_candidate(book, f"design/{character_id}", canonical_candidate_id)  # recorded once the run is queued
    return run_id


@locked
def approve_references(book: OpenBook, character_id: str) -> str:
    """Approve the chosen canonical image and the three chosen views. Returns the new revision.

    Raises unless all four are chosen, and unless every view was made from the chosen design.
    The set is recorded as made from the character as it is now, unless a chosen picture was made
    from older inputs; then it is recorded as made from those, so it reads stale and says why."""
    book.store.require_writable()
    character = find_character(book.store.spec, character_id)
    store = book.store
    chosen = {"canonical": store.selected(f"design/{character_id}")}
    for role in VIEW_ROLES:
        chosen[role] = store.selected(f"view/{character_id}/{role}")
    missing = [role.replace("_", " ") for role, candidate in chosen.items() if candidate is None]
    if missing:
        raise BookError(
            f"Choose a picture for every view of {character.name} before approving. "
            f"Still missing: {', '.join(missing)}."
        )
    canonical = chosen["canonical"]
    images: dict[str, bytes] = {}
    for role, candidate in chosen.items():
        if role != "canonical":
            made_from = [r.get("sha256") for r in candidate.metadata.get("references", [])]
            if made_from != [canonical.fingerprint]:
                raise BookError(
                    f"The {role.replace('_', ' ')} view was made from a different design than the "
                    "one chosen now. Make the views again from the chosen design."
                )
        try:
            data = store.path(candidate.path).read_bytes()
        except OSError:
            raise BookError(f"The chosen {role} picture is missing from the book") from None
        if _sha256(data) != candidate.fingerprint:
            raise BookError(f"The chosen {role} picture changed on disk; choose it again")
        images[role] = data

    # The references were made under the provider of the chosen design, which may not be the
    # current one; each chosen picture is judged under the provider it was made with.
    provider = known_provider(canonical.metadata.get("provider")) or store.spec.generation.image_provider
    current = reference_inputs_fingerprint(store, character_id, provider)
    older = []
    for candidate in chosen.values():
        made_with = known_provider(candidate.metadata.get("provider")) or provider
        recorded = str(candidate.metadata.get("fingerprint", ""))
        if recorded != reference_inputs_fingerprint(store, character_id, made_with):
            older.append(recorded)
    if older:
        approved = store.add_reference_set(
            character_id, images, older[0] or "outdated", {}, provider=provider
        )
    else:
        approved = store.add_reference_set(
            character_id,
            images,
            current,
            reference_input_parts(store, character_id, provider),
            provider=provider,
        )
    return approved.revision


# ------------------------------------------------------------------- packages


def export_character(book: OpenBook, character_id: str, dest: Path) -> None:
    """Write the character and its approved references to the zip file `dest`."""
    character = find_character(book.store.spec, character_id)
    store = book.store
    approved = store.state.references.get(character_id)
    if approved is None or not all(role in approved.files for role in REFERENCE_ROLES):
        raise BookError(
            f"{character.name} has no approved references yet. Approve them before exporting."
        )
    entries: dict[str, bytes] = {}
    for role in REFERENCE_ROLES:
        try:
            data = store.path(approved.files[role]).read_bytes()
        except (OSError, BookError):
            raise BookError(f"The approved {role} picture of {character.name} is missing") from None
        if _sha256(data) != approved.hashes.get(role):
            raise BookError(f"The approved {role} picture of {character.name} changed on disk")
        entries[f"references/{role}.png"] = data
    description = {
        "version": PACKAGE_VERSION,
        "character": character.model_dump(mode="json", exclude={"photos", "use_photos_with_openai"}),
        "style_id": store.spec.style.id,
    }
    entries = {
        "character.json": json.dumps(description, indent=2, ensure_ascii=False).encode("utf-8"),
        **entries,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, _ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            package.writestr(info, data)
    atomic_write(Path(dest), out.getvalue())


def _entry_count(path: Path) -> int:
    """How many entries a zip claims to hold, from its end record, before anything is parsed.
    A real package has five; counting first keeps a hostile one from making us build a huge list."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65_557))
            tail = f.read()
    except OSError:
        raise BookError(f"Cannot read {path.name}") from None
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) - at < 22:
        raise BookError(_NOT_A_PACKAGE)
    return struct.unpack("<H", tail[at + 10 : at + 12])[0]


def _declared_total(infos: list[zipfile.ZipInfo]) -> int:
    return sum(info.file_size for info in infos)


def _unsafe_name(name: str) -> bool:
    parts = name.split("/")
    return (
        not name
        or "\0" in name
        or "\\" in name
        or name.startswith("/")
        or re.match(r"^[A-Za-z]:", name) is not None
        or any(part in ("", ".", "..") for part in parts)
    )


def _shown(name: str) -> str:
    return ascii(name[:60])


def _check_entries(infos: list[zipfile.ZipInfo]) -> None:
    seen: set[str] = set()
    for info in infos:
        name = info.filename
        if info.is_dir() or _unsafe_name(name):
            raise BookError(f"The package has an entry that is not allowed: {_shown(name)}")
        if name not in PACKAGE_ENTRIES:
            raise BookError(f"The package has an unexpected entry: {_shown(name)}")
        kind = stat.S_IFMT(info.external_attr >> 16)  # 0 when the zip does not say
        if kind not in (0, stat.S_IFREG):
            raise BookError(f"The package has a link or special file: {_shown(name)}")
        if info.flag_bits & 0x1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BookError(f"The package entry {_shown(name)} is encrypted or compressed unusually")
        if name in seen:
            raise BookError(f"The package lists {_shown(name)} twice")
        seen.add(name)
    for required in PACKAGE_ENTRIES:
        if required not in seen:
            raise BookError(f"The package is missing {required}")


def _read_entries(package: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> dict[str, bytes]:
    """Read every entry, never more than the cap in total, whatever the headers claim."""
    if _declared_total(infos) > MAX_PACKAGE_BYTES:
        raise BookError(_PACKAGE_TOO_BIG)
    remaining = MAX_PACKAGE_BYTES
    entries: dict[str, bytes] = {}
    for info in infos:
        try:
            with package.open(info) as f:
                data = f.read(remaining + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError):
            raise BookError(_NOT_A_PACKAGE) from None
        if len(data) > remaining:
            raise BookError(_PACKAGE_TOO_BIG)
        remaining -= len(data)
        entries[info.filename] = data
    return entries


def _read_description(raw: bytes) -> tuple[Character, str]:
    bad = "character.json in the package is not valid"
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BookError(f"{bad}.") from None
    if not isinstance(data, dict) or set(data) != {"version", "character", "style_id"}:
        raise BookError(f"{bad}.")
    if data["version"] != PACKAGE_VERSION or isinstance(data["version"], bool):
        raise BookError("This package was made by a different version of BookCreator.")
    style_id, raw_character = data["style_id"], data["character"]
    if not isinstance(style_id, str) or not isinstance(raw_character, dict):
        raise BookError(f"{bad}.")
    if set(raw_character) - PACKAGE_CHARACTER_FIELDS:
        raise BookError(f"{bad}: it holds more than a character's description.")
    try:
        return Character.model_validate(raw_character), style_id
    except ValidationError as exc:
        where = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
        raise BookError(f"{bad} ({where}).") from None


@locked
def import_character(book: OpenBook, src: Path) -> str:
    """Add the character of a package to this book as an independent copy. Returns its id.

    The id is changed if this book already has it. The copy is a snapshot: editing the original
    later changes nothing here. References made in another art style read as stale."""
    book.store.require_writable()
    src = Path(src)
    if not src.is_file():
        raise BookError(f"Cannot read {src.name}")
    if _entry_count(src) > len(PACKAGE_ENTRIES) + 2:  # a few extra, so the error can name one
        raise BookError("The package has far more entries than a character package holds.")
    try:
        with zipfile.ZipFile(src) as package:
            infos = package.infolist()
            _check_entries(infos)
            entries = _read_entries(package, infos)
    except (zipfile.BadZipFile, OSError):
        raise BookError(_NOT_A_PACKAGE) from None
    character, style_id = _read_description(entries["character.json"])
    images: dict[str, bytes] = {}
    for role in REFERENCE_ROLES:
        data = entries[f"references/{role}.png"]
        _, pixels = _decode_image(data, f"The {role} picture", ("PNG", "JPEG"))
        # Every picture is encoded again as a plain PNG, so nothing a stranger put in the file
        # (text chunks, EXIF, a trailer) reaches the book or, later, OpenAI.
        images[role] = _clean_encode(pixels, "PNG")

    store = book.store
    # Nothing has been written yet; from here on the only writes go through the store.
    new = character.model_copy(update={"id": _free_id(book, character.id), "photos": []})
    spec = store.spec.model_copy(deep=True)
    spec.characters.append(new)
    store.save_spec(spec)
    try:
        inputs = reference_input_parts(store, new.id)
        approved_for = reference_inputs_fingerprint(store, new.id)
        if style_id != store.spec.style.id:
            inputs["style"] = fingerprint({"imported_from_style": style_id})
            approved_for = fingerprint(inputs)
        store.add_reference_set(
            new.id, images, approved_for, inputs, provider=store.spec.generation.image_provider
        )
    except BaseException:
        spec.characters.pop()
        store.save_spec(spec)
        raise
    return new.id

