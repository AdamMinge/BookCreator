"""Places and things: the model, one id space with the characters, their looks (designs, approval,
staleness), the pictures that use them, and "Use in scenes".

They go through the generic subject seams (`core.subjects`, `services.subjects`, `services.photos`)
the characters use; these tests talk to the place entry points and to those seams."""

import asyncio
import io
import threading
from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError

from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    BookSpec,
    CastMember,
    Character,
    ComicSettings,
    FormatPreset,
    FrontMatter,
    GenerationSettings,
    Illustration,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    Place,
    ReferenceSet,
    StoryDraft,
    StoryInputs,
    StylePreset,
    Target,
    Typography,
)
from bookcreator.core.staleness import (
    accept_stale,
    book_progress,
    illustration_fingerprint,
    illustration_input_parts,
    illustration_stale_reason,
    illustration_status,
    reference_inputs,
    reference_inputs_fingerprint,
    references_stale_reason,
    references_status,
)
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import (
    NotFound,
    find_subject,
    subject_ids,
    subject_type,
    usages,
)
from bookcreator.core.validate import validate_plan
from bookcreator.images.prompts import place_design_request
from bookcreator.services import Conflict, OpenBook, characters, places, subjects
from bookcreator.services import plan as plan_service
from bookcreator.services.plan_ids import carry_ids
from bookcreator.services.settings_update import update_settings
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.testing.fakes import VaryingImageProvider

WAIT = 10.0


def png_bytes(color="tan", size=(8, 6), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt)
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
    book.provider = provider  # for the assertions
    return book


@pytest.fixture
def book(tmp_path):
    book = make_book(tmp_path)
    characters.create_character(book, {"name": "Max", "description": "A tall boy", "outfits": {"everyday": "a jumper"}})
    places.create_place(book, {"name": "Garden", "description": "A green lawn with an apple tree"})
    yield book
    book.close()


def set_provider(book, provider):
    spec = book.store.spec.model_copy(deep=True)
    spec.generation.image_provider = provider
    book.store.save_spec(spec)


def make_designs(book, pid="garden", count=2):
    asyncio.run(places.generate_designs(book, pid, count))
    assert book.queue.wait_idle(WAIT)
    return book.store.candidates(f"design/{pid}")


def approve_look(book, pid="garden", which=-1):
    designs = make_designs(book, pid)
    book.store.select(f"design/{pid}", designs[which].id)
    return places.approve(book, pid)


def character_look(book, cid):
    """Designs, views, a choice of each and the approval of a character's references."""
    asyncio.run(subjects.generate_designs(book, cid, 2))
    assert book.queue.wait_idle(WAIT)
    designs = book.store.candidates(f"design/{cid}")
    asyncio.run(characters.generate_views(book, cid, designs[1].id))
    assert book.queue.wait_idle(WAIT)
    for role in characters.VIEW_ROLES:
        book.store.select(f"view/{cid}/{role}", book.store.candidates(f"view/{cid}/{role}")[-1].id)
    return subjects.approve(book, cid)


def story_with(store, *beats):
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    store.save_revision("story", StoryDraft(outline=outline, beats=list(beats)))


def three_scenes(book, *, locations=("the park", "the kitchen", "the beach"), descriptions=None):
    """A story of three beats and a plan of three scenes (one page each), saved through the plan's
    own validated save so that the pictures' shapes are what the plan makes them."""
    descriptions = descriptions or ("Max runs", "Max eats", "Max swims")
    story_with(book.store, *(Beat(id=f"b{n}", action="a", location=loc) for n, loc in enumerate(locations, 1)))
    spec = book.store.spec
    pages, scenes = [], []
    for n, text in enumerate(descriptions, 1):
        pages.append(Page(id=f"pg{n}", template="image_above_text",
                          panels=[Panel(id=f"pn{n}", beat_ids=[f"b{n}"], illustration_id=f"ill-{n}")]))
        scenes.append(Illustration(id=f"ill-{n}", description=text, aspect_ratio=1.0,
                                   cast=[CastMember(character_id="max", outfit="everyday")]))
    pages += [Page(id=f"pg{n}", template="image_above_text",
                   panels=[Panel(id=f"pn{n}", beat_ids=["b3"], illustration_id=f"ill-{n}")])
              for n in range(4, spec.content_pages + 1)]  # fmt: skip
    scenes += [Illustration(id=f"ill-{n}", description="More", aspect_ratio=1.0) for n in range(4, spec.content_pages + 1)]
    plan_service.save_plan(book, PagePlan(pages=pages, illustrations=scenes))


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


