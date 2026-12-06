"""What a picture asks of the image engine: roles per provider, and the reference budget."""

from pathlib import Path

import pytest

from bookcreator.core.models import CastMember, Illustration
from bookcreator.images import prompts
from bookcreator.images.base import Capabilities, GenerationError, ImageRequest, Reference
from bookcreator.images.budget import reference_budget
from bookcreator.images.fake import FakeImageProvider
from bookcreator.images.local import LOCAL_ROLES, local_capabilities
from bookcreator.images.openai import OpenAIImageProvider


def picture(*characters: str) -> Illustration:
    return Illustration(
        id="ill",
        description="A scene",
        cast=[CastMember(character_id=c, outfit="everyday") for c in characters],
        aspect_ratio=1.0,
    )


def test_budget_counts_roles_per_provider():
    two = picture("max", "rosa")
    assert reference_budget(OpenAIImageProvider.capabilities, two) == (6, 16)
    assert reference_budget(local_capabilities("", 512), two) == (4, 6)
    assert reference_budget(local_capabilities("", 768), two) == (4, 4)


def test_budget_counts_a_character_once_however_often_it_appears():
    twice = picture("max", "max", "rosa")
    assert reference_budget(OpenAIImageProvider.capabilities, twice) == (6, 16)
    assert reference_budget(OpenAIImageProvider.capabilities, picture()) == (0, 16)


def test_providers_own_their_roles():
    openai, local = OpenAIImageProvider.capabilities, local_capabilities("")
    assert openai.scene_roles == {"character": ("face", "body", "three_quarter"), "item": ("canonical",)}
    assert openai.light_roles == ("body",)
    assert local.scene_roles == {"character": LOCAL_ROLES, "item": ("canonical",)}
    assert local.light_roles == ("canonical",)


def test_a_provider_that_says_nothing_gets_openai_roles():
    plain = Capabilities(16, {"human"}, None, True)
    assert plain.scene_roles == OpenAIImageProvider.capabilities.scene_roles
    assert plain.light_roles == OpenAIImageProvider.capabilities.light_roles
    assert FakeImageProvider.capabilities.scene_roles["character"] == ("face", "body", "three_quarter")
    other = Capabilities(16, {"human"}, None, True)
    other.scene_roles["character"] = ("face",)
    assert Capabilities(16, {"human"}, None, True).scene_roles["character"] != ("face",)  # not shared


def test_scene_request_has_no_provider_branch():
    source = Path(prompts.__file__).read_text()
    assert "images.local" not in source and "LOCAL_ROLES" not in source
    assert "OPENAI_ROLES" not in source


def test_the_refusal_names_the_count_and_the_way_out(tmp_path):
    caps = Capabilities(2, {"human"}, None, True)
    ref = tmp_path / "r.png"
    ref.write_bytes(b"x")
    refs = [Reference(str(ref), "0" * 64, "max", "face")] * 3
    with pytest.raises(GenerationError) as info:
        caps.check(ImageRequest("scene", "x", "", refs, 512, 512), ["human"])
    assert info.value.kind == "invalid"
    assert info.value.message == (
        "This picture needs 3 reference images but the image engine takes at most 2. "
        "Take a character, place or thing out of this picture, or use one image per character for it."
    )
