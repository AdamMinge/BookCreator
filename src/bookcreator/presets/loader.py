"""Load built-in and user style/format presets. User presets override built-ins by id.

User presets live in `<user_dir>/styles/<id>.yaml` and `<user_dir>/formats/<id>.yaml`.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Literal, TypeVar

import yaml
from pydantic import ValidationError

from bookcreator.core.models import ID_PATTERN, FormatPreset, StylePreset

log = logging.getLogger(__name__)

BUILTIN_DIR = Path(__file__).parent / "builtin"

Kind = Literal["style", "format"]
_SUBDIR = {"style": "styles", "format": "formats"}

P = TypeVar("P", StylePreset, FormatPreset)


class PresetError(Exception):
    pass


def _read_dir(directory: Path, model: type[P], *, user: bool) -> dict[str, P]:
    found: dict[str, P] = {}
    if not directory.is_dir():
        return found
    for path in sorted(directory.glob("*.yaml")):
        try:
            preset = model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
            if user and preset.id != path.stem:
                raise ValueError(f"id {preset.id!r} does not match the file name")
        except (OSError, yaml.YAMLError, ValidationError, ValueError) as exc:
            if not user:
                raise PresetError(f"built-in preset {path.name} is invalid: {exc}") from exc
            log.warning("Skipping invalid preset file %s: %s", path, exc)
            continue
        found[preset.id] = preset
    return found


def _list(user_dir: Path, kind: Kind, model: type[P]) -> list[P]:
    presets = _read_dir(BUILTIN_DIR / _SUBDIR[kind], model, user=False)
    presets.update(_read_dir(Path(user_dir) / _SUBDIR[kind], model, user=True))
    return sorted(presets.values(), key=lambda p: p.id)


def list_styles(user_dir: Path) -> list[StylePreset]:
    return _list(user_dir, "style", StylePreset)


def list_formats(user_dir: Path) -> list[FormatPreset]:
    return _list(user_dir, "format", FormatPreset)


def _save(user_dir: Path, kind: Kind, preset: StylePreset | FormatPreset) -> None:
    preset = type(preset).model_validate(preset.model_dump())  # reject ids like "../x"
    directory = Path(user_dir) / _SUBDIR[kind]
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{preset.id}.yaml"
    tmp = target.with_suffix(".yaml.tmp")
    text = yaml.safe_dump(
        preset.model_dump(mode="json"), sort_keys=False, allow_unicode=True, width=100
    )
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)


def save_user_style(user_dir: Path, preset: StylePreset) -> None:
    _save(user_dir, "style", preset)


def save_user_format(user_dir: Path, preset: FormatPreset) -> None:
    _save(user_dir, "format", preset)


def delete_user_preset(user_dir: Path, kind: Kind, id: str) -> None:
    """Delete a user preset (or user override). Built-ins cannot be deleted."""
    if kind not in _SUBDIR:
        raise PresetError(f"unknown preset kind {kind!r}")
    if not re.fullmatch(ID_PATTERN, id):
        raise PresetError(f"invalid preset id {id!r}")
    user_file = Path(user_dir) / _SUBDIR[kind] / f"{id}.yaml"
    if user_file.is_file():
        user_file.unlink()
        return
    if (BUILTIN_DIR / _SUBDIR[kind] / f"{id}.yaml").is_file():
        raise PresetError(f"{id} is a built-in {kind} preset and cannot be deleted")
    raise PresetError(f"no user {kind} preset {id}")
