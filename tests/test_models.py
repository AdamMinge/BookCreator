import pytest
from pydantic import ValidationError

from bookcreator.core.models import (
    Beat,
    BookSpec,
    Bubble,
    CastMember,
    Character,
    ComicSettings,
    FormatPreset,
    FrontMatter,
    GenerationSettings,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    StoryDraft,
    StoryInputs,
    StylePreset,
    Target,
    Typography,
)
from bookcreator.core.validate import validate_plan

ALL_TEMPLATES = [
    "image_above_text",
    "image_beside_text",
    "full_page_caption",
    "spread",
    "comic_1",
    "comic_2",
    "comic_3",
    "comic_4",
]


def make_spec(content_pages=2, kind="picture_book", templates=None) -> BookSpec:
    fmt = FormatPreset(
        id="fmt",
        name="Fmt",
        description="",
        kind=kind,
        page_sizes={"sq": (210, 210)},
        default_page_size="sq",
        templates=templates or ALL_TEMPLATES,
        typography=Typography(),
        comic=ComicSettings() if kind == "comic" else None,
        front_matter=FrontMatter(),
    )
    style = StylePreset(
        id="sty",
        name="Sty",
        description="",
        prompt="soft",
        avoid="",
        palette=["#ffffff"],
        sample=None,
    )
    return BookSpec(
        id="book",
        title="Book",
        content_pages=content_pages,
        page_size="sq",
        story=StoryInputs(),
        characters=[
            Character(id="max", name="Max", outfits={"everyday": "", "pj": "pyjamas"}),
        ],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic",
            text_model=None,
            image_provider="local",
            openai_model="gpt-image-1",
            local_engine="sdxl",
        ),
    )


def make_draft(n=2, speaker="max", outfit="everyday") -> StoryDraft:
    ids = [f"b{i + 1}" for i in range(n)]
    return StoryDraft(
        outline=Outline(
            title_suggestion="T",
            beats=[OutlineBeat(id=i, summary="s") for i in ids],
            continuity=[],
        ),
        beats=[
            Beat(
                id=i,
                narration="n",
                lines=[Line(speaker=speaker, text="hi")],
                action="a",
                cast=[CastMember(character_id="max", outfit=outfit)],
            )
            for i in ids
        ],
    )


def panel(pid, beat_ids, ill="i1", lines=None):
    return Panel(id=pid, beat_ids=beat_ids, illustration_id=ill, lines=lines or [])


def ill(iid="i1", kind="scene"):
    return Illustration(id=iid, kind=kind, description="d", aspect_ratio=1.0)


def test_character_default_outfit_must_exist():
    with pytest.raises(ValidationError):
        Character(id="max", name="Max", outfits={"a": ""}, default_outfit="b")


def test_ids_reject_paths():
    with pytest.raises(ValidationError):
        Character(id="../x", name="X")


def test_bubble_must_fit_panel():
    with pytest.raises(ValidationError):
        Bubble(id="b", line_index=0, x=0.8, y=0, w=0.4, h=0.2, tail_x=0.5, tail_y=0.5)


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        Character(id="max", name="Max", bogus=1)


def test_target_key_roundtrip():
    t = Target.parse("view/max/face")
    assert t == Target(kind="view", id="max", role="face")
    assert t.key == "view/max/face"
    assert Target(kind="design", id="max").key == "design/max"
    assert Target.parse("illustration/p3").key == "illustration/p3"


def test_target_parse_rejects_garbage():
    with pytest.raises(ValueError):
        Target.parse("nonsense")
    with pytest.raises(ValueError):
        Target.parse("view/../x/face")


def test_validate_plan_counts_spread_as_two_pages():
    spec = make_spec(content_pages=2)
    draft = make_draft(2)
    plan = PagePlan(
        pages=[Page(id="p1", template="spread", panels=[panel("pa1", ["b1", "b2"])])],
        illustrations=[ill()],
    )
    assert validate_plan(spec, draft, plan) == []


