import json
import os

import pytest
from PIL import Image

from bookcreator.core.models import (
    Beat,
    BookSpec,
    Character,
    GenerationSettings,
    Outline,
    OutlineBeat,
    PagePlan,
    StoryDraft,
    StoryInputs,
    Target,
)
from bookcreator.core.store import BookError, BookStore, atomic_write, sha256_file
from bookcreator.presets.loader import list_formats, list_styles


@pytest.fixture
def spec(tmp_path) -> BookSpec:
    style = list_styles(tmp_path / "user")[0]
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    return BookSpec(
        id="my-book",
        title="My Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[Character(id="max", name="Max")],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic",
            image_provider="local",
            openai_model="gpt-image-1",
            local_engine="sdxl",
        ),
    )


@pytest.fixture
def store(tmp_path, spec):
    s = BookStore.create(tmp_path / "book", spec)
    yield s
    s.close()


def draft(title="T") -> StoryDraft:
    return StoryDraft(
        outline=Outline(
            title_suggestion=title, beats=[OutlineBeat(id="b1", summary="s")], continuity=[]
        ),
        beats=[Beat(id="b1", action="a")],
    )


def staged_png(tmp_path, name="staged.png", color="red") -> "os.PathLike":
    path = tmp_path / name
    Image.new("RGB", (8, 6), color).save(path)
    return path


ILLUSTRATION = Target(kind="illustration", id="p1")


def test_create_reopen_roundtrip(tmp_path, spec):
    root = tmp_path / "book"
    s = BookStore.create(root, spec)
    rev = s.save_revision("story", draft())
    plan_rev = s.save_revision("plan", PagePlan(pages=[], illustrations=[]))
    s.close()

    again = BookStore.open(root)
    try:
        assert not again.read_only
        assert again.spec == spec
        assert again.state.current == {"story": rev, "plan": plan_rev}
        assert again.load_revision("story") == draft()
        assert again.load_revision("plan") == PagePlan(pages=[], illustrations=[])
    finally:
        again.close()


def test_create_refuses_non_empty_folder(tmp_path, spec):
    root = tmp_path / "book"
    root.mkdir()
    (root / "something.txt").write_text("x")
    with pytest.raises(BookError):
        BookStore.create(root, spec)
    assert [p.name for p in root.iterdir()] == ["something.txt"]


def test_create_in_empty_existing_folder(tmp_path, spec):
    root = tmp_path / "book"
    root.mkdir()
    BookStore.create(root, spec).close()
    assert (root / "book.yaml").is_file()
    assert (root / "state.json").is_file()


def test_second_open_is_read_only(store):
    other = BookStore.open(store.root)
    try:
        assert other.read_only is True
        assert store.read_only is False
        with pytest.raises(BookError, match="read-only"):
            other.save_spec(other.spec)
        with pytest.raises(BookError, match="read-only"):
            other.save_revision("story", draft())
    finally:
        other.close()
    store.close()
    third = BookStore.open(store.root)
    try:
        assert third.read_only is False
    finally:
        third.close()


def test_read_only_blocks_every_mutation(tmp_path, store):
    cand = store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {})
    rev = store.save_revision("story", draft())
    photo = staged_png(tmp_path, "photo.png")
    other = BookStore.open(store.root)
    try:
        calls = [
            lambda: other.save_state(),
            lambda: other.restore_revision("story", rev),
            lambda: other.add_candidate(ILLUSTRATION, staged_png(tmp_path), {}),
            lambda: other.select(ILLUSTRATION.key, cand.id),
            lambda: other.update_candidate_metadata(ILLUSTRATION.key, cand.id, {"k": 1}),
            lambda: other.undo_selection(),
            lambda: other.import_photo("max", photo),
        ]
        for call in calls:
            with pytest.raises(BookError, match="read-only"):
                call()
        assert other.candidates(ILLUSTRATION.key) == [cand]
    finally:
        other.close()


def test_external_edit_detected(store):
    book_yaml = store.root / "book.yaml"
    edited = book_yaml.read_text() + "\n# edited by hand\n"
    book_yaml.write_text(edited)
    with pytest.raises(BookError, match="changed on disk"):
        store.save_spec(store.spec)
    assert book_yaml.read_text() == edited
    store.reload()
    store.save_spec(store.spec.model_copy(update={"title": "New"}))
    assert BookStore.open(store.root).spec.title == "New"