def subject_state(store, sid) -> dict:
    state = store.state
    mine = lambda key: key.split("/")[0] in ("design", "view") and key.split("/")[1] == sid  # noqa: E731
    return {
        "references": sid in state.references,
        "approvals": sid in state.approvals,
        "selections": [k for k in state.selections if mine(k)],
        "history": [e for e in state.selection_history if mine(e["target"])],
        "accepted": [k for k in state.accepted_stale if k == f"references/{sid}"],
    }


EMPTY = {"references": False, "approvals": False, "selections": [], "history": [], "accepted": []}


# ---------------------------------------------------------------------- the model


def test_old_book_loads_without_places(book):
    data = book.store.spec.model_dump(mode="json")
    del data["places"]
    old = BookSpec.model_validate(data)
    assert old.places == [] and old.schema_version == 1
    beat = Beat.model_validate({"id": "b1", "action": "a"})
    assert beat.places == []
    illustration = Illustration.model_validate({"id": "ill-1", "description": "x", "aspect_ratio": 1.0})
    assert illustration.places == [] and illustration.reference_detail == "full"
    with pytest.raises(ValidationError):  # extra fields stay forbidden
        Place.model_validate({"id": "garden", "name": "Garden", "outfits": {}})
    # a book saved before places existed opens as it was
    folder = book.store.root.parent / "old"
    created = BookStore.create(folder, old)
    created.close()
    text = (folder / "book.yaml").read_text()
    (folder / "book.yaml").write_text("\n".join(line for line in text.splitlines() if not line.startswith("places:")))
    reopened = BookStore.open(folder)
    assert reopened.spec.places == []
    reopened.close()


def test_ids_unique_across_characters_and_places(book):
    store = book.store
    assert subject_ids(store.spec) == ["max", "garden"]
    assert subject_type(find_subject(store.spec, "garden")) == "place"
    clash = store.spec.model_dump(mode="json")
    clash["places"].append({"id": "max", "name": "Max's room"})
    with pytest.raises(ValidationError, match="max"):
        BookSpec.model_validate(clash)
    # a new place named like a character (or a place) gets an id of its own
    assert places.create_place(book, {"name": "Max"}).id == "max-2"
    assert characters.create_character(book, {"name": "Garden"}).id == "garden-2"
    assert subject_ids(store.spec) == ["max", "garden-2", "garden", "max-2"]

    # the plan check counts one id space too, even for a spec that skipped the model's check
    unchecked = BookSpec.model_construct(**{**dict(store.spec), "places": [Place(id="max", name="Max's room")]})
    draft = StoryDraft(outline=Outline(title_suggestion="T", beats=[], continuity=[]), beats=[])
    errors = validate_plan(unchecked, draft, PagePlan(pages=[], illustrations=[]))
    assert "duplicate character, place or thing id max" in errors


def test_find_subject_names_any_subject_when_missing(book):
    with pytest.raises(NotFound, match="No character, place or thing 'nowhere'"):
        find_subject(book.store.spec, "nowhere")
    with pytest.raises(NotFound):  # a place is not a character, and the other way round
        characters.add_photo(book, "garden", "x.png", png_bytes())
    with pytest.raises(NotFound):
        places.add_photo(book, "max", "x.png", png_bytes())


def test_place_name_and_description_caps(book):
    with pytest.raises(BookError, match="80"):
        places.create_place(book, {"name": "x" * 81})
    with pytest.raises(BookError, match="600"):
        places.update_place(book, "garden", {"description": "y" * 601})
    with pytest.raises(BookError, match="name"):
        places.update_place(book, "garden", {"name": "  "})
    edited = places.update_place(book, "garden", {"name": "n" * 80, "description": "d" * 600, "kind": "thing"})
    assert (len(edited.name), len(edited.description), edited.kind) == (80, 600, "thing")


# ------------------------------------------------------------------- the looks


def test_place_design_prompt_place_and_thing(book):
    store = book.store
    rel = places.add_photo(book, "garden", "our garden.jpg", png_bytes(fmt="JPEG"))
    assert rel.startswith("characters/garden/photos/")
    places.create_place(book, {"name": "Teddy", "kind": "thing", "description": "A brown bear with one ear"})
    places.add_photo(book, "teddy", "teddy.png", png_bytes("brown"))

    set_provider(book, "openai")
    garden = place_design_request(store.spec, store, "garden")
    assert "An establishing view of Garden: A green lawn with an apple tree" in garden.prompt
    assert "No people or animals, no text or signs with writing." in garden.prompt
    assert (garden.width, garden.height) == (1536, 1024)  # 3:2
    assert garden.references == []  # OpenAI, and the place does not allow its photos
    assert garden.operation == "design" and garden.options["kinds"] == []
    assert garden.options["fingerprint"] == reference_inputs_fingerprint(store, "garden")

    teddy = place_design_request(store.spec, store, "teddy")
    assert "Teddy: A brown bear with one ear. The object alone, centred, whole, on a plain light background; no people, no text." in teddy.prompt
    assert (teddy.width, teddy.height) == (1024, 1024)  # 1:1
    assert teddy.references == []

    places.update_place(book, "garden", {"use_photos_with_openai": True})
    garden = place_design_request(store.spec, store, "garden")
    assert [(r.character_id, r.role) for r in garden.references] == [("garden", "photo")]
    assert "Reference image 1: garden — photo of the real place" in garden.prompt
    assert "Keep the layout, landmarks, shapes and colours of the place in the photos" in garden.prompt
    assert "person" not in garden.prompt

    set_provider(book, "local")  # local: the photos stay on this computer, so they are used
    teddy = place_design_request(store.spec, store, "teddy")
    assert [(r.character_id, r.role) for r in teddy.references] == [("teddy", "photo")]
    assert "Reference image 1: teddy — photo of the real object" in teddy.prompt
    assert "It must be this exact object: shape, colours, markings." in teddy.prompt


