import asyncio
import io
import json
import os
import warnings
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError

from bookcreator.context import AppContext
from bookcreator.core.models import (
    CastMember,
    Illustration,
    Page,
    PagePlan,
    Panel,
)
from bookcreator.core.staleness import (
    illustration_fingerprint,
    references_stale_reason,
    references_status,
)
from bookcreator.core.store import BookError, BookStore
from bookcreator.images.fake import FakeImageProvider
from bookcreator.images.prompts import scene_request
from bookcreator.services import Conflict, NotFound, OpenBook, characters, packages, photos
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.testing.fakes import VaryingImageProvider

WAIT = 10.0
ROLES = ("face", "body", "three_quarter")


def png_bytes(color="red", size=(8, 6), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt)
    return out.getvalue()


def make_ctx(root: Path, provider) -> AppContext:
    config = root / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(root / "books"),
        cache_dir=str(root / "cache"),
        openai_concurrency=1,
    )
    ctx = AppContext(
        config_dir=config,
        prefs=prefs,
        secrets=None,  # never read: the image factory below ignores it
        library=Library(config),
        presets_dir=config / "presets",
    )
    ctx.image_factory = lambda spec, secrets: provider
    return ctx


def make_book(root: Path, name="book", style="anime-film", provider=None) -> OpenBook:
    provider = provider or VaryingImageProvider()
    ctx = make_ctx(root, provider)
    spec = new_book_spec(ctx.prefs, name.title(), "square-picture-book", style, ctx.presets_dir)
    store = BookStore.create(root / name, spec)
    book = OpenBook.open(store, ctx)
    book.provider = provider  # for the assertions
    return book


@pytest.fixture
def book(tmp_path):
    book = make_book(tmp_path)
    characters.create_character(
        book,
        {"name": "Max", "description": "A tall boy with red hair", "outfits": {"everyday": "a green jumper", "pj": "blue pyjamas"}},
    )  # fmt: skip
    yield book
    book.close()


def make_designs(book, cid="max", count=3):
    asyncio.run(characters.generate_designs(book, cid, count))
    assert book.queue.wait_idle(WAIT)
    return book.store.candidates(f"design/{cid}")


def make_views(book, canonical_id, cid="max", roles=None):
    asyncio.run(characters.generate_views(book, cid, canonical_id, roles))
    assert book.queue.wait_idle(WAIT)


def select_views(book, cid="max", roles=ROLES):
    for role in roles:
        views = book.store.candidates(f"view/{cid}/{role}")
        book.store.select(f"view/{cid}/{role}", views[-1].id)


def approved(book, cid="max"):
    """Go the whole way: designs, views from design 2, selections, approval."""
    designs = make_designs(book, cid)
    make_views(book, designs[1].id, cid)
    select_views(book, cid)
    return designs, characters.approve_references(book, cid)


# ------------------------------------------------------------------ the flow


def test_design_to_approval_flow(book):
    store = book.store
    designs = make_designs(book)
    assert len(designs) == 3 and len({d.fingerprint for d in designs}) == 3
    assert store.selected("design/max") is None  # results are never chosen for the author

    make_views(book, designs[1].id)
    # the canonical choice is recorded, and each view was made from that design alone
    assert store.selected("design/max").id == designs[1].id
    view_requests = book.provider.requests[-3:]
    assert sorted(r.options["role"] for r in view_requests) == sorted(ROLES)
    for request in view_requests:
        assert [(r.role, r.sha256) for r in request.references] == [
            ("canonical", designs[1].fingerprint)
        ]
    assert references_status(store, "max") == "missing"

    select_views(book)
    rev = characters.approve_references(book, "max")
    assert references_status(store, "max") == "fresh"
    approved_set = store.state.references["max"]
    assert approved_set.revision == rev
    assert set(approved_set.files) == {"canonical", *ROLES}
    assert all(f"/references/{rev}/" in rel for rel in approved_set.files.values())
    assert (
        store.path(approved_set.files["canonical"]).read_bytes()
        == store.path(designs[1].path).read_bytes()
    )
    for role in ROLES:
        chosen = store.selected(f"view/max/{role}")
        assert store.path(approved_set.files[role]).read_bytes() == store.path(chosen.path).read_bytes()
    assert BookStore.peek(store.root).state.references["max"].revision == rev  # it is saved


def test_designs_default_to_the_book_setting_and_need_a_character(book):
    assert len(make_designs(book, count=None)) == book.store.spec.generation.design_versions
    with pytest.raises(BookError, match="nobody"):
        asyncio.run(characters.generate_designs(book, "nobody", 1))
    with pytest.raises(BookError, match="at least 1"):
        asyncio.run(characters.generate_designs(book, "max", 0))


