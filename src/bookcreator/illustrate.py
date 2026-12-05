"""Generate one image per scene; skip unchanged ones; never leave a corrupt file behind."""
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Callable

from bookcreator.backends.base import ImageBackend
from bookcreator.characters import load_face
from bookcreator.project import BookProject, ProjectError
from bookcreator.prompts import build_request
from bookcreator.schemas import Scene

DEFAULT_SIZE = (1216, 832)


def _input_hash(project: BookProject, scene: Scene, seed: int, size: tuple[int, int]) -> str:
    payload = {
        "scene": scene.model_dump(),
        "characters": {c.name: project.load_character(c.name).model_dump() for c in scene.image.characters},
        "seed": seed, "size": list(size),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _atomic_write(path: Path, write: Callable[[Path], None]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        write(tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def illustrate(project: BookProject, backend: ImageBackend, scene_ids: list[int] | None = None,
               seed: int | None = None, force: bool = False, size: tuple[int, int] = DEFAULT_SIZE,
               on_progress: Callable[[int, int, int], None] = lambda *_: None) -> list[int]:
    project.validate()
    scenes = project.load_scenes()
    if scene_ids:
        known = {s.id for s in scenes}
        missing = [i for i in scene_ids if i not in known]
        if missing:
            raise ProjectError(f"no such scene: {', '.join(map(str, missing))}")
        scenes = [s for s in scenes if s.id in scene_ids]

    todo: list[tuple[Scene, int, str]] = []
    for scene in scenes:
        if scene_ids:  # explicitly asked for: always redraw, with a fresh seed so the picture differs
            effective = seed if seed is not None else secrets.randbelow(2**31)
        else:
            effective = seed if seed is not None else (
                scene.image.seed if scene.image.seed is not None else scene.id)
        digest = _input_hash(project, scene, effective, size)
        meta = project.image_path(scene.id).with_suffix(".json")
        fresh = False
        if not force and not scene_ids and project.image_path(scene.id).is_file() and meta.is_file():
            fresh = json.loads(meta.read_text()).get("hash") == digest
        if not fresh:
            todo.append((scene, effective, digest))

    specs = {n: project.load_character(n) for n in project.list_characters()}
    faces = {n: load_face(project, n) for n in specs}
    done: list[int] = []
    for i, (scene, effective, digest) in enumerate(todo, 1):
        request = build_request(scene, specs, faces, size, seed=effective)
        image = backend.generate(request)
        path = project.image_path(scene.id)
        _atomic_write(path, lambda t: image.save(t, format="PNG"))
        _atomic_write(path.with_suffix(".json"),
                      lambda t: t.write_text(json.dumps({"hash": digest, "seed": effective})))
        done.append(scene.id)
        on_progress(i, len(todo), scene.id)
    return done
