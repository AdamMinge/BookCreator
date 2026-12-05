"""Atomic project persistence. Only the application supervisor writes here."""
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import yaml
from PIL import Image

from bookcreator.core.models import BookSpec, Candidate, Manifest, PublicationPlan
from bookcreator.core.presets import resolve_style


class ProjectError(ValueError):
    """An actionable authoring/storage error."""


def fingerprint(data: object) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def uid(prefix: str = "r") -> str:
    return prefix + uuid4().hex[:16]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data.encode("utf-8") if isinstance(data, str) else data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def write_json(path: Path, data: object) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))


def safe_id(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", value):
        raise ProjectError(f"invalid ID/path: {value}")
    return value


class Project:
    def __init__(self, root: Path, spec: BookSpec, manifest: Manifest, writable: bool):
        self.root, self.spec, self.manifest = root.resolve(), spec, manifest
        self._lock = None
        self.read_only = not writable
        self._config_hash = file_hash(self.root / "book.yaml")
        if writable:
            import fcntl
            self._lock = (self.root / ".bookcreator.lock").open("a+")
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self._lock.close()
                self._lock = None
                self.read_only = True

    @classmethod
    def create(cls, root: Path, spec: BookSpec) -> "Project":
        spec = BookSpec.model_validate(spec.model_dump())
        root = Path(root).resolve()
        if root.exists():
            raise ProjectError("Choose a new folder; this project folder already exists")
        root.mkdir(parents=True)
        atomic_write(root / "book.yaml", yaml.safe_dump(spec.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
        write_json(root / "state/manifest.json", Manifest().model_dump(mode="json"))
        return cls.open(root)

    @classmethod
    def open(cls, root: Path, writable: bool = True) -> "Project":
        root = Path(root).resolve()
        try:
            raw = yaml.safe_load((root / "book.yaml").read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or raw.get("schema_version") != 2:
                raise ProjectError("Unsupported project version. Keep this book in the previous application; create a new v2 book.")
            spec = BookSpec.model_validate(raw)
            manifest = Manifest.model_validate_json((root / "state/manifest.json").read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError, ValueError) as e:
            if isinstance(e, ProjectError):
                raise
            raise ProjectError(f"Cannot open book: {e}") from e
        return cls(root, spec, manifest, writable)

    def close(self) -> None:
        if self._lock:
            self._lock.close()
            self._lock = None
        self.read_only = True

    def path(self, relative: str) -> Path:
        rel = Path(relative)
        resolved = (self.root / rel).resolve()
        if rel.is_absolute() or ".." in rel.parts or not resolved.is_relative_to(self.root):
            raise ProjectError(f"path must stay inside the book: {relative}")
        return resolved

    def check_write(self) -> None:
        if self.read_only:
            raise ProjectError("This book is read-only (another window may be editing it)")
        if file_hash(self.root / "book.yaml") != self._config_hash:
            raise ProjectError("Book settings changed externally. Reopen the book before saving.")

    def save_spec(self, spec: BookSpec) -> None:
        self.check_write()
        checked = BookSpec.model_validate(spec.model_dump())
        atomic_write(self.root / "book.yaml", yaml.safe_dump(checked.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
        self.spec = checked
        self._config_hash = file_hash(self.root / "book.yaml")

    def save_manifest(self) -> None:
        self.check_write()
        checked = Manifest.model_validate(self.manifest.model_dump())
        write_json(self.path("state/manifest.json"), checked.model_dump(mode="json"))

    def save_revision(self, kind: str, data: dict) -> str:
        self.check_write()
        safe_id(kind)
        revision = uid()
        write_json(self.path(f"revisions/{kind}/{revision}.json"), data)
        self.manifest.revisions[kind] = revision
        self.save_manifest()
        return revision

    def read_revision(self, kind: str, revision: str | None = None) -> dict | None:
        revision = revision or self.manifest.revisions.get(kind)
        if not revision:
            return None
        return json.loads(self.path(f"revisions/{safe_id(kind)}/{safe_id(revision)}.json").read_text())

    def plan(self) -> PublicationPlan | None:
        data = self.read_revision("plan")
        return PublicationPlan.model_validate(data) if data else None

    def add_candidate(self, illustration_id: str, staged: Path, metadata: dict) -> Candidate:
        self.check_write()
        safe_id(illustration_id)
        candidate_id = uid("c")
        relative = f"images/{illustration_id}/{candidate_id}.png"
        # Decode and normalize before committing any candidate record.
        import io
        with Image.open(staged) as img:
            img.load()
            normalized = io.BytesIO()
            img.convert("RGB").save(normalized, format="PNG")
            dimensions = list(img.size)
        candidate = Candidate(id=candidate_id, illustration_id=illustration_id,
                              path=relative, fingerprint=metadata.get("fingerprint", ""),
                              metadata={**metadata, "dimensions": dimensions}, created_at=now())
        atomic_write(self.path(relative), normalized.getvalue())
        write_json(self.path(relative).with_suffix(".json"), candidate.model_dump(mode="json"))
        self.manifest.candidates.append(candidate)
        self.save_manifest()
        return candidate

    def candidate(self, candidate_id: str) -> Candidate:
        for item in self.manifest.candidates:
            if item.id == candidate_id:
                return item
        raise ProjectError(f"Unknown candidate: {candidate_id}")

    def select(self, illustration_id: str, candidate_id: str) -> None:
        self.check_write()
        item = self.candidate(candidate_id)
        if item.illustration_id != illustration_id:
            raise ProjectError("Candidate belongs to another illustration")
        self.manifest.selection_history.append(dict(self.manifest.selections))
        self.manifest.selections[illustration_id] = candidate_id
        self.save_manifest()

    def undo_selection(self) -> None:
        self.check_write()
        if self.manifest.selection_history:
            self.manifest.selections = self.manifest.selection_history.pop()
            self.save_manifest()

    def selected(self, illustration_id: str) -> Candidate | None:
        chosen = self.manifest.selections.get(illustration_id)
        return self.candidate(chosen) if chosen else None

    def illustration_inputs(self, illustration_id: str) -> dict:
        plan = self.plan()
        image = next((i for i in plan.illustrations if i.id == illustration_id), None) if plan else None
        if image is None:
            raise ProjectError(f"Unknown illustration: {illustration_id}")
        cast = {c.id: c for c in self.spec.characters}
        characters = {}
        for member in image.characters:
            if member.character_id not in cast:
                raise ProjectError(f"Unknown character: {member.character_id}")
            char = cast[member.character_id]
            state = self.manifest.characters.get(char.id, {})
            refs = state.get("references", {})
            characters[char.id] = {
                "description": char.description, "kind": char.kind,
                "outfit": char.outfits.get(member.outfit), "revision": state.get("revision"),
                "references": {role: file_hash(self.path(path)) if self.path(path).is_file() else "missing"
                               for role, path in refs.items()},
            }
        options = self.spec.generation.images
        return {"image": image.model_dump(mode="json"), "characters": characters,
                "style": resolve_style(self.spec), "world": self.spec.world.model_dump(mode="json"),
                "provider": options.provider, "options": getattr(options, options.provider).model_dump(mode="json"),
                "prompt_version": 1}

    def current_fingerprint(self, illustration_id: str) -> str:
        return fingerprint(self.illustration_inputs(illustration_id))

    def selection_fresh(self, illustration_id: str) -> bool:
        item = self.selected(illustration_id)
        return bool(item and self.path(item.path).is_file()
                    and item.fingerprint == self.current_fingerprint(illustration_id))

    def import_asset(self, source: Path, destination: str) -> str:
        self.check_write()
        import io
        with Image.open(source) as image:
            image.load()
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="PNG")
        atomic_write(self.path(destination), buf.getvalue())
        return destination