def test_save_spec_roundtrip(store):
    store.save_spec(store.spec.model_copy(update={"title": "Renamed"}))
    store.save_spec(store.spec.model_copy(update={"title": "Again"}))  # hash tracks own writes
    assert store.spec.title == "Again"


def test_legacy_folder_untouched(tmp_path):
    root = tmp_path / "old"
    root.mkdir()
    (root / "book.yaml").write_text("title: Old\n")
    (root / "pages").mkdir()

    def snapshot():
        return sorted(
            (str(p.relative_to(root)), p.stat().st_mtime_ns) for p in [root, *root.rglob("*")]
        )

    before = snapshot()
    with pytest.raises(BookError, match="Not a BookCreator book"):
        BookStore.open(root)
    assert snapshot() == before
    assert not (root / ".bookcreator.lock").exists()


@pytest.mark.parametrize("content", [None, "schema_version: 2\n", ": : not yaml [", "- a\n- b\n"])
def test_not_a_book(tmp_path, content):
    root = tmp_path / "x"
    root.mkdir()
    if content is not None:
        (root / "book.yaml").write_text(content)
    with pytest.raises(BookError, match="Not a BookCreator book"):
        BookStore.open(root)
    assert not (root / ".bookcreator.lock").exists()


def test_missing_folder_is_not_a_book(tmp_path):
    with pytest.raises(BookError, match="Not a BookCreator book"):
        BookStore.open(tmp_path / "nope")


@pytest.mark.parametrize("bad", ["../x", "/etc/passwd", "images/../../x", "", "a\0b"])
def test_path_escape_rejected(store, bad):
    with pytest.raises(BookError):
        store.path(bad)


def test_path_symlink_escape_rejected(tmp_path, store):
    outside = tmp_path / "outside"
    outside.mkdir()
    (store.root / "link").symlink_to(outside)
    with pytest.raises(BookError):
        store.path("link/file.png")


def test_path_inside_ok(store):
    assert store.path("images/p1/a.png") == store.root.resolve() / "images/p1/a.png"


def test_new_candidate_never_changes_selection(tmp_path, store):
    a = store.add_candidate(ILLUSTRATION, staged_png(tmp_path, color="red"), {"seed": 1})
    store.select(ILLUSTRATION.key, a.id)
    b = store.add_candidate(ILLUSTRATION, staged_png(tmp_path, color="blue"), {"seed": 2})
    assert store.selected(ILLUSTRATION.key) == a
    store.select(ILLUSTRATION.key, b.id)
    assert store.selected(ILLUSTRATION.key) == b
    store.undo_selection()
    assert store.selected(ILLUSTRATION.key) == a
    store.undo_selection()
    assert store.selected(ILLUSTRATION.key) is None
    with pytest.raises(BookError):
        store.undo_selection()


def test_selection_persists(tmp_path, store):
    a = store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {})
    store.select(ILLUSTRATION.key, a.id)
    root = store.root
    store.close()
    again = BookStore.open(root)
    try:
        assert again.selected(ILLUSTRATION.key) == a
    finally:
        again.close()


def test_select_unknown_candidate_rejected(tmp_path, store):
    a = store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {})
    with pytest.raises(BookError):
        store.select(ILLUSTRATION.key, "c000000000000")
    with pytest.raises(BookError):
        store.select("illustration/p2", a.id)
    assert store.selected(ILLUSTRATION.key) is None


def test_candidates_survive_reopen_and_ids_unique(tmp_path, store):
    added = [
        store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {"n": i}) for i in range(20)
    ]
    assert len({c.id for c in added}) == 20
    assert all(c.id.startswith("c") and len(c.id) == 13 for c in added)
    root = store.root
    store.close()
    again = BookStore.open(root)
    try:
        loaded = again.candidates(ILLUSTRATION.key)
        assert [c.id for c in loaded] == [c.id for c in added]  # oldest first
        assert loaded == added
        assert loaded[3].metadata == {"n": 3}
    finally:
        again.close()