def test_validate_plan_page_count_mismatch():
    spec = make_spec(content_pages=3)
    plan = PagePlan(
        pages=[Page(id="p1", template="spread", panels=[panel("pa1", ["b1", "b2"])])],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("3" in e and "2" in e for e in errors)


def test_validate_plan_reports_unknown_speaker_and_outfit():
    spec = make_spec(content_pages=1)
    draft = make_draft(1, speaker="zed", outfit="tuxedo")
    plan = PagePlan(
        pages=[Page(id="p1", template="image_above_text", panels=[panel("pa1", ["b1"])])],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, draft, plan)
    assert any("unknown speaker zed" in e for e in errors)
    assert any("unknown outfit" in e for e in errors)


def test_validate_plan_requires_beats_in_order():
    spec = make_spec(content_pages=2)
    plan = PagePlan(
        pages=[
            Page(id="p1", template="image_above_text", panels=[panel("pa1", ["b2"])]),
            Page(id="p2", template="image_above_text", panels=[panel("pa2", ["b1"])]),
        ],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("order" in e for e in errors)


def test_validate_plan_requires_every_beat_covered():
    spec = make_spec(content_pages=1)
    plan = PagePlan(
        pages=[Page(id="p1", template="image_above_text", panels=[panel("pa1", ["b1"])])],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("b2" in e for e in errors)


def test_validate_plan_unknown_illustration_template_and_duplicates():
    spec = make_spec(content_pages=2, templates=["image_above_text"])
    plan = PagePlan(
        pages=[
            Page(id="p1", template="image_above_text", panels=[panel("pa1", ["b1"], ill="nope")]),
            Page(id="p1", template="comic_1", panels=[panel("pa2", ["b2"])]),
        ],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("nope" in e for e in errors)
    assert any("comic_1" in e and "not available" in e for e in errors)
    assert any("duplicate" in e and "p1" in e for e in errors)


def test_validate_comic_panel_count_matches_template():
    spec = make_spec(content_pages=1, kind="comic")
    plan = PagePlan(
        pages=[
            Page(
                id="p1",
                template="comic_3",
                panels=[panel("pa1", ["b1"]), panel("pa2", ["b2"])],
            )
        ],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("comic_3" in e and "3" in e for e in errors)


def test_validate_picture_book_page_needs_one_panel():
    spec = make_spec(content_pages=1)
    plan = PagePlan(
        pages=[
            Page(
                id="p1",
                template="image_above_text",
                panels=[panel("pa1", ["b1"]), panel("pa2", ["b2"])],
            )
        ],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(2), plan)
    assert any("1 panel" in e for e in errors)


def test_validate_cover_not_counted():
    spec = make_spec(content_pages=1)
    plan = PagePlan(
        pages=[Page(id="p1", template="image_above_text", panels=[panel("pa1", ["b1"])])],
        illustrations=[ill(), ill("cover", kind="cover")],
    )
    assert validate_plan(spec, make_draft(1), plan) == []


def test_validate_bubble_line_index_and_panel_speaker():
    spec = make_spec(content_pages=1)
    bad = Panel(
        id="pa1",
        beat_ids=["b1"],
        illustration_id="i1",
        lines=[Line(speaker="max", text="x")],
        bubbles=[Bubble(id="bb", line_index=3, x=0, y=0, w=0.2, h=0.2, tail_x=0.5, tail_y=0.5)],
    )
    plan = PagePlan(
        pages=[Page(id="p1", template="image_above_text", panels=[bad])],
        illustrations=[ill()],
    )
    errors = validate_plan(spec, make_draft(1), plan)
    assert any("line_index" in e for e in errors)


# ------------------------------------------------------------------ hardening


@pytest.mark.parametrize(
    "key", ["view/max/", "design/max/..", "view/max", "view/max/Face", "design/max/face",
            "illustration/p1/face", "view/max/" + "a" * 33, "view/max/1x"]
)
def test_target_role_rules(key):
    with pytest.raises(ValueError):
        Target.parse(key)


def test_target_role_valid():
    assert Target.parse("view/max/face_left").role == "face_left"


def test_numeric_bounds():
    spec = make_spec()
    data = spec.model_dump()
    for field, bad in [("content_pages", 0), ("page_size", "nope"), ("age_range", (8, 3))]:
        with pytest.raises(ValidationError):
            BookSpec.model_validate({**data, field: bad})
    BookSpec.model_validate({**data, "age_range": (3, 8)})
    BookSpec.model_validate({**data, "age_range": (5, 5)})
    for field in ["design_versions", "illustration_versions", "pilot_count",
                  "max_requests_per_run"]:
        with pytest.raises(ValidationError):
            GenerationSettings.model_validate({**data["generation"], field: 0})
    for bad in (0, -1):
        with pytest.raises(ValidationError):
            Illustration(id="i1", description="d", aspect_ratio=bad)
    fmt = data["format"]
    with pytest.raises(ValidationError):
        FormatPreset.model_validate({**fmt, "page_sizes": {"sq": (0, 210)}})
    with pytest.raises(ValidationError):
        FormatPreset.model_validate({**fmt, "page_sizes": {"sq": (210, -5)}})


def test_a_book_saved_with_the_retired_book_wide_photo_switch_still_loads():
    settings = {
        "text_provider": "anthropic",
        "image_provider": "openai",
        "openai_model": "gpt-image-1",
        "local_engine": "sdxl",
        "share_photos_with_openai": True,
    }
    loaded = GenerationSettings.model_validate(settings)
    assert "share_photos_with_openai" not in loaded.model_dump()  # photos are decided per character
    with pytest.raises(ValidationError):
        GenerationSettings.model_validate({**settings, "something_else": 1})


def test_an_old_book_names_a_paid_provider_and_loads_as_local():
    old = {
        "text_provider": "codex",
        "text_model": "gpt-5-codex",
        "image_provider": "openai",
        "openai_model": "gpt-image-1",
        "openai_quality": "high",
        "local_engine": "",
    }
    loaded = GenerationSettings.model_validate(old)
    assert (loaded.text_provider, loaded.image_provider) == ("local", "local")
    assert loaded.text_model is None  # not a story model of the engine: the chosen one is used
    dumped = loaded.model_dump()
    assert "openai_model" not in dumped and "openai_quality" not in dumped  # gone on the next save
    assert GenerationSettings().model_dump() == {**dumped, "local_engine": ""}  # all defaults
    with pytest.raises(ValidationError):  # still strict about anything else
        GenerationSettings.model_validate({**old, "something_else": 1})


def test_a_story_model_named_by_an_old_book_is_kept():
    kept = GenerationSettings.model_validate({"text_provider": "ollama", "text_model": "qwen3.5:9b"})
    assert (kept.text_provider, kept.text_model) == ("local", "qwen3.5:9b")
    assert GenerationSettings.model_validate({"text_model": "llama3.1"}).text_model is None


def test_story_and_plan_approvals_have_their_own_place_and_old_books_are_migrated():
    from bookcreator.core.models import BookState

    old = BookState.model_validate({"approvals": {"story": "r1", "plan": "r2", "max": "r3"}})
    assert old.step_approvals == {"story": "r1", "plan": "r2"}
    assert old.approvals == {"max": "r3"}

    ref = {"revision": "r5", "files": {}, "hashes": {}, "fingerprint": "f"}
    owned = BookState.model_validate({"approvals": {"story": "r5"}, "references": {"story": ref}})
    assert owned.approvals == {"story": "r5"} and owned.step_approvals == {}  # a character called "story"

    current = BookState.model_validate({"approvals": {"story": "r9"}, "step_approvals": {"story": "r1"}})
    assert current.step_approvals == {"story": "r1"} and current.approvals == {"story": "r9"}


def test_character_defaults_looks_and_body():
    c = Character(id="a", name="A")
    assert c.looks == "" and c.animal_body == "real"
    old = Character.model_validate({"id": "a", "name": "A", "kind": "animal", "description": "a dog"})
    assert old.looks == "" and old.animal_body == "real"
    with pytest.raises(ValidationError):
        Character(id="a", name="A", animal_body="cartoon")


def test_a_hand_edited_long_looks_still_loads():
    # The 400-character limit is the card's (the API refuses more); a book.yaml edited by hand
    # with a longer line still opens.
    c = Character.model_validate({"id": "a", "name": "A", "looks": "a" * 1000})
    assert len(c.looks) == 1000
