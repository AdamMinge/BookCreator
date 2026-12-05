from pathlib import Path

import pytest
from PIL import Image

from bookcreator.core.models import BookSpec


def test_create_reopen_preserves_selections(tmp_path):
    from bookcreator.core.store import Project
    p = Project.create(tmp_path / "book", BookSpec())
    source = tmp_path / "image.png"
    Image.new("RGB", (40, 30), "red").save(source)
    c = p.add_candidate("scene1", source, {"fingerprint": "one"})
    p.select("scene1", c.id)
    p.close()
    other = Project.open(tmp_path / "book")
    assert other.selected("scene1").id == c.id
    assert other.path(c.path).is_file()
    other.close()


def test_new_candidate_does_not_replace_selection(tmp_path):
    from bookcreator.core.store import Project
    p = Project.create(tmp_path / "book", BookSpec())
    source = tmp_path / "image.png"
    Image.new("RGB", (40, 30), "red").save(source)
    a = p.add_candidate("scene1", source, {"fingerprint": "one"})
    p.select("scene1", a.id)
    b = p.add_candidate("scene1", source, {"fingerprint": "two"})
    assert p.selected("scene1").id == a.id
    p.select("scene1", b.id)
    p.undo_selection()
    assert p.selected("scene1").id == a.id
    assert a.path != b.path
    p.close()


def test_external_edit_is_not_overwritten(tmp_path):
    from bookcreator.core.store import Project, ProjectError
    p = Project.create(tmp_path / "book", BookSpec())
    file = p.root / "book.yaml"
    file.write_text(file.read_text().replace("Untitled book", "External title"))
    with pytest.raises(ProjectError, match="externally"):
        p.save_spec(BookSpec())
    assert "External title" in file.read_text()
    p.close()


def test_second_writer_is_readonly(tmp_path):
    from bookcreator.core.store import Project, ProjectError
    p = Project.create(tmp_path / "book", BookSpec())
    q = Project.open(p.root)
    assert q.read_only
    with pytest.raises(ProjectError, match="read.only"):
        q.save_spec(BookSpec())
    q.close()
    p.close()


def test_reference_bytes_change_fingerprint(tmp_path):
    from bookcreator.core.store import Project
    spec = BookSpec.model_validate({"characters": [{"id": "max", "name": "Max"}]})
    p = Project.create(tmp_path / "book", spec)
    p.save_revision("plan", {"pages": [], "illustrations": [{"id": "i1", "characters": [{"character_id": "max"}]}]})
    ref = p.path("assets/max.png")
    ref.parent.mkdir()
    Image.new("RGB", (40, 40), "red").save(ref)
    p.manifest.characters["max"] = {"references": {"face": "assets/max.png"}, "revision": "v1"}
    a = p.current_fingerprint("i1")
    Image.new("RGB", (40, 40), "blue").save(ref)
    assert p.current_fingerprint("i1") != a
    p.close()


def test_reject_legacy_without_mutation(tmp_path):
    from bookcreator.core.store import Project, ProjectError
    (tmp_path / "book.yaml").write_text("title: Old book\n")
    before = set(tmp_path.iterdir())
    with pytest.raises(ProjectError, match="version"):
        Project.open(tmp_path)
    assert set(tmp_path.iterdir()) == before


@pytest.mark.parametrize("path", ["../escape", "/tmp/escape", "images/../../escape"])
def test_path_escape_is_rejected(tmp_path, path):
    from bookcreator.core.store import Project, ProjectError
    p = Project.create(tmp_path / "book", BookSpec())
    with pytest.raises(ProjectError, match="path"):
        p.path(path)
    p.close()


def test_revision_is_immutable_and_old_revision_is_retained(tmp_path):
    from bookcreator.core.store import Project
    p = Project.create(tmp_path / "book", BookSpec())
    a = p.save_revision("script", {"text": "first"})
    b = p.save_revision("script", {"text": "second"})
    assert a != b
    assert p.read_revision("script", a) == {"text": "first"}
    assert p.read_revision("script") == {"text": "second"}
    p.close()
