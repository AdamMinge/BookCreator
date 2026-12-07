"""Places and things in scenes: the prompt and its references, the reference budget, the lighter
mode, what the picture list and the estimate say, the picture edit and the pilot.

The story writer and the page planner tag places and things in `test_planner.py`."""

import asyncio
import io
from pathlib import Path

import pytest
from PIL import Image

from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    CastMember,
    Illustration,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    StoryDraft,
    Target,
)
from bookcreator.core.staleness import (
    accept_stale,
    illustration_fingerprint,
    illustration_input_parts,
    illustration_stale_reason,
    reference_input_parts,
    reference_inputs_fingerprint,
    references_stale_reason,
)
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError, BookStore
from bookcreator.images.base import GenerationError
from bookcreator.images.budget import reference_budget
from bookcreator.images.local import local_capabilities
from bookcreator.images.openai import OpenAIImageProvider
from bookcreator.images.prompts import scene_request
from bookcreator.services import NotFound, OpenBook, characters, illustrations, places
from bookcreator.services import plan as plan_service
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.story.planner import panel_aspect
from bookcreator.testing.fakes import VaryingImageProvider

OPENAI = OpenAIImageProvider.capabilities
LOCAL = local_capabilities("", 512)  # six reference images
ROLES = ("canonical", "face", "body", "three_quarter")
HEADING = "Places and things in this picture:"


def png_bytes(color="tan") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(out, "PNG")
    return out.getvalue()


def make_book(root: Path, name="book") -> OpenBook:
    provider = VaryingImageProvider()
    config = root / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(root / "books"),
        cache_dir=str(root / "cache"),
        openai_concurrency=1,
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets"
    )
    ctx.image_factory = lambda spec, secrets: provider
    spec = new_book_spec(ctx.prefs, name.title(), "square-picture-book", "anime-film", ctx.presets_dir)
    book = OpenBook.open(BookStore.create(root / name, spec), ctx)
    book.provider = provider
    return book


def approve(store, subject_id, roles):
    images = {role: png_bytes("blue" if role == "canonical" else "green") for role in roles}
    store.add_reference_set(
        subject_id,
        images,
        reference_inputs_fingerprint(store, subject_id),
        reference_input_parts(store, subject_id),
    )


def cast(*ids):
    return [CastMember(character_id=c, outfit="everyday") for c in ids]


def plan_of(*pictures, **kwargs):
    """A plan with one page per picture, saved straight to the store (the pictures are as given)."""
    pages = [
        Page(id=f"pg{n}", template="image_above_text",
             panels=[Panel(id=f"pn{n}", beat_ids=[f"b{n}"], illustration_id=p.id)])
        for n, p in enumerate(pictures, 1)
    ]  # fmt: skip
    return PagePlan(pages=pages, illustrations=list(pictures), **kwargs)


def picture(iid, *characters_, places_=(), detail="full", description="A scene"):
    return Illustration(
        id=iid, description=description, cast=cast(*characters_), places=list(places_),
        reference_detail=detail, aspect_ratio=1.0,
    )  # fmt: skip


@pytest.fixture
def book(tmp_path):
    book = make_book(tmp_path)
    for name in ("Max", "Leo", "Zoe", "Ann"):
        characters.create_character(book, {"name": name, "description": f"{name} looks like this"})
        approve(book.store, name.lower(), ROLES)
    places.create_place(book, {"name": "Garden", "description": "A green lawn with an apple tree."})
    places.create_place(book, {"name": "Teddy", "kind": "thing", "description": "A brown bear with one ear"})
    for pid in ("garden", "teddy"):
        approve(book.store, pid, ("canonical",))
    yield book
    book.close()


def set_provider(book, provider):
    spec = book.store.spec.model_copy(deep=True)
    spec.generation.image_provider = provider
    book.store.save_spec(spec)


def save_plan(book, *pictures):
    """A story of a beat per picture, and a plan of a page per picture (their shape as a page
    makes it, so that a later edit through the plan's own save changes nothing else)."""
    beats = [Beat(id=f"b{n}", action="a", location="somewhere") for n, _ in enumerate(pictures, 1)]
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    book.store.save_revision("story", StoryDraft(outline=outline, beats=beats))
    shape = panel_aspect(book.store.spec, "image_above_text", 0)
    for pic in pictures:
        pic.aspect_ratio = shape
    book.store.save_revision("plan", plan_of(*pictures))