def test_views_need_a_design_of_this_character_and_known_roles(book):
    designs = make_designs(book, count=1)
    with pytest.raises(BookError, match="cnope"):
        asyncio.run(characters.generate_views(book, "max", "cnope", None))
    with pytest.raises(BookError, match="profile"):
        asyncio.run(characters.generate_views(book, "max", designs[0].id, ["profile"]))
    assert book.store.selected("design/max") is None  # nothing was recorded for a refused request


def test_views_can_be_regenerated_one_role_at_a_time(book):
    designs = make_designs(book)
    make_views(book, designs[0].id)
    before = len(book.store.candidates("view/max/face"))
    make_views(book, designs[0].id, roles=["face"])
    assert len(book.store.candidates("view/max/face")) == before + 1
    assert len(book.store.candidates("view/max/body")) == 1


def test_approval_requires_all_roles(book):
    store = book.store
    designs = make_designs(book)
    with pytest.raises(BookError, match="canonical"):
        characters.approve_references(book, "max")
    make_views(book, designs[1].id)
    select_views(book, roles=("face", "three_quarter"))
    with pytest.raises(BookError, match="body"):
        characters.approve_references(book, "max")
    assert "max" not in store.state.references
    assert not (store.root / "characters/max/references").exists()
    select_views(book, roles=("body",))
    characters.approve_references(book, "max")


def test_approval_refuses_views_made_from_another_design(book):
    designs = make_designs(book)
    make_views(book, designs[1].id)
    select_views(book)
    book.store.select("design/max", designs[0].id)  # changes the look after the views were made
    with pytest.raises(BookError, match="different design"):
        characters.approve_references(book, "max")
    assert "max" not in book.store.state.references


def test_scene_request_after_approval_uses_new_reference_hashes(book):
    store = book.store
    designs, _ = approved(book)
    cast = [CastMember(character_id="max", outfit="everyday")]
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text",
                        panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-1")])],
            illustrations=[Illustration(id="ill-1", description="Max waves", cast=cast, aspect_ratio=1.0)],
        ),
    )  # fmt: skip
    first = scene_request(store.spec, store, "ill-1", capabilities=FakeImageProvider.capabilities)
    old = store.state.references["max"]
    assert [r.sha256 for r in first.references] == [old.hashes[role] for role in ROLES]
    first_fingerprint = illustration_fingerprint(store, "ill-1")

    make_views(book, designs[1].id)  # new views, same design
    select_views(book)
    characters.approve_references(book, "max")
    new = store.state.references["max"]
    assert new.revision != old.revision and new.hashes != old.hashes
    second = scene_request(store.spec, store, "ill-1", capabilities=FakeImageProvider.capabilities)
    assert [r.sha256 for r in second.references] == [new.hashes[role] for role in ROLES]
    assert illustration_fingerprint(store, "ill-1") != first_fingerprint
    assert (store.root / old.files["face"]).is_file()  # the old revision is kept


def test_editing_a_character_makes_its_references_stale_with_a_reason(book):
    store = book.store
    approved(book)
    assert references_stale_reason(store, "max") is None
    characters.update_character(book, "max", {"description": "A tall boy with a blue beard"})
    assert references_status(store, "max") == "stale"
    assert "description" in references_stale_reason(store, "max")
    characters.update_character(book, "max", {"outfits": {"everyday": "a red coat", "pj": "x"}})
    reason = references_stale_reason(store, "max")
    assert "description" in reason and "outfit" in reason
    # nothing is deleted: the old references are still what scenes can use once accepted
    assert "max" in store.state.references


def test_character_fields_are_validated_and_ids_are_unique(book):
    other = characters.create_character(book, {"name": "Max"})
    assert other.id == "max-2"
    with pytest.raises(ValidationError):
        characters.create_character(book, {"name": "Zed", "kind": "robot"})
    with pytest.raises(ValidationError):
        characters.update_character(book, "max", {"default_outfit": "missing"})
    with pytest.raises(BookError, match="id"):
        characters.update_character(book, "max", {"id": "other"})
    with pytest.raises(BookError, match="name"):
        characters.create_character(book, {"name": "  "})
    with pytest.raises(BookError, match="name"):
        characters.update_character(book, "max", {"name": ""})
    assert [c.id for c in book.store.spec.characters] == ["max", "max-2"]


def test_deleting_a_character_keeps_its_files_and_is_refused_while_a_scene_uses_it(book):
    store = book.store
    approved(book)
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text",
                        panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-1")])],
            illustrations=[Illustration(id="ill-1", description="x", aspect_ratio=1.0,
                                        cast=[CastMember(character_id="max", outfit="everyday")])],
        ),
    )  # fmt: skip
    with pytest.raises(BookError, match="ill-1"):
        characters.delete_character(book, "max")
    store.save_revision("plan", PagePlan(pages=[], illustrations=[]))
    characters.delete_character(book, "max")
    assert store.spec.characters == []
    assert list((store.root / "characters/max/designs").glob("*.png"))  # images are never deleted
    again = characters.create_character(book, {"name": "Max"})
    assert again.id == "max-2"  # a new character never inherits the old one's files and approvals


