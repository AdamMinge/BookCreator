import pytest

from bookcreator.project import BookProject
from bookcreator.schemas import CharacterSpec


@pytest.fixture
def project(tmp_path) -> BookProject:
    p = BookProject.create(tmp_path / "book", title="Test Book")
    p.save_character(CharacterSpec(name="Max", description="blond bowl-cut hair, brown eyes", outfit="blue striped shirt"))
    p.save_character(CharacterSpec(name="Leo", description="dark curly hair, dark eyes", outfit="light blue shirt"))
    return p