# ---------------------------------------------------------------------- the prompt


def test_scene_prompt_numbers_place_references_after_characters(book):
    save_plan(book, picture("ill-1", "max", "leo", places_=["garden", "teddy"]))
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=OPENAI)
    assert [(r.character_id, r.role) for r in request.references] == [
        ("max", "face"), ("max", "body"), ("max", "three_quarter"),
        ("leo", "face"), ("leo", "body"), ("leo", "three_quarter"),
        ("garden", "canonical"), ("teddy", "canonical"),
    ]  # fmt: skip
    lines = request.prompt.splitlines()
    heading = lines.index(HEADING)
    assert lines[heading + 1] == (
        "- garden (Garden, place): A green lawn with an apple tree. The setting must match "
        "Reference image 7: same layout, landmarks and colours, seen from whatever angle the scene needs."
    )
    assert lines[heading + 2] == (
        "- teddy (Teddy, thing): A brown bear with one ear. It must look exactly like Reference image 8."
    )
    assert lines.index("Characters in this picture:") < heading  # the characters come first
    assert "Reference image 6: Leo, the person — three-quarter view." in request.prompt  # the characters' line ends there
    assert "Reference image 7: garden" not in request.prompt  # a place says "Reference image 7" in its own line
    assert request.options["kinds"] == ["human"]  # character kinds only
    assert request.options["places"] == ["garden", "teddy"]
    assert request.options["characters"] == ["max", "leo"]
    for ref in request.references:
        assert Path(ref.path).is_file()


def test_a_picture_of_a_place_alone_counts_its_references_from_one(book):
    save_plan(book, picture("ill-1", places_=["teddy", "teddy"]))  # named twice: sent once
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=OPENAI)
    assert [r.character_id for r in request.references] == ["teddy"]
    assert "Characters in this picture:" not in request.prompt
    assert "It must look exactly like Reference image 1." in request.prompt
    assert request.options["kinds"] == [] and request.options["places"] == ["teddy"]


def test_place_numbers_follow_the_running_reference_count_when_an_item_has_several_images(book):
    """An engine that sends two images per place or thing still gets each one's right numbers."""
    from dataclasses import replace

    approve(book.store, "garden", ("canonical", "face"))
    approve(book.store, "teddy", ("canonical", "face"))
    save_plan(book, picture("ill-1", "max", places_=["garden", "teddy"]))
    two_each = replace(OPENAI, scene_roles={**OPENAI.scene_roles, "item": ("canonical", "face")})
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=two_each)
    assert [(r.character_id, r.role) for r in request.references[3:]] == [
        ("garden", "canonical"), ("garden", "face"), ("teddy", "canonical"), ("teddy", "face"),
    ]  # fmt: skip
    lines = request.prompt.splitlines()
    heading = lines.index(HEADING)
    assert "Reference images 4 to 5" in lines[heading + 1]
    assert "Reference images 6 to 7" in lines[heading + 2]
    assert "Reference image 5" not in lines[heading + 2]


def test_a_picture_without_places_has_no_places_lines(book):
    save_plan(book, picture("ill-1", "max"))
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=OPENAI)
    assert HEADING not in request.prompt and "Reference image 4" not in request.prompt
    assert request.options["places"] == []


def test_scene_refuses_missing_and_stale_place_looks(book):
    save_plan(book, picture("ill-1", "max", places_=["garden"]))
    store = book.store
    del store.state.references["garden"]
    with pytest.raises(BookError) as missing:
        scene_request(store.spec, store, "ill-1", capabilities=OPENAI)
    assert str(missing.value) == (
        "Garden has no approved look yet. Approve it in Places & things before making pictures with it."
    )

    approve(store, "garden", ("canonical",))
    scene_request(store.spec, store, "ill-1", capabilities=OPENAI)  # fine again
    places.update_place(book, "garden", {"description": "A garden at night"})
    reason = references_reason(store, "garden")
    with pytest.raises(BookError) as stale:
        scene_request(store.spec, store, "ill-1", capabilities=OPENAI)
    assert str(stale.value) == (
        f"The look of Garden is out of date: {reason} "
        "Make new looks or keep the old one (Accept as is) in Places & things."
    )
    assert "description" in reason
    # keeping the old look lets the scene through, as for a character
    accept_stale(store, "references/garden")
    scene_request(store.spec, store, "ill-1", capabilities=OPENAI)


