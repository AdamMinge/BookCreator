import pytest
from PIL import Image

from bookcreator.core.models import (
    Beat,
    BookSpec,
    CastMember,
    Character,
    GenerationSettings,
    Illustration,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryDraft,
    StoryInputs,
    Target,
)
from bookcreator.core.staleness import (
    accept_stale,
    book_progress,
    fingerprint,
    illustration_fingerprint,
    illustration_status,
    reference_inputs_fingerprint,
    references_status,
)
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.images.fake import FakeImageProvider
from bookcreator.presets.loader import list_formats, list_styles

MAX_DESC = "A tall boy with red hair"
ROSA_DESC = "A small girl with a green coat"


@pytest.fixture
def spec(tmp_path) -> BookSpec:
    styles = list_styles(tmp_path / "user")
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    return BookSpec(
        id="my-book",
        title="My Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[
            Character(id="max", name="Max", description=MAX_DESC),
            Character(id="rosa", name="Rosa", description=ROSA_DESC),
        ],
        style=styles[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic",
            image_provider="local",
            openai_model="gpt-image-1",
            local_engine="sdxl",
        ),
    )


def make_plan(max_desc="Max climbs a hill", rosa_desc="Rosa feeds the ducks") -> PagePlan:
    return PagePlan(
        pages=[
            Page(
                id="pg1",
                template="image_above_text",
                panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-max")],
            ),
            Page(
                id="pg2",
                template="image_above_text",
                panels=[Panel(id="pn2", beat_ids=["b2"], illustration_id="ill-rosa")],
            ),
        ],
        illustrations=[
            Illustration(
                id="ill-max",
                description=max_desc,
                cast=[CastMember(character_id="max", outfit="everyday")],
                aspect_ratio=1.5,
            ),
            Illustration(
                id="ill-rosa",
                description=rosa_desc,
                cast=[CastMember(character_id="rosa", outfit="everyday")],
                aspect_ratio=1.5,
            ),
        ],
    )


def make_story(narration="Max went up.") -> StoryDraft:
    return StoryDraft(
        outline=Outline(
            title_suggestion="T", beats=[OutlineBeat(id="b1", summary="s")], continuity=[]
        ),
        beats=[Beat(id="b1", action="a", narration=narration)],
    )


def png(path, color):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 6), color).save(path)
    return path


def approve(store, character_id, color="red", provider=None):
    """Record an approved ReferenceSet for a character, as the references step will."""
    rev = f"ref-{color}"
    files, hashes = {}, {}
    for role in ("face", "body", "three_quarter"):
        rel = f"characters/{character_id}/references/{rev}/{role}.png"
        png(store.root / rel, color if role == "face" else "blue")
        files[role] = rel
        hashes[role] = sha256_file(store.root / rel)
    store.state.references[character_id] = ReferenceSet(
        revision=rev,
        files=files,
        hashes=hashes,
        fingerprint=reference_inputs_fingerprint(store, character_id),
        **({"provider": provider} if provider else {}),
    )
    store.save_state()


def choose(store, illustration_id, tmp_path):
    """Add and select a candidate carrying the current illustration fingerprint."""
    target = Target(kind="illustration", id=illustration_id)
    staged = png(tmp_path / f"staged-{illustration_id}.png", "green")
    cand = store.add_candidate(
        target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)}
    )
    store.select(target.key, cand.id)
    return cand


@pytest.fixture
def store(tmp_path, spec):
    s = BookStore.create(tmp_path / "book", spec)
    approve(s, "max")
    approve(s, "rosa")
    s.save_revision("story", make_story())
    s.save_revision("plan", make_plan())
    choose(s, "ill-max", tmp_path)
    choose(s, "ill-rosa", tmp_path)
    yield s
    s.close()


def edit_spec(store, **changes):
    store.save_spec(store.spec.model_copy(update=changes))


def edit_character(store, character_id, **changes):
    characters = [
        c.model_copy(update=changes) if c.id == character_id else c for c in store.spec.characters
    ]
    edit_spec(store, characters=characters)


def statuses(store):
    return (
        references_status(store, "max"),
        references_status(store, "rosa"),
        illustration_status(store, "ill-max"),
        illustration_status(store, "ill-rosa"),
    )


def test_everything_starts_fresh(store):
    assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")


def test_fingerprint_is_canonical():
    assert fingerprint({"a": 1, "b": [1, 2]}) == fingerprint({"b": [1, 2], "a": 1})
    assert fingerprint({"a": 1}) != fingerprint({"a": 2})
    assert fingerprint({"a": "é"}) == fingerprint({"a": "é"})
    assert len(fingerprint("x")) == 64