# -------------------------------------------------------------------- photos


def test_description_only_works_without_photos(book):
    make_designs(book, count=1)
    request = book.provider.requests[0]
    assert request.references == [] and "A tall boy with red hair" in request.prompt
    assert request.operation == "design"


def test_photos_are_only_sent_when_this_character_allows_it(book):
    rel = characters.add_photo(book, "max", "Me & Dad.JPG", png_bytes("tan", fmt="JPEG"))
    assert rel.startswith("characters/max/photos/") and (book.store.root / rel).is_file()
    assert book.store.spec.characters[0].photos == [rel]

    make_designs(book, count=1)  # the character's toggle is off
    assert book.provider.requests[-1].references == []

    characters.update_character(book, "max", {"use_photos_with_openai": True})
    make_designs(book, count=1)
    sent = book.provider.requests[-1].references
    assert [(r.character_id, r.role) for r in sent] == [("max", "photo")]


def photo_bytes(fmt="JPEG", secret="emma-smith-age-5 GPS 51.5074N 0.1278W") -> bytes:
    """A picture carrying EXIF with a GPS position and a description (as a phone would)."""
    exif = Image.Exif()
    exif[0x010E] = secret  # ImageDescription
    exif[0x0112] = 6  # Orientation: rotate when shown
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (51.0, 30.0, 26.0), "W", (0.0, 7.0, 40.0)
    out = io.BytesIO()
    Image.new("RGB", (8, 4), "tan").save(out, fmt, exif=exif)
    return out.getvalue()


def test_photos_are_stored_without_metadata_under_a_neutral_name(book):
    original = photo_bytes()
    assert b"emma-smith" in original and b"Exif" in original  # the fixture really carries it
    rel = characters.add_photo(book, "max", "emma-smith-age-5.jpg", original)
    stored = (book.store.root / rel).read_bytes()
    name = Path(rel).name
    assert name.startswith("photo-") and name.endswith(".jpg") and "emma" not in rel
    assert b"Exif" not in stored and b"emma-smith" not in stored and b"http://ns.adobe.com/xap" not in stored
    with Image.open(io.BytesIO(stored)) as img:
        assert not img.getexif() and img.size == (4, 8)  # turned upright, as the orientation said
    # the same picture added again is the same file
    assert characters.add_photo(book, "max", "other-name.jpg", original) == rel


def test_what_the_provider_receives_carries_no_metadata_or_original_name(book):
    characters.add_photo(book, "max", "emma-smith-age-5.jpg", photo_bytes())
    characters.update_character(book, "max", {"use_photos_with_openai": True})
    make_designs(book, count=1)
    (sent,) = book.provider.requests[-1].references
    data = Path(sent.path).read_bytes()
    assert b"Exif" not in data and b"emma-smith" not in data and "emma" not in Path(sent.path).name
    # and what OpenAI's request carries: the data and the file name sent in the multipart part
    from bookcreator.images.openai import OpenAIImageProvider

    name, body, _ = OpenAIImageProvider._part(sent)
    assert name.startswith("photo-") and b"Exif" not in body and b"emma-smith" not in body


def test_other_photo_formats_are_cleaned_too(book):
    for fmt, suffix in (("PNG", ".png"), ("WEBP", ".webp")):
        out = io.BytesIO()
        exif = Image.Exif()
        exif[0x010E] = "emma-smith-age-5"
        Image.new("RGB", (8, 4), "tan").save(out, fmt, exif=exif)
        rel = characters.add_photo(book, "max", f"emma-smith{suffix}", out.getvalue())
        stored = (book.store.root / rel).read_bytes()
        assert b"emma-smith" not in stored and rel.endswith(suffix)


def use_openai_photos(book, on=True):
    characters.update_character(book, "max", {"use_photos_with_openai": on})


def test_a_photo_that_is_not_sent_does_not_stale_the_references(book):
    approved(book)  # an OpenAI book; the character's toggle is off
    characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    assert references_status(book.store, "max") == "fresh"


def test_turning_photos_on_or_off_changes_the_references_when_there_are_photos(book):
    characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    approved(book)
    assert references_status(book.store, "max") == "fresh"
    use_openai_photos(book)
    assert references_status(book.store, "max") == "stale"
    reason = references_stale_reason(book.store, "max")
    assert "photo" in reason and "description" not in reason
    use_openai_photos(book, False)
    assert references_status(book.store, "max") == "fresh"  # back to what they were made from


def test_the_toggle_without_photos_changes_nothing(book):
    approved(book)
    use_openai_photos(book)
    assert references_status(book.store, "max") == "fresh"


def test_a_sent_photo_changes_the_reference_inputs(book):
    use_openai_photos(book)
    approved(book)
    characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    assert references_status(book.store, "max") == "stale"
    assert "photo" in references_stale_reason(book.store, "max")