def test_candidate_files_and_layout(tmp_path, store):
    cases = [
        (Target(kind="design", id="max"), "characters/max/designs"),
        (Target(kind="view", id="max", role="face"), "characters/max/views/face"),
        (ILLUSTRATION, "images/p1"),
    ]
    for target, folder in cases:
        c = store.add_candidate(target, staged_png(tmp_path), {"k": "v"})
        assert c.target == target.key
        assert c.path == f"{folder}/{c.id}.png"
        png = store.path(c.path)
        assert Image.open(png).format == "PNG"
        assert c.fingerprint == sha256_file(png)
        sidecar = json.loads(png.with_suffix(".json").read_text())
        assert sidecar["id"] == c.id and sidecar["metadata"] == {"k": "v"}
        assert store.candidates(target.key) == [c]
    assert store.candidates("design/nobody") == []


def test_add_candidate_reencodes_to_png(tmp_path, store):
    jpg = tmp_path / "x.jpg"
    Image.new("RGB", (5, 5), "green").save(jpg, "JPEG")
    c = store.add_candidate(ILLUSTRATION, jpg, {})
    assert Image.open(store.path(c.path)).format == "PNG"
    assert jpg.exists()  # the staged file is the caller's


def test_add_candidate_rejects_non_image(tmp_path, store):
    junk = tmp_path / "junk.png"
    junk.write_text("not an image")
    with pytest.raises(BookError):
        store.add_candidate(ILLUSTRATION, junk, {})
    with pytest.raises(BookError):
        store.add_candidate(ILLUSTRATION, tmp_path / "missing.png", {})
    assert not (store.root / "images").exists() or not list((store.root / "images").rglob("*.*"))
    assert store.candidates(ILLUSTRATION.key) == []


def test_update_candidate_metadata_rewrites_the_sidecar_only(tmp_path, store):
    cand = store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {"seed": 1, "check": {"status": "not_checked"}})
    image = (store.root / cand.path).read_bytes()
    check = {"status": "failed", "problems": ["Ruby is missing"], "tries": 2}
    updated = store.update_candidate_metadata(ILLUSTRATION.key, cand.id, {"check": check})
    assert updated.metadata == {"seed": 1, "check": check}
    assert (updated.id, updated.path, updated.fingerprint, updated.created_at) == (
        cand.id, cand.path, cand.fingerprint, cand.created_at,
    )  # fmt: skip
    assert store.candidates(ILLUSTRATION.key) == [updated]
    assert (store.root / cand.path).read_bytes() == image
    sidecar = json.loads((store.root / cand.path).with_suffix(".json").read_text())
    assert sidecar["metadata"]["check"] == check
    root = store.root
    store.close()
    again = BookStore.open(root)
    try:
        assert again.candidates(ILLUSTRATION.key)[0].metadata["check"] == check
        with pytest.raises(BookError):
            again.update_candidate_metadata(ILLUSTRATION.key, "cmissing", {"check": check})
        with pytest.raises(BookError):
            again.update_candidate_metadata(ILLUSTRATION.key, cand.id, {"x": object()})
        assert again.candidates(ILLUSTRATION.key)[0].metadata["check"] == check
    finally:
        again.close()


def test_add_candidate_rejects_bad_metadata(tmp_path, store):
    with pytest.raises(BookError):
        store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {"x": object()})
    assert store.candidates(ILLUSTRATION.key) == []
    assert not list(store.root.glob("images/**/*.*"))


def test_revisions_immutable_and_restorable(store):
    r1 = store.save_revision("story", draft("One"))
    r2 = store.save_revision("story", draft("Two"))
    assert r1 != r2
    assert store.state.current["story"] == r2
    assert (store.root / "story" / f"{r1}.json").is_file()
    assert (store.root / "story" / f"{r2}.json").is_file()
    assert [r["rev"] for r in store.list_revisions("story")] == [r1, r2]
    assert all(r["created_at"] for r in store.list_revisions("story"))
    assert store.load_revision("story").outline.title_suggestion == "Two"
    assert store.load_revision("story", r1).outline.title_suggestion == "One"
    store.restore_revision("story", r1)
    assert store.state.current["story"] == r1
    assert store.load_revision("story").outline.title_suggestion == "One"
    assert len(store.list_revisions("story")) == 2  # nothing deleted, nothing added
    assert store.load_revision("plan") is None
    assert store.list_revisions("plan") == []


