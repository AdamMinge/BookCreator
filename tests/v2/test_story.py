import json

import pytest

from bookcreator.core.models import BookSpec, PublicationPlan, Script
from bookcreator.core.store import Project


class Replies:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.prompts = []

    def complete(self, system, prompt):
        self.prompts.append(prompt)
        value = next(self.replies)
        return value if isinstance(value, str) else json.dumps(value)


def document(comic=False):
    count = 2 if comic else 1
    return {"script": {"beats": [{"id": "b1", "narration": "Zażółć gęślą jaźń", "action": "walking"}]},
            "plan": {"pages": [{"id": "p1", "template": "comic_2" if comic else "image_above_text",
                "panels": [{"id": f"panel{k}", "beat_ids": ["b1"], "illustration_id": f"image{k}",
                            "narration": "Hello"} for k in range(count)]}],
                "illustrations": [{"id": f"image{k}", "action": "walking"} for k in range(count)]}}


@pytest.mark.parametrize("comic", [False, True])
def test_generate_validated_picture_book_and_comic(comic):
    from bookcreator.core.story import generate_story
    spec = BookSpec.model_validate({"story": {"premise": "A walk"}, "publication": {"content_pages": 1, "format": "comic" if comic else "picture_book"}})
    backend = Replies([{"title": "Suggestion", "beats": ["A walk"]}, document(comic)])
    outline, script, plan = generate_story(spec, backend)
    assert script.beats[0].narration == "Zażółć gęślą jaźń"
    assert len(plan.pages) == 1
    assert any(i.kind == "cover" for i in plan.illustrations)
    assert spec.book.title == "Untitled book"


def test_retry_malformed_json_then_validate_unknown_speaker():
    from bookcreator.core.story import generate_story, StoryError
    spec = BookSpec.model_validate({"story": {"premise": "A walk"}, "publication": {"content_pages": 1}})
    bad = document()
    bad["script"]["beats"][0]["dialog"] = [{"speaker": "ghost", "text": "boo"}]
    backend = Replies(["not JSON", {"title": "Walk", "beats": ["walk"]}, bad, bad, bad])
    with pytest.raises(StoryError, match="speaker"):
        generate_story(spec, backend)
    assert "rejected" in backend.prompts[1]


def test_text_edit_retains_images_but_action_edit_invalidates(tmp_path):
    from bookcreator.core.story import save_story, approve_story, story_approved
    spec = BookSpec.model_validate({"publication": {"content_pages": 1}})
    p = Project.create(tmp_path / "book", spec)
    raw = document()
    script, plan = Script.model_validate(raw["script"]), PublicationPlan.model_validate(raw["plan"])
    save_story(p, {}, script, plan)
    approve_story(p)
    assert story_approved(p)
    before = p.current_fingerprint("image0")
    plan.pages[0].panels[0].narration = "A spelling correction"
    save_story(p, {}, script, plan)
    assert p.current_fingerprint("image0") == before
    assert not story_approved(p)
    plan.illustrations[0].action = "jumping"
    save_story(p, {}, script, plan)
    assert p.current_fingerprint("image0") != before
    p.close()


def test_invalid_new_story_does_not_replace_previous_revision(tmp_path):
    from bookcreator.core.story import save_story
    p = Project.create(tmp_path / "book", BookSpec.model_validate({"publication": {"content_pages": 1}}))
    raw = document()
    script, plan = Script.model_validate(raw["script"]), PublicationPlan.model_validate(raw["plan"])
    save_story(p, {}, script, plan)
    old = dict(p.manifest.revisions)
    plan.pages = []
    with pytest.raises(ValueError):
        save_story(p, {}, script, plan)
    assert p.manifest.revisions == old
    p.close()
