"""Characterization pins: the fingerprints of a fixed book, as literal hex.

A fingerprint decides whether a picture or a set of references is stale. If the code changes one
of these values, every existing book would read as out of date, so these literals must never
change by accident: a refactor keeps them byte for byte. (A deliberate change of what counts as
an input, with a PROMPT_VERSION bump, is the only reason to edit them.)

The book is fully fixed: made-up ids, a hand-written style and format (not the built-in
presets), photo bytes that are not even a picture, and nothing that depends on the time.
"""

import pytest

from bookcreator.core.models import (
    BookSpec,
    CastMember,
    Character,
    ComicSettings,
    FormatPreset,
    FrontMatter,
    GenerationSettings,
    Illustration,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryInputs,
    StylePreset,
    Typography,
)
from bookcreator.core.staleness import (
    illustration_fingerprint,
    illustration_input_parts,
    reference_input_parts,
    reference_inputs_fingerprint,
)
from bookcreator.core.store import BookStore

PHOTO_BYTES = b"not a real picture, just fixed bytes for a stable hash"


def _references(character_id: str) -> ReferenceSet:
    roles = ("canonical", "face", "body", "three_quarter")
    return ReferenceSet(
        revision="r-fixed",
        files={r: f"characters/{character_id}/references/r-fixed/{r}.png" for r in roles},
        hashes={r: f"{character_id}-{r}".ljust(64, "0") for r in roles},
        fingerprint="unused-by-the-pins",
        provider="openai",
    )


@pytest.fixture
def store(tmp_path):
    style = StylePreset(
        id="pin-style",
        name="Pin style",
        description="For the pins",
        prompt="soft watercolour, warm light",
        avoid="photo realism",
        palette=["#112233", "#445566"],
        local={"model": "pin"},
        openai_prompt="watercolour",
    )
    fmt = FormatPreset(
        id="pin-format",
        name="Pin format",
        description="For the pins",
        kind="picture_book",
        page_sizes={"square": (200.0, 200.0)},
        default_page_size="square",
        templates=["image_above_text"],
        typography=Typography(),
        comic=ComicSettings(),
        front_matter=FrontMatter(),
    )
    spec = BookSpec(
        id="pin-book",
        title="Pin Book",
        page_size="square",
        story=StoryInputs(premise="A day out"),
        characters=[
            Character(
                id="max",
                name="Max",
                description="A tall boy with red hair",
                outfits={"everyday": "a blue jumper", "rain": "a yellow coat"},
                use_photos_with_openai=True,
            ),
            Character(
                id="rosa",
                name="Rosa",
                kind="animal",
                description="A small fox with a green scarf",
            ),
        ],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic",
            image_provider="openai",
            openai_model="gpt-image-1",
            local_engine="sdxl",
        ),
    )
    store = BookStore.create(tmp_path / "book", spec)
    source = tmp_path / "Max Photo.jpg"
    source.write_bytes(PHOTO_BYTES)
    rel = store.import_photo("max", source)
    spec = store.spec.model_copy(deep=True)
    spec.characters[0].photos = [rel]
    store.save_spec(spec)
    store.state.references = {c.id: _references(c.id) for c in spec.characters}
    store.save_state()
    plan = PagePlan(
        pages=[
            Page(
                id=f"pg{n}",
                template="image_above_text",
                panels=[Panel(id=f"pn{n}", beat_ids=[f"b{n}"], illustration_id=f"ill-{n}")],
            )
            for n in (1, 2, 3)
        ],
        illustrations=[
            Illustration(
                id="ill-1",
                description="Max climbs a hill",
                cast=[CastMember(character_id="max", outfit="everyday")],
                aspect_ratio=1.5,
            ),
            Illustration(
                id="ill-2",
                description="Rosa feeds the ducks",
                cast=[CastMember(character_id="rosa", outfit="everyday")],
                aspect_ratio=1.0,
            ),
            Illustration(
                id="ill-3",
                description="Max and Rosa in the rain",
                cast=[
                    CastMember(character_id="max", outfit="rain"),
                    CastMember(character_id="rosa", outfit="everyday"),
                ],
                aspect_ratio=0.75,
            ),
        ],
    )
    store.save_revision("plan", plan)
    yield store
    store.close()


