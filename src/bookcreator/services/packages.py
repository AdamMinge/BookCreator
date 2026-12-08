"""Character packages: a zip that moves an approved character between books.

Importing reads an untrusted file, so nothing is extracted: every entry is checked and decoded in
memory first, and only then is the result written, through the store, as a fresh snapshot owned
by this book. All of the reading and decoding happens before the book's write lock is taken; the
lock is held only to add the character and its reference set.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import struct
import zipfile
import zlib
from pathlib import Path

from pydantic import ValidationError

from bookcreator.core.models import Character
from bookcreator.core.staleness import fingerprint, reference_input_parts, reference_inputs_fingerprint
from bookcreator.core.store import BookError, atomic_write
from bookcreator.core.subjects import find_character
from bookcreator.services import OpenBook, photos
from bookcreator.services.characters import CHARACTER_FIELDS, REFERENCE_ROLES
from bookcreator.services.subjects import free_id

MAX_PACKAGE_BYTES = 50 * 1024 * 1024  # all entries together, uncompressed
PACKAGE_VERSION = 1

# What a package says about a character: what its card edits, and no photos (they stay in their
# book).
PACKAGE_CHARACTER_FIELDS = frozenset(CHARACTER_FIELDS) | {"id"}
PACKAGE_ENTRIES = ("character.json", *(f"references/{role}.png" for role in REFERENCE_ROLES))
_PACKAGE_TOO_BIG = "The package is more than 50 MB when unpacked, so it was not imported."
_NOT_A_PACKAGE = "That file is not a BookCreator character package."
_ZIP_DATE = (2020, 1, 1, 0, 0, 0)  # fixed, so exporting twice gives the same bytes


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
        "character": character.model_dump(mode="json", include=set(PACKAGE_CHARACTER_FIELDS)),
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


def import_character(book: OpenBook, src: Path) -> str:
    """Add the character of a package to this book as an independent copy. Returns its id.

    The id is changed if this book already has it. The copy is a snapshot: editing the original
    later changes nothing here. References made in another art style read as stale.

    The package is read, checked and decoded without the write lock; only adding the character
    and its references holds it."""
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
        _, pixels = photos.decode_image(data, f"The {role} picture", ("PNG", "JPEG"))
        # Every picture is encoded again as a plain PNG, so nothing a stranger put in the file
        # (text chunks, EXIF, a trailer) reaches the book.
        images[role] = photos.clean_encode(pixels, "PNG")

    with book.write_lock:
        store = book.store
        store.require_writable()
        # Nothing has been written yet; from here on the only writes go through the store.
        new = character.model_copy(update={"id": free_id(store, character.id), "photos": []})
        spec = store.spec.model_copy(deep=True)
        spec.characters.append(new)
        store.save_spec(spec)
        try:
            provider = store.spec.generation.image_provider  # approved now, as a new design is
            inputs = reference_input_parts(store, new.id, provider)
            approved_for = reference_inputs_fingerprint(store, new.id, provider)
            if style_id != store.spec.style.id:
                inputs["style"] = fingerprint({"imported_from_style": style_id})
                approved_for = fingerprint(inputs)
            store.add_reference_set(
                new.id, images, approved_for, inputs, provider=provider
            )
        except BaseException:
            spec.characters.pop()
            store.save_spec(spec)
            raise
        return new.id

