"""A book project is a folder of plain files; this class is the one place that knows the layout."""
from pathlib import Path

import yaml

from bookcreator.schemas import BookConfig, CharacterSpec, Scene


class ProjectError(Exception):
    """A problem the user can fix; shown without a traceback."""


def _dump(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _load(path: Path) -> dict:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ProjectError(f"{path} is not valid YAML: {e}") from e


class BookProject:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()

    # --- construction -------------------------------------------------
    @classmethod
    def create(cls, root: Path, title: str, **config) -> "BookProject":
        root = Path(root)
        if root.exists():
            raise ProjectError(f"{root} already exists")
        for d in ["characters", "scenes", "images/print", "build"]:
            (root / d).mkdir(parents=True)
        _dump(root / "book.yaml", BookConfig(title=title, **config).model_dump())
        return cls(root)

    @classmethod
    def open(cls, root: Path) -> "BookProject":
        root = Path(root)
        if not (root / "book.yaml").is_file():
            raise ProjectError(f"{root} is not a book folder (no book.yaml); run `bookcreator init` first")
        return cls(root)

    # --- config -------------------------------------------------------
    @property
    def config(self) -> BookConfig:
        return BookConfig.model_validate(_load(self.root / "book.yaml"))

    def save_config(self, config: BookConfig) -> None:
        _dump(self.root / "book.yaml", config.model_dump())

    # --- paths --------------------------------------------------------
    def scene_path(self, id: int) -> Path:
        return self.root / "scenes" / f"{id:03d}.yaml"

    def image_path(self, id: int) -> Path:
        return self.root / "images" / f"{id:03d}.png"

    def print_image_path(self, id: int) -> Path:
        return self.root / "images" / "print" / f"{id:03d}.png"

    def character_dir(self, name: str) -> Path:
        if not name or name != Path(name).name or name.startswith("."):
            raise ProjectError(f"invalid character name: {name!r}")
        return self.root / "characters" / name

    # --- scenes -------------------------------------------------------
    def load_scenes(self) -> list[Scene]:
        scenes = [Scene.model_validate(_load(p)) for p in (self.root / "scenes").glob("*.yaml")]
        return sorted(scenes, key=lambda s: s.id)

    def save_scene(self, scene: Scene) -> None:
        _dump(self.scene_path(scene.id), scene.model_dump())

    # --- characters ---------------------------------------------------
    def list_characters(self) -> list[str]:
        base = self.root / "characters"
        return sorted(d.name for d in base.iterdir() if (d / "character.yaml").is_file())

    def load_character(self, name: str) -> CharacterSpec:
        path = self.character_dir(name) / "character.yaml"
        if not path.is_file():
            raise ProjectError(f"unknown character '{name}'")
        return CharacterSpec.model_validate(_load(path))

    def save_character(self, spec: CharacterSpec) -> None:
        _dump(self.character_dir(spec.name) / "character.yaml", spec.model_dump())

    # --- checks -------------------------------------------------------
    def validate(self) -> None:
        known = set(self.list_characters())
        for scene in self.load_scenes():
            for c in scene.image.characters:
                if c.name not in known:
                    raise ProjectError(
                        f"scene {scene.id}: unknown character '{c.name}' "
                        f"(known: {', '.join(sorted(known)) or 'none'})")

    def status(self) -> list[tuple[str, str]]:
        chars = self.list_characters()
        scenes = self.load_scenes()
        done = sum(1 for s in scenes if self.image_path(s.id).is_file())
        if not chars:
            nxt = 'bookcreator character add <name> <photo> --description "..." --outfit "..."'
        elif not scenes:
            nxt = 'bookcreator story "<your story idea>"'
        elif done < len(scenes):
            nxt = "bookcreator illustrate"
        else:
            nxt = "bookcreator build"
        return [
            ("title", self.config.title),
            ("characters", f"{len(chars)} ({', '.join(chars)})" if chars else "0"),
            ("scenes", str(len(scenes))),
            ("images", f"{done}/{len(scenes)} done"),
            ("next", nxt),
        ]
