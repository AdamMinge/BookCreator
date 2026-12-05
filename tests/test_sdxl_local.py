import subprocess
import sys

import pytest
from PIL import Image

from bookcreator.backends.base import CharacterRef, GenerationRequest
from bookcreator.prompts import NEGATIVE_PROMPT


def test_import_without_torch_is_lazy():
    code = ("import sys\n"
            "from bookcreator.backends.sdxl_local import SdxlLocalBackend\n"
            "SdxlLocalBackend()\n"
            "assert 'torch' not in sys.modules, 'torch imported eagerly'\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.gpu
def test_generates_one_then_two_character_images():
    from bookcreator.backends.sdxl_local import SdxlLocalBackend

    backend = SdxlLocalBackend()
    face = Image.open("tests/data/face.png").convert("RGB")
    face2 = Image.open("tests/data/face_offcenter.png").convert("RGB")
    one = GenerationRequest(
        prompt="studghib, a small boy in a sunny meadow, simple flat colors, soft shapes",
        negative_prompt=NEGATIVE_PROMPT,
        characters=[CharacterRef("Max", face, "center", "blond hair")], width=1024, height=768, seed=1)
    two = GenerationRequest(
        prompt="studghib, two small boys on a bench, simple flat colors, soft shapes",
        negative_prompt=NEGATIVE_PROMPT,
        characters=[CharacterRef("Max", face, "left", "blond hair"), CharacterRef("Leo", face2, "right", "dark curls")],
        width=1024, height=768, seed=2)
    for req in (one, two):
        img = backend.generate(req)
        assert img.size == (req.width, req.height)
