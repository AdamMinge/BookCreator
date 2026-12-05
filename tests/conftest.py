import pytest
from PIL import Image

from bookcreator.project import BookProject
from bookcreator.schemas import CharacterSpec


@pytest.fixture
def project(tmp_path) -> BookProject:
    p = BookProject.create(tmp_path / "book", title="Test Book")
    for name, desc, outfit in [("Max", "blond bowl-cut hair, brown eyes", "blue striped shirt"),
                               ("Leo", "dark curly hair, dark eyes", "light blue shirt")]:
        p.save_character(CharacterSpec(name=name, description=desc, outfit=outfit))
        Image.new("RGB", (64, 64), "white").save(p.character_dir(name) / "face.png")
    return p