def test_designs_run_under_the_places_target(book):
    run_id = asyncio.run(places.generate_designs(book, "garden", 1))
    assert book.queue.wait_idle(WAIT)
    run = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert run["target"] == "place:garden"
    assert [c.target for c in book.store.candidates("design/garden")] == ["design/garden"]
    assert subjects.REQUIRED_ROLES["place"] == ("canonical",)


def test_approving_a_place_needs_one_chosen_design(book):
    with pytest.raises(BookError, match="Choose a design of Garden"):
        places.approve(book, "garden")
    revision = approve_look(book)
    approved = book.store.state.references["garden"]
    assert approved.revision == revision and list(approved.files) == ["canonical"]
    assert references_status(book.store, "garden") == "fresh"


def test_place_look_goes_stale_on_description_change(book):
    store = book.store
    approve_look(book)
    assert references_status(store, "garden") == "fresh"
    places.update_place(book, "garden", {"description": "A garden with a red shed"})
    assert references_status(store, "garden") == "stale"
    assert references_stale_reason(store, "garden") == "The description changed after these references were approved."
    places.update_place(book, "garden", {"kind": "thing"})
    assert "kind" in references_stale_reason(store, "garden")
    accept_stale(store, "references/garden")
    assert references_status(store, "garden") == "accepted"


def test_place_reference_inputs_and_the_photo_rule(book):
    store = book.store
    rel = places.add_photo(book, "garden", "g.png", png_bytes())
    inputs = reference_inputs(store, find_subject(store.spec, "garden"), "openai")
    assert set(inputs) == {"description", "kind", "photos_used", "photos", "style"}
    assert inputs["photos_used"] is False and inputs["photos"] == []
    local = reference_inputs(store, find_subject(store.spec, "garden"), "local")
    assert local["photos_used"] is True and len(local["photos"]) == 1
    assert rel in find_subject(store.spec, "garden").photos

    # consent is judged under the provider the look was made with
    set_provider(book, "local")
    approve_look(book)
    assert store.state.references["garden"].provider == "local"
    set_provider(book, "openai")  # switching provider does not make the look stale
    assert references_status(store, "garden") == "fresh"


def test_approve_refuses_old_place_designs_with_the_right_words(book):
    store = book.store
    make_designs(book)
    store.select("design/garden", store.candidates("design/garden")[0].id)
    places.update_place(book, "garden", {"description": "A garden with a red shed"})
    with pytest.raises(Conflict) as refused:
        places.approve(book, "garden")
    assert refused.value.code == "made_from_old_inputs"
    assert refused.value.message.endswith("To go on, make new versions.")  # nothing approved to keep
    assert "Accept as is" not in refused.value.message


# ------------------------------------------------------------------ the pictures


def test_picture_with_place_goes_stale_when_its_look_changes(book):
    store = book.store
    approve_look(book, which=0)
    three_scenes(book)
    places.set_item_scenes(book, "garden", ["ill-1"])
    choose_picture(store, "ill-1")
    assert illustration_status(store, "ill-1") == "fresh"
    assert "place:garden" in illustration_input_parts(store, "ill-1")

    store.select("design/garden", store.candidates("design/garden")[1].id)
    places.approve(book, "garden")  # a new look
    assert illustration_status(store, "ill-1") == "stale"
    assert illustration_stale_reason(store, "ill-1") == "The look of Garden changed after this picture was made."
    assert StalenessView(store).illustration_stale_by("ill-1") == ["garden"]

    # a change to the description reaches the picture too
    accept_stale(store, "illustration/ill-1")
    places.update_place(book, "garden", {"description": "A garden at night"})
    assert illustration_status(store, "ill-1") == "stale"
    assert "Garden" in illustration_stale_reason(store, "ill-1")