def test_fingerprints_ignore_absolute_paths(tmp_path, spec, store):
    other = BookStore.create(tmp_path / "elsewhere" / "copy", spec)
    try:
        approve(other, "max")
        approve(other, "rosa")
        other.save_revision("plan", make_plan())
        assert reference_inputs_fingerprint(other, "max") == reference_inputs_fingerprint(
            store, "max"
        )
        assert illustration_fingerprint(other, "ill-max") == illustration_fingerprint(
            store, "ill-max"
        )
    finally:
        other.close()


def test_missing_when_nothing_chosen(tmp_path, spec):
    s = BookStore.create(tmp_path / "empty", spec)
    try:
        s.save_revision("plan", make_plan())
        assert references_status(s, "max") == "missing"
        assert illustration_status(s, "ill-max") == "missing"
    finally:
        s.close()


def test_narration_edit_keeps_images_fresh(store):
    store.save_revision("story", make_story(narration="A completely different line."))
    assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")


def test_scene_description_edit_stales_only_that_illustration(store):
    store.save_revision("plan", make_plan(max_desc="Max sits on the hill at night"))
    assert statuses(store) == ("fresh", "fresh", "stale", "fresh")


def test_scene_cast_and_outfit_edits_stale_that_illustration(store):
    plan = make_plan()
    plan.illustrations[0].cast = [CastMember(character_id="max", outfit="rainy")]
    edit_character(store, "max", outfits={"everyday": "", "rainy": "a yellow raincoat"})
    store.save_revision("plan", plan)
    assert illustration_status(store, "ill-max") == "stale"
    assert illustration_status(store, "ill-rosa") == "fresh"

    again = make_plan()
    again.illustrations[1].cast.append(CastMember(character_id="max", outfit="everyday"))
    store.save_revision("plan", again)
    assert illustration_status(store, "ill-rosa") == "stale"


def test_character_description_edit_stales_references_and_their_scenes_not_others(store):
    edit_character(store, "max", description="A tall boy with blue hair")
    assert statuses(store) == ("stale", "fresh", "stale", "fresh")


def test_character_outfit_text_edit_stales_references_and_their_scenes(store):
    edit_character(store, "max", outfits={"everyday": "a striped jumper"})
    assert statuses(store) == ("stale", "fresh", "stale", "fresh")


def test_character_photo_change_stales_references_and_their_scenes(store, tmp_path):
    photo = png(tmp_path / "max.png", "red")
    rel = store.import_photo("max", photo)
    edit_character(store, "max", photos=[rel])
    assert statuses(store) == ("stale", "fresh", "stale", "fresh")
    approve(store, "max")
    assert references_status(store, "max") == "fresh"
    # the same path with different bytes is a different input
    (store.root / rel).write_bytes(png(tmp_path / "other.png", "blue").read_bytes())
    assert references_status(store, "max") == "stale"


def test_new_reference_bytes_stale_scenes_with_that_character(store):
    approve(store, "max", color="yellow")
    assert statuses(store) == ("fresh", "fresh", "stale", "fresh")


def test_style_change_stales_references_and_all_illustrations(store, tmp_path):
    other_style = list_styles(tmp_path / "user")[1]
    assert other_style.prompt != store.spec.style.prompt
    edit_spec(store, style=other_style)
    assert statuses(store) == ("stale", "stale", "stale", "stale")


def test_style_name_only_change_keeps_everything_fresh(store):
    edit_spec(store, style=store.spec.style.model_copy(update={"name": "Renamed"}))
    assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")


def test_provider_change_keeps_choices_fresh(store):
    generation = store.spec.generation.model_copy(
        update={"image_provider": "openai", "openai_model": "another-model"}
    )
    edit_spec(store, generation=generation)
    assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")


def test_replan_keeps_unchanged_illustrations_fresh(store):
    plan = make_plan(rosa_desc="Rosa chases a butterfly")
    plan.pages.reverse()  # a different page layout, same illustration inputs for ill-max
    store.save_revision("plan", plan)
    assert illustration_status(store, "ill-max") == "fresh"
    assert illustration_status(store, "ill-rosa") == "stale"


def test_replan_dropping_an_illustration_is_an_error_for_it(store):
    plan = make_plan()
    plan.illustrations = plan.illustrations[:1]
    plan.pages = plan.pages[:1]
    store.save_revision("plan", plan)
    with pytest.raises(BookError):
        illustration_status(store, "ill-rosa")


