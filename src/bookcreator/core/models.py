"""Pydantic models shared by the whole app: presets, book settings, story, page plan, state."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
    model_validator,
)

ID_PATTERN = r"^[a-z0-9][a-z0-9-]{0,63}$"

Id = Annotated[str, StringConstraints(pattern=ID_PATTERN)]

ROLE_PATTERN = r"^[a-z][a-z_]{0,31}$"

TemplateId = Literal[
    "image_above_text",
    "image_beside_text",
    "full_page_caption",
    "spread",
    "half_image_text",
    "small_image_text",
    "text_only",
    "comic_1",
    "comic_2",
    "comic_3",
    "comic_4",
]

# The templates for pages with more text: any picture book may use them, whatever its format
# lists (`BookSpec.templates`), since the book's own text settings decide when they are needed.
TEXT_TEMPLATES: tuple[TemplateId, ...] = ("half_image_text", "small_image_text", "text_only")
TEXT_ONLY: TemplateId = "text_only"  # the one template without a picture

# How much text a picture-book page has, and how often a page has a picture (every page, every
# second, every third). A comic has neither: its panels decide.
PageText = Literal["short", "medium", "long"]
PicturesEvery = Literal[1, 2, 3]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------- presets


class StylePreset(_Model):
    id: Id
    name: str
    description: str
    prompt: str
    avoid: str
    palette: list[str]
    sample: str | None = None
    local: dict = Field(default_factory=dict)
    # Extra wording an older BookCreator added for OpenAI. Nothing reads it to make a picture, but
    # it is part of the style's fingerprint (`staleness.style_image_fields`), so it is kept as
    # the book has it: dropping it would make every picture of a book that set it out of date.
    openai_prompt: str = ""
    version: int = 1


# Fields of a style that nothing sets any more but that are in its fingerprint: a preset keeps
# the value it has (`api.routes.presets.put_preset` ignores a new one).
RETIRED_STYLE_FIELDS = ("openai_prompt",)


class Typography(_Model):
    font: Literal["serif", "sans", "comic"] = "serif"
    body_pt: float = 16
    min_pt: float = 11
    line_height: float = 1.35


class ComicSettings(_Model):
    panels_min: int = 1
    panels_max: int = 4
    gutter_mm: Annotated[float, Field(ge=0, le=30)] = 4
    reading: Literal["ltr", "rtl"] = "ltr"


class FrontMatter(_Model):
    cover: bool = True
    title_page: bool = True
    dedication: bool = False
    end_page: bool = False
    back_cover: bool = False


class FormatPreset(_Model):
    id: Id
    name: str
    description: str
    kind: Literal["picture_book", "comic"]
    page_sizes: dict[str, tuple[PositiveFloat, PositiveFloat]]  # millimetres (width, height)
    default_page_size: str
    bleed_mm: float = 3
    safe_margin_mm: float = 10
    templates: list[TemplateId]
    typography: Typography
    comic: ComicSettings | None = None
    front_matter: FrontMatter
    version: int = 1

    @model_validator(mode="after")
    def _default_size_exists(self) -> FormatPreset:
        if self.default_page_size not in self.page_sizes:
            raise ValueError(f"default_page_size {self.default_page_size!r} is not in page_sizes")
        return self


# --------------------------------------------------------------- book settings

# Who writes a book's text: the story model on this computer, or OpenAI (only when the author
# chose it). A setting of its own: an old book's `text_provider: openai`, from before BookCreator
# was local only, must never make it send its text anywhere.
StoryWriter = Literal["local", "openai"]

LocalQuality = Literal["fast", "balanced", "best", "custom"]
LocalSteps = Annotated[int, Field(ge=1, le=16)]
LocalSize = Annotated[int, Field(ge=512, le=1536, multiple_of=64)]  # about this many px square
LocalRefSize = Annotated[int, Field(ge=256, le=768, multiple_of=64)]  # 768: the 8 GB limit


# Settings an older BookCreator wrote for its paid providers. A book or prefs file that has them
# still loads; they are read for nothing and are gone on the next save (none is in a fingerprint).
RETIRED_GENERATION_FIELDS = (
    "openai_model",
    "openai_quality",
    "share_photos_with_openai",  # a book-wide switch from before photos were decided per subject
)


def local_story_model(value: Any) -> str | None:
    """A book's or the prefs' own `text_model`, kept only when it names a story model of the
    engine; an older free-text name (a model of the author's own Ollama) gives None, the story
    model chosen in Settings. Whether it is installed is decided when the text is written."""
    from bookcreator.engine.models import is_story_model

    return value if is_story_model(value) else None


def migrate_generation(data: Any) -> Any:
    """Old generation settings as they load today: the old provider fields are always "local",
    whatever an older book or prefs file names (OpenAI writes the text only by `story_writer`)."""
    if not isinstance(data, dict):
        return data
    data = {k: v for k, v in data.items() if k not in RETIRED_GENERATION_FIELDS}
    data["text_provider"] = "local"
    if "image_provider" in data:
        data["image_provider"] = "local"
    if "text_model" in data:
        data["text_model"] = local_story_model(data["text_model"])
    return data


class GenerationSettings(_Model):
    # Always "local"; older values load as "local". `story_writer` says who writes the text.
    text_provider: Literal["local"] = "local"
    story_writer: StoryWriter = "local"
    text_model: str | None = None  # a story model of the engine; None: the one chosen in Settings
    image_provider: Literal["local"] = "local"
    local_engine: str = ""
    # Local engine only: how long each picture takes, and how much detail it gets. "custom" uses
    # the three values below; the named presets have their own (`images.local.QUALITY_PRESETS`).
    local_quality: LocalQuality = "balanced"
    local_steps: LocalSteps = 4
    local_size: LocalSize = 1024
    local_ref_size: LocalRefSize = 512
    design_versions: PositiveInt = 3
    illustration_versions: PositiveInt = 3
    pilot_count: PositiveInt = 3
    max_requests_per_run: PositiveInt = 100

    @model_validator(mode="before")
    @classmethod
    def _migrate(cls, data: Any) -> Any:
        return migrate_generation(data)


class Character(_Model):
    id: Id
    name: str
    kind: Literal["human", "animal", "other"] = "human"
    role: str = ""
    description: str = ""
    # How to draw it, in English for the picture model ("A golden retriever dog, ..."); the
    # description may be in any language. Empty means the description is used as it is.
    looks: str = ""
    # An animal is drawn as the real animal, or as a storybook one that walks, talks and has hands.
    animal_body: Literal["real", "storybook"] = "real"
    personality: str = ""
    outfits: dict[str, str] = Field(default_factory=lambda: {"everyday": ""})
    default_outfit: str = "everyday"
    photos: list[str] = Field(default_factory=list)
    # Whether an older BookCreator could send the photos to OpenAI. Read only by staleness, for
    # pictures OpenAI made (`staleness.photo_paths_used`); never set by this version.
    use_photos_with_openai: bool = False

    @model_validator(mode="after")
    def _default_outfit_exists(self) -> Character:
        if self.default_outfit not in self.outfits:
            raise ValueError(f"default_outfit {self.default_outfit!r} is not one of the outfits")
        return self


class Place(_Model):
    """A place or a thing the book draws again and again (Grandma's garden, a red bike): one
    approved look, kept the same on every page it is in. Its id shares one id space with the
    characters (see `BookSpec`), because looks, choices and approvals are keyed by subject id."""

    id: Id
    name: str
    kind: Literal["place", "thing"] = "place"
    description: str = ""
    photos: list[str] = Field(default_factory=list)
    use_photos_with_openai: bool = False  # read only by staleness, as for a `Character`


class StoryInputs(_Model):
    premise: str = ""
    tone: str = ""
    themes: list[str] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    # A genre id of `story.genres.GENRES` ("horror"), or the author's own words for one; empty in
    # books made before genres. Only the story writer reads it: no picture depends on it.
    genre: str = ""


class BookSpec(_Model):
    schema_version: Literal[1] = 1
    id: Id
    title: str
    language: str = "en"
    audience: str = ""
    age_range: tuple[int, int] | None = None
    content_pages: PositiveInt = 12
    # A book saved before these existed has a few sentences under a picture on every page.
    page_text: PageText = "short"
    pictures_every: PicturesEvery = 1
    page_size: str
    dedication: str = ""
    end_text: str = ""
    story: StoryInputs
    characters: list[Character]
    # Places and things; a book saved before they existed has none.
    places: list[Place] = Field(default_factory=list)
    style: StylePreset
    format: FormatPreset
    generation: GenerationSettings

    @property
    def templates(self) -> list[TemplateId]:
        """The templates a page of this book may have: the format's, and in a picture book those
        for more text (`TEXT_TEMPLATES`)."""
        if self.format.kind == "comic":
            return list(self.format.templates)
        return list(dict.fromkeys([*self.format.templates, *TEXT_TEMPLATES]))

    @model_validator(mode="after")
    def _consistent(self) -> BookSpec:
        if self.age_range is not None and self.age_range[0] > self.age_range[1]:
            raise ValueError("age_range must be ascending")
        if self.page_size not in self.format.page_sizes:
            raise ValueError(f"page_size {self.page_size!r} is not a size of the format")
        seen: set[str] = set()
        for subject_id in [c.id for c in self.characters] + [p.id for p in self.places]:
            if subject_id in seen:
                raise ValueError(
                    f"the id {subject_id!r} is used by more than one character, place or thing"
                )
            seen.add(subject_id)
        return self


# ----------------------------------------------------------------------- story


class Line(_Model):
    speaker: Id
    text: str


class CastMember(_Model):
    character_id: Id
    outfit: str


class OutlineBeat(_Model):
    id: Id
    summary: str


class Setup(_Model):
    """Something planted early in the story (`setup_beat`) that pays off later (`payoff_beat`)."""

    setup_beat: str
    payoff_beat: str
    what: str


class Outline(_Model):
    title_suggestion: str
    beats: list[OutlineBeat]
    continuity: list[str]
    # The story's shape, for the writer; empty in outlines made before they were asked for.
    premise_line: str = ""  # one sentence: who wants what, what stands in the way, what is at stake
    arc: list[str] = Field(default_factory=list)  # want, obstacle, stakes, turning points, change, subplot
    setups: list[Setup] = Field(default_factory=list)
    # How each declared character talks, by character id ("short, sarcastic, asks questions");
    # empty in outlines made before it was asked for, and a character may have none.
    voices: dict[str, str] = Field(default_factory=dict)


class Beat(_Model):
    id: Id
    narration: str = ""
    lines: list[Line] = Field(default_factory=list)
    action: str
    location: str = ""
    time: str = "day"
    cast: list[CastMember] = Field(default_factory=list)
    places: list[Id] = Field(default_factory=list)  # declared places and things, in order


class StoryDraft(_Model):
    outline: Outline
    beats: list[Beat]
    # Characters the model proposed while writing; they are only proposals until the author adds
    # them in Characters, and they travel with the draft they came from.
    suggested_characters: list[Character] = Field(default_factory=list)
    # Parts of the story the language pass could not check (its request failed, or no answer was
    # usable): their text is as the model first wrote it. The Story step says so.
    unchecked_language_parts: int = Field(default=0, ge=0)
    # The cards the app made from the story (`story.cast`), as it made them: a card that still
    # reads so was not touched by the author, and may go when a new story no longer needs it.
    found_characters: list[Character] = Field(default_factory=list)
    found_places: list[Place] = Field(default_factory=list)
    # The app could not read who and what matters out of this story; the Story step says so.
    cast_not_found: bool = False


# ------------------------------------------------------------------- page plan

Unit = Annotated[float, Field(ge=0, le=1)]


class Crop(_Model):
    focus_x: Unit = 0.5
    focus_y: Unit = 0.5
    zoom: Annotated[float, Field(ge=1, le=4)] = 1


class Bubble(_Model):
    """Speech bubble in normalized (0-1) panel coordinates; the body must fit in the panel."""

    id: Id
    line_index: int
    x: Unit
    y: Unit
    w: Unit
    h: Unit
    tail_x: Unit
    tail_y: Unit

    @model_validator(mode="after")
    def _fits_panel(self) -> Bubble:
        if self.x + self.w > 1 + 1e-9 or self.y + self.h > 1 + 1e-9:
            raise ValueError("bubble body must fit inside the panel")
        return self


class Panel(_Model):
    id: Id
    beat_ids: list[Id]
    illustration_id: Id | None  # None on a page without a picture (`TEXT_ONLY`), and only there
    narration: str = ""
    lines: list[Line] = Field(default_factory=list)
    bubbles: list[Bubble] = Field(default_factory=list)
    crop: Crop = Field(default_factory=Crop)


class Page(_Model):
    id: Id
    template: TemplateId
    panels: list[Panel]


class Illustration(_Model):
    id: Id
    kind: Literal["scene", "cover", "back_cover"] = "scene"
    description: str
    cast: list[CastMember] = Field(default_factory=list)
    aspect_ratio: PositiveFloat
    places: list[Id] = Field(default_factory=list)  # the places and things in it, in order
    # "light": one reference image per character instead of all its views (to fit the engine's
    # reference budget). Only "light" counts in the picture's fingerprint.
    reference_detail: Literal["full", "light"] = "full"


class PagePlan(_Model):
    pages: list[Page]
    illustrations: list[Illustration]


# ------------------------------------------------------------ candidates, state


class Target(_Model):
    kind: Literal["design", "view", "illustration"]
    id: Id
    role: Annotated[str, StringConstraints(pattern=ROLE_PATTERN)] | None = None

    @model_validator(mode="after")
    def _role_matches_kind(self) -> Target:
        if self.kind == "view" and self.role is None:
            raise ValueError("a view target needs a role")
        if self.kind != "view" and self.role is not None:
            raise ValueError(f"a {self.kind} target cannot have a role")
        return self

    @property
    def key(self) -> str:
        parts = [self.kind, self.id]
        if self.role is not None:
            parts.append(self.role)
        return "/".join(parts)

    @classmethod
    def parse(cls, key: str) -> Target:
        parts = key.split("/")
        if len(parts) not in (2, 3):
            raise ValueError(f"invalid target key {key!r}")
        kind, id_, *role = parts
        return cls.model_validate({"kind": kind, "id": id_, "role": role[0] if role else None})


class Candidate(_Model):
    id: Id
    target: str
    path: str
    created_at: str
    fingerprint: str
    metadata: dict[str, Any] = Field(default_factory=dict)


# The image provider a picture or a set of references was made under, as a book recorded it:
# "local", or "openai" in a book made before BookCreator was local only. Staleness reads it (the
# photos of a subject shaped OpenAI's pictures only with its consent); nothing new writes "openai".
RecordedProvider = Literal["openai", "local"]


class ReferenceSet(_Model):
    """An approved set of reference images. `fingerprint` is the hash of the character inputs they
    were made from; `inputs` keeps one hash per input, so the UI can say what changed since."""

    revision: str
    files: dict[str, str]
    hashes: dict[str, str]
    fingerprint: str
    inputs: dict[str, str] = Field(default_factory=dict)
    # The image provider the references were made under. It decides whether the character's
    # photos shaped them, so a later switch of provider does not make them stale. None for a
    # book saved before it was kept (staleness then looks at the chosen design).
    provider: RecordedProvider | None = None


class Accepted(_Model):
    """"Accept as is": the inputs (`fingerprint`) a stale item was accepted under and, for a
    picture, which candidate was accepted. The acceptance holds for that candidate and those
    inputs only; choosing another picture, or changing the inputs again, ends it."""

    fingerprint: str
    candidate_id: str | None = None


class BookState(_Model):
    current: dict[str, str] = Field(default_factory=dict)
    # Approved reference sets, by subject id (a character, place or thing).
    approvals: dict[str, str] = Field(default_factory=dict)
    # The approved story and page plan ("story", "plan"): the revision id. Kept apart from
    # `approvals` so that no character id can collide with them.
    step_approvals: dict[Literal["story", "plan"], str] = Field(default_factory=dict)
    selections: dict[str, str] = Field(default_factory=dict)
    selection_history: list[dict[str, str]] = Field(default_factory=list)
    references: dict[str, ReferenceSet] = Field(default_factory=dict)
    accepted_stale: dict[str, Accepted] = Field(default_factory=dict)
    # The illustrations made as the pilot, and (once the author marked it OK) a digest of what
    # each was made from, so that changing a pilot scene or its characters undoes the OK.
    pilot_ids: list[str] = Field(default_factory=list)
    pilot_ok: str | None = None
    # Made while the fake providers were in use (development only): nothing in the book is real,
    # and the library and the book's header say so. Books from before the mark read as real.
    test_mode: bool = False

    @model_validator(mode="before")
    @classmethod
    def _old_acceptances(cls, data: Any) -> Any:
        # Acceptances were once only the fingerprint. Without a candidate they never match a
        # picture, so an old one reads as stale again until the author accepts it afresh.
        if isinstance(data, dict) and isinstance(data.get("accepted_stale"), dict):
            old = data["accepted_stale"]
            if any(isinstance(v, str) for v in old.values()):
                data = {**data, "accepted_stale": {k: {"fingerprint": v} if isinstance(v, str) else v for k, v in old.items()}}
        return data

    @model_validator(mode="before")
    @classmethod
    def _move_step_approvals(cls, data: Any) -> Any:
        # Books saved while the story and plan approvals shared `approvals` with the characters.
        # An entry that is a character's own reference approval (its revision is the one in
        # `references`) stays where it is; any other "story"/"plan" entry is the step's.
        if not isinstance(data, dict) or not isinstance(data.get("approvals"), dict):
            return data
        approvals, steps = dict(data["approvals"]), dict(data.get("step_approvals") or {})
        references = data.get("references") or {}
        moved = False
        for kind in ("story", "plan"):
            if kind not in approvals or kind in steps:
                continue
            reference = references.get(kind)
            revision = reference.get("revision") if isinstance(reference, dict) else getattr(reference, "revision", None)
            if revision == approvals[kind]:
                continue
            steps[kind] = approvals.pop(kind)
            moved = True
        return {**data, "approvals": approvals, "step_approvals": steps} if moved else data