def test_a_local_book_uses_photos_without_the_toggle(book):
    spec = book.store.spec.model_copy(deep=True)
    spec.generation.image_provider = "local"
    book.store.save_spec(spec)
    approved(book)
    characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    assert references_status(book.store, "max") == "stale"


def test_prompts_and_staleness_agree_on_which_photos_are_used(book):
    from bookcreator.core.staleness import photo_paths_used
    from bookcreator.images.prompts import design_request

    rel = characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    for provider, toggle in (("openai", False), ("openai", True), ("local", False), ("local", True)):
        spec = book.store.spec.model_copy(deep=True)
        spec.generation.image_provider = provider
        spec.characters[0].use_photos_with_openai = toggle
        used = photo_paths_used(spec, spec.characters[0])
        attached = design_request(spec, book.store, "max").references
        assert [Path(r.path).relative_to(book.store.root).as_posix() for r in attached] == used
        assert used == ([rel] if provider == "local" or toggle else [])


def test_photos_must_be_images_and_can_be_removed_from_a_character(book):
    with pytest.raises(BookError, match="not a readable image"):
        characters.add_photo(book, "max", "notes.png", b"%PDF-1.4 not an image")
    with pytest.raises(BookError, match="too large"):
        characters.add_photo(book, "max", "big.png", b"0" * (photos.MAX_PHOTO_BYTES + 1))
    assert book.store.spec.characters[0].photos == []
    rel = characters.add_photo(book, "max", "me.png", png_bytes())
    characters.update_character(book, "max", {"photos": []})
    assert book.store.spec.characters[0].photos == []
    assert (book.store.root / rel).is_file()  # the file stays
    with pytest.raises(BookError, match="photos"):
        characters.update_character(book, "max", {"photos": ["characters/max/photos/other.png"]})


# ----------------------------------------------------------------------- undo


def test_undo_by_target_leaves_other_choices_alone(tmp_path):
    book = make_book(tmp_path)
    characters.create_character(book, {"name": "Max"})
    characters.create_character(book, {"name": "Zoe"})
    try:
        designs = {cid: make_designs(book, cid, 2) for cid in ("max", "zoe")}
        store = book.store
        store.select("design/max", designs["max"][0].id)
        store.select("design/max", designs["max"][1].id)
        store.select("design/zoe", designs["zoe"][0].id)  # the latest choice in the book
        store.undo_selection("design/max")
        assert store.selected("design/max").id == designs["max"][0].id  # Max's own last choice
        assert store.selected("design/zoe").id == designs["zoe"][0].id  # Zoe's is untouched
        store.undo_selection("design/max")
        assert store.selected("design/max") is None
        with pytest.raises(BookError, match="Nothing to undo"):
            store.undo_selection("design/max")
        store.undo_selection()  # no target: the latest choice, as before
        assert store.selected("design/zoe") is None
    finally:
        book.close()


# ------------------------------------------------------------------ read-only


def test_a_read_only_book_cannot_generate_or_change_anything(tmp_path):
    first = make_book(tmp_path)
    characters.create_character(first, {"name": "Max"})
    second = OpenBook.open(BookStore.open(first.store.root), first.ctx)
    try:
        assert second.store.read_only and second.queue is None
        with pytest.raises(BookError, match="read-only"):
            asyncio.run(characters.generate_designs(second, "max", 1))
        with pytest.raises(BookError, match="read-only"):
            characters.create_character(second, {"name": "Zed"})
        with pytest.raises(BookError, match="read-only"):
            characters.update_character(second, "max", {"role": "hero"})
        with pytest.raises(BookError, match="read-only"):
            characters.add_photo(second, "max", "me.png", png_bytes())
    finally:
        second.close()
        first.close()


# ------------------------------------------------------------------- packages


def export_to(book, tmp_path, cid="max", name="max.zip") -> Path:
    dest = tmp_path / name
    packages.export_character(book, cid, dest)
    return dest


# --------------------------------------------- the provider an approval is made under


class OpenAIProvider(VaryingImageProvider):
    name = "openai"  # what a real OpenAI run writes into a picture's metadata


class LocalProvider(VaryingImageProvider):
    name = "local"


def use_provider(book, name, provider=None):
    """Switch the book's image provider (and, when given, what makes the pictures)."""
    spec = book.store.spec.model_copy(deep=True)
    spec.generation.image_provider = name
    book.store.save_spec(spec)
    if provider is not None:
        book.ctx.image_factory = lambda spec, secrets: provider


@pytest.fixture
def photo_book(tmp_path):
    """An OpenAI book whose Max has a photo he does not share with OpenAI."""
    book = make_book(tmp_path, provider=OpenAIProvider())
    use_provider(book, "openai")
    characters.create_character(book, {"name": "Max", "description": "A tall boy with red hair"})
    characters.add_photo(book, "max", "me.png", png_bytes("tan"))
    yield book
    book.close()


