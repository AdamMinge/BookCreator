import json

import pytest

from bookcreator.project import BookProject
from bookcreator.schemas import Scene
from bookcreator.story import StoryError, generate_story
from bookcreator.text.claude import ClaudeTextBackend


class FakeTextBackend:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def complete(self, system, user):
        self.requests.append((system, user))
        return self.replies.pop(0)


def outline(n=2, title="The Kitten"):
    return json.dumps({"title": title, "beats": [f"beat {i}" for i in range(1, n + 1)]})


def scenes(n=2, names=("Max", "Leo")):
    pos = ["left", "right"]
    return json.dumps({"scenes": [{
        "id": i, "narration": f"Narration {i}.",
        "dialog": [{"speaker": names[0], "text": "Hi!"}],
        "image": {"setting": "forest", "action": "walk",
                  "characters": [{"name": nm, "position": pos[k]} for k, nm in enumerate(names)]}}
        for i in range(1, n + 1)]})


def test_valid_story_saves_scenes_and_title(project):
    backend = FakeTextBackend([outline(), scenes()])
    result = generate_story(project, "two boys find a kitten", backend, pages=2)
    assert [s.id for s in result] == [1, 2]
    assert project.load_scenes() == result
    assert project.config.title == "The Kitten"


def test_fenced_json_accepted(project):
    backend = FakeTextBackend(["Here you go:\n```json\n" + outline() + "\n```", "```json\n" + scenes() + "\n```"])
    assert len(generate_story(project, "idea", backend, pages=2)) == 2


def test_malformed_reply_retries_then_succeeds(project):
    backend = FakeTextBackend(["this is not json", outline(), scenes()])
    assert len(generate_story(project, "idea", backend, pages=2)) == 2
    assert "not valid JSON" in backend.requests[1][1] or "JSON" in backend.requests[1][1]


def test_always_malformed_raises_story_error_and_saves_nothing(project):
    backend = FakeTextBackend(["nope"] * 3)
    with pytest.raises(StoryError):
        generate_story(project, "idea", backend, pages=2)
    assert project.load_scenes() == []
    assert project.config.title == "Test Book"


def test_wrong_scene_count_is_retried(project):
    backend = FakeTextBackend([outline(2), scenes(1), scenes(2)])
    assert len(generate_story(project, "idea", backend, pages=2)) == 2


def test_unknown_character_in_reply_is_rejected_and_retried(project):
    backend = FakeTextBackend([outline(), scenes(2, ("Max", "Zed")), scenes(2)])
    result = generate_story(project, "idea", backend, pages=2)
    assert {c.name for s in result for c in s.image.characters} == {"Max", "Leo"}
    assert "Zed" in backend.requests[2][1]


def test_existing_scenes_not_overwritten_without_force(project):
    first = generate_story(project, "idea", FakeTextBackend([outline(), scenes()]), pages=2)
    backend = FakeTextBackend([])
    with pytest.raises(StoryError, match="--force"):
        generate_story(project, "idea", backend, pages=2)
    assert project.load_scenes() == first and backend.requests == []


def test_force_replaces_scenes(project):
    generate_story(project, "idea", FakeTextBackend([outline(3), scenes(3)]), pages=3)
    generate_story(project, "idea", FakeTextBackend([outline(2), scenes(2)]), pages=2, force=True)
    assert [s.id for s in project.load_scenes()] == [1, 2]


def test_no_characters_is_an_error(tmp_path):
    p = BookProject.create(tmp_path / "x", title="t")
    with pytest.raises(StoryError, match="character"):
        generate_story(p, "idea", FakeTextBackend([]), pages=2)


def test_prompt_contains_no_photo_paths(project):
    backend = FakeTextBackend([outline(), scenes()])
    generate_story(project, "idea", backend, pages=2)
    for system, user in backend.requests:
        for bad in ("photos/", ".png", ".jpg", "face"):
            assert bad not in system + user
        assert "blue striped shirt" in user  # descriptions are sent, files never


def test_claude_backend_missing_key_message(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        ClaudeTextBackend()


def test_prompt_keeps_image_fields_in_english_and_narration_free_of_looks(project):
    project.save_config(project.config.model_copy(update={"language": "pl"}))
    backend = FakeTextBackend([outline(), scenes()])
    generate_story(project, "idea", backend, pages=2)
    scene_request = backend.requests[1][1].lower()
    assert "english" in scene_request and "image.setting" in scene_request   # picture prompts must stay English
    assert "pl" in backend.requests[0][1]                                    # story text follows the book language
    joined = " ".join(s + u for s, u in backend.requests).lower()
    assert "do not describe" in joined                                       # no hair/clothes in the narration
