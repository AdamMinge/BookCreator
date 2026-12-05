"""Versioned authoring and publication contracts shared by GUI and workers."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")]
Unit = Annotated[float, Field(ge=0, le=1)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def unique(items, label="IDs"):
    values = [item.id for item in items]
    if len(values) != len(set(values)):
        raise ValueError(f"duplicate {label}")


class BookInfo(Model):
    id: Id = "new-book"
    title: str = "Untitled book"
    language: str = "en"
    audience_age: tuple[int, int] = (5, 8)

    @model_validator(mode="after")
    def ages(self):
        if not 0 <= self.audience_age[0] <= self.audience_age[1] <= 120:
            raise ValueError("audience ages must be an ascending range")
        return self


class StorySettings(Model):
    premise: str = ""
    tone: str = "warm adventure"
    themes: list[str] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)


class Character(Model):
    id: Id
    name: str = Field(min_length=1)
    kind: Literal["human", "animal", "fantasy"] = "human"
    role: str = "protagonist"
    description: str = ""
    personality: str = ""
    outfits: dict[str, str] = Field(default_factory=lambda: {"everyday": ""})
    default_outfit: str = "everyday"
    reference_photos: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def outfit_exists(self):
        if self.default_outfit not in self.outfits:
            raise ValueError("default_outfit must name an existing outfit")
        return self


class WorldItem(Model):
    id: Id
    description: str


class World(Model):
    locations: list[WorldItem] = Field(default_factory=list)
    props: list[WorldItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def ids(self):
        unique(self.locations, "location IDs")
        unique(self.props, "prop IDs")
        return self


class Style(Model):
    preset: Literal["soft_storybook", "watercolor", "ink_comic", "custom"] = "soft_storybook"
    description: str = ""
    palette: list[str] = Field(default_factory=list)


class TextSettings(Model):
    provider: Literal["codex", "openai", "anthropic", "ollama"] = "codex"
    model: str | None = None


class LocalSettings(Model):
    preset: str = "sdxl_storybook"
    model: str = "stabilityai/stable-diffusion-xl-base-1.0"
    lora_repo: str = "rajfct/sdxl_ghibli"
    lora_file: str = "sdxl_ghibli.safetensors"
    lora_trigger: str = "studghib"
    lora_weight: float = Field(default=1, ge=0, le=2)
    steps: int = Field(default=30, ge=1, le=100)
    guidance: float = Field(default=6, ge=0, le=30)
    reference_strength: float = Field(default=0.4, ge=0, le=1)


class OpenAISettings(Model):
    model: str = "gpt-image-2.5-flare"
    quality: Literal["low", "medium", "high", "auto"] = "medium"


class ImageSettings(Model):
    provider: Literal["local", "openai"] = "local"
    character_candidates: int = Field(default=3, ge=1, le=10)
    candidates_per_illustration: int = Field(default=3, ge=1, le=10)
    pilot_illustrations: int = Field(default=3, ge=1, le=10)
    max_requests_per_run: int = Field(default=100, ge=1, le=10000)
    local: LocalSettings = Field(default_factory=LocalSettings)
    openai: OpenAISettings = Field(default_factory=OpenAISettings)


class GenerationSettings(Model):
    text: TextSettings = Field(default_factory=TextSettings)
    images: ImageSettings = Field(default_factory=ImageSettings)


class PictureBookSettings(Model):
    templates: list[str] = Field(default_factory=lambda: ["image_above_text", "full_page_with_caption", "facing_pages"])


class ComicSettings(Model):
    panels_per_page: tuple[int, int] = (2, 4)
    reading_direction: Literal["ltr", "rtl"] = "ltr"
    lettering: Literal["speech_bubbles", "captions"] = "speech_bubbles"

    @model_validator(mode="after")
    def panel_range(self):
        if not 1 <= self.panels_per_page[0] <= self.panels_per_page[1] <= 4:
            raise ValueError("panels_per_page must be an ascending range from 1 to 4")
        return self


class Typography(Model):
    preset: Literal["readable_serif", "clean_sans"] = "readable_serif"
    minimum_font_pt: float = Field(default=11, ge=8, le=28)
    font_pt: float = Field(default=15, ge=8, le=40)


class Publication(Model):
    format: Literal["picture_book", "comic"] = "picture_book"
    content_pages: int = Field(default=12, ge=1, le=128)
    page_size: Literal["square21", "a5", "a4"] = "square21"
    picture_book: PictureBookSettings = Field(default_factory=PictureBookSettings)
    comic: ComicSettings = Field(default_factory=ComicSettings)
    typography: Typography = Field(default_factory=Typography)
    cover: bool = True
    title_page: bool = True
    back_cover: bool = False
    dedication: str = ""
    end_matter: str = ""


class ExportSettings(Model):
    formats: list[Literal["pdf", "html"]] = Field(default_factory=lambda: ["pdf", "html"])
    bleed_mm: float = Field(default=3, ge=0, le=10)
    safe_margin_mm: float = Field(default=10, ge=3, le=30)
    target_dpi: int = Field(default=300, ge=72, le=600)


class BookSpec(Model):
    schema_version: Literal[2] = 2
    book: BookInfo = Field(default_factory=BookInfo)
    story: StorySettings = Field(default_factory=StorySettings)
    characters: list[Character] = Field(default_factory=list)
    world: World = Field(default_factory=World)
    style: Style = Field(default_factory=Style)
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    publication: Publication = Field(default_factory=Publication)
    export: ExportSettings = Field(default_factory=ExportSettings)

    @model_validator(mode="after")
    def ids(self):
        unique(self.characters, "character IDs")
        allowed = {"image_above_text", "image_beside_text", "full_page_with_caption", "facing_pages"}
        if not self.publication.picture_book.templates or not set(self.publication.picture_book.templates) <= allowed:
            raise ValueError("unknown or empty picture book templates")
        return self


class Dialog(Model):
    speaker: Id
    text: str


class CastMember(Model):
    character_id: Id
    outfit: str = "everyday"
    x: Unit = 0.5
    y: Unit = 0.5


class Beat(Model):
    id: Id
    narration: str = ""
    dialog: list[Dialog] = Field(default_factory=list)
    action: str = ""
    setting: str = ""
    location_id: str | None = None
    time: str = "day"
    characters: list[CastMember] = Field(default_factory=list)


class Script(Model):
    beats: list[Beat]


class Bubble(Model):
    id: Id
    dialog_index: int = Field(default=0, ge=0)
    x: Unit = 0.05
    y: Unit = 0.05
    width: Annotated[float, Field(gt=0, le=1)] = 0.4
    height: Annotated[float, Field(gt=0, le=1)] = 0.2
    tail_x: Unit = 0.5
    tail_y: Unit = 0.65

    @model_validator(mode="after")
    def inside(self):
        if self.x + self.width > 1.00001 or self.y + self.height > 1.00001:
            raise ValueError("bubble must fit inside the panel")
        return self


class Crop(Model):
    x: Unit = 0.5
    y: Unit = 0.5
    zoom: float = Field(default=1, ge=1, le=4)


class Panel(Model):
    id: Id
    beat_ids: list[Id]
    illustration_id: Id
    narration: str = ""
    dialog: list[Dialog] = Field(default_factory=list)
    bubbles: list[Bubble] = Field(default_factory=list)
    crop: Crop = Field(default_factory=Crop)


Template = Literal["image_above_text", "image_beside_text", "full_page_with_caption", "facing_pages", "comic_1", "comic_2", "comic_3", "comic_4"]


class Page(Model):
    id: Id
    template: Template = "image_above_text"
    panels: list[Panel] = Field(min_length=1, max_length=4)


class Illustration(Model):
    id: Id
    kind: Literal["scene", "cover", "back_cover"] = "scene"
    setting: str = ""
    action: str = ""
    framing: str = "medium view"
    characters: list[CastMember] = Field(default_factory=list)
    aspect_ratio: float = Field(default=1.46, ge=0.33, le=3)
    seed: int | None = None


class PublicationPlan(Model):
    pages: list[Page]
    illustrations: list[Illustration]


class Candidate(Model):
    id: Id
    illustration_id: Id
    path: str
    fingerprint: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class Job(Model):
    id: Id
    run_id: Id
    kind: str
    target_id: Id
    fingerprint: str = ""
    request: dict[str, Any] = Field(default_factory=dict)
    state: Literal["pending", "running", "paused", "cancelled", "complete", "failed", "unknown"] = "pending"
    error: str = ""
    attempts: int = 0
    result: dict[str, Any] = Field(default_factory=dict)


class Manifest(Model):
    schema_version: Literal[2] = 2
    candidates: list[Candidate] = Field(default_factory=list)
    selections: dict[str, str] = Field(default_factory=dict)
    selection_history: list[dict[str, str]] = Field(default_factory=list)
    characters: dict[str, dict[str, Any]] = Field(default_factory=dict)
    revisions: dict[str, str] = Field(default_factory=dict)
    approvals: dict[str, str] = Field(default_factory=dict)
    jobs: list[Job] = Field(default_factory=list)
    requests: dict[str, int] = Field(default_factory=dict)


def validate_plan(spec: BookSpec, script: Script, plan: PublicationPlan) -> None:
    unique(script.beats, "beat IDs")
    unique(plan.pages, "page IDs")
    unique(plan.illustrations, "illustration IDs")
    unique([p for page in plan.pages for p in page.panels], "panel IDs")
    cast = {c.id: c for c in spec.characters}
    beats = {b.id: i for i, b in enumerate(script.beats)}
    illustrations = {i.id for i in plan.illustrations}
    covered = []
    count = sum(2 if p.template == "facing_pages" else 1 for p in plan.pages)
    if count != spec.publication.content_pages:
        raise ValueError(f"expected {spec.publication.content_pages} content pages, got {count}")
    for obj in [*script.beats, *plan.illustrations]:
        names = [c.character_id for c in obj.characters]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate character in {obj.id}")
        for member in obj.characters:
            if member.character_id not in cast:
                raise ValueError(f"unknown character {member.character_id}")
            if member.outfit not in cast[member.character_id].outfits:
                raise ValueError(f"unknown outfit {member.outfit} for {member.character_id}")
    for page in plan.pages:
        expected = int(page.template[-1]) if page.template.startswith("comic_") else 1
        if len(page.panels) != expected:
            raise ValueError(f"page {page.id} requires {expected} panels")
        if spec.publication.format == "comic":
            lo, hi = spec.publication.comic.panels_per_page
            if not page.template.startswith("comic_") or not lo <= expected <= hi:
                raise ValueError(f"page {page.id} violates comic panel range")
        elif page.template not in spec.publication.picture_book.templates:
            raise ValueError(f"page {page.id} has a disabled template")
        for panel in page.panels:
            if panel.illustration_id not in illustrations:
                raise ValueError(f"unknown illustration {panel.illustration_id}")
            if not panel.beat_ids or any(b not in beats for b in panel.beat_ids):
                raise ValueError(f"unknown or empty beats for panel {panel.id}")
            covered.extend(beats[b] for b in panel.beat_ids)
            for bubble in panel.bubbles:
                if bubble.dialog_index >= len(panel.dialog):
                    raise ValueError(f"bubble {bubble.id} points to missing dialogue")
    if covered != sorted(covered) or set(covered) != set(range(len(script.beats))):
        raise ValueError("pages must cover every story beat in reading order")
    for obj in [*script.beats, *(p for page in plan.pages for p in page.panels)]:
        for line in obj.dialog:
            if line.speaker not in cast:
                raise ValueError(f"unknown speaker {line.speaker}")
