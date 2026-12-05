import pytest
from PIL import Image

from bookcreator.backends.fake import FakeImageBackend
from bookcreator.characters import add_character, approve_preview, load_face
from bookcreator.project import BookProject, ProjectError


@pytest.fixture
def empty(tmp_path):
    return BookProject.create(tmp_path / "b", title="t")


def photo(tmp_path, name="p.jpg", fmt="WEBP", color="grey"):
    p = tmp_path / name
    Image.new("RGB", (300, 200), color).save(p, format=fmt)
    return p


def test_add_character_writes_files(empty, tmp_path):
    spec = add_character(empty, "Max", [photo(tmp_path)], "blond hair", "blue shirt", backend=None)
    d = empty.character_dir("Max")
    assert (d / "photos" / "1.png").is_file()
    assert Image.open(d / "photos" / "1.png").format == "PNG"
    assert (d / "face.png").is_file()
    assert empty.load_character("Max") == spec
    assert spec.description == "blond hair" and spec.outfit == "blue shirt"
    assert load_face(empty, "Max").size[0] > 0


def test_add_character_accepts_webp_named_jpg(empty, tmp_path):
    add_character(empty, "Max", [photo(tmp_path, "x.jpg", "WEBP")], "d", "o", backend=None)
    assert "Max" in empty.list_characters()


def test_no_face_warns_and_still_succeeds(empty, tmp_path):
    warnings = []
    add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=None, warn=warnings.append)
    assert len(warnings) == 1 and "face" in warnings[0].lower()


def test_previews_generated_with_backend(empty, tmp_path):
    backend = FakeImageBackend()
    add_character(empty, "Max", [photo(tmp_path)], "blond hair", "blue shirt", backend=backend, previews=3)
    files = sorted(p.name for p in (empty.character_dir("Max") / "previews").glob("*.png"))
    assert files == ["1.png", "2.png", "3.png"]
    assert len(backend.calls) == 3
    assert all("blue shirt" in c.prompt for c in backend.calls)


def test_add_existing_character_raises(empty, tmp_path):
    add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=None)
    with pytest.raises(ProjectError):
        add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=None)


def test_add_without_photos_raises(empty):
    with pytest.raises(ProjectError):
        add_character(empty, "Max", [], "d", "o", backend=None)


def test_unreadable_photo_raises_projecterror_and_leaves_nothing(empty, tmp_path):
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"nope")
    with pytest.raises(ProjectError, match="bad.jpg"):
        add_character(empty, "Max", [bad], "d", "o", backend=None)
    assert empty.list_characters() == []


def test_approve_preview(empty, tmp_path):
    add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=FakeImageBackend(), previews=2)
    approve_preview(empty, "Max", 2)
    assert empty.load_character("Max").approved_preview == "previews/2.png"


def test_approve_preview_missing_raises(empty, tmp_path):
    add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=None)
    with pytest.raises(ProjectError):
        approve_preview(empty, "Max", 1)


def test_failed_previews_leave_no_half_made_character(empty, tmp_path):
    with pytest.raises(RuntimeError):
        add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=FakeImageBackend(fail_on={2}), previews=3)
    assert empty.list_characters() == []
    assert not empty.character_dir("Max").exists()
    add_character(empty, "Max", [photo(tmp_path)], "d", "o", backend=FakeImageBackend(), previews=1)  # can retry
