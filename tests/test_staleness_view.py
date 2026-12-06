"""The staleness view: one request's answers share the plan and the photo hashes."""

import os

import pytest

from bookcreator.api.routes.books import book_payload
from bookcreator.core import staleness, staleness_view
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
    StoryDraft,
    StoryInputs,
)
from bookcreator.core.staleness_view import StalenessView, candidate_is_stale
from bookcreator.core.store import BookStore
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.services import OpenBook
from bookcreator.services.illustrations import list_view

PICTURES = 24


class _Ctx:  # list_view and book_payload never touch the context
    pass


@pytest.fixture
def store(tmp_path):
    styles = list_styles(tmp_path / "user")
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    spec = BookSpec(
        id="b",
        title="B",
        page_size=fmt.default_page_size,
        story=StoryInputs(),
        characters=[Character(id="max", name="Max"), Character(id="rosa", name="Rosa")],
        style=styles[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="gpt-image-1", local_engine=""
        ),
    )
    s = BookStore.create(tmp_path / "book", spec)
    for cid in ("max", "rosa"):
        for n in range(2):
            src = tmp_path / f"{cid}{n}.jpg"
            src.write_bytes(f"photo {cid} {n}".encode() * 100)
            rel = s.import_photo(cid, src)
            edited = s.spec.model_copy(deep=True)
            next(c for c in edited.characters if c.id == cid).photos.append(rel)
            s.save_spec(edited)
    beats, ills, pages = [], [], []
    for i in range(1, PICTURES + 1):
        beats.append(Beat(id=f"b{i}", action="x", cast=[]))
        ills.append(
            Illustration(
                id=f"ill-{i}",
                description=f"scene {i}",
                cast=[CastMember(character_id="max", outfit="everyday"), CastMember(character_id="rosa", outfit="everyday")],
                aspect_ratio=1.0,
            )
        )
        pages.append(
            Page(id=f"p{i}", template="image_above_text", panels=[Panel(id=f"pn{i}", beat_ids=[f"b{i}"], illustration_id=f"ill-{i}")])
        )
    outline = Outline(title_suggestion="t", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    s.save_revision("story", StoryDraft(outline=outline, beats=beats))
    s.save_revision("plan", PagePlan(pages=pages, illustrations=ills))
    yield s
    s.close()


@pytest.fixture
def reads(monkeypatch):
    """Every file the view really reads to hash it, by path."""
    seen: list[str] = []
    real = staleness_view.sha256_file

    def counting(path):
        seen.append(str(path))
        return real(path)

    monkeypatch.setattr(staleness_view, "sha256_file", counting)
    return seen


def test_list_view_hashes_each_photo_once(store, reads):
    list_view(OpenBook(store, _Ctx()))
    assert len(reads) == 4  # two photos of each of two characters, 24 pictures
    assert len(set(reads)) == len(reads)


def test_book_payload_hashes_each_photo_once(store, reads):
    book_payload(OpenBook(store, _Ctx()))
    assert len(set(reads)) == len(reads) == 4


def test_a_second_request_reads_the_photos_again(store, reads):
    """The cache lives and dies with one view: nothing carries over to the next request."""
    book = OpenBook(store, _Ctx())
    list_view(book)
    list_view(book)
    assert len(reads) == 8


def test_a_photo_replaced_between_requests_is_noticed(store):
    rel = store.spec.characters[0].photos[0]
    before = StalenessView(store).illustration_fingerprint("ill-1")
    path = store.path(rel)
    path.write_bytes(b"a different photo")
    assert StalenessView(store).illustration_fingerprint("ill-1") != before


def test_a_photo_replaced_in_place_during_a_view_is_read_again(store):
    """The key is (path, mtime_ns, size): a rewrite of the same length is told by its time."""
    view = StalenessView(store)
    path = store.path(store.spec.characters[0].photos[0])
    first = view.photo_hash(store.spec.characters[0].photos[0])
    stat = path.stat()
    path.write_bytes(b"x" * stat.st_size)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert view.photo_hash(store.spec.characters[0].photos[0]) != first


def test_a_missing_photo_hashes_as_missing(store):
    assert StalenessView(store).photo_hash("characters/max/photos/nope.jpg") == "missing"


def test_the_plan_is_loaded_once_per_view(store, monkeypatch):
    loads = []
    real = BookStore.current_plan

    def counting(self):
        loads.append(1)
        return real(self)

    monkeypatch.setattr(BookStore, "current_plan", counting)
    list_view(OpenBook(store, _Ctx()))
    assert len(loads) <= 2  # list_view itself, and the one view it builds


def test_module_functions_agree_with_the_view(store):
    view = StalenessView(store)
    for i in range(1, 4):
        assert staleness.illustration_fingerprint(store, f"ill-{i}") == view.illustration_fingerprint(f"ill-{i}")
        assert staleness.illustration_status(store, f"ill-{i}") == view.illustration_status(f"ill-{i}")
    assert staleness.references_status(store, "max") == view.references_status("max") == "missing"
    assert staleness.book_progress(store) == view.progress()


def test_candidate_is_stale_judges_pictures_by_their_fingerprint(store):
    from bookcreator.core.models import Candidate

    view = StalenessView(store)
    current = view.illustration_fingerprint("ill-1")

    def candidate(fingerprint):
        return Candidate(
            id="c1", target="illustration/ill-1", path="illustrations/ill-1/c1.png",
            fingerprint="x" * 64, created_at="2026-01-01T00:00:00Z", metadata={"fingerprint": fingerprint},
        )

    assert candidate_is_stale(view, candidate(current)) is False
    assert candidate_is_stale(view, candidate("old")) is True


def test_candidate_of_a_gone_character_is_not_stale(store):
    from bookcreator.core.models import Candidate

    gone = Candidate(
        id="c1", target="design/nobody", path="characters/nobody/designs/c1.png",
        fingerprint="x" * 64, created_at="2026-01-01T00:00:00Z", metadata={"fingerprint": "old"},
    )
    assert StalenessView(store).candidate_is_stale(gone) is False
