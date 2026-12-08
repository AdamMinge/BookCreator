"""The book folder store: the only code that writes a book folder.

Layout (all paths relative to the book root):

    book.yaml                                   BookSpec (user-editable settings)
    state.json                                  BookState (current revisions, selections, ...)
    .bookcreator.lock                           held (flock) while a writable store is open
    story/<rev>.json, plan/<rev>.json           immutable revisions; state.current points at one
    characters/<id>/photos/<name>               imported reference photos
    characters/<id>/designs/<cand>.png|.json    character design candidates
    characters/<id>/views/<role>/<cand>.png|.json
    images/<id>/<cand>.png|.json                illustration candidates

Rules: every write is atomic (temp file + os.replace); candidates and revisions are immutable;
revisions are never deleted, and a candidate only by the author's "clean up unused images"
(`delete_candidate`, which refuses anything chosen now or in the selection history); a selection
is only a pointer; stored paths are relative and stay inside the book.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import io
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import yaml
from PIL import Image, ImageOps
from pydantic import ValidationError

from bookcreator.core.models import (
    ID_PATTERN,
    ROLE_PATTERN,
    BookSpec,
    BookState,
    Candidate,
    PagePlan,
    RecordedProvider,
    ReferenceSet,
    StoryDraft,
    Target,
)

log = logging.getLogger(__name__)

BOOK_FILE = "book.yaml"
STATE_FILE = "state.json"
LOCK_FILE = ".bookcreator.lock"

RevisionKind = Literal["story", "plan"]
_REVISION_MODELS: dict[str, type[StoryDraft] | type[PagePlan]] = {
    "story": StoryDraft,
    "plan": PagePlan,
}
_REV_PATTERN = re.compile(r"^r(\d{20})-[0-9a-f]{6}$")
_REV_TIME_FORMAT = "%Y%m%d%H%M%S%f"
_CANDIDATE_GLOBS = (
    "characters/*/designs/*.json",
    "characters/*/views/*/*.json",
    "images/*/*.json",
)


class BookError(Exception):
    """A problem with a book folder, with a message the user can read."""


class BookChangedOnDisk(BookError):
    """book.yaml was edited outside this store since it was loaded (the caller must reload)."""


# ---------------------------------------------------------------------- helpers


def atomic_write(path: Path, data: bytes | str) -> None:
    """Write `data` to `path` so readers see the old or the new file, never a partial one."""
    path = Path(path)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _try_lock(path: Path) -> int | None:
    """Take an exclusive non-blocking flock on `path`. Returns the fd, or None if it is held.

    Each call opens its own file description, so two stores in one process conflict too.
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:  # BlockingIOError (held elsewhere) or an unsupported filesystem
        os.close(fd)
        return None
    return fd


def _now(after: str | None = None) -> str:
    """Current UTC time as ISO text with microseconds; strictly later than `after` if given."""
    now = datetime.now(UTC)
    if after is not None:
        last = datetime.fromisoformat(after)
        if now <= last:
            now = last + timedelta(microseconds=1)
    return now.isoformat(timespec="microseconds")


def _parse_spec(raw: bytes) -> BookSpec:
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise BookError("Not a BookCreator book") from exc
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise BookError("Not a BookCreator book")
    try:
        return BookSpec.model_validate(data)
    except ValidationError as exc:
        raise BookError(f"book.yaml is not valid: {exc}") from exc


def _dump_spec(spec: BookSpec) -> str:
    return yaml.safe_dump(
        spec.model_dump(mode="json"), sort_keys=False, allow_unicode=True, width=100
    )


# ------------------------------------------------------------------------ store