def test_set_item_scenes_is_one_revision_and_stales_only_changed(book):
    store = book.store
    approve_look(book)
    three_scenes(book)
    for n in (1, 2, 3):
        choose_picture(store, f"ill-{n}")
    revisions = len(store.list_revisions("plan"))
    before = {n: illustration_fingerprint(store, f"ill-{n}") for n in (1, 2, 3)}

    places.set_item_scenes(book, "garden", ["ill-1", "ill-3"])
    assert len(store.list_revisions("plan")) == revisions + 1
    plan = store.current_plan()
    assert [i.places for i in plan.illustrations[:3]] == [["garden"], [], ["garden"]]
    assert [illustration_status(store, f"ill-{n}") for n in (1, 2, 3)] == ["stale", "fresh", "stale"]
    assert illustration_fingerprint(store, "ill-2") == before[2]
    assert illustration_stale_reason(store, "ill-1") == "The places and things in the scene changed after this picture was made."

    places.set_item_scenes(book, "garden", ["ill-1", "ill-3"])  # nothing to change: no revision
    assert len(store.list_revisions("plan")) == revisions + 1
    places.set_item_scenes(book, "garden", ["ill-3"])
    assert len(store.list_revisions("plan")) == revisions + 2
    assert [i.places for i in store.current_plan().illustrations[:3]] == [[], [], ["garden"]]
    assert illustration_fingerprint(store, "ill-1") == before[1]  # back to what it was
    with pytest.raises(NotFound, match="ill-99"):
        places.set_item_scenes(book, "garden", ["ill-99"])
    with pytest.raises(NotFound):
        places.set_item_scenes(book, "max", ["ill-1"])


def test_set_item_scenes_keeps_the_order_of_the_other_items(book):
    places.create_place(book, {"name": "Shed"})
    three_scenes(book)
    places.set_item_scenes(book, "shed", ["ill-1"])
    places.set_item_scenes(book, "garden", ["ill-1"])
    assert book.store.current_plan().illustrations[0].places == ["shed", "garden"]


def test_scenes_marks_mentions_by_name(book):
    places.update_place(book, "garden", {"name": "Grandma's garden"})
    places.create_place(book, {"name": "Red bike", "kind": "thing"})
    three_scenes(
        book,
        locations=("in the GARDEN", "the kitchen", "the park"),
        descriptions=("Max digs", "Max rides his red ball", "Max and the gardener at grandma's garden"),
    )
    places.set_item_scenes(book, "garden", ["ill-2"])
    scenes = places.item_scenes(book, "garden")
    ids = [s["illustration_id"] for s in scenes]
    assert ids[:2] == ["ill-1", "ill-3"]  # mentioned first, then the rest in reading order
    assert set(ids) == {i.id for i in book.store.current_plan().illustrations}
    by_id = {s["illustration_id"]: s for s in scenes}
    assert by_id["ill-1"] == {"illustration_id": "ill-1", "label": "Page 1", "uses": False, "mentions": True}
    assert by_id["ill-2"] == {"illustration_id": "ill-2", "label": "Page 2", "uses": True, "mentions": False}
    assert by_id["ill-3"]["mentions"] is True
    # whole words only, and short name words do not count on their own
    bike = {s["illustration_id"]: s["mentions"] for s in places.item_scenes(book, "red-bike")}
    assert bike["ill-2"] is False  # "red" alone is too short, "bike" is not there
    places.update_place(book, "red-bike", {"name": "Bike"})
    three_scenes(book, descriptions=("Max and his bikes", "A bike!", "Biker"))
    bike = {s["illustration_id"]: s["mentions"] for s in places.item_scenes(book, "red-bike")}
    assert (bike["ill-1"], bike["ill-2"], bike["ill-3"]) == (False, True, False)


def test_scenes_without_a_plan_are_empty(book):
    assert places.item_scenes(book, "garden") == []


def test_picture_without_places_keeps_its_fingerprint(book):
    store = book.store
    three_scenes(book)
    before = {n: illustration_fingerprint(store, f"ill-{n}") for n in (1, 2, 3)}
    before_parts = illustration_input_parts(store, "ill-2")
    places.set_item_scenes(book, "garden", ["ill-1"])
    assert illustration_fingerprint(store, "ill-2") == before[2]
    assert illustration_input_parts(store, "ill-2") == before_parts
    assert not any(k.startswith("place") or k == "reference_detail" for k in before_parts)
    # a light picture differs, a full one does not
    plan = store.current_plan().model_copy(deep=True)
    plan.illustrations[2].reference_detail = "full"
    plan_service.save_plan(book, plan, store.current_plan())
    assert illustration_fingerprint(store, "ill-3") == before[3]
    plan.illustrations[2].reference_detail = "light"
    plan_service.save_plan(book, plan, store.current_plan())
    assert illustration_fingerprint(store, "ill-3") != before[3]
    assert "reference_detail" in illustration_input_parts(store, "ill-3")