def references_reason(store, pid):
    reason = references_stale_reason(store, pid)
    assert reason
    return reason


def test_a_look_that_changed_after_approval_or_lost_its_file_is_refused_with_words(book):
    save_plan(book, picture("ill-1", places_=["garden"]))
    store = book.store
    look = store.path(store.state.references["garden"].files["canonical"])
    look.write_bytes(png_bytes("black"))
    with pytest.raises(BookError, match="Garden.*changed after it was approved"):
        scene_request(store.spec, store, "ill-1", capabilities=OPENAI)
    look.unlink()
    with pytest.raises(BookError, match="Garden.*missing from the book"):
        scene_request(store.spec, store, "ill-1", capabilities=OPENAI)


# --------------------------------------------------------------------- the budget


def test_budget_refuses_three_characters_and_a_place_locally_with_words(book):
    pic = picture("ill-1", "max", "leo", "zoe", places_=["garden"])
    save_plan(book, pic)
    assert reference_budget(LOCAL, pic) == (7, 6)  # 3 characters x 2 + 1 place
    assert reference_budget(OPENAI, pic) == (10, 16)  # 3 x 3 + 1
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=LOCAL)
    assert len(request.references) == 7  # built whole: never trimmed to fit
    with pytest.raises(GenerationError) as refused:
        LOCAL.check(request, request.options["kinds"])
    assert refused.value.kind == "invalid"
    assert refused.value.message == (
        "This picture needs 7 reference images but the image engine takes at most 6. "
        "Take a character, place or thing out of this picture, or use one image per character for it."
    )


def test_a_batch_with_a_picture_over_the_budget_queues_nothing(book):
    book.provider.capabilities = LOCAL
    save_plan(
        book,
        picture("ill-1", "max", places_=["garden"]),
        picture("ill-2", "max", "leo", "zoe", places_=["garden"]),
    )
    with pytest.raises(BookError) as failed:
        asyncio.run(illustrations.generate(book, ["ill-1", "ill-2"], 1))
    assert "Page 2" in str(failed.value) and "needs 7 reference images" in str(failed.value)
    assert book.queue.snapshot()["runs"] == [] and book.provider.calls == 0


def test_light_mode_fits_three_characters_and_a_place_locally(book):
    pic = picture("ill-1", "max", "leo", "zoe", places_=["garden"], detail="light")
    save_plan(book, pic)
    assert reference_budget(LOCAL, pic) == (4, 6)
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=LOCAL)
    assert [(r.character_id, r.role) for r in request.references] == [
        ("max", "canonical"), ("leo", "canonical"), ("zoe", "canonical"), ("garden", "canonical"),
    ]  # fmt: skip
    LOCAL.check(request, request.options["kinds"])  # fits
    assert "It must look exactly like Reference image 4" not in request.prompt  # a place: its own words
    assert "must match Reference image 4: same layout" in request.prompt


def test_light_mode_sends_one_image_per_character_for_openai_and_keeps_places(book):
    pic = picture("ill-1", "max", "leo", places_=["garden"], detail="light")
    save_plan(book, pic)
    assert reference_budget(OPENAI, pic) == (3, 16)
    request = scene_request(book.store.spec, book.store, "ill-1", capabilities=OPENAI)
    assert [(r.character_id, r.role) for r in request.references] == [
        ("max", "body"), ("leo", "body"), ("garden", "canonical"),
    ]  # fmt: skip
    assert "must match Reference image 3: same layout" in request.prompt  # the place is the third image


def test_light_mode_enters_the_fingerprint_only_when_light(book):
    save_plan(book, picture("ill-1", "max", places_=["garden"]))
    store = book.store
    full = illustration_fingerprint(store, "ill-1")
    assert "reference_detail" not in illustration_input_parts(store, "ill-1")

    plan = store.current_plan().model_copy(deep=True)
    plan.illustrations[0].reference_detail = "light"
    store.save_revision("plan", plan)
    assert illustration_fingerprint(store, "ill-1") != full
    assert "reference_detail" in illustration_input_parts(store, "ill-1")

    plan.illustrations[0].reference_detail = "full"
    store.save_revision("plan", plan)
    assert illustration_fingerprint(store, "ill-1") == full  # back to the old inputs
    assert "reference_detail" not in illustration_input_parts(store, "ill-1")