def test_approval_records_the_provider_the_design_was_made_with(photo_book):
    book = photo_book
    designs = make_designs(book)
    use_provider(book, "local", LocalProvider())  # switched before approving
    make_views(book, designs[1].id)  # the views are made locally, the design was not
    select_views(book)
    characters.approve_references(book, "max")
    reference = book.store.state.references["max"]
    assert reference.provider == "openai"
    assert references_status(book.store, "max") == "fresh"
    use_provider(book, "openai", OpenAIProvider())
    assert references_status(book.store, "max") == "fresh"


def test_references_made_locally_stay_fresh_when_the_book_switches_to_openai(photo_book):
    book = photo_book
    use_provider(book, "local", LocalProvider())
    approved(book)  # the photo is used locally
    assert book.store.state.references["max"].provider == "local"
    assert references_status(book.store, "max") == "fresh"
    use_provider(book, "openai", OpenAIProvider())  # Max does not share photos with OpenAI
    assert references_status(book.store, "max") == "fresh"


def test_an_approval_from_an_older_design_is_refused(photo_book):
    """Approving pictures made from older inputs would record a look that is already out of
    date (I2): it is refused, and nothing is recorded."""
    book = photo_book
    designs = make_designs(book)
    characters.update_character(book, "max", {"description": "A tall boy with a blue beard"})
    make_views(book, designs[1].id)  # views of the new description from the old design
    select_views(book)
    use_provider(book, "local", LocalProvider())
    with pytest.raises(Conflict) as refused:
        characters.approve_references(book, "max")
    assert refused.value.code == "made_from_old_inputs"
    assert "max" not in book.store.state.references
    assert references_status(book.store, "max") == "missing"


def test_an_imported_character_records_the_provider_of_the_book_it_joins(photo_book, tmp_path):
    approved(photo_book)
    dest = export_to(photo_book, tmp_path)
    other = make_book(tmp_path, "other")
    try:
        use_provider(other, "local")
        packages.import_character(other, dest)
        assert other.store.state.references["max"].provider == "local"
        use_provider(other, "openai")
        assert references_status(other.store, "max") == "fresh"
    finally:
        other.close()


def test_export_needs_approved_references(book, tmp_path):
    with pytest.raises(BookError, match="approved"):
        packages.export_character(book, "max", tmp_path / "x.zip")
    assert not (tmp_path / "x.zip").exists()


def test_package_contents(book, tmp_path):
    characters.add_photo(book, "max", "me.png", png_bytes())
    characters.update_character(book, "max", {"use_photos_with_openai": True})
    approved(book)
    dest = export_to(book, tmp_path)
    with zipfile.ZipFile(dest) as z:
        assert sorted(z.namelist()) == sorted(
            ["character.json", *(f"references/{r}.png" for r in ("canonical", *ROLES))]
        )
        data = json.loads(z.read("character.json"))
    assert data["version"] == 1 and data["style_id"] == "anime-film"
    assert "photos" not in data["character"] and "use_photos_with_openai" not in data["character"]
    assert data["character"]["id"] == "max" and data["character"]["outfits"]["pj"] == "blue pyjamas"


def test_package_roundtrip_independent_snapshot(book, tmp_path):
    approved(book)
    dest = export_to(book, tmp_path)
    other = make_book(tmp_path, "other")
    try:
        new_id = packages.import_character(other, dest)
        assert new_id == "max"
        imported = other.store.spec.characters[0]
        assert imported.photos == [] and imported.use_photos_with_openai is False
        assert references_status(other.store, "max") == "fresh"
        source_set, copy_set = book.store.state.references["max"], other.store.state.references["max"]
        assert copy_set.hashes == source_set.hashes
        for role, rel in copy_set.files.items():
            assert (other.store.root / rel).read_bytes() == (book.store.root / source_set.files[role]).read_bytes()
            assert str(other.store.root) in str(other.store.path(rel))

        characters.update_character(book, "max", {"description": "Now a grown man"})
        assert other.store.spec.characters[0].description == "A tall boy with red hair"
        assert references_status(other.store, "max") == "fresh"
        assert references_status(book.store, "max") == "stale"

        # it survives a reopen, and a second import does not overwrite the first
        assert packages.import_character(other, dest) == "max-2"
        assert [c.id for c in other.store.spec.characters] == ["max", "max-2"]
        assert other.store.state.references["max-2"].revision != copy_set.revision
        assert set(BookStore.peek(other.store.root).state.references) == {"max", "max-2"}
    finally:
        other.close()


def test_import_from_a_book_with_another_style_is_stale(book, tmp_path):
    approved(book)
    dest = export_to(book, tmp_path)
    other = make_book(tmp_path, "other", style="watercolor")
    try:
        packages.import_character(other, dest)
        assert references_status(other.store, "max") == "stale"
        assert "style" in references_stale_reason(other.store, "max")
    finally:
        other.close()


