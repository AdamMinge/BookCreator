import re

from PIL import Image

from bookcreator.prompts import NEGATIVE_PROMPT, STYLE_SUFFIX, STYLE_TRIGGER, build_request, region_boxes
from bookcreator.schemas import CharacterSpec, Scene

SPECS = {
    "Max": CharacterSpec(name="Max", description="blond bowl-cut hair", outfit="blue striped shirt"),
    "Leo": CharacterSpec(name="Leo", description="dark curly hair", outfit="light blue shirt"),
}
FACES = {n: Image.new("RGB", (64, 64), "white") for n in SPECS}


def scene(seed=None):
    return Scene.model_validate({
        "id": 1, "narration": "n",
        "image": {"setting": "sunny garden", "action": "two boys sit on a bench",
                  "characters": [{"name": "Max", "position": "left"}, {"name": "Leo", "position": "right"}],
                  "seed": seed}})


def test_region_boxes_one_two_three():
    assert region_boxes(["center"], 1024, 768) == [(0, 0, 1024, 768)]
    assert region_boxes(["left", "right"], 1024, 768) == [(0, 0, 512, 768), (512, 0, 1024, 768)]
    assert region_boxes(["left", "center", "right"], 999, 768) == [
        (0, 0, 333, 768), (333, 0, 666, 768), (666, 0, 999, 768)]


def test_region_boxes_follow_input_order():
    boxes = region_boxes(["right", "left"], 1024, 768)
    assert boxes[0] == (512, 0, 1024, 768) and boxes[1] == (0, 0, 512, 768)


def test_prompt_contains_trigger_setting_outfit_and_suffix():
    req = build_request(scene(), SPECS, FACES, (1216, 832), seed=5)
    assert req.prompt.startswith(STYLE_TRIGGER)
    for part in ["sunny garden", "two boys sit on a bench", "blue striped shirt", "dark curly hair", STYLE_SUFFIX]:
        assert part in req.prompt
    assert req.negative_prompt == NEGATIVE_PROMPT
    assert [c.name for c in req.characters] == ["Max", "Leo"]
    assert (req.width, req.height) == (1216, 832)


def test_prompt_has_no_text_rendering_words():
    prompt = build_request(scene(), SPECS, FACES, (1216, 832), seed=5).prompt.lower()
    assert not re.search(r"\b(text|caption|speech bubble|subtitle)\b", prompt)


def test_scene_seed_overrides_default():
    assert build_request(scene(seed=42), SPECS, FACES, (64, 64), seed=5).seed == 42
    assert build_request(scene(), SPECS, FACES, (64, 64), seed=5).seed == 5