def choose_picture(store, illustration_id):
    """Add and choose a picture made from the illustration's inputs as they are now."""
    staged = store.root / f"staged-{illustration_id}.png"
    staged.write_bytes(png_bytes("green"))
    view = StalenessView(store)
    candidate = store.add_candidate(
        Target(kind="illustration", id=illustration_id),
        staged,
        {
            "fingerprint": view.illustration_fingerprint(illustration_id),
            "fingerprint_parts": view.illustration_input_parts(illustration_id),
        },
    )
    store.select(f"illustration/{illustration_id}", candidate.id)
    return candidate


def test_switching_light_mode_stales_the_chosen_picture_in_words(book):
    save_plan(book, picture("ill-1", "max"))
    choose_picture(book.store, "ill-1")
    illustrations.edit_illustration(book, "ill-1", reference_detail="light")
    assert illustration_stale_reason(book.store, "ill-1") == (
        "The number of reference images changed after this picture was made."
    )
    illustrations.edit_illustration(book, "ill-1", reference_detail="full")
    assert illustration_stale_reason(book.store, "ill-1") is None  # the old picture is current again


# ----------------------------------------------------- the picture list and the estimate


def local_book(book):
    book.provider.capabilities = LOCAL
    return book


def test_list_view_says_what_each_picture_needs_and_the_engine_takes(book):
    local_book(book)
    save_plan(
        book,
        picture("ill-1", "max", places_=["garden", "teddy"]),
        picture("ill-2", "max", "leo", "zoe", places_=["garden"]),
        picture("ill-3", "max", "leo", "zoe", places_=["garden"], detail="light"),
        picture("ill-4"),
    )
    view = illustrations.list_view(book)
    by_id = {i["id"]: i for i in view["illustrations"]}
    assert [(i, by_id[i]["needed"]) for i in ("ill-1", "ill-2", "ill-3", "ill-4")] == [
        ("ill-1", 4), ("ill-2", 7), ("ill-3", 4), ("ill-4", 0),
    ]  # fmt: skip
    assert {i["limit"] for i in view["illustrations"]} == {6}
    assert by_id["ill-1"]["places"] == ["garden", "teddy"] and by_id["ill-4"]["places"] == []
    assert by_id["ill-2"]["reference_detail"] == "full" and by_id["ill-3"]["reference_detail"] == "light"
    assert view["limit"] == book.store.spec.generation.max_requests_per_run  # the run's request limit is untouched


def test_list_view_limit_is_null_without_capabilities(book):
    def no_key(spec, secrets):
        raise GenerationError("No OpenAI API key. Add one in Settings.", "auth")

    book.ctx.image_factory = no_key
    save_plan(book, picture("ill-1", "max", "leo", places_=["garden"]))
    view = illustrations.list_view(book)
    (item,) = view["illustrations"]
    assert item["limit"] is None and item["needed"] == 7  # 2 x 3 + 1, and still known
    assert item["places"] == ["garden"]


def test_estimate_lists_over_budget_pictures(book):
    local_book(book)
    save_plan(
        book,
        picture("ill-1", "max", places_=["garden"]),
        picture("ill-2", "max", "leo", "zoe", places_=["garden"]),
        picture("ill-3", "max", "leo", "zoe", places_=["garden"], detail="light"),
        picture("ill-4", "max", "leo", "zoe", "ann"),
    )
    estimate = illustrations.batch_estimate(book, ["ill-1", "ill-2", "ill-3", "ill-4"], 2)
    assert estimate["over_budget"] == ["ill-2", "ill-4"]
    assert estimate["requests"] == 8  # the count of requests is as before
    assert illustrations.batch_estimate(book, ["ill-1", "ill-3"], 1)["over_budget"] == []


def test_estimate_has_no_over_budget_when_the_engine_cannot_be_read(book):
    def no_key(spec, secrets):
        raise GenerationError("No OpenAI API key. Add one in Settings.", "auth")

    book.ctx.image_factory = no_key
    save_plan(book, picture("ill-1", "max", "leo", "zoe", "ann", places_=["garden"]))
    assert illustrations.batch_estimate(book, ["ill-1"], 1)["over_budget"] == []


