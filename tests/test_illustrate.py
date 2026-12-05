import pytest
from PIL import Image

from bookcreator.backends.fake import FakeImageBackend
from bookcreator.illustrate import illustrate
from bookcreator.project import ProjectError
from bookcreator.schemas import Scene


def sc(i, names=("Max",), action="walk"):
    pos = ["left", "right"]
    return Scene.model_validate({"id": i, "narration": f"n{i}", "image": {
        "setting": "forest", "action": action,
        "characters": [{"name": n, "position": pos[k]} for k, n in enumerate(names)]}})


@pytest.fixture
def three(project):
    for i in (1, 2, 3):
        project.save_scene(sc(i, ("Max", "Leo")))
    return project


def test_generates_all_missing(three):
    backend = FakeImageBackend()
    assert illustrate(three, backend, size=(64, 48)) == [1, 2, 3]
    for i in (1, 2, 3):
        assert Image.open(three.image_path(i)).size == (64, 48)


def test_second_run_skips_unchanged(three):
    illustrate(three, FakeImageBackend(), size=(64, 48))
    backend = FakeImageBackend()
    assert illustrate(three, backend, size=(64, 48)) == []
    assert backend.calls == []


def test_edited_scene_regenerates_only_that_scene(three):
    illustrate(three, FakeImageBackend(), size=(64, 48))
    three.save_scene(sc(2, ("Max", "Leo"), action="jump"))
    backend = FakeImageBackend()
    assert illustrate(three, backend, size=(64, 48)) == [2]


def test_edited_character_outfit_regenerates_scenes_using_it(three):
    illustrate(three, FakeImageBackend(), size=(64, 48))
    spec = three.load_character("Leo")
    spec.outfit = "red coat"
    three.save_character(spec)
    three.save_scene(sc(3, ("Max",)))  # scene 3 no longer uses Leo
    assert illustrate(three, FakeImageBackend(), size=(64, 48)) == [1, 2, 3]  # 3 changed itself, 1-2 use Leo


def test_single_scene_with_seed(three):
    illustrate(three, FakeImageBackend(), size=(64, 48))
    backend = FakeImageBackend()
    assert illustrate(three, backend, scene_ids=[2], seed=99, size=(64, 48)) == [2]
    assert [c.seed for c in backend.calls] == [99]


def test_explicit_scene_without_seed_gets_a_fresh_seed(three):
    illustrate(three, FakeImageBackend(), size=(64, 48))
    backend = FakeImageBackend()
    assert illustrate(three, backend, scene_ids=[2], size=(64, 48)) == [2]
    assert backend.calls[0].seed != 2  # default seed for scene 2 would reproduce the same picture


def test_unknown_scene_id_raises(three):
    with pytest.raises(ProjectError, match="9"):
        illustrate(three, FakeImageBackend(), scene_ids=[9], size=(64, 48))


def test_undefined_character_fails_before_any_generation(three):
    three.save_scene(sc(2, ("Max", "Zed")))
    backend = FakeImageBackend()
    with pytest.raises(ProjectError, match="Zed"):
        illustrate(three, backend, size=(64, 48))
    assert backend.calls == []


def test_failure_midway_keeps_finished_images_and_resumes(three):
    with pytest.raises(RuntimeError):
        illustrate(three, FakeImageBackend(fail_on={3}), size=(64, 48))
    assert three.image_path(1).is_file() and three.image_path(2).is_file()
    assert not three.image_path(3).exists()
    assert not list((three.root / "images").glob("*.tmp"))
    backend = FakeImageBackend()
    assert illustrate(three, backend, size=(64, 48)) == [3]


def test_progress_callback_called(three):
    seen = []
    illustrate(three, FakeImageBackend(), size=(64, 48), on_progress=lambda i, n, sid: seen.append((i, n, sid)))
    assert seen == [(1, 3, 1), (2, 3, 2), (3, 3, 3)]
