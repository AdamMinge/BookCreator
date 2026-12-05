import os
from pathlib import Path

import pytest
from pypdf import PdfReader

from bookcreator.characters import add_character
from bookcreator.illustrate import illustrate
from bookcreator.layout.pages import PAGE_SIZES, image_size_for
from bookcreator.layout.picture_book import build_pdf
from bookcreator.project import BookProject
from bookcreator.schemas import Scene

PHOTOS = Path(os.environ.get("BOOKCREATOR_TEST_PHOTOS", Path(__file__).parent / "data"))


def _scene(i, narration, action, chars):
    pos = ["left", "right"]
    return Scene.model_validate({"id": i, "narration": narration, "image": {
        "setting": "sunny garden, soft light", "action": action,
        "characters": [{"name": n, "position": pos[k] if len(chars) == 2 else "center"} for k, n in enumerate(chars)]}})


@pytest.mark.gpu
@pytest.mark.skipif(not (PHOTOS / "face.png").exists() or not (PHOTOS / "face_offcenter.png").exists(),
                    reason="set BOOKCREATOR_TEST_PHOTOS to a folder with face.png and face_offcenter.png")
def test_two_character_book_end_to_end(tmp_path):
    from bookcreator.backends.sdxl_local import SdxlLocalBackend

    project = BookProject.create(tmp_path / "book", title="Max and Leo")
    add_character(project, "Max", [PHOTOS / "face.png"], "blond bowl-cut hair, brown eyes", "blue striped shirt", backend=None)
    add_character(project, "Leo", [PHOTOS / "face_offcenter.png"], "dark curly hair, dark eyes", "light blue shirt", backend=None)
    project.save_scene(_scene(1, "Max waved hello.", "a boy waves happily", ["Max"]))
    project.save_scene(_scene(2, "Max and Leo sat on a bench.", "two boys sit side by side on a wooden bench", ["Max", "Leo"]))
    project.save_scene(_scene(3, "Leo looked at the stars.", "a boy looks up at the night sky", ["Leo"]))

    size = image_size_for(PAGE_SIZES[project.config.page_size])
    assert illustrate(project, SdxlLocalBackend(), size=size) == [1, 2, 3]
    for i in (1, 2, 3):
        assert project.image_path(i).is_file()
    pdf = build_pdf(project)
    assert len(PdfReader(pdf).pages) == 4
    print(f"\nreview by eye: {project.root}  (copy before pytest cleans tmp)")