# ------------------------------------------------------------------- the picture edit


def test_edit_illustration_sets_places_and_the_reference_detail(book):
    save_plan(book, picture("ill-1", "max"), picture("ill-2", "max"))
    illustrations.edit_illustration(book, "ill-1", places=["teddy", "garden"], reference_detail="light")
    first = book.store.current_plan().illustrations[0]
    assert (first.places, first.reference_detail) == (["teddy", "garden"], "light")
    assert book.store.current_plan().illustrations[1].places == []
    illustrations.edit_illustration(book, "ill-1", places=[])  # an empty list takes them all out
    assert book.store.current_plan().illustrations[0].places == []
    assert book.store.current_plan().illustrations[0].reference_detail == "light"  # not named: kept
    illustrations.edit_illustration(book, "ill-1", description="Max, alone")
    assert book.store.current_plan().illustrations[0].reference_detail == "light"
    with pytest.raises(plan_service.PlanInvalid, match="unknown place or thing shed"):
        illustrations.edit_illustration(book, "ill-1", places=["shed"])
    with pytest.raises(plan_service.PlanInvalid, match="unknown place or thing max"):  # a character is not a place
        illustrations.edit_illustration(book, "ill-1", places=["max"])
    with pytest.raises(NotFound):
        illustrations.edit_illustration(book, "nope", places=["garden"])
    assert book.store.current_plan().illustrations[0].places == []  # nothing half-saved


def test_a_picture_with_a_place_in_two_lists_keeps_one_entry(book):
    save_plan(book, picture("ill-1", "max"))
    illustrations.edit_illustration(book, "ill-1", places=["garden", "garden", "teddy"])
    assert book.store.current_plan().illustrations[0].places == ["garden", "teddy"]


# ----------------------------------------------------------------------- the pilot


def test_pilot_prefers_scenes_with_uncovered_places(book):
    scenes = [
        picture("s1", "max", "leo", "zoe"),  # most characters: the first pick
        picture("s2", "max"),  # a single character: the second pick
        picture("s3", "leo", places_=["garden"]),  # the first scene with a place nobody covers
        picture("s4", "zoe", places_=["garden"]),  # the garden is covered by then
        picture("s5", "ann", places_=["teddy"]),
        picture("s6", "ann"),
    ]
    plan = plan_of(*scenes)
    # as it was: characters, a single, a new location, then spread
    assert illustrations.pilot_ids(plan, 3) == ["s1", "s2", "s3"]
    assert illustrations.pilot_ids(plan, 4) == ["s1", "s2", "s3", "s5"]  # the thing is next, not a spread pick
    assert illustrations.pilot_ids(plan, 2) == ["s1", "s2"]  # the count is kept
    assert len(illustrations.pilot_ids(plan, 20)) == 6  # no scene twice


def test_pilot_of_pictures_without_places_is_as_before():
    scenes = [picture(f"s{n}", *who) for n, who in enumerate([("max",), ("max", "leo"), ("zoe",), ("max", "zoe")], 1)]
    # the most characters, then a single character, then the scene farthest from both
    assert illustrations.pilot_ids(plan_of(*scenes), 3) == ["s2", "s1", "s4"]


def test_pilot_takes_the_scene_with_the_most_uncovered_places_and_keeps_the_count():
    scenes = [
        picture("s1", "max", "leo"),
        picture("s2", "max"),
        picture("s3", "leo", places_=["garden"]),
        picture("s4", "leo", places_=["garden", "teddy"]),  # two new ones: before s3
    ]
    assert illustrations.pilot_ids(plan_of(*scenes), 3) == ["s1", "s2", "s4"]
    assert illustrations.pilot_ids(plan_of(*scenes), 1) == ["s1"]


def test_declared_capabilities_fallback_keeps_the_reference_size(book):
    """An engine this version does not have still counts references at the chosen size."""
    from bookcreator.images.engine_options import declared_capabilities

    spec = book.store.spec.model_copy(deep=True)
    spec.generation.image_provider = "local"
    spec.generation.local_engine = "some-other-engine"
    for ref_size, expected in ((512, 6), (768, 4)):
        spec.generation.local_quality = "custom"
        spec.generation.local_ref_size = ref_size
        assert declared_capabilities(spec).max_references == expected