def build_package(path: Path, entries, *, character=None, version=1, style_id="anime-film"):
    """A package zip; `entries` replaces the default image entries (name -> bytes)."""
    character = character or {
        "id": "max", "name": "Max", "kind": "human", "role": "", "description": "Tall",
        "personality": "", "outfits": {"everyday": "a jumper"}, "default_outfit": "everyday",
    }  # fmt: skip
    default = {f"references/{r}.png": png_bytes() for r in ("canonical", *ROLES)}
    default["character.json"] = json.dumps(
        {"version": version, "character": character, "style_id": style_id}
    ).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in (default if entries is None else entries).items():
            z.writestr(name, data)
    return path


def tree(root: Path) -> set[Path]:
    return {p.relative_to(root) for p in root.rglob("*")}


def refuse(book, tmp_path, package, match):
    before_book, before_all = tree(book.store.root), tree(tmp_path)
    spec_before = book.store.spec.model_copy(deep=True)
    with pytest.raises(BookError, match=match):
        packages.import_character(book, package)
    # nothing was imported, and nothing was written anywhere (no temp files left behind)
    assert tree(book.store.root) == before_book and tree(tmp_path) == before_all
    assert book.store.spec == spec_before


def good_entries():
    entries = {f"references/{r}.png": png_bytes() for r in ("canonical", *ROLES)}
    entries["character.json"] = build_json()
    return entries


def build_json(**changes) -> bytes:
    data = {
        "version": 1,
        "character": {
            "id": "max", "name": "Max", "kind": "human", "role": "", "description": "Tall",
            "personality": "", "outfits": {"everyday": "a jumper"}, "default_outfit": "everyday",
        },
        "style_id": "anime-film",
    }  # fmt: skip
    data.update(changes)
    return json.dumps(data).encode()


def test_a_good_hand_built_package_imports(book, tmp_path):
    assert packages.import_character(book, build_package(tmp_path / "ok.zip", None)) == "max-2"


def test_package_rejects_traversal_and_extra_entries(book, tmp_path):
    for name, extra in (("../evil.png", "evil"), ("extra.txt", "extra")):
        entries = {**good_entries(), name: png_bytes() if name.endswith(".png") else b"hello"}
        refuse(book, tmp_path, build_package(tmp_path / f"{extra}.zip", entries), "not allowed|unexpected")
    assert not (tmp_path / "evil.png").exists() and not (book.store.root.parent / "evil.png").exists()


@pytest.mark.parametrize(
    "name",
    [
        "/references/face.png",
        "references/../references/face.png",
        "references\\face.png",
        "C:/references/face.png",
        "references//face.png",
        "references/Face.png",
        "references/other.png",
        "notes/character.json",
    ],
)
def test_package_rejects_unsafe_and_unknown_names(book, tmp_path, name):
    entries = good_entries()
    entries.pop("references/face.png")
    entries[name] = png_bytes()
    refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "not allowed|unexpected")


def test_package_rejects_duplicate_names(book, tmp_path):
    path = tmp_path / "dup.zip"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns about the very thing we test
        with zipfile.ZipFile(path, "w") as z:
            for name, data in good_entries().items():
                z.writestr(name, data)
            z.writestr("references/face.png", png_bytes("blue"))
    refuse(book, tmp_path, path, "twice|duplicate")


def test_package_rejects_symlinks_and_directories(book, tmp_path):
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in good_entries().items():
            if name == "references/face.png":
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (0o120777 << 16)
                z.writestr(info, "/etc/passwd")
            else:
                z.writestr(name, data)
    refuse(book, tmp_path, path, "link")
    path = tmp_path / "dir.zip"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in good_entries().items():
            z.writestr(name, data)
        z.writestr("references/", b"")
    refuse(book, tmp_path, path, "not allowed|unexpected")


def test_package_rejects_a_flood_of_entries_before_listing_them(book, tmp_path):
    entries = good_entries()
    entries.update({f"references/extra-{n}.png": b"x" for n in range(50)})
    refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "far more entries")


def test_package_rejects_missing_entries(book, tmp_path):
    entries = good_entries()
    del entries["references/body.png"]
    refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "body")
    entries = good_entries()
    del entries["character.json"]
    refuse(book, tmp_path, build_package(tmp_path / "q.zip", entries), "character.json")


def test_package_rejects_more_than_50_mb_uncompressed(book, tmp_path):
    entries = good_entries()
    entries["references/face.png"] = b"\0" * (packages.MAX_PACKAGE_BYTES + 1)  # tiny when zipped
    path = build_package(tmp_path / "big.zip", entries)
    assert path.stat().st_size < 1_000_000
    refuse(book, tmp_path, path, "50 MB")


def test_package_caps_what_is_actually_read_not_only_what_is_declared(book, tmp_path, monkeypatch):
    path = build_package(tmp_path / "p.zip", good_entries())
    monkeypatch.setattr(packages, "MAX_PACKAGE_BYTES", 100)  # declared sizes are small enough...
    monkeypatch.setattr(packages, "_declared_total", lambda infos: 0)  # ...as a lying header says
    refuse(book, tmp_path, path, "50 MB|too large")