def test_unknown_places_in_the_plan_or_story_are_refused(book):
    three_scenes(book)
    plan = book.store.current_plan().model_copy(deep=True)
    plan.illustrations[0].places = ["nowhere"]
    with pytest.raises(plan_service.PlanInvalid, match="illustration ill-1: unknown place or thing nowhere"):
        plan_service.save_plan(book, plan, book.store.current_plan())
    draft = book.store.current_story().model_copy(deep=True)
    draft.beats[0].places = ["max"]  # a character is not a place
    errors = validate_plan(book.store.spec, draft, book.store.current_plan())
    assert "beat b1: unknown place or thing max" in errors


# --------------------------------------------------------- deleting and old ids


def test_delete_place_in_use_is_refused(book):
    store = book.store
    three_scenes(book)
    places.set_item_scenes(book, "garden", ["ill-2"])
    with pytest.raises(Conflict) as refused:
        places.delete_place(book, "garden")
    assert refused.value.code == "in_use"
    assert refused.value.usages == ["picture ill-2"]
    assert "Garden is still in picture ill-2" in refused.value.message
    places.set_item_scenes(book, "garden", [])
    draft = store.current_story().model_copy(deep=True)
    draft.beats[0].places = ["garden"]
    store.save_revision("story", draft)
    with pytest.raises(Conflict, match="beat b1"):
        places.delete_place(book, "garden")
    assert "garden" in subject_ids(store.spec)
    draft.beats[0].places = []
    store.save_revision("story", draft)
    places.delete_place(book, "garden")
    assert store.spec.places == []
    with pytest.raises(NotFound):
        places.delete_place(book, "max")  # a character goes through the character routes


def test_new_place_with_old_id_starts_empty(book):
    store = book.store
    approve_look(book)
    places.update_place(book, "garden", {"description": "A garden at night"})
    accept_stale(store, "references/garden")
    assert subject_state(store, "garden") != EMPTY
    places.delete_place(book, "garden")
    assert subject_state(store, "garden") == EMPTY

    again = places.create_place(book, {"name": "Garden"})
    assert again.id == "garden-2"  # the old folder is still there: its id is never reused
    assert subject_state(store, "garden-2") == EMPTY
    assert references_status(store, "garden-2") == "missing"
    assert store.candidates("design/garden-2") == []


def test_a_deleted_character_and_a_new_place_of_its_name_never_share_a_look(book):
    store = book.store
    # the character has a look, an approval, a chosen design and an accepted-stale mark
    character_look(book, "max")
    characters.update_character(book, "max", {"description": "A very tall boy"})
    accept_stale(store, "references/max")
    assert subject_state(store, "max") != EMPTY
    characters.delete_character(book, "max")
    assert subject_state(store, "max") == EMPTY

    again = places.create_place(book, {"name": "Max"})
    assert again.id == "max-2"  # the ids are one space, and a left-over folder is never reused
    assert subject_state(store, "max-2") == EMPTY
    assert references_status(store, "max-2") == "missing"
    assert store.candidates("design/max-2") == [] and store.selected("design/max-2") is None


def test_a_deleted_place_and_a_new_character_of_its_name_never_share_a_look(book):
    store = book.store
    approve_look(book)
    places.update_place(book, "garden", {"description": "A garden at night"})
    accept_stale(store, "references/garden")
    assert subject_state(store, "garden") != EMPTY
    places.delete_place(book, "garden")
    assert subject_state(store, "garden") == EMPTY

    again = characters.create_character(book, {"name": "Garden"})
    assert again.id == "garden-2"
    assert subject_state(store, "garden-2") == EMPTY
    assert references_status(store, "garden-2") == "missing"
    assert store.candidates("design/garden-2") == [] and store.selected("design/garden-2") is None
    assert store.state.accepted_stale == {}


# ------------------------------------------------------------------- re-planning


def test_replan_keeps_picture_places():
    def plan(description, places_, detail):
        return PagePlan(
            pages=[Page(id="page-1", template="image_above_text",
                        panels=[Panel(id="panel-1-1", beat_ids=["b1"], illustration_id="ill-1-1")]),
                   Page(id="page-2", template="image_above_text",
                        panels=[Panel(id="panel-2-1", beat_ids=["b2", "b3"], illustration_id="ill-2-1")])],
            illustrations=[Illustration(id="ill-1-1", description=description, aspect_ratio=1.0,
                                        places=places_, reference_detail=detail),
                           Illustration(id="ill-2-1", description=description, aspect_ratio=1.0,
                                        places=places_, reference_detail=detail)],
        )  # fmt: skip

    old = plan("Old", ["garden", "teddy"], "light")
    new = plan("New", [], "full")
    new.pages[1].panels[0].beat_ids = ["b2"]  # only part of the second scene is the same
    out = carry_ids(old, new, {"ill-1-1", "ill-2-1", "panel-1-1", "panel-2-1"})
    same = next(i for i in out.illustrations if i.id == "ill-1-1")
    assert (same.places, same.reference_detail) == (["garden", "teddy"], "light")
    changed = next(i for i in out.illustrations if i.id == "ill-2-1")
    assert (changed.places, changed.reference_detail) == ([], "full")  # a new scene: its own


