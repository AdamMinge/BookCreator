import pytest
import yaml
from pydantic import ValidationError

from bookcreator.schemas import BookConfig, Scene

SPEC_SCENE = """
id: 3
narration: "Max and Leo found a small white cat in the forest."
dialog:
  - {speaker: Max, text: "Look, a kitten!"}
  - {speaker: Leo, text: "Let's take it home."}
image:
  setting: "quiet forest with tall trees, soft morning light"
  action: "two boys kneel and pet a small white cat"
  characters:
    - {name: Max, position: left}
    - {name: Leo, position: right}
  seed: null
"""


def _scene_with(chars):
    return {
        "id": 1,
        "narration": "n",
        "image": {"setting": "s", "action": "a", "characters": chars},
    }


def test_scene_roundtrips_from_spec_yaml():
    scene = Scene.model_validate(yaml.safe_load(SPEC_SCENE))
    assert scene.id == 3
    assert [c.name for c in scene.image.characters] == ["Max", "Leo"]
    assert scene.image.characters[1].position == "right"
    assert scene.dialog[0].speaker == "Max"
    assert scene.image.seed is None


def test_more_than_three_characters_rejected():
    chars = [{"name": n, "position": p} for n, p in
             [("A", "left"), ("B", "center"), ("C", "right"), ("D", "left")]]
    with pytest.raises(ValidationError):
        Scene.model_validate(_scene_with(chars))


def test_duplicate_position_rejected():
    chars = [{"name": "A", "position": "left"}, {"name": "B", "position": "left"}]
    with pytest.raises(ValidationError):
        Scene.model_validate(_scene_with(chars))


def test_zero_characters_rejected():
    with pytest.raises(ValidationError):
        Scene.model_validate(_scene_with([]))


def test_book_config_defaults():
    cfg = BookConfig(title="T")
    assert cfg.language == "en"
    assert cfg.page_size == "square21"
    assert cfg.style == "picture-book"
    assert cfg.layout == "picture-book"