def test_accept_as_is_until_inputs_change_again(store):
    store.save_revision("plan", make_plan(max_desc="Max sits on the hill at night"))
    assert illustration_status(store, "ill-max") == "stale"
    accept_stale(store, "illustration/ill-max")
    assert illustration_status(store, "ill-max") == "accepted"
    store.reload()
    assert illustration_status(store, "ill-max") == "accepted"
    store.save_revision("plan", make_plan(max_desc="Max naps on the hill"))
    assert illustration_status(store, "ill-max") == "stale"


def test_accept_stale_references(store):
    edit_character(store, "max", description="A tall boy with blue hair")
    assert references_status(store, "max") == "stale"
    accept_stale(store, "references/max")
    assert references_status(store, "max") == "accepted"
    edit_character(store, "max", description="A tall boy with a hat")
    assert references_status(store, "max") == "stale"


def test_accept_stale_rejects_unknown_or_missing_targets(store, tmp_path):
    for key in ("illustration/nope", "references/nobody", "design/max", "bogus", "a/b/c/d"):
        with pytest.raises(BookError):
            accept_stale(store, key)
    empty = BookStore.create(tmp_path / "empty", store.spec)
    try:
        empty.save_revision("plan", make_plan())
        with pytest.raises(BookError):
            accept_stale(empty, "illustration/ill-max")  # nothing selected yet
        with pytest.raises(BookError):
            accept_stale(empty, "references/max")  # no approved references yet
    finally:
        empty.close()


def test_candidate_without_fingerprint_metadata_is_stale(store, tmp_path):
    target = Target(kind="illustration", id="ill-max")
    cand = store.add_candidate(target, png(tmp_path / "x.png", "red"), {})
    store.select(target.key, cand.id)
    assert illustration_status(store, "ill-max") == "stale"


def test_progress_label(tmp_path, spec):
    s = BookStore.create(tmp_path / "progress", spec)
    try:
        assert book_progress(s)["step"] == "characters"
        approve(s, "max")
        assert book_progress(s)["step"] == "characters"
        approve(s, "rosa")
        assert book_progress(s)["step"] == "story"
        s.save_revision("story", make_story())
        assert book_progress(s)["step"] == "pages"
        s.save_revision("plan", make_plan())
        choose(s, "ill-max", tmp_path)
        progress = book_progress(s)
        assert progress["step"] == "illustrations"
        assert progress["label"] == "Illustrations 1/2 chosen"
        assert (progress["chosen"], progress["total"], progress["stale"]) == (1, 2, 0)
        choose(s, "ill-rosa", tmp_path)
        progress = book_progress(s)
        assert progress["step"] == "export"
        assert progress["label"] == "Ready to export"
        assert (progress["chosen"], progress["total"]) == (2, 2)
    finally:
        s.close()


def test_progress_asks_for_the_story_while_only_an_outline_exists(tmp_path, spec):
    s = BookStore.create(tmp_path / "outline", spec)
    try:
        approve(s, "max")
        approve(s, "rosa")
        s.save_revision("story", make_story().model_copy(update={"beats": []}))
        assert book_progress(s)["step"] == "story"
        s.save_revision("story", make_story())
        assert book_progress(s)["step"] == "pages"
    finally:
        s.close()


def test_progress_counts_stale_and_goes_back(store):
    store.save_revision("plan", make_plan(max_desc="Max sits on the hill at night"))
    progress = book_progress(store)
    assert progress["step"] == "illustrations"
    assert (progress["chosen"], progress["total"], progress["stale"]) == (1, 2, 1)
    accept_stale(store, "illustration/ill-max")
    assert book_progress(store)["step"] == "export"
    edit_character(store, "rosa", description="A small girl with a red coat")
    progress = book_progress(store)
    assert progress["step"] == "characters"
    assert progress["stale"] == 2  # rosa's references and her scene


def test_accept_as_is_applies_to_the_accepted_picture_only(store, tmp_path):
    old = store.selected("illustration/ill-max")  # made from the inputs before the edit
    other_old = store.add_candidate(
        Target(kind="illustration", id="ill-max"),
        png(tmp_path / "other.png", "red"),
        {"fingerprint": old.metadata["fingerprint"]},
    )
    store.save_revision("plan", make_plan(max_desc="Max sits on the hill at night"))
    accept_stale(store, "illustration/ill-max")
    assert illustration_status(store, "ill-max") == "accepted"

    store.select("illustration/ill-max", other_old.id)  # same old inputs, but not the accepted picture
    assert illustration_status(store, "ill-max") == "stale"
    store.select("illustration/ill-max", old.id)
    assert illustration_status(store, "ill-max") == "accepted"
    store.reload()
    assert illustration_status(store, "ill-max") == "accepted"  # survives a restart
    assert store.state.accepted_stale["illustration/ill-max"].candidate_id == old.id

    store.save_revision("plan", make_plan(max_desc="Max naps on the hill"))  # inputs changed again
    assert illustration_status(store, "ill-max") == "stale"


