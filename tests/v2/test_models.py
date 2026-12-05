import pytest
from pydantic import ValidationError


def test_description_only_spec():
    from bookcreator.core.models import BookSpec
    spec = BookSpec.model_validate({"characters": [{"id": "max", "name": "Max", "description": "Curly hair"}]})
    assert spec.characters[0].reference_photos == []
    assert spec.generation.images.candidates_per_illustration == 3
    assert spec.publication.content_pages == 12


@pytest.mark.parametrize("data", [
    {"misspelled": True},
    {"characters": [{"id": "max", "name": "Max"}, {"id": "max", "name": "Another"}]},
    {"characters": [{"id": "max", "name": "Max", "default_outfit": "missing"}]},
    {"characters": [{"id": "../escape", "name": "Max"}]},
    {"publication": {"content_pages": 0}},
    {"book": {"audience_age": [8, 4]}},
])
def test_reject_unknown_duplicate_and_bad_outfit(data):
    from bookcreator.core.models import BookSpec
    with pytest.raises(ValidationError):
        BookSpec.model_validate(data)


def fixture_plan():
    from bookcreator.core.models import BookSpec, Script, PublicationPlan
    spec = BookSpec.model_validate({"publication": {"content_pages": 1}, "characters": [{"id": "max", "name": "Max"}]})
    script = Script.model_validate({"beats": [{"id": "b1", "narration": "Hello"}]})
    plan = PublicationPlan.model_validate({"pages": [{"id": "p1", "panels": [{"id": "p1-a", "beat_ids": ["b1"], "illustration_id": "i1"}]}], "illustrations": [{"id": "i1", "action": "A forest"}]})
    return spec, script, plan


def test_plan_rejects_unknown_speaker_and_wrong_page_count():
    from bookcreator.core.models import Dialog, validate_plan
    spec, script, plan = fixture_plan()
    plan.pages[0].panels[0].dialog = [Dialog(speaker="ghost", text="Hello")]
    with pytest.raises(ValueError, match="speaker"):
        validate_plan(spec, script, plan)
    plan.pages[0].panels[0].dialog = []
    spec.publication.content_pages = 2
    with pytest.raises(ValueError, match="page"):
        validate_plan(spec, script, plan)


def test_establishing_scene_has_no_character_requirement():
    from bookcreator.core.models import validate_plan
    spec, script, plan = fixture_plan()
    validate_plan(spec, script, plan)
    assert plan.illustrations[0].characters == []


def test_spread_consumes_two_pages_and_bad_coordinates_fail():
    from bookcreator.core.models import Bubble, validate_plan
    spec, script, plan = fixture_plan()
    spec.publication.content_pages = 2
    plan.pages[0].template = "facing_pages"
    validate_plan(spec, script, plan)
    with pytest.raises(ValidationError):
        Bubble(id="bubble", x=0.9, width=0.4)