def test_reference_inputs_fingerprints_are_pinned(store):
    assert reference_inputs_fingerprint(store, "max") == (
        "182e8b10d89dc07eb411d777f43b5e7ebedbd173cc5e066222fd382b09bae438"
    )
    assert reference_inputs_fingerprint(store, "rosa") == (
        "36d6087edce00eb57f2318a1b62cad21fd0b5da8d623f4eeb1d8d7418625456e"
    )


def test_the_photo_rule_is_pinned(store):
    # a local engine uses the photo whatever the consent says; OpenAI only with consent
    spec = store.spec.model_copy(deep=True)
    spec.characters[0].use_photos_with_openai = False
    store.save_spec(spec)
    without_consent = "41d1fc3d4f118abb9982bdddc43b3c2ddb3b26599c769faf9774bdc4b1d4d442"
    assert reference_inputs_fingerprint(store, "max") == without_consent
    assert reference_inputs_fingerprint(store, "max", "openai") == without_consent
    assert reference_inputs_fingerprint(store, "max", "local") == (
        "182e8b10d89dc07eb411d777f43b5e7ebedbd173cc5e066222fd382b09bae438"
    )


def test_reference_input_parts_are_pinned(store):
    assert reference_input_parts(store, "max") == {
        "default_outfit": "0cf7a501474a1c2b7495772e7982b1d8ee1cd5c303eb2e35dcf09386c49b46d6",
        "description": "15ad48b91ec52a33a09c0f4f58f68ca4b06fc72189c18af0aaa5430e1769495d",
        "kind": "11e25bab0df4bb9f63c6dde985fea5de0ef16abdb2ec640dc08e7e97ec6b1d15",
        "outfits": "b62a9027c82f7214205e58cd206bcd55bc93badf1c08ab95d102097fba805689",
        "photos": "448a523111e15ba1dd6401532c83fc948ad4cb90f5bb104b94921003a5813b9b",
        "photos_used": "b5bea41b6c623f7c09f1bf24dcae58ebab3c0cdd90ad966bc43a45b44867e12b",
        "style": "e13b4b7121a5c1a5cf128c7eaad3853e4a36c2b89a62b0ad73bafccc5a3e7598",
    }


def test_illustration_fingerprints_are_pinned(store):
    assert illustration_fingerprint(store, "ill-1") == (
        "e557918694f09f16d234654d00442c1389a4dae9af728da81936587eaf0be464"
    )
    assert illustration_fingerprint(store, "ill-2") == (
        "d1e7ea1017cd4ee1a5f4453aa4bb2dfecd28096f83467394787bb01c2ae865ba"
    )
    assert illustration_fingerprint(store, "ill-3") == (
        "a6f90af0d7058426248a6aab7bab9f7adf1df5453a3d119c435e41ba482d56a4"
    )


def test_illustration_input_parts_are_pinned(store):
    assert illustration_input_parts(store, "ill-3") == {
        "aspect_ratio": "ce5d3aa79ae56155078af52e8fac68eb2d0a78489f82bc26c1e1bbc667ba9fde",
        "cast": "ffa4e84aea1b6f3b10c0b3580e97279fbda9156b968ae45aafd1cb1b418fe806",
        "cast:max": "135cadeea649b51baafd9f48cdbd929c8ba77116a26469b2da1250129777608d",
        "cast:rosa": "6e3e7537356d3c824de64651598d3670cb9c919a1f7e4873518c8bd4f2348a20",
        "description": "98f97bd6a00f559229985871558fc471ea8e2b1b7c7bf9994280714e6a081d5c",
        "prompt_version": "6b86b273ff34fce19d6b804eff5a3f5747ada4eaa22f1d49c01e52ddb7875b4b",
        "style": "e13b4b7121a5c1a5cf128c7eaad3853e4a36c2b89a62b0ad73bafccc5a3e7598",
    }
