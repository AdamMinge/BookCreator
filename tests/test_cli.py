import json
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from bookcreator import cli
from bookcreator.backends.fake import FakeImageBackend

runner = CliRunner()
OUTPUTS: list[str] = []


class FakeText:
    def __init__(self):
        self.replies = [
            json.dumps({"title": "The Kitten", "beats": ["b1", "b2"]}),
            json.dumps({"scenes": [
                {"id": i, "narration": f"Narration {i}.", "dialog": [],
                 "image": {"setting": "forest", "action": "walk",
                           "characters": [{"name": "Max", "position": "left"}, {"name": "Leo", "position": "right"}]}}
                for i in (1, 2)]})]

    def complete(self, system, user):
        return self.replies.pop(0)


@pytest.fixture(autouse=True)
def fakes(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "make_image_backend", lambda: FakeImageBackend())
    monkeypatch.setattr(cli, "make_text_backend", lambda provider=None, model=None: FakeText())


def run(*args):
    result = runner.invoke(cli.app, list(args))
    OUTPUTS.append(result.output)
    return result


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "kid.jpg"
    Image.new("RGB", (200, 200), "grey").save(p)
    return str(p)


def make_book(photo):
    assert run("init", "demo", "--title", "Demo").exit_code == 0
    for name in ("Max", "Leo"):
        r = run("--book", "books/demo", "character", "add", name, photo,
                "--description", "blond hair", "--outfit", "blue shirt")
        assert r.exit_code == 0, r.output


def test_init_creates_book():
    r = run("init", "demo", "--title", "Demo")
    assert r.exit_code == 0 and Path("books/demo/book.yaml").is_file()
    assert "character add" in r.output  # next-step hint


def test_status_shows_next_hint(photo):
    make_book(photo)
    r = run("--book", "books/demo", "status")
    assert r.exit_code == 0 and "bookcreator story" in r.output


def test_character_add_then_story_then_illustrate_then_build(photo):
    make_book(photo)
    assert run("--book", "books/demo", "story", "two boys find a kitten", "--pages", "2").exit_code == 0
    r = run("--book", "books/demo", "illustrate")
    assert r.exit_code == 0, r.output
    r = run("--book", "books/demo", "build")
    assert r.exit_code == 0, r.output
    assert Path("books/demo/build/book.pdf").is_file()


def test_illustrate_single_scene_only_touches_that_image(photo):
    make_book(photo)
    run("--book", "books/demo", "story", "idea", "--pages", "2")
    run("--book", "books/demo", "illustrate")
    first = Path("books/demo/images/001.png").read_bytes()
    second = Path("books/demo/images/002.png").read_bytes()
    assert run("--book", "books/demo", "illustrate", "--scene", "2", "--seed", "77").exit_code == 0
    assert Path("books/demo/images/001.png").read_bytes() == first
    assert Path("books/demo/images/002.png").read_bytes() != second


def test_errors_exit_1_without_traceback(photo):
    make_book(photo)
    run("--book", "books/demo", "story", "idea", "--pages", "2")
    scene = Path("books/demo/scenes/001.yaml")
    scene.write_text(scene.read_text().replace("name: Leo", "name: Zed"))
    r = run("--book", "books/demo", "illustrate")
    assert r.exit_code == 1
    assert "Traceback" not in r.output and "Zed" in r.output


def test_not_a_book_folder_is_a_clean_error():
    r = run("status")
    assert r.exit_code == 1 and "Traceback" not in r.output and "init" in r.output


def test_cli_output_has_no_studio_name():
    run("--help")
    assert all("ghibli" not in out.lower() for out in OUTPUTS)


def test_bare_command_in_non_interactive_shell_explains_instead_of_hanging():
    r = runner.invoke(cli.app, [])
    assert r.exit_code == 1
    assert "interactive terminal" in r.output and "--help" in r.output


def test_bare_command_starts_the_wizard_in_a_terminal(monkeypatch):
    called = {}
    monkeypatch.setattr(cli, "_is_interactive", lambda: True)
    monkeypatch.setattr(cli, "run_wizard", lambda ui, deps: called.update(deps=deps))
    r = runner.invoke(cli.app, [])
    assert r.exit_code == 0 and called["deps"].books_dir == Path("books")


def test_subcommands_still_work_without_starting_the_wizard(monkeypatch):
    monkeypatch.setattr(cli, "_is_interactive", lambda: True)
    monkeypatch.setattr(cli, "run_wizard", lambda ui, deps: pytest.fail("wizard must not start"))
    assert run("init", "demo", "--title", "Demo").exit_code == 0
