import pytest

from bookcreator.project import BookProject, ProjectError
from bookcreator.schemas import Scene


def make_scene(i, names=("Max",)):
    positions = ["left", "center", "right"]
    return Scene.model_validate({
        "id": i, "narration": f"n{i}",
        "image": {"setting": "s", "action": "a",
                  "characters": [{"name": n, "position": positions[k]} for k, n in enumerate(names)]},
    })


def test_create_makes_layout(tmp_path):
    p = BookProject.create(tmp_path / "b", title="Hello", language="pl")
    for d in ["characters", "scenes", "images/print", "build"]:
        assert (tmp_path / "b" / d).is_dir()
    assert (tmp_path / "b" / "book.yaml").is_file()
    assert BookProject.open(tmp_path / "b").config.title == "Hello"
    assert p.config.language == "pl"


def test_create_existing_raises(tmp_path):
    BookProject.create(tmp_path / "b", title="x")
    with pytest.raises(ProjectError):
        BookProject.create(tmp_path / "b", title="x")


def test_open_without_book_yaml_raises(tmp_path):
    with pytest.raises(ProjectError):
        BookProject.open(tmp_path)


def test_scene_save_load_roundtrip(project):
    for i in (2, 1, 10):
        project.save_scene(make_scene(i, ("Max", "Leo")))
    loaded = project.load_scenes()
    assert [s.id for s in loaded] == [1, 2, 10]
    assert loaded[0] == make_scene(1, ("Max", "Leo"))
    assert project.scene_path(3).name == "003.yaml"
    assert project.image_path(3).name == "003.png"


def test_validate_unknown_character_names_scene_and_character(project):
    project.save_scene(make_scene(3, ("Max", "Zed")))
    with pytest.raises(ProjectError) as e:
        project.validate()
    assert "scene 3" in str(e.value) and "Zed" in str(e.value)


def test_character_name_cannot_escape_folder(project):
    with pytest.raises(ProjectError):
        project.character_dir("../evil")


def test_list_characters(project):
    assert project.list_characters() == ["Leo", "Max"]
    assert project.load_character("Max").outfit == "blue striped shirt"


def test_status_suggests_next_command(tmp_path):
    p = BookProject.create(tmp_path / "b", title="t")
    nxt = lambda: dict(p.status())["next"]
    assert "character add" in nxt()
    from bookcreator.schemas import CharacterSpec
    p.save_character(CharacterSpec(name="Max", description="d", outfit="o"))
    assert "story" in nxt()
    p.save_scene(make_scene(1)); p.save_scene(make_scene(2))
    assert "illustrate" in nxt()
    assert dict(p.status())["images"] == "0/2 done"
    p.image_path(1).write_bytes(b"x"); p.image_path(2).write_bytes(b"x")
    assert "build" in nxt()


def test_relative_root_becomes_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = BookProject.create(__import__("pathlib").Path("rel"), title="t")
    assert p.root.is_absolute()
    assert p.image_path(1).is_absolute()


def test_broken_yaml_gives_projecterror_naming_the_file(project):
    project.scene_path(1).write_text("id: 1\nnarration: [unclosed\n")
    with pytest.raises(ProjectError, match="001.yaml"):
        project.load_scenes()
