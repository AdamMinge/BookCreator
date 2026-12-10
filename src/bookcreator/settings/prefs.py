"""Global preferences (`prefs.yaml`) and the one place a new book takes its settings from.

Preferences only seed *new* books: `new_book_spec` copies the chosen presets and the generation
settings into the book, so later changes here (or to a preset) never touch an existing book.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Literal

import platformdirs
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationError,
    field_validator,
    model_validator,
)

from bookcreator.core.models import (
    BookSpec,
    GenerationSettings,
    LocalQuality,
    LocalRefSize,
    LocalSize,
    LocalSteps,
    PageText,
    PicturesEvery,
    StoryInputs,
    StoryWriter,
    migrate_generation,
)
from bookcreator.core.store import BookError, atomic_write
from bookcreator.engine.models import DEFAULT_STORY_MODEL, is_story_model
from bookcreator.presets.loader import list_formats, list_styles

log = logging.getLogger(__name__)

PREFS_FILE = "prefs.yaml"
MODELS_DIR = "models"  # the cache folder's subfolder for downloaded local models
# Pictures are always made by the app's own picture engine, and stories are written by a story
# model in its local AI engine unless the author chose OpenAI (`story_writer`).
DEFAULT_TEXT_PROVIDER = "local"
DEFAULT_OPENAI_MODEL = "gpt-6-luna"  # OpenAI's low-cost model (December 2026)


def _default_books_dir() -> str:
    return str(Path.home() / "Documents" / "BookCreator")


def _default_cache_dir() -> str:
    return platformdirs.user_cache_dir("bookcreator")


class Preferences(BaseModel):
    # Unknown keys are dropped so a prefs file from a newer version still loads, and so do the
    # options of the paid providers an older version had: they are gone on the next save.
    model_config = ConfigDict(extra="ignore")

    text_provider: Literal["local"] = DEFAULT_TEXT_PROVIDER
    text_model: str | None = None
    story_writer: StoryWriter = "local"
    # The model OpenAI writes with, for every book it writes: names change, so it is free text
    # (but only what can be a name: it is part of an address).
    openai_text_model: str = Field(default=DEFAULT_OPENAI_MODEL, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
    # The story model the local AI engine writes with (an `engine.models` id of purpose "story").
    # About this computer, not a book: a book uses it unless its own `text_model` names another
    # installed story model.
    story_model: str = DEFAULT_STORY_MODEL
    image_provider: Literal["local"] = "local"
    local_engine: str = ""
    local_quality: LocalQuality = "balanced"
    local_steps: LocalSteps = 4
    local_size: LocalSize = 1024
    local_ref_size: LocalRefSize = 512
    design_versions: PositiveInt = 3
    illustration_versions: PositiveInt = 3
    pilot_count: PositiveInt = 3
    max_requests_per_run: PositiveInt = 100
    default_format: str = "square-picture-book"
    default_style: str = "anime-film"
    default_language: str = "en"
    default_audience: str = "children"
    default_content_pages: PositiveInt = 12
    default_page_text: PageText = "medium"
    default_pictures_every: PicturesEvery = 1
    books_dir: str = Field(default_factory=_default_books_dir)
    cache_dir: str = Field(default_factory=_default_cache_dir)
    # Check each new picture with the local picture checker (when it is installed). About this
    # computer, not a book: books do not copy it.
    check_pictures: bool = True

    @model_validator(mode="before")
    @classmethod
    def _migrate(cls, data: Any) -> Any:
        # an older prefs file names its providers as a book does (a null provider too)
        return migrate_generation(data)

    @field_validator("story_model", mode="before")
    @classmethod
    def _known_story_model(cls, value: object) -> object:
        # a model this version does not list (an older or newer prefs file) gives the default
        return value if is_story_model(value) else DEFAULT_STORY_MODEL


def default_config_dir() -> Path:
    return Path(platformdirs.user_config_dir("bookcreator"))


def load_prefs(config_dir: Path) -> Preferences:
    """Read `prefs.yaml`; a missing or damaged file gives the defaults (a damaged one is kept)."""
    path = Path(config_dir) / PREFS_FILE
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Preferences()
    except OSError as exc:
        log.warning("Cannot read %s: %s", path, exc)
        return Preferences()
    try:
        data = yaml.safe_load(raw)
        return Preferences.model_validate(data if data is not None else {})
    except (yaml.YAMLError, ValidationError) as exc:
        log.warning("Ignoring damaged preferences %s: %s", path, exc)
        try:
            path.replace(path.with_name(PREFS_FILE + ".corrupt"))
        except OSError:
            pass
        return Preferences()


def save_prefs(config_dir: Path, prefs: Preferences) -> None:
    prefs = Preferences.model_validate(prefs.model_dump())
    text = yaml.safe_dump(prefs.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    atomic_write(Path(config_dir) / PREFS_FILE, text)


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:64].strip("-")
    return slug or "book"


def new_book_spec(
    prefs: Preferences,
    title: str,
    format_id: str,
    style_id: str,
    user_dir: Path,
    **overrides: Any,
) -> BookSpec:
    """A new book's settings: presets and generation settings are copied in, not referenced.

    `overrides` are `BookSpec` fields (`id`, `language`, `page_size`, `characters`, ...); a
    `generation` dict is merged over the generation settings taken from `prefs`.
    """
    fmt = next((f for f in list_formats(user_dir) if f.id == format_id), None)
    if fmt is None:
        raise BookError(f"No format preset {format_id!r}")
    style = next((s for s in list_styles(user_dir) if s.id == style_id), None)
    if style is None:
        raise BookError(f"No style preset {style_id!r}")

    generation: dict[str, Any] = {
        "text_provider": prefs.text_provider,
        "text_model": prefs.text_model,
        "story_writer": prefs.story_writer,
        "image_provider": prefs.image_provider,
        "local_engine": prefs.local_engine,
        "local_quality": prefs.local_quality,
        "local_steps": prefs.local_steps,
        "local_size": prefs.local_size,
        "local_ref_size": prefs.local_ref_size,
        "design_versions": prefs.design_versions,
        "illustration_versions": prefs.illustration_versions,
        "pilot_count": prefs.pilot_count,
        "max_requests_per_run": prefs.max_requests_per_run,
    }
    extra_generation = overrides.pop("generation", None)
    if isinstance(extra_generation, GenerationSettings):
        extra_generation = extra_generation.model_dump()
    generation.update(extra_generation or {})

    fields: dict[str, Any] = {
        "id": slugify(title),
        "title": title,
        "language": prefs.default_language,
        "audience": prefs.default_audience,
        "content_pages": prefs.default_content_pages,
        "page_text": prefs.default_page_text,
        "pictures_every": prefs.default_pictures_every,
        "page_size": fmt.default_page_size,
        "story": StoryInputs(),
        "characters": [],
    }
    fields.update(overrides)
    try:
        return BookSpec.model_validate(
            {
                **fields,
                "style": style.model_dump(),
                "format": fmt.model_dump(),
                "generation": generation,
            }
        )
    except ValidationError as exc:
        raise BookError(f"Invalid book settings: {exc}") from exc