def test_revision_validation(store):
    with pytest.raises(BookError):
        store.save_revision("story", PagePlan(pages=[], illustrations=[]))
    with pytest.raises(BookError):
        store.save_revision("nonsense", draft())
    with pytest.raises(BookError):
        store.load_revision("story", "../book")
    with pytest.raises(BookError):
        store.restore_revision("story", "r20200101000000000000-abcdef")
    with pytest.raises(BookError):
        store.load_revision("story", "r20200101000000000000-abcdef")


def test_import_photo(tmp_path, store):
    src = staged_png(tmp_path, "My Photo.PNG")
    rel = store.import_photo("max", src)
    assert rel.startswith("characters/max/photos/")
    assert store.path(rel).read_bytes() == src.read_bytes()
    assert store.import_photo("max", src) == rel  # same content: reuse
    other = staged_png(tmp_path, "sub.png", color="blue")
    other_same_name = tmp_path / "other" / "My Photo.PNG"
    other_same_name.parent.mkdir()
    other.rename(other_same_name)
    rel2 = store.import_photo("max", other_same_name)
    assert rel2 != rel
    assert store.path(rel2).read_bytes() == other_same_name.read_bytes()
    with pytest.raises(BookError):
        store.import_photo("../x", src)
    with pytest.raises(BookError):
        store.import_photo("max", tmp_path / "missing.png")


def test_atomic_write_leaves_no_temp_on_error(tmp_path, monkeypatch):
    target = tmp_path / "f.txt"
    atomic_write(target, "old")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write(target, "new")
    monkeypatch.undo()
    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]

    with pytest.raises(TypeError):
        atomic_write(tmp_path / "g.txt", 123)  # type: ignore[arg-type]
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]


def test_atomic_write_bytes_and_parent_creation(tmp_path):
    atomic_write(tmp_path / "a" / "b.bin", b"\x00\x01")
    assert (tmp_path / "a" / "b.bin").read_bytes() == b"\x00\x01"
    assert sha256_file(tmp_path / "a" / "b.bin") == (
        "b413f47d13ee2fe6c845b2ee141af81de858df4ec549a58b7970bb96645bc8d2"
    )


def test_closed_store_is_read_only(tmp_path, spec):
    s = BookStore.create(tmp_path / "closed-book", spec)
    cand = s.add_candidate(ILLUSTRATION, staged_png(tmp_path), {})
    rev = s.save_revision("story", draft())
    photo = staged_png(tmp_path, "photo.png")
    s.close()
    calls = [
        lambda: s.save_state(),
        lambda: s.save_spec(spec),
        lambda: s.save_revision("story", draft()),
        lambda: s.restore_revision("story", rev),
        lambda: s.add_candidate(ILLUSTRATION, staged_png(tmp_path), {}),
        lambda: s.select(ILLUSTRATION.key, cand.id),
        lambda: s.undo_selection(),
        lambda: s.import_photo("max", photo),
    ]
    for call in calls:
        with pytest.raises(BookError, match="read-only"):
            call()
    assert s.candidates(ILLUSTRATION.key) == [cand]


def test_add_candidate_removes_png_when_sidecar_write_fails(tmp_path, store, monkeypatch):
    import bookcreator.core.store as store_module

    real_write = store_module.atomic_write

    def failing_write(path, data):
        if str(path).endswith(".json"):
            raise OSError("disk full")
        real_write(path, data)

    monkeypatch.setattr(store_module, "atomic_write", failing_write)
    with pytest.raises(OSError):
        store.add_candidate(ILLUSTRATION, staged_png(tmp_path), {})
    monkeypatch.undo()
    assert list((store.root / "images").rglob("*.png")) == []
    assert store.candidates(ILLUSTRATION.key) == []


def test_peek_is_read_only_and_takes_no_lock(tmp_path, spec):
    BookStore.create(tmp_path / "peek-book", spec).close()
    root = tmp_path / "peek-book"
    (root / ".bookcreator.lock").unlink()
    before = sorted(p.name for p in root.rglob("*"))
    with BookStore.open(root) as holder:  # a writable store elsewhere does not matter
        peeked = BookStore.peek(root)
        assert peeked.read_only is True
        assert peeked.spec.title == "My Book"
        assert holder.read_only is False
    (root / ".bookcreator.lock").unlink()
    peeked = BookStore.peek(root)
    assert sorted(p.name for p in root.rglob("*")) == before
    with pytest.raises(BookError):
        peeked.save_state()
    with pytest.raises(BookError):
        BookStore.peek(tmp_path / "nowhere")