# ------------------------------------------------------------------ the progress


def test_progress_counts_stale_place_looks_but_places_are_optional(book):
    store = book.store
    assert book_progress(store)["step"] == "characters"
    approve_look(book)
    places.update_place(book, "garden", {"description": "A garden at night"})
    progress = book_progress(store)
    assert progress["stale"] == 1  # the place's look
    places.create_place(book, {"name": "Shed"})  # never approved: places do not hold the book back
    assert book_progress(store)["label"] == "Characters 0/1 ready"


# ------------------------------------------------------------------------- pins


def _pinned_store(tmp_path) -> BookStore:
    """The fixed book of `test_fingerprint_pins`, with a place and a fourth picture that uses it."""
    style = StylePreset(
        id="pin-style", name="Pin style", description="For the pins", prompt="soft watercolour, warm light",
        avoid="photo realism", palette=["#112233", "#445566"], local={"model": "pin"}, openai_prompt="watercolour",
    )  # fmt: skip
    fmt = FormatPreset(
        id="pin-format", name="Pin format", description="For the pins", kind="picture_book",
        page_sizes={"square": (200.0, 200.0)}, default_page_size="square", templates=["image_above_text"],
        typography=Typography(), comic=ComicSettings(), front_matter=FrontMatter(),
    )  # fmt: skip
    spec = BookSpec(
        id="pin-book",
        title="Pin Book",
        page_size="square",
        story=StoryInputs(premise="A day out"),
        characters=[
            Character(id="max", name="Max", description="A tall boy with red hair",
                      outfits={"everyday": "a blue jumper", "rain": "a yellow coat"}, use_photos_with_openai=True),
            Character(id="rosa", name="Rosa", kind="animal", description="A small fox with a green scarf"),
        ],  # fmt: skip
        places=[Place(id="garden", name="Garden", description="A lawn with an apple tree")],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="openai", openai_model="gpt-image-1", local_engine="sdxl"
        ),
    )
    store = BookStore.create(tmp_path / "pins", spec)
    source = tmp_path / "Max Photo.jpg"
    source.write_bytes(b"not a real picture, just fixed bytes for a stable hash")
    rel = store.import_photo("max", source)
    spec = store.spec.model_copy(deep=True)
    spec.characters[0].photos = [rel]
    store.save_spec(spec)

    def references(sid, roles):
        return ReferenceSet(
            revision="r-fixed",
            files={r: f"characters/{sid}/references/r-fixed/{r}.png" for r in roles},
            hashes={r: f"{sid}-{r}".ljust(64, "0") for r in roles},
            fingerprint="unused-by-the-pins",
            provider="openai",
        )

    full = ("canonical", "face", "body", "three_quarter")
    store.state.references = {"max": references("max", full), "rosa": references("rosa", full),
                              "garden": references("garden", ("canonical",))}  # fmt: skip
    store.save_state()
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id=f"pg{n}", template="image_above_text",
                        panels=[Panel(id=f"pn{n}", beat_ids=[f"b{n}"], illustration_id=f"ill-{n}")])
                   for n in (1, 2, 3, 4)],
            illustrations=[
                Illustration(id="ill-1", description="Max climbs a hill",
                             cast=[CastMember(character_id="max", outfit="everyday")], aspect_ratio=1.5),
                Illustration(id="ill-2", description="Rosa feeds the ducks",
                             cast=[CastMember(character_id="rosa", outfit="everyday")], aspect_ratio=1.0),
                Illustration(id="ill-3", description="Max and Rosa in the rain",
                             cast=[CastMember(character_id="max", outfit="rain"),
                                   CastMember(character_id="rosa", outfit="everyday")], aspect_ratio=0.75),
                Illustration(id="ill-4", description="Max in the garden",
                             cast=[CastMember(character_id="max", outfit="everyday")], aspect_ratio=1.5,
                             places=["garden"]),
            ],
        ),  # fmt: skip
    )
    return store


