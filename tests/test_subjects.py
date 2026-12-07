"""The generic subject seams: finding, using, deleting and approving a subject of a book, and the
photo and package intake that must never hold the book's write lock while decoding.

A book's subjects are its characters today; places and things join them later through the same
seams, so these tests talk to the generic functions, not to the character ones."""

import asyncio
import io
import shutil
import threading
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from bookcreator.context import AppContext
from bookcreator.core.models import (
    Accepted,
    Beat,
    CastMember,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryDraft,
)
from bookcreator.core.staleness import accept_stale, references_status
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import NotFound, find_subject, subject_ids, usages
from bookcreator.core.validate import subject_problems
from bookcreator.services import Conflict, OpenBook, characters, packages, photos, subjects
from bookcreator.services import story as story_service
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.testing.fakes import VaryingImageProvider

WAIT = 10.0
VIEWS = ("face", "body", "three_quarter")


def png_bytes(color="red", size=(8, 6), fmt="PNG") -> bytes:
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
    return OpenBook.open(BookStore.create(root / name, spec), ctx)


@pytest.fixture
def book(tmp_path):
    book = make_book(tmp_path)
    characters.create_character(book, {"name": "Max", "description": "A tall boy", "outfits": {"everyday": "a jumper"}})
    yield book
    book.close()


def make_designs(book, cid="max", count=2):
    asyncio.run(subjects.generate_designs(book, cid, count))
    assert book.queue.wait_idle(WAIT)
    return book.store.candidates(f"design/{cid}")


def make_views(book, canonical_id, cid="max"):
    asyncio.run(characters.generate_views(book, cid, canonical_id))
    assert book.queue.wait_idle(WAIT)


def select_views(book, cid="max"):
    for role in VIEWS:
        views = book.store.candidates(f"view/{cid}/{role}")
        book.store.select(f"view/{cid}/{role}", views[-1].id)


def approve_look(book, cid="max"):
    designs = make_designs(book, cid)
    make_views(book, designs[1].id, cid)
    select_views(book, cid)
    return subjects.approve(book, cid)


def plan_with(store, *illustrations):
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text",
                        panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id=illustrations[0].id)])],
            illustrations=list(illustrations),
        ),
    )  # fmt: skip


def story_with(store, *beats):
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    store.save_revision("story", StoryDraft(outline=outline, beats=list(beats)))


def subject_state(store, cid) -> dict:
    """Everything in the book's state that belongs to the subject `cid`."""
    state = store.state
    mine = lambda key: key.split("/")[0] in ("design", "view") and key.split("/")[1] == cid  # noqa: E731
    return {
        "references": cid in state.references,
        "approvals": cid in state.approvals,
        "selections": [k for k in state.selections if mine(k)],
        "history": [e for e in state.selection_history if mine(e["target"])],
        "accepted": [k for k in state.accepted_stale if k == f"references/{cid}"],
    }


EMPTY = {"references": False, "approvals": False, "selections": [], "history": [], "accepted": []}


# ------------------------------------------------------------------- finding


def test_find_subject_and_subject_ids(book):
    assert find_subject(book.store.spec, "max").name == "Max"
    assert subject_ids(book.store.spec) == ["max"]
    with pytest.raises(NotFound):
        find_subject(book.store.spec, "nobody")
    with pytest.raises(BookError, match="nobody"):  # still a problem with the book, as before
        find_subject(book.store.spec, "nobody")


def test_usages_name_the_pictures_and_beats_that_use_a_subject(book):
    store = book.store
    characters.create_character(book, {"name": "Zoe"})
    assert usages(store, "max") == []
    plan_with(
        store,
        Illustration(id="ill-1", description="x", aspect_ratio=1.0, cast=[CastMember(character_id="max", outfit="everyday")]),
        Illustration(id="ill-2", description="y", aspect_ratio=1.0, cast=[CastMember(character_id="zoe", outfit="everyday")]),
    )  # fmt: skip
    story_with(
        store,
        Beat(id="b1", narration="", action="a", location="l", lines=[Line(speaker="max", text="Hi")]),
        Beat(id="b2", narration="", action="a", location="l", cast=[CastMember(character_id="max", outfit="everyday")]),
        Beat(id="b3", narration="", action="a", location="l", cast=[CastMember(character_id="zoe", outfit="everyday")]),
    )  # fmt: skip
    assert usages(store, "max") == ["picture ill-1", "beat b1", "beat b2"]
    assert usages(store, "zoe") == ["picture ill-2", "beat b3"]


def test_a_used_subject_cannot_be_deleted_and_the_message_says_where(book):
    store = book.store
    story_with(store, Beat(id="b1", narration="", action="a", location="l", lines=[Line(speaker="max", text="Hi")]))
    with pytest.raises(BookError, match="beat b1"):
        characters.delete_character(book, "max")
    assert subject_ids(store.spec) == ["max"]


# ------------------------------------------------------------ deleting state