def test_package_rejects_files_that_are_not_images(book, tmp_path):
    for bad in (b"just text", b"<svg xmlns='http://www.w3.org/2000/svg'/>", png_bytes()[:40]):
        entries = {**good_entries(), "references/face.png": bad}
        refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "face.*image")
    gif = io.BytesIO()
    Image.new("RGB", (4, 4)).save(gif, "GIF")
    entries = {**good_entries(), "references/body.png": gif.getvalue()}
    refuse(book, tmp_path, build_package(tmp_path / "q.zip", entries), "body.*PNG or JPEG")


def test_package_rejects_enormous_pictures(book, tmp_path):
    huge = io.BytesIO()
    Image.new("1", (9000, 9000)).save(huge, "PNG")  # tiny file, 81 million pixels
    entries = {**good_entries(), "references/face.png": huge.getvalue()}
    refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "face.*large")


def test_package_rejects_bad_character_json(book, tmp_path):
    cases = {
        "version": build_json(version=2),
        "style": build_json(style_id=7),
        "extra field": build_json(extra=1),
        "bad id": build_json(character={"id": "../x", "name": "X"}),
        "unknown character field": build_json(character={"id": "x", "name": "X", "photos": ["a.png"]}),
        "not json": b"{nope",
        "not an object": b"[1]",
    }
    for label, text in cases.items():
        entries = {**good_entries(), "character.json": text}
        refuse(book, tmp_path, build_package(tmp_path / "p.zip", entries), "character.json|package")


def test_package_that_is_not_a_zip_is_refused(book, tmp_path):
    path = tmp_path / "x.zip"
    path.write_bytes(b"this is not a zip")
    refuse(book, tmp_path, path, "not a BookCreator character package")
    with pytest.raises(BookError, match="Cannot read"):
        packages.import_character(book, tmp_path / "missing.zip")


def test_jpeg_pictures_are_stored_as_png(book, tmp_path):
    entries = {**good_entries(), "references/face.png": png_bytes("blue", fmt="JPEG")}
    new_id = packages.import_character(book, build_package(tmp_path / "p.zip", entries))
    face = book.store.path(book.store.state.references[new_id].files["face"]).read_bytes()
    assert face.startswith(b"\x89PNG")
    assert book.store.state.references[new_id].hashes["face"] != ""


def png_with_chunks(secret="emma-smith-age-5") -> bytes:
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Comment", secret)  # a tEXt chunk
    info.add_itxt("Description", secret)  # an iTXt chunk
    exif = Image.Exif()
    exif[0x010E] = secret
    out = io.BytesIO()
    Image.new("RGB", (8, 6), "red").save(out, "PNG", pnginfo=info, exif=exif)
    return out.getvalue()


def test_imported_pngs_are_re_encoded_without_ancillary_chunks(book, tmp_path):
    dirty = png_with_chunks()
    assert all(tag in dirty for tag in (b"tEXt", b"iTXt", b"eXIf"))  # the fixture really has them
    entries = {**good_entries(), "references/face.png": dirty, "references/canonical.png": dirty}
    new_id = packages.import_character(book, build_package(tmp_path / "p.zip", entries))
    for role, rel in book.store.state.references[new_id].files.items():
        data = book.store.path(rel).read_bytes()
        assert data.startswith(b"\x89PNG")
        assert not any(tag in data for tag in (b"tEXt", b"iTXt", b"eXIf", b"zTXt"))
        assert b"emma-smith" not in data
        assert book.store.state.references[new_id].hashes[role] == __import__("hashlib").sha256(data).hexdigest()
    with Image.open(io.BytesIO(book.store.path(book.store.state.references[new_id].files["face"]).read_bytes())) as img:
        assert img.size == (8, 6) and img.getpixel((0, 0)) == (255, 0, 0)  # the picture itself is kept