def test_pins_hold_in_a_book_with_places_and_a_picture_with_a_place_is_pinned(tmp_path):
    store = _pinned_store(tmp_path)
    # the pictures without places keep the literal fingerprints of `test_fingerprint_pins`
    assert illustration_fingerprint(store, "ill-1") == "e557918694f09f16d234654d00442c1389a4dae9af728da81936587eaf0be464"
    assert illustration_fingerprint(store, "ill-2") == "d1e7ea1017cd4ee1a5f4453aa4bb2dfecd28096f83467394787bb01c2ae865ba"
    assert illustration_fingerprint(store, "ill-3") == "a6f90af0d7058426248a6aab7bab9f7adf1df5453a3d119c435e41ba482d56a4"
    assert reference_inputs_fingerprint(store, "max") == "182e8b10d89dc07eb411d777f43b5e7ebedbd173cc5e066222fd382b09bae438"
    # the new pins: a place's look, and a picture with a place
    assert reference_inputs_fingerprint(store, "garden") == (
        "f56360f31ed59c6bbe4e822a123fa5f6b84aebc72d06e38f36d1a25b356450ab"
    )
    assert illustration_fingerprint(store, "ill-4") == (
        "660b8a78ecc69ce6b19a14eee103d323e83015babf4b5bf2ea0f33855a20710f"
    )
    parts = illustration_input_parts(store, "ill-4")
    assert set(parts) == {"aspect_ratio", "cast", "cast:max", "description", "places", "place:garden",
                          "prompt_version", "style"}  # fmt: skip
    store.close()


# ------------------------------------------------------------------- usages


def test_usages_count_places_and_panel_line_speakers(book):
    store = book.store
    three_scenes(book)
    places.set_item_scenes(book, "garden", ["ill-3"])
    assert usages(store, "garden") == ["picture ill-3"]
    plan = store.current_plan().model_copy(deep=True)
    plan.illustrations[0].cast = []
    store.save_revision("plan", plan)
    assert usages(store, "max") == [f"picture ill-{n}" for n in (2, 3)]
    from bookcreator.core.models import Line

    plan.pages[0].panels[0].lines = [Line(speaker="max", text="Hello")]
    store.save_revision("plan", plan)
    assert usages(store, "max") == ["picture ill-2", "picture ill-3", "panel pn1"]


def revisions(store, kind):
    return [r["rev"] for r in store.list_revisions(kind)]


def name_in_beats(book, *beat_ids, extra=()):
    """The story's beats `beat_ids` name the garden (and `extra` places); returns the draft."""
    store = book.store
    draft = store.current_story().model_copy(deep=True)
    for beat in draft.beats:
        if beat.id in beat_ids:
            beat.places = ["garden", *extra]
    store.save_revision("story", draft)
    return draft


# ------------------------------------------------------------------ I2: the story names it


def test_delete_from_story_is_one_story_revision_that_drops_only_that_id_and_changes_no_text(book):
    store = book.store
    places.create_place(book, {"name": "Shed", "kind": "place"})
    three_scenes(book)
    name_in_beats(book, "b1", "b3", extra=("shed",))
    before = store.current_story().model_copy(deep=True)
    story_revs, plan_revs = revisions(store, "story"), revisions(store, "plan")

    places.delete_place(book, "garden", from_story=True)

    assert "garden" not in subject_ids(store.spec)
    assert len(revisions(store, "story")) == len(story_revs) + 1  # exactly one
    assert revisions(store, "plan") == plan_revs  # no picture named it: no plan revision
    after = store.current_story()
    assert [b.places for b in after.beats] == [["shed"], [], ["shed"]]
    for was, now in zip(before.beats, after.beats):  # nothing but `places` differs
        assert was.model_dump(exclude={"places"}) == now.model_dump(exclude={"places"})
    assert after.outline == before.outline


def test_delete_from_story_is_not_the_default(book):
    store = book.store
    three_scenes(book)
    name_in_beats(book, "b1")
    story_revs = revisions(store, "story")
    with pytest.raises(Conflict) as refused:
        places.delete_place(book, "garden")
    assert refused.value.code == "in_use" and refused.value.usages == ["beat b1"]
    assert "garden" in subject_ids(store.spec)
    assert revisions(store, "story") == story_revs


def test_delete_from_story_still_refuses_a_picture_or_line_the_author_chose(book):
    store = book.store
    three_scenes(book)
    name_in_beats(book, "b1")
    places.set_item_scenes(book, "garden", ["ill-2"])  # the author ticked it in Use in scenes
    story_revs, plan_revs = revisions(store, "story"), revisions(store, "plan")
    with pytest.raises(Conflict) as refused:
        places.delete_place(book, "garden", from_story=True)
    assert refused.value.code == "in_use"
    assert refused.value.usages == ["picture ill-2", "beat b1"]
    assert "garden" in subject_ids(store.spec)
    assert revisions(store, "story") == story_revs and revisions(store, "plan") == plan_revs
    assert store.current_story().beats[0].places == ["garden"]  # nothing was dropped