def test_a_book_saved_with_the_old_acceptance_format_still_opens(store, tmp_path):
    from bookcreator.core.models import BookState

    state = BookState.model_validate({"accepted_stale": {"references/max": "abc"}})
    assert state.accepted_stale["references/max"].fingerprint == "abc"
    assert state.accepted_stale["references/max"].candidate_id is None


# ------------------------------------------------------------ switching the image provider


def _openai_book_with_photos(store, tmp_path):
    """An OpenAI book whose Max has a photo he does not share with OpenAI, references approved
    and a scene chosen, all under OpenAI."""
    generation = store.spec.generation.model_copy(
        update={"image_provider": "openai", "local_engine": ""}
    )
    edit_spec(store, generation=generation)
    rel = store.import_photo("max", png(tmp_path / "max-photo.png", "red"))
    edit_character(store, "max", photos=[rel], use_photos_with_openai=False)
    approve(store, "max", provider="openai")
    approve(store, "rosa", provider="openai")
    store.save_revision("plan", make_plan())
    choose(store, "ill-max", tmp_path)
    choose(store, "ill-rosa", tmp_path)
    assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")
    return rel


def _use_provider(store, name):
    edit_spec(
        store, generation=store.spec.generation.model_copy(update={"image_provider": name})
    )


def test_switching_provider_keeps_photo_characters_fresh(store, tmp_path):
    from bookcreator.images.prompts import scene_request

    _openai_book_with_photos(store, tmp_path)
    for name in ("local", "openai"):
        _use_provider(store, name)
        assert references_status(store, "max") == "fresh"
        assert illustration_status(store, "ill-max") == "fresh"
        assert statuses(store) == ("fresh", "fresh", "fresh", "fresh")
        scene_request(store.spec, store, "ill-max", roles=("face",), capabilities=FakeImageProvider.capabilities)  # no BookError


def test_new_designs_use_the_current_provider_photos(store, tmp_path):
    from bookcreator.images.prompts import design_request

    rel = _openai_book_with_photos(store, tmp_path)
    assert design_request(store.spec, store, "max").references == []  # OpenAI: no consent
    _use_provider(store, "local")
    photos = design_request(store.spec, store, "max").references
    assert [r.path.endswith(rel) for r in photos] == [True]
    assert references_status(store, "max") == "fresh"  # the old approval is judged as made


def test_an_old_approval_is_judged_by_the_provider_of_its_design(store, tmp_path):
    """No provider recorded (a book from before): the chosen design's metadata says it."""
    _openai_book_with_photos(store, tmp_path)
    target = Target(kind="design", id="max")
    reference = store.state.references["max"]
    design = store.add_candidate(
        target,
        png(tmp_path / "design.png", "red"),
        {"provider": "openai", "fingerprint": reference.fingerprint},
    )
    store.state.references["max"] = reference.model_copy(
        update={"provider": None, "hashes": {**reference.hashes, "canonical": design.fingerprint}}
    )
    _use_provider(store, "local")
    assert references_status(store, "max") == "fresh"


def _fingerprints(store, character_id="max", illustration_id="ill-max"):
    return (
        reference_inputs_fingerprint(store, character_id),
        illustration_fingerprint(store, illustration_id),
    )


def test_default_looks_and_body_do_not_change_fingerprints(store):
    before = _fingerprints(store)
    edit_character(store, "max", looks="", animal_body="real")
    assert _fingerprints(store) == before


def test_looks_changes_fingerprints(store):
    before = _fingerprints(store)
    other = _fingerprints(store, "rosa", "ill-rosa")
    edit_character(store, "max", looks="A golden retriever dog")
    after = _fingerprints(store)
    assert after[0] != before[0] and after[1] != before[1]
    assert _fingerprints(store, "rosa", "ill-rosa") == other  # nobody else is touched


def test_animal_body_changes_fingerprints_of_an_animal_only(store):
    edit_character(store, "max", kind="animal")
    animal = _fingerprints(store)
    edit_character(store, "max", animal_body="storybook")
    storybook = _fingerprints(store)
    assert storybook[0] != animal[0] and storybook[1] != animal[1]
    edit_character(store, "rosa", animal_body="storybook")  # a human: the body does not matter
    human = _fingerprints(store, "rosa", "ill-rosa")
    edit_character(store, "rosa", animal_body="real")
    assert _fingerprints(store, "rosa", "ill-rosa") == human
