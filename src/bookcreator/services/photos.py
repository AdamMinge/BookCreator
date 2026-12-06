"""Photos of a book's subjects, and the decoding and clean re-encoding of untrusted pictures.

A photo of a family member carries a camera's EXIF (where, when, who). Neither the book nor
OpenAI gets it: the picture is decoded, turned upright, encoded again with nothing else in it,
and stored under a neutral name (the original file name can hold a name too).

Decoding a picture can take a while (up to 40 megapixels, 25 MB of file), so it is never done
while holding the book's write lock: `intake_photo` decodes, then locks, then stores. Only the
short copy into the book and the change of the card happen under the lock.
"""

from __future__ import annotations

import hashlib
import io
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from bookcreator.core.store import BookError
from bookcreator.core.subjects import find_subject, replace_subject
from bookcreator.services import OpenBook, locked

MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 40_000_000  # a reference or photo bigger than this is refused before it is decoded
PHOTO_FORMATS = ("PNG", "JPEG", "WEBP")
_SUFFIXES = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}


def decode_image(data: bytes, what: str, formats: tuple[str, ...]) -> tuple[str, Image.Image]:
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


def clean_encode(pixels: Image.Image, fmt: str) -> bytes:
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


def intake_photo(book: OpenBook, subject_id: str, filename: str, data: bytes) -> str:
    """Copy a photo into the book for a subject (any type). Returns its book-relative path.

    Decode, then lock, then store: the picture is checked, turned upright and cleaned without
    the write lock; the lock is held only to copy the clean file in and add it to the card."""
    store = book.store
    store.require_writable()
    find_subject(store.spec, subject_id)  # an unknown subject is refused before any decoding
    name = Path(filename or "photo").name or "photo"
    if len(data) > MAX_PHOTO_BYTES:
        raise BookError(f"{name} is too large (the limit is {MAX_PHOTO_BYTES // 2**20} MB).")
    fmt, pixels = decode_image(data, name, PHOTO_FORMATS)
    clean = clean_encode(ImageOps.exif_transpose(pixels), fmt)
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / f"photo-{hashlib.sha256(clean).hexdigest()[:10]}{_SUFFIXES[fmt]}"
        source.write_bytes(clean)
        with book.write_lock:
            store.require_writable()
            subject = find_subject(store.spec, subject_id)  # as it is now, not before decoding
            rel = store.import_photo(subject_id, source)
            if rel not in subject.photos:
                updated = subject.model_copy(update={"photos": [*subject.photos, rel]})
                store.save_spec(replace_subject(store.spec, updated))
    return rel


@locked
def remove_photo(book: OpenBook, subject_id: str, rel: str) -> None:
    """Take one photo off a subject's card. Only that photo goes: whatever else the card holds
    now (a photo added from another window or tab a moment ago) stays. A photo that is not on the
    card is not an error; the picture file itself stays in the book."""
    book.store.require_writable()
    subject = find_subject(book.store.spec, subject_id)
    if rel in subject.photos:
        updated = subject.model_copy(update={"photos": [p for p in subject.photos if p != rel]})
        book.store.save_spec(replace_subject(book.store.spec, updated))