def test_delete_from_story_with_nothing_using_it_just_deletes(book):
    places.delete_place(book, "garden", from_story=True)
    assert book.store.spec.places == []


def test_delete_from_story_is_refused_while_the_story_or_the_pages_are_being_made(book, monkeypatch):
    three_scenes(book)
    name_in_beats(book, "b1")
    for target in ("story", "plan"):
        monkeypatch.setattr(
            book.queue, "snapshot", lambda target=target: {"runs": [{"target": target, "state": "running"}]}
        )
        with pytest.raises(Conflict) as refused:
            places.delete_place(book, "garden", from_story=True)
        assert refused.value.code == "job_running"
    assert book.store.current_story().beats[0].places == ["garden"]


# --------------------------------------------------------- m1: a picture id is never reused


def test_split_choose_merge_split_gives_the_new_picture_a_fresh_id(book):
    store = book.store
    n = store.spec.content_pages - 1
    story_with(store, *(Beat(id=f"b{i}", action="a") for i in range(1, n + 2)))
    pages = [Page(id="pg1", template="image_above_text",
                  panels=[Panel(id="pn1", beat_ids=["b1", "b2"], illustration_id="ill-1-1")])]
    pages += [Page(id=f"pg{i}", template="image_above_text",
                   panels=[Panel(id=f"pn{i}", beat_ids=[f"b{i + 1}"], illustration_id=f"ill-{i}-1")])
              for i in range(2, n + 1)]  # fmt: skip
    pics = [Illustration(id=f"ill-{i}-1", description=f"Scene {i}", aspect_ratio=1.0) for i in range(1, n + 1)]
    store.save_revision("plan", PagePlan(pages=pages, illustrations=pics))
    original = {p.id for p in pics}

    plan_service.split_page(book, "pg1")
    first_copy = next(i.id for i in store.current_plan().illustrations if i.id not in original)
    choose_picture(store, first_copy)
    second = store.current_plan().pages[1].id
    update_settings(book, {"content_pages": n})
    plan_service.merge_pages(book, "pg1", second)
    update_settings(book, {"content_pages": n + 1})
    plan_service.split_page(book, "pg1")

    plan = store.current_plan()
    again = next(i.id for i in plan.illustrations if i.id not in original)
    assert again != first_copy  # the first copy still has a version and a choice
    assert store.selected(f"illustration/{again}") is None
    panel_ids = [p.id for page in plan.pages for p in page.panels]
    assert len(panel_ids) == len(set(panel_ids))


# --------------------------------------------- m3: a subject with a live run is not removed


class Gate:
    """Holds the first picture of a run until the test opens it."""

    def __init__(self, provider, monkeypatch):
        self.started, self.proceed = threading.Event(), threading.Event()
        real = provider.generate

        def generate(request):
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
            return real(request)

        monkeypatch.setattr(provider, "generate", generate)


@pytest.mark.parametrize("subject_id,make,delete", [
    ("garden", lambda book: places.generate_designs(book, "garden", 1), places.delete_place),
    ("max", lambda book: characters.generate_designs(book, "max", 1), characters.delete_character),
])  # fmt: skip
def test_a_subject_is_not_removed_while_its_designs_are_being_made(book, monkeypatch, subject_id, make, delete):
    gate = Gate(book.provider, monkeypatch)
    asyncio.run(make(book))
    assert gate.started.wait(WAIT)
    try:
        with pytest.raises(Conflict) as refused:
            delete(book, subject_id)
        assert refused.value.code == "jobs_running"
        assert "being made" in refused.value.message and "Pause or cancel" in refused.value.message
        assert subject_id in subject_ids(book.store.spec)
    finally:
        gate.proceed.set()
    assert book.queue.wait_idle(WAIT)
    delete(book, subject_id)  # nothing is running any more
    assert subject_id not in subject_ids(book.store.spec)


def test_a_paused_run_of_the_subject_also_blocks_the_removal(book, monkeypatch):
    gate = Gate(book.provider, monkeypatch)
    run_id = asyncio.run(places.generate_designs(book, "garden", 2))
    assert gate.started.wait(WAIT)
    book.queue.pause(run_id)
    gate.proceed.set()
    try:
        with pytest.raises(Conflict) as refused:
            places.delete_place(book, "garden")
        assert refused.value.code == "jobs_running"
    finally:
        book.queue.resume(run_id)
    assert book.queue.wait_idle(WAIT)


def test_another_subjects_run_does_not_block_the_removal(book, monkeypatch):
    gate = Gate(book.provider, monkeypatch)
    asyncio.run(characters.generate_designs(book, "max", 1))
    assert gate.started.wait(WAIT)
    try:
        places.delete_place(book, "garden")
    finally:
        gate.proceed.set()
    assert book.queue.wait_idle(WAIT)