def test_import_never_writes_through_a_symlinked_character_folder(book, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (book.store.root / "characters").mkdir(exist_ok=True)
    os.symlink(outside, book.store.root / "characters" / "max-2")
    new_id = packages.import_character(book, build_package(tmp_path / "p.zip", None))
    assert new_id == "max-3"  # a taken name is skipped, even one that is a link
    assert list(outside.iterdir()) == []


# ------------------------------------------- the same early checks as for illustrations


def test_designs_and_views_fail_before_anything_is_queued_when_the_engine_cannot_draw_them(book):
    from bookcreator.images.base import Capabilities

    designs = make_designs(book, count=1)
    book.provider.capabilities = Capabilities(16, {"animal"}, None, True)  # Max is a human
    calls = book.provider.calls
    with pytest.raises(BookError) as failed:
        asyncio.run(characters.generate_designs(book, "max", 2))
    assert "Max" in str(failed.value) and "kind human" in str(failed.value)
    with pytest.raises(BookError) as failed:
        asyncio.run(characters.generate_views(book, "max", designs[0].id))
    assert "Max" in str(failed.value)
    runs = book.queue.snapshot()["runs"]
    assert len(runs) == 1 and book.provider.calls == calls  # only the first designs run exists
    assert book.store.selected("design/max") is None  # a refused views run records no canonical choice


def test_too_many_references_fail_views_early_naming_the_character(book):
    from bookcreator.images.base import Capabilities

    made = make_designs(book, count=1)
    designs_before = len(book.queue.snapshot()["runs"])
    book.provider.capabilities = Capabilities(0, {"human", "animal", "other"}, None, True)
    with pytest.raises(BookError) as failed:
        asyncio.run(characters.generate_views(book, "max", made[0].id))
    assert "Max" in str(failed.value) and "at most 0" in str(failed.value)
    assert len(book.queue.snapshot()["runs"]) == designs_before  # no views run was started
    assert book.store.selected("design/max") is None


def test_character_runs_have_a_target_and_one_live_run_per_character(book):
    run_id = asyncio.run(characters.generate_designs(book, "max", 1))
    assert book.queue.wait_idle(WAIT)
    assert next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)["target"] == "character:max"


# ---------------------------------------------------- one write path, photos by intent


def test_concurrent_character_updates_keep_both(book, monkeypatch):
    """Two cards saved at once (different fields): each is read, changed and saved under the
    book's write lock, so neither writes over the other."""
    import threading
    import time

    real_save = book.store.save_spec

    def slow_save(spec):
        time.sleep(0.15)  # long enough for the other thread to have read the old character
        real_save(spec)

    monkeypatch.setattr(book.store, "save_spec", slow_save)
    ready = threading.Barrier(2)
    errors = []

    def update(fields):
        try:
            ready.wait(5)
            characters.update_character(book, "max", fields)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [
        threading.Thread(target=update, args=({"role": "hero"},)),
        threading.Thread(target=update, args=({"personality": "brave"},)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == []
    reread = BookStore.peek(book.store.root).spec.characters[0]
    assert (reread.role, reread.personality) == ("hero", "brave")


def test_remove_photo_removes_only_that_photo(book):
    """A photo added after the client last looked survives: removal names the photo, it does not
    send back the list the client had."""
    first = characters.add_photo(book, "max", "a.png", png_bytes("red"))
    second = characters.add_photo(book, "max", "b.png", png_bytes("blue"))
    third = characters.add_photo(book, "max", "c.png", png_bytes("green"))  # "added after the client's last load"
    characters.remove_photo(book, "max", second)
    assert book.store.spec.characters[0].photos == [first, third]
    assert BookStore.peek(book.store.root).spec.characters[0].photos == [first, third]
    characters.remove_photo(book, "max", second)  # already gone: nothing to do, nothing else lost
    assert book.store.spec.characters[0].photos == [first, third]


def test_remove_photo_refuses_a_read_only_book_and_an_unknown_character(tmp_path):
    first = make_book(tmp_path)
    characters.create_character(first, {"name": "Max"})
    second = OpenBook.open(BookStore.open(first.store.root), first.ctx)
    try:
        with pytest.raises(BookError, match="read-only"):
            characters.remove_photo(second, "max", "characters/max/photos/x.png")
        with pytest.raises(NotFound):
            characters.remove_photo(first, "nobody", "characters/nobody/photos/x.png")
    finally:
        second.close()
        first.close()


def test_a_missing_character_is_a_not_found_and_still_a_book_error(book):
    from bookcreator.core.subjects import find_character

    assert find_character(book.store.spec, "max").name == "Max"
    with pytest.raises(NotFound):
        find_character(book.store.spec, "nobody")
    with pytest.raises(BookError, match="No character"):
        find_character(book.store.spec, "nobody")


def test_selecting_and_undoing_are_locked_service_calls(book):
    asyncio.run(characters.generate_designs(book, "max", 2))
    assert book.queue.wait_idle(WAIT)
    ids = [c.id for c in book.store.candidates("design/max")]
    characters.select_candidate(book, "design/max", ids[0])
    characters.select_candidate(book, "design/max", ids[1])
    assert book.store.selected("design/max").id == ids[1]
    characters.undo_selection(book, "design/max")
    assert book.store.selected("design/max").id == ids[0]


def test_a_job_in_the_way_is_a_conflict_with_the_jobs_code(book, monkeypatch):
    from bookcreator.jobs.queue import JobError

    async def refuse(*args, **kwargs):
        raise JobError("A run for this character is already going.")

    monkeypatch.setattr(book.queue, "submit_images", refuse)
    with pytest.raises(Conflict) as caught:
        asyncio.run(characters.generate_designs(book, "max", 1))
    assert caught.value.code == "jobs" and "already going" in caught.value.message