def test_delete_character_clears_its_state(book):
    store = book.store
    characters.create_character(book, {"name": "Zoe"})
    approve_look(book, "max")
    approve_look(book, "zoe")
    characters.update_character(book, "max", {"description": "A short boy"})
    accept_stale(store, "references/max")
    # a picture whose id happens to be the character's id is not the character's
    store.state.selections["illustration/max"] = "c000000000001"
    store.state.selection_history.append({"target": "illustration/max", "from": "", "to": "c000000000001"})
    store.save_state()
    zoe_before = subject_state(store, "zoe")
    assert subject_state(store, "max") != EMPTY

    characters.delete_character(book, "max")
    assert subject_state(store, "max") == EMPTY
    assert subject_state(BookStore.peek(store.root), "max") == EMPTY  # and it is saved
    assert subject_state(store, "zoe") == zoe_before  # nobody else's state is touched
    assert store.state.selections["illustration/max"] == "c000000000001"
    assert {"target": "illustration/max", "from": "", "to": "c000000000001"} in store.state.selection_history
    assert list((store.root / "characters/max/designs").glob("*.png"))  # the files stay


def test_new_character_with_old_id_starts_empty(book):
    store = book.store
    approve_look(book, "max")
    characters.update_character(book, "max", {"description": "A short boy"})
    accept_stale(store, "references/max")
    characters.delete_character(book, "max")

    again = characters.create_character(book, {"name": "Max"})
    assert again.id == "max-2"  # the old folder is still there: its id is never reused
    assert subject_state(store, "max-2") == EMPTY
    assert references_status(store, "max-2") == "missing"

    shutil.rmtree(store.root / "characters/max")
    assert subjects.free_id(store, "max") == "max"  # no state and no folder left: free again

    # state left behind without a folder (an older build deleted without clearing) blocks the id
    store.state.approvals["zed"] = "r-old"
    store.state.selections["design/zed"] = "c000000000002"
    store.save_state()
    assert subjects.free_id(store, "zed") == "zed-2"
    created = characters.create_character(book, {"name": "Zed"})
    assert created.id == "zed-2" and subject_state(store, "zed-2") == EMPTY
    subjects.delete_subject_state(store, "zed")
    assert subject_state(store, "zed") == EMPTY
    assert subjects.free_id(store, "zed") == "zed"


def test_deleting_max_leaves_max_2_alone(book):
    """Ids that share a prefix are different subjects: clearing `max` never touches `max-2`."""
    store = book.store
    other = characters.create_character(book, {"name": "Max"})
    assert other.id == "max-2"
    approve_look(book, "max")
    approve_look(book, "max-2")
    characters.update_character(book, "max-2", {"description": "A short boy"})
    accept_stale(store, "references/max-2")
    designs = store.candidates("design/max-2")
    store.select("design/max-2", designs[0].id)  # one more choice, so the history has entries
    before = subject_state(store, "max-2")
    assert before["references"] and before["approvals"] and before["selections"] and before["history"]
    assert before["accepted"] == ["references/max-2"]

    characters.delete_character(book, "max")
    assert subject_state(store, "max") == EMPTY
    assert subject_state(store, "max-2") == before
    assert references_status(store, "max-2") == "accepted"


@pytest.mark.parametrize(
    "leftover",
    [
        pytest.param(lambda s: s.references.__setitem__("zed", _reference_set()), id="references-only"),
        pytest.param(lambda s: s.accepted_stale.__setitem__("references/zed", Accepted(fingerprint="f")), id="accepted-stale-only"),
        pytest.param(lambda s: s.selection_history.append({"target": "view/zed/face", "from": "", "to": "c1"}), id="history-only"),
    ],
)  # fmt: skip
def test_free_id_skips_each_kind_of_leftover(book, leftover):
    store = book.store
    assert subjects.free_id(store, "zed") == "zed"
    leftover(store.state)
    store.save_state()
    assert subjects.has_leftovers(store, "zed")
    assert subjects.free_id(store, "zed") == "zed-2"
    assert subjects.has_leftovers(store, "zed-2") is False
    subjects.delete_subject_state(store, "zed")
    assert subjects.free_id(store, "zed") == "zed"


def _reference_set() -> ReferenceSet:
    return ReferenceSet(revision="r-old", files={}, hashes={}, fingerprint="f")


# ----------------------------------------------------------------- validation


def test_subject_problems_matches_old_messages(book):
    spec = book.store.spec
    lines = [Line(speaker="max", text="Hi"), Line(speaker="ghost", text="Boo")]
    cast = [
        CastMember(character_id="ghost", outfit="everyday"),
        CastMember(character_id="max", outfit="tuxedo"),
        CastMember(character_id="max", outfit="everyday"),
    ]
    assert subject_problems(spec, "beat b1", cast=cast, lines=lines) == [
        "beat b1: unknown speaker ghost",
        "beat b1: unknown character ghost",
        "beat b1: unknown outfit tuxedo for max",
    ]
    assert subject_problems(spec, "panel pn1", lines=lines) == ["panel pn1: unknown speaker ghost"]
    assert subject_problems(spec, "illustration ill-1", cast=cast[2:]) == []
    assert subject_problems(spec, "beat b2", places=["garden"]) == ["beat b2: unknown place or thing garden"]


