"""The library: the list of book folders the user has added, kept in `library.yaml`.

The library stores only paths. Titles, formats and progress are read from each book folder every
time the list is built, with `BookStore.peek` (no lock, no writes), so a book that is open in a
window and a book on a slow or unplugged drive both list fine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from bookcreator.core.staleness import book_progress
from bookcreator.core.store import BOOK_FILE, BookError, BookStore, atomic_write

log = logging.getLogger(__name__)

LIBRARY_FILE = "library.yaml"


@dataclass(frozen=True)
class LibraryEntry:
    path: Path
    title: str
    format_name: str
    cover: str | None  # book-relative path of the chosen cover image, if there is one
    progress_label: str
    missing: bool
    content_pages: int | None = None  # None when the book cannot be read
    test_mode: bool = False  # made with the fake providers (development only)


def normalize_path(path: Path | str) -> Path:
    """One spelling per folder, so `a/../b` and `b` are the same entry."""
    return Path(path).expanduser().resolve()


_MAX_LABEL = 120


def _unreadable_label(exc: Exception) -> str:
    """One short line: the first line of the error, however long and multi-line it was."""
    lines = str(exc).strip().splitlines()
    first = lines[0].strip() if lines else type(exc).__name__
    label = f"Cannot read this book: {first}"
    return label if len(label) <= _MAX_LABEL else label[: _MAX_LABEL - 1].rstrip() + "…"


def cover_of(store: BookStore) -> str | None:
    """The picture that stands for a book: its chosen cover, else the look of its first
    character (an approved canonical image, else a chosen design). Book-relative, or None."""
    plan = store.load_revision("plan")
    for illustration in getattr(plan, "illustrations", []):
        if illustration.kind == "cover":
            chosen = store.selected(f"illustration/{illustration.id}")
            if chosen is not None:
                return chosen.path
    for character in store.spec.characters:
        approved = store.state.references.get(character.id)
        if approved is not None and "canonical" in approved.files:
            return approved.files["canonical"]
        chosen = store.selected(f"design/{character.id}")
        if chosen is not None:
            return chosen.path
    return None


def _entry(path: Path) -> LibraryEntry:
    if not path.is_dir():
        return LibraryEntry(path, path.name, "", None, "Folder not found", missing=True)
    try:
        store = BookStore.peek(path)
        return LibraryEntry(
            path=path,
            title=store.spec.title,
            format_name=store.spec.format.name,
            cover=cover_of(store),
            progress_label=book_progress(store)["label"],
            missing=False,
            content_pages=store.spec.content_pages,
            test_mode=store.state.test_mode,
        )
    except (BookError, OSError, ValidationError, ValueError) as exc:
        log.warning("Cannot read book %s: %s", path, exc)
        return LibraryEntry(path, path.name, "", None, _unreadable_label(exc), False)


class Library:
    def __init__(self, config_dir: Path):
        self._file = Path(config_dir) / LIBRARY_FILE

    def _read(self) -> list[Path]:
        try:
            raw = self._file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as exc:
            log.warning("Cannot read %s: %s", self._file, exc)
            return []
        try:
            books = (yaml.safe_load(raw) or {}).get("books", [])
            if not isinstance(books, list) or not all(isinstance(b, str) for b in books):
                raise ValueError("books must be a list of paths")
        except (yaml.YAMLError, AttributeError, ValueError) as exc:
            log.warning("Ignoring damaged library index %s: %s", self._file, exc)
            try:
                self._file.replace(self._file.with_name(LIBRARY_FILE + ".corrupt"))
            except OSError:
                pass
            return []
        return [normalize_path(b) for b in books]

    def _write(self, paths: list[Path]) -> None:
        text = yaml.safe_dump({"books": [str(p) for p in paths]}, allow_unicode=True)
        atomic_write(self._file, text)

    @staticmethod
    def _require_book(path: Path) -> None:
        if not (path / BOOK_FILE).is_file():
            raise BookError(f"{path} is not a BookCreator book folder")

    def paths(self) -> list[Path]:
        """The book folders in the library (nothing is read from them)."""
        return self._read()

    def entries(self) -> list[LibraryEntry]:
        return [_entry(p) for p in self._read()]

    def add(self, path: Path) -> None:
        path = normalize_path(path)
        self._require_book(path)
        paths = self._read()
        if path not in paths:
            self._write([*paths, path])

    def remove(self, path: Path) -> None:
        """Take a book out of the library. The folder itself is left alone."""
        path = normalize_path(path)
        paths = self._read()
        if path in paths:
            self._write([p for p in paths if p != path])

    def relocate(self, old: Path, new: Path) -> None:
        """Point a library entry at the folder the book was moved to."""
        old, new = normalize_path(old), normalize_path(new)
        self._require_book(new)
        paths = [p for p in self._read() if p != new]  # no duplicates if `new` is already listed
        if old in paths:
            paths[paths.index(old)] = new
        else:
            paths.append(new)
        self._write(paths)
