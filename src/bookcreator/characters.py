"""Adding a child to a book: normalize photos, crop a face reference, preview the stylized look."""
import shutil
from pathlib import Path
from typing import Callable

from PIL import Image

from bookcreator.backends.base import ImageBackend
from bookcreator.imageio import crop_face, open_image
from bookcreator.project import BookProject, ProjectError
from bookcreator.prompts import build_request
from bookcreator.schemas import CharacterSpec, Scene


def add_character(project: BookProject, name: str, photos: list[Path], description: str, outfit: str,
                  backend: ImageBackend | None, previews: int = 3,
                  warn: Callable[[str], None] = print) -> CharacterSpec:
    d = project.character_dir(name)
    if d.exists():
        raise ProjectError(f"character '{name}' already exists")
    if not photos:
        raise ProjectError("at least one photo is required")
    try:  # read every photo first so a bad file leaves no half-made character behind
        images = [open_image(Path(p)) for p in photos]
    except ValueError as e:
        raise ProjectError(str(e)) from e

    (d / "photos").mkdir(parents=True)
    for i, img in enumerate(images, 1):
        img.save(d / "photos" / f"{i}.png")
    face, found = crop_face(images[0])
    if not found:
        warn(f"no face detected in the first photo of {name}; using the centre of the image instead")
    face.save(d / "face.png")
    spec = CharacterSpec(name=name, description=description, outfit=outfit)
    project.save_character(spec)

    if backend is not None:
        try:
            _make_previews(d / "previews", backend, spec, face, previews)
        except BaseException:  # incl. Ctrl-C: never leave a half-made character that blocks a retry
            shutil.rmtree(d, ignore_errors=True)
            raise
    return spec


def _make_previews(out: Path, backend: ImageBackend, spec: CharacterSpec, face: Image.Image, previews: int) -> None:
    out.mkdir()
    scene = Scene.model_validate({
        "id": 0, "narration": "",
        "image": {"setting": "soft plain background", "action": "standing and smiling, portrait",
                  "characters": [{"name": spec.name, "position": "center"}]}})
    for k in range(1, previews + 1):
        req = build_request(scene, {spec.name: spec}, {spec.name: face}, (1024, 1024), seed=k)
        backend.generate(req).save(out / f"{k}.png")


def approve_preview(project: BookProject, name: str, index: int) -> None:
    spec = project.load_character(name)
    rel = f"previews/{index}.png"
    if not (project.character_dir(name) / rel).is_file():
        raise ProjectError(f"{name} has no preview {index}")
    spec.approved_preview = rel
    project.save_character(spec)


def load_face(project: BookProject, name: str) -> Image.Image:
    path = project.character_dir(name) / "face.png"
    if not path.is_file():
        raise ProjectError(f"character '{name}' has no face.png")
    return open_image(path)