# ------------------------------------------------------------------ approving


def test_approve_refuses_pictures_made_from_old_inputs(book):
    store = book.store
    designs = make_designs(book)
    characters.update_character(book, "max", {"description": "A tall boy with a blue hat"})
    make_views(book, designs[1].id)  # views of the new description, from a design of the old one
    select_views(book)
    with pytest.raises(Conflict) as refused:
        subjects.approve(book, "max")
    assert refused.value.code == "made_from_old_inputs"
    # nothing is approved yet, so there is no old look to keep: only "make new versions"
    assert refused.value.message.endswith("To go on, make new versions.")
    assert "Accept as is" not in refused.value.message
    assert "max" not in store.state.references and "max" not in store.state.approvals
    assert not (store.root / "characters/max/references").exists()

    # made again from the current inputs, the same flow approves and reads fresh
    fresh = make_designs(book, count=1)[-1]
    make_views(book, fresh.id)
    select_views(book)
    revision = subjects.approve(book, "max")
    assert store.state.references["max"].revision == revision
    assert references_status(store, "max") == "fresh"


def test_approve_refuses_old_pictures_and_keeps_the_old_look(book):
    store = book.store
    first = approve_look(book, "max")
    designs = store.candidates("design/max")
    characters.update_character(book, "max", {"description": "A tall boy with a blue hat"})
    make_views(book, designs[0].id)  # new views from a design of the old description
    select_views(book)
    with pytest.raises(Conflict) as refused:
        subjects.approve(book, "max")
    assert refused.value.message.endswith("make new versions or keep the old look (Accept as is).")
    assert store.state.references["max"].revision == first  # the approved look is untouched
    assert references_status(store, "max") == "stale"


def test_generate_designs_runs_under_the_subjects_target(book):
    run_id = asyncio.run(subjects.generate_designs(book, "max", 1))
    assert book.queue.wait_idle(WAIT)
    run = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert run["target"] == "character:max"
    assert subjects.run_target(find_subject(book.store.spec, "max")) == "character:max"
    assert subjects.REQUIRED_ROLES["character"] == ("canonical", "face", "body", "three_quarter")


# --------------------------------------------- no decoding under the write lock


def lock_is_free(book) -> bool:
    """True when another thread could take the book's write lock right now."""
    free = []

    def probe():
        got = book.write_lock.acquire(blocking=False)
        if got:
            book.write_lock.release()
        free.append(got)

    t = threading.Thread(target=probe)
    t.start()
    t.join(5)
    return free == [True]


def watch_decoding(monkeypatch, book) -> list[tuple[str, bool]]:
    seen: list[tuple[str, bool]] = []
    real_decode, real_encode = photos.decode_image, photos.clean_encode

    def decode(*args, **kwargs):
        seen.append(("decode", lock_is_free(book)))
        return real_decode(*args, **kwargs)

    def encode(*args, **kwargs):
        seen.append(("encode", lock_is_free(book)))
        return real_encode(*args, **kwargs)

    monkeypatch.setattr(photos, "decode_image", decode)
    monkeypatch.setattr(photos, "clean_encode", encode)
    return seen


def test_photo_intake_decodes_before_taking_the_write_lock(book, monkeypatch):
    seen = watch_decoding(monkeypatch, book)
    rel = photos.intake_photo(book, "max", "me.jpg", png_bytes("tan", fmt="JPEG"))
    assert seen == [("decode", True), ("encode", True)]
    assert book.store.spec.characters[0].photos == [rel]
    with pytest.raises(NotFound):  # an unknown subject is refused before anything is decoded
        photos.intake_photo(book, "nobody", "me.jpg", png_bytes())
    assert len(seen) == 2


def test_package_import_decodes_before_taking_the_write_lock(book, tmp_path, monkeypatch):
    approve_look(book, "max")
    package = tmp_path / "max.zip"
    packages.export_character(book, "max", package)
    with zipfile.ZipFile(package) as z:
        assert len(z.namelist()) == 5
    seen = watch_decoding(monkeypatch, book)
    new_id = packages.import_character(book, package)
    assert new_id == "max-2"
    assert len(seen) == 8 and all(free for _, free in seen)


# ------------------------------------------------- the outline lands under the lock


def test_the_outline_job_commits_under_the_write_lock(book, monkeypatch):
    captured = {}

    async def submit(book_, label, target, run, commit):
        captured["commit"] = commit
        return "run-1"

    monkeypatch.setattr(story_service, "_submit", submit)
    asyncio.run(story_service.generate_outline(book))
    held = []
    real_save = book.store.save_revision

    def save_revision(kind, model):
        held.append(not lock_is_free(book))
        return real_save(kind, model)

    monkeypatch.setattr(book.store, "save_revision", save_revision)
    captured["commit"](Outline(title_suggestion="T", beats=[OutlineBeat(id="b1", summary="s")], continuity=[]))
    assert held == [True]
    assert book.store.current_story().outline.beats[0].id == "b1"