class BookStore:
    root: Path
    spec: BookSpec
    state: BookState
    read_only: bool

    def __init__(self, root: Path, spec: BookSpec, spec_hash: str, lock_fd: int | None):
        self.root = Path(root)
        self._real_root = self.root.resolve()
        self.spec = spec
        self._spec_hash = spec_hash
        self._lock_fd = lock_fd
        self.read_only = lock_fd is None
        self._closed = False
        self.state = BookState()
        self._candidates: dict[str, list[Candidate]] = {}
        self._mutex = threading.RLock()

    # ------------------------------------------------------- opening and closing

    @classmethod
    def create(cls, root: Path, spec: BookSpec) -> BookStore:
        root = Path(root)
        try:
            spec = BookSpec.model_validate(spec.model_dump())
        except ValidationError as exc:
            raise BookError(f"Invalid book settings: {exc}") from exc
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise BookError(f"{root} already exists and is not empty")
        root.mkdir(parents=True, exist_ok=True)
        fd = _try_lock(root / LOCK_FILE)
        if fd is None:
            raise BookError(f"{root} is in use by another BookCreator window")
        try:
            text = _dump_spec(spec)
            store = cls(root, spec, _sha256_bytes(text.encode("utf-8")), fd)
            atomic_write(root / BOOK_FILE, text)
            store.save_state()
        except BaseException:
            os.close(fd)
            raise
        return store

    @classmethod
    def open(cls, root: Path) -> BookStore:
        root = Path(root)
        try:
            raw = (root / BOOK_FILE).read_bytes()
        except OSError as exc:
            raise BookError("Not a BookCreator book") from exc
        spec = _parse_spec(raw)  # nothing has been written yet if this raises
        try:
            fd = _try_lock(root / LOCK_FILE)
        except OSError:  # cannot create the lock file (e.g. a read-only folder)
            fd = None
        store = cls(root, spec, _sha256_bytes(raw), fd)
        try:
            store._load_state()
            store._scan_candidates()
        except BaseException:
            store.close()
            raise
        return store

    @classmethod
    def peek(cls, root: Path) -> BookStore:
        """Open a book read-only for a quick look: takes no lock and writes nothing.

        Meant for listings (the library). It works even while another window has the book open.
        """
        root = Path(root)
        try:
            raw = (root / BOOK_FILE).read_bytes()
        except OSError as exc:
            raise BookError("Not a BookCreator book") from exc
        store = cls(root, _parse_spec(raw), _sha256_bytes(raw), None)
        store._load_state()
        store._scan_candidates()
        return store

    def close(self) -> None:
        self._closed = True
        self.read_only = True
        fd, self._lock_fd = self._lock_fd, None
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def __enter__(self) -> BookStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def require_writable(self) -> None:
        """Raise `BookError` (the one read-only message) unless this store may write."""
        if self._closed:
            raise BookError("This book is closed and read-only")
        if self.read_only:
            raise BookError(
                "This book is open read-only because another BookCreator window has it open"
            )

    # ------------------------------------------------------------------- paths

    def path(self, rel: str) -> Path:
        """Absolute path of a book-relative path; refuses anything that leaves the book."""
        if not isinstance(rel, str) or not rel or "\0" in rel or Path(rel).is_absolute():
            raise BookError(f"Invalid book path {rel!r}")
        resolved = (self._real_root / rel).resolve()
        if not resolved.is_relative_to(self._real_root) or resolved == self._real_root:
            raise BookError(f"Path {rel!r} is outside the book")
        return resolved

    # ---------------------------------------------------------- settings, state

    def save_spec(self, spec: BookSpec) -> None:
        with self._mutex:
            self.require_writable()
            try:
                spec = BookSpec.model_validate(spec.model_dump())
            except ValidationError as exc:
                raise BookError(f"Invalid book settings: {exc}") from exc
            book_file = self.root / BOOK_FILE
            try:
                on_disk = _sha256_bytes(book_file.read_bytes())
            except OSError as exc:
                raise BookError("book.yaml is missing") from exc
            if on_disk != self._spec_hash:
                raise BookChangedOnDisk(
                    "book.yaml changed on disk since it was loaded; reload the book "
                    "before saving settings"
                )
            text = _dump_spec(spec)
            atomic_write(book_file, text)
            self.spec = spec
            self._spec_hash = _sha256_bytes(text.encode("utf-8"))

    def reload(self) -> None:
        """Re-read book.yaml, state.json and the candidate sidecars from disk."""
        with self._mutex:
            try:
                raw = (self.root / BOOK_FILE).read_bytes()
            except OSError as exc:
                raise BookError("Not a BookCreator book") from exc
            self.spec = _parse_spec(raw)
            self._spec_hash = _sha256_bytes(raw)
            self._load_state()
            self._scan_candidates()

    def save_state(self) -> None:
        with self._mutex:
            self.require_writable()
            atomic_write(self.root / STATE_FILE, self.state.model_dump_json(indent=2))

    def _load_state(self) -> None:
        path = self.root / STATE_FILE
        if not path.exists():
            self.state = BookState()
            return
        try:
            self.state = BookState.model_validate_json(path.read_bytes())
        except (OSError, ValidationError) as exc:
            raise BookError(f"state.json is damaged: {exc}") from exc

    # --------------------------------------------------------------- revisions

    @staticmethod
    def _check_kind(kind: str) -> type[StoryDraft] | type[PagePlan]:
        try:
            return _REVISION_MODELS[kind]
        except KeyError:
            raise BookError(f"Unknown revision kind {kind!r}") from None

    @staticmethod
    def _check_rev(rev: str) -> None:
        if not isinstance(rev, str) or not _REV_PATTERN.match(rev):
            raise BookError(f"Invalid revision id {rev!r}")

    def save_revision(self, kind: RevisionKind, model: StoryDraft | PagePlan) -> str:
        """Write a new immutable revision and make it current. Returns its id."""
        with self._mutex:
            self.require_writable()
            model_type = self._check_kind(kind)
            if not isinstance(model, model_type):
                raise BookError(f"A {kind} revision must be a {model_type.__name__}")
            directory = self.root / kind
            while True:
                stamp = datetime.now(UTC).strftime(_REV_TIME_FORMAT)
                rev = f"r{stamp}-{secrets.token_hex(3)}"
                if not (directory / f"{rev}.json").exists():
                    break
            atomic_write(directory / f"{rev}.json", model.model_dump_json(indent=2))
            self.state.current[kind] = rev
            self.save_state()
            return rev

    def current_story(self) -> StoryDraft | None:
        """The current story draft, or None while there is none."""
        draft = self.load_revision("story")
        if draft is not None and not isinstance(draft, StoryDraft):
            raise BookError("The current story is not a story draft")
        return draft

    def current_plan(self) -> PagePlan | None:
        """The current page plan, or None while there is none."""
        plan = self.load_revision("plan")
        if plan is not None and not isinstance(plan, PagePlan):
            raise BookError("The current page plan is not a page plan")
        return plan

    def load_revision(
        self, kind: RevisionKind, rev: str | None = None
    ) -> StoryDraft | PagePlan | None:
        model_type = self._check_kind(kind)
        with self._mutex:
            if rev is None:
                rev = self.state.current.get(kind)
                if rev is None:
                    return None
            self._check_rev(rev)
            path = self.root / kind / f"{rev}.json"
            try:
                return model_type.model_validate_json(path.read_bytes())
            except FileNotFoundError:
                raise BookError(f"No {kind} revision {rev}") from None
            except (OSError, ValidationError) as exc:
                raise BookError(f"{kind} revision {rev} is damaged: {exc}") from exc

    def list_revisions(self, kind: RevisionKind) -> list[dict[str, str]]:
        self._check_kind(kind)
        found = []
        for path in sorted((self.root / kind).glob("r*.json")):
            match = _REV_PATTERN.match(path.stem)
            if match:
                created = datetime.strptime(match.group(1), _REV_TIME_FORMAT).replace(tzinfo=UTC)
                found.append(
                    {"rev": path.stem, "created_at": created.isoformat(timespec="microseconds")}
                )
        return found

    def restore_revision(self, kind: RevisionKind, rev: str) -> None:
        """Make an existing revision current again (nothing is copied or deleted)."""
        with self._mutex:
            self.require_writable()
            self._check_kind(kind)
            self._check_rev(rev)
            if not (self.root / kind / f"{rev}.json").is_file():
                raise BookError(f"No {kind} revision {rev}")
            self.state.current[kind] = rev
            self.save_state()

    # -------------------------------------------------------------- candidates

    @staticmethod
    def _candidate_dir(target: Target) -> str:
        if target.kind == "design":
            return f"characters/{target.id}/designs"
        if target.kind == "view":
            return f"characters/{target.id}/views/{target.role}"
        return f"images/{target.id}"

    @staticmethod
    def _parse_target(key: str) -> Target:
        try:
            return Target.parse(key)
        except ValueError as exc:
            raise BookError(f"Invalid target {key!r}") from exc

    def add_candidate(self, target: Target, staged: Path, metadata: dict[str, Any]) -> Candidate:
        """Store a generated image as a new candidate. Never changes the selection."""
        with self._mutex:
            self.require_writable()
            target = Target.model_validate(target.model_dump())
            png = self._to_png(Path(staged))
            folder = self._candidate_dir(target)
            existing = self._candidates.get(target.key, [])
            while True:
                cid = f"c{secrets.token_hex(6)}"
                if not (self.root / folder / f"{cid}.png").exists():
                    break
            last = max((c.created_at for c in self._all_candidates()), default=None)
            candidate = Candidate(
                id=cid,
                target=target.key,
                path=f"{folder}/{cid}.png",
                created_at=_now(after=last),
                fingerprint=_sha256_bytes(png),
                metadata=metadata,
            )
            try:
                sidecar = candidate.model_dump_json(indent=2)
            except (ValueError, TypeError) as exc:
                raise BookError(f"Candidate metadata cannot be saved: {exc}") from exc
            png_path = self.path(candidate.path)
            atomic_write(png_path, png)
            try:
                atomic_write(png_path.with_suffix(".json"), sidecar)
            except BaseException:
                png_path.unlink(missing_ok=True)  # leave no image without its sidecar
                raise
            self._candidates[target.key] = [*existing, candidate]
            return candidate

    @staticmethod
    def _to_png(staged: Path) -> bytes:
        try:
            with Image.open(staged) as img:
                img.load()
                img = ImageOps.exif_transpose(img)
                if img.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I;16"):
                    img = img.convert("RGBA" if "A" in img.mode else "RGB")
                out = io.BytesIO()
                img.save(out, "PNG")
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            # UnidentifiedImageError is an OSError; so is a missing file
            raise BookError(f"{staged.name} is not a readable image") from exc
        return out.getvalue()

    def _all_candidates(self) -> list[Candidate]:
        return [c for group in self._candidates.values() for c in group]

    def all_candidates(self) -> list[Candidate]:
        """Every candidate of every target (designs, views and illustrations)."""
        with self._mutex:
            return self._all_candidates()

    def _scan_candidates(self) -> None:
        found: dict[str, list[Candidate]] = {}
        for pattern in _CANDIDATE_GLOBS:
            for sidecar in sorted(self.root.glob(pattern)):
                candidate = self._read_sidecar(sidecar)
                if candidate is not None:
                    found.setdefault(candidate.target, []).append(candidate)
        for group in found.values():
            group.sort(key=lambda c: (c.created_at, c.id))
        self._candidates = found

    def _read_sidecar(self, sidecar: Path) -> Candidate | None:
        try:
            candidate = Candidate.model_validate_json(sidecar.read_bytes())
            target = Target.parse(candidate.target)
            expected = f"{self._candidate_dir(target)}/{candidate.id}.png"
            if candidate.path != expected or not self.path(candidate.path).is_file():
                raise ValueError("sidecar does not match its image")
            if self.path(candidate.path).with_suffix(".json") != sidecar.resolve():
                raise ValueError("sidecar is in the wrong folder")
        except (OSError, ValueError, BookError) as exc:  # ValidationError is a ValueError
            log.warning("Ignoring unreadable candidate %s: %s", sidecar, exc)
            return None
        return candidate

    def candidates(self, target_key: str) -> list[Candidate]:
        """Candidates for a target, oldest first."""
        with self._mutex:
            return list(self._candidates.get(self._parse_target(target_key).key, []))

    def update_candidate_metadata(self, target_key: str, candidate_id: str, changes: dict[str, Any]) -> Candidate:
        """Set top-level keys of a candidate's metadata (e.g. its picture check) and rewrite its
        sidecar. The image, its id and its fingerprint stay as they are (metadata never enters a
        fingerprint). `BookError` if there is no such candidate or the metadata cannot be saved."""
        with self._mutex:
            self.require_writable()
            key = self._parse_target(target_key).key
            group = self._candidates.get(key, [])
            found = next((c for c in group if c.id == candidate_id), None)
            if found is None:
                raise BookError(f"No candidate {candidate_id} for {key}")
            updated = found.model_copy(update={"metadata": {**found.metadata, **copy.deepcopy(changes)}})
            try:
                sidecar = updated.model_dump_json(indent=2)
            except (ValueError, TypeError) as exc:
                raise BookError(f"Candidate metadata cannot be saved: {exc}") from exc
            try:
                atomic_write(self.path(found.path).with_suffix(".json"), sidecar)
            except OSError as exc:
                raise BookError(f"Cannot save {found.path}'s details: {exc.strerror}") from exc
            self._candidates[key] = [updated if c.id == candidate_id else c for c in group]
            return updated

    def delete_candidate(self, target_key: str, candidate_id: str) -> bool:
        """Delete one candidate that is not chosen and was never chosen (undo must keep working).
        True if its image is gone too; False if only the candidate is (the file could not be
        removed and stays, ignored, until the next clean-up of the folder).

        Safe if interrupted: the sidecar goes first, so the picture stops being a candidate in
        one step; an image left without its sidecar is ignored when the folder is read."""
        with self._mutex:
            self.require_writable()
            key = self._parse_target(target_key).key
            found = next((c for c in self._candidates.get(key, []) if c.id == candidate_id), None)
            if found is None:
                raise BookError(f"No candidate {candidate_id} for {key}")
            if self.state.selections.get(key) == candidate_id or any(
                entry["target"] == key and candidate_id in (entry["from"], entry["to"])
                for entry in self.state.selection_history
            ):
                raise BookError("A picture that is chosen, or was chosen, is never deleted")
            png = self.path(found.path)
            try:
                png.with_suffix(".json").unlink(missing_ok=True)
            except OSError as exc:
                raise BookError(f"Cannot delete {found.path}: {exc.strerror}") from exc
            self._candidates[key] = [c for c in self._candidates[key] if c.id != candidate_id]
            try:
                png.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not delete %s (its sidecar is gone, so it is ignored)", png)
                return False
            return True

    # --------------------------------------------------------------- selection

    def select(self, target_key: str, candidate_id: str) -> None:
        with self._mutex:
            self.require_writable()
            key = self._parse_target(target_key).key
            if not any(c.id == candidate_id for c in self._candidates.get(key, [])):
                raise BookError(f"No candidate {candidate_id} for {key}")
            previous = self.state.selections.get(key, "")
            if previous == candidate_id:
                return
            self.state.selections[key] = candidate_id
            self.state.selection_history.append(
                {"target": key, "from": previous, "to": candidate_id}
            )
            self.save_state()

    def undo_selection(self, target_key: str | None = None) -> None:
        """Undo a selection change (the candidates themselves are untouched).

        Without a target, the most recent change in the book. With one, the most recent change
        of that target only; changes made to other targets since are left alone."""
        with self._mutex:
            self.require_writable()
            if target_key is None:
                if not self.state.selection_history:
                    raise BookError("Nothing to undo")
                index = len(self.state.selection_history) - 1
            else:
                key = self._parse_target(target_key).key
                found = [
                    i for i, e in enumerate(self.state.selection_history) if e["target"] == key
                ]
                if not found:
                    raise BookError(f"Nothing to undo for {key}")
                index = found[-1]
            entry = self.state.selection_history.pop(index)
            if entry["from"]:
                self.state.selections[entry["target"]] = entry["from"]
            else:
                self.state.selections.pop(entry["target"], None)
            self.save_state()

    def selected(self, target_key: str) -> Candidate | None:
        with self._mutex:
            key = self._parse_target(target_key).key
            cid = self.state.selections.get(key)
            return next((c for c in self._candidates.get(key, []) if c.id == cid), None)

    # ---------------------------------------------------------- character files

    def add_reference_set(
        self,
        character_id: str,
        images: dict[str, bytes],
        fingerprint: str,
        inputs: dict[str, str],
        provider: RecordedProvider | None = None,
    ) -> ReferenceSet:
        """Approve a character's references: write `images` (role -> PNG bytes) as a new
        immutable revision and make it the character's approved set. Older revisions are kept.

        The folder appears all at once (it is written aside and renamed), so a crash never leaves
        a half-written revision that looks approved."""
        with self._mutex:
            self.require_writable()
            if not re.fullmatch(ID_PATTERN, character_id):
                raise BookError(f"Invalid character id {character_id!r}")
            if not images or not all(re.fullmatch(ROLE_PATTERN, role) for role in images):
                raise BookError("Invalid reference roles")
            parent = self.path(f"characters/{character_id}/references")
            parent.mkdir(parents=True, exist_ok=True)
            while True:
                stamp = datetime.now(UTC).strftime(_REV_TIME_FORMAT)
                rev = f"r{stamp}-{secrets.token_hex(3)}"
                if not (parent / rev).exists():
                    break
            aside = Path(tempfile.mkdtemp(prefix=".incoming-", dir=parent))
            try:
                aside.chmod(0o755)
                for role, data in images.items():
                    atomic_write(aside / f"{role}.png", data)
                os.rename(aside, parent / rev)
            except BaseException:
                shutil.rmtree(aside, ignore_errors=True)
                raise
            folder = f"characters/{character_id}/references/{rev}"
            approved = ReferenceSet(
                revision=rev,
                files={role: f"{folder}/{role}.png" for role in images},
                hashes={role: _sha256_bytes(data) for role, data in images.items()},
                fingerprint=fingerprint,
                inputs=inputs,
                provider=provider,
            )
            self.state.references[character_id] = approved
            self.state.approvals[character_id] = rev
            self.state.accepted_stale.pop(f"references/{character_id}", None)
            self.save_state()
            return approved


    def import_photo(self, character_id: str, source: Path) -> str:
        """Copy a reference photo into the book. Returns its book-relative path."""
        with self._mutex:
            self.require_writable()
            if not re.fullmatch(ID_PATTERN, character_id):
                raise BookError(f"Invalid character id {character_id!r}")
            source = Path(source)
            try:
                data = source.read_bytes()
            except OSError as exc:
                raise BookError(f"Cannot read photo {source.name}") from exc
            stem = re.sub(r"[^a-z0-9]+", "-", source.stem.lower()).strip("-")[:40] or "photo"
            suffix = source.suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
                suffix = ""
            folder = f"characters/{character_id}/photos"
            digest = _sha256_bytes(data)
            n = 1
            while True:
                name = f"{stem}{'' if n == 1 else f'-{n}'}{suffix}"
                target = self.path(f"{folder}/{name}")
                if not target.exists():
                    atomic_write(target, data)
                    return f"{folder}/{name}"
                if sha256_file(target) == digest:
                    return f"{folder}/{name}"
                n += 1
