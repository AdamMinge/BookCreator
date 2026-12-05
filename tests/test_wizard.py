import json
from contextlib import contextmanager
from pathlib import Path

import pytest
from PIL import Image

from bookcreator import settings as settings_mod
from bookcreator.backends.fake import FakeImageBackend
from bookcreator.project import BookProject
from bookcreator.wizard import WizardDeps, clean_path, run_wizard


class Scripted:
    """Stands in for the terminal: answers come from a list, in order."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.said: list[str] = []
        self.asked: list[str] = []

    def _next(self, question):
        self.asked.append(question)
        assert self.answers, f"unexpected question: {question!r}"
        a = self.answers.pop(0)
        if a is KeyboardInterrupt:
            raise KeyboardInterrupt
        return a

    def say(self, text): self.said.append(text)
    def text(self, question, default=""): return self._next(question)
    def choice(self, question, options):
        a = self._next(question)
        assert a in [v for v, _ in options], f"{a!r} is not an option for {question!r}: {options}"
        return a
    def confirm(self, question, default=True): return self._next(question)

    @contextmanager
    def busy(self, message):
        yield

    @contextmanager
    def progress(self, label):
        yield lambda *_: None

    @property
    def all_said(self): return "\n".join(self.said)


class FakeText:
    def __init__(self, replies=None, n=2):
        scene = lambda i: {"id": i, "narration": f"Narration {i}.", "dialog": [{"speaker": "Max", "text": "Hi"}],
                           "image": {"setting": "forest", "action": "walk",
                                     "characters": [{"name": "Max", "position": "center"}]}}
        self.replies = replies if replies is not None else [
            json.dumps({"title": "The Kitten", "beats": [f"b{i}" for i in range(1, n + 1)]}),
            json.dumps({"scenes": [scene(i) for i in range(1, n + 1)]})]

    def complete(self, system, user):
        return self.replies.pop(0) if self.replies else "garbage"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKCREATOR_CONFIG_DIR", str(tmp_path / "cfg"))
    opened: list[Path] = []
    deps = WizardDeps(
        books_dir=tmp_path / "books",
        make_image_backend=lambda: FakeImageBackend(),
        make_text_backend=lambda provider, model: FakeText(),
        available_providers=lambda: ["codex"],
        open_path=opened.append)
    deps.opened = opened
    return deps


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "kid.jpg"
    Image.new("RGB", (200, 200), (128, 128, 128)).save(p)  # no face in it
    return str(p)


NEW_BOOK = ["Kitten Tale", "en", "square21"]                      # title, language, page size


def child(photo, *, face_choice="continue"):
    return ["Max", photo, face_choice, "blond hair, brown eyes", "blue striped shirt", "1"]  # ...then preview pick


def test_full_flow_new_book_to_pdf(env, photo):
    ui = Scripted(NEW_BOOK + child(photo) + [False]      # add another child? no
                  + ["a boy finds a kitten", "2", "accept"]  # idea, pages, outline verdict
                  + [True]                                    # start drawing?
                  + ["ok"]                                    # review pictures
                  + ["quit"])                                 # final menu
    run_wizard(ui, env)
    book = env.books_dir / "kitten-tale"
    assert (book / "build" / "book.pdf").is_file()
    project = BookProject.open(book)
    assert project.load_character("Max").approved_preview == "previews/1.png"
    assert len(project.load_scenes()) == 2 and project.config.title == "The Kitten"
    assert settings_mod.load_settings().text_provider == "codex"
    assert book / "images" in env.opened and book / "build" / "book.pdf" in env.opened
    assert not ui.answers


def test_photo_without_face_can_be_retried(env, photo):
    ui = Scripted(NEW_BOOK + ["Max", photo, "retry", photo, "continue", "d", "o", "1", False]
                  + ["idea", "2", "accept", True, "ok", "quit"])
    run_wizard(ui, env)
    assert "face" in ui.all_said.lower()
    assert (env.books_dir / "kitten-tale" / "build" / "book.pdf").is_file()


def test_missing_photo_file_asks_again(env, photo):
    ui = Scripted(NEW_BOOK + ["Max", "/no/such/photo.jpg", photo, "continue", "d", "o", "1", False]
                  + ["idea", "2", "accept", True, "ok", "quit"])
    run_wizard(ui, env)
    assert "can't find" in ui.all_said.lower()


def test_dislike_previews_changes_description_and_redraws(env, photo):
    ui = Scripted(NEW_BOOK + ["Max", photo, "continue", "d1", "o1", "redo", "d2", "o2", "2", False]
                  + ["idea", "2", "accept", True, "ok", "quit"])
    run_wizard(ui, env)
    spec = BookProject.open(env.books_dir / "kitten-tale").load_character("Max")
    assert (spec.description, spec.outfit, spec.approved_preview) == ("d2", "o2", "previews/2.png")


def test_resume_existing_book_skips_finished_steps(env, photo):
    first = Scripted(NEW_BOOK + child(photo) + [False] + ["idea", "2", "accept", True, "ok", "quit"])
    run_wizard(first, env)
    again = Scripted(["kitten-tale"]      # pick existing book
                     + ["ok"]             # review pictures
                     + ["quit"])
    run_wizard(again, env)
    assert not again.answers
    assert "already" in again.all_said.lower() or "ready" in again.all_said.lower()


def test_redraw_some_pages(env, photo):
    ui = Scripted(NEW_BOOK + child(photo) + [False] + ["idea", "2", "accept", True]
                  + ["redraw", "abc", "9", "2", "ok", "quit"])
    run_wizard(ui, env)
    assert "abc" in ui.all_said and "9" in ui.all_said    # both bad answers were explained, not crashed on
    assert (env.books_dir / "kitten-tale" / "images" / "002.png").is_file()


def test_story_failure_offers_retry_then_can_quit(env, photo):
    env.make_text_backend = lambda p, m: FakeText(replies=[])      # always garbage
    ui = Scripted(NEW_BOOK + child(photo) + [False] + ["idea", "2"] + ["quit"])
    run_wizard(ui, env)
    assert "could not get a valid" in ui.all_said
    assert BookProject.open(env.books_dir / "kitten-tale").load_scenes() == []


def test_no_provider_available_explains_options(env, photo):
    env.available_providers = lambda: []
    ui = Scripted(NEW_BOOK + child(photo) + [False] + ["idea", "2"] + ["quit"])
    run_wizard(ui, env)
    text = ui.all_said.lower()
    assert "codex" in text and "openai" in text and "anthropic" in text


def test_ctrl_c_exits_cleanly_and_says_progress_is_saved(env, photo):
    ui = Scripted(NEW_BOOK + ["Max", KeyboardInterrupt])
    run_wizard(ui, env)           # must not raise
    assert "saved" in ui.all_said.lower()
    assert (env.books_dir / "kitten-tale" / "book.yaml").is_file()


def test_duplicate_title_gets_unique_folder(env, photo):
    BookProject.create(env.books_dir / "kitten-tale", title="old")
    ui = Scripted(["__new__"] + NEW_BOOK + ["Max", KeyboardInterrupt])
    run_wizard(ui, env)
    assert (env.books_dir / "kitten-tale-2" / "book.yaml").is_file()


@pytest.mark.parametrize("raw,expected", [
    ("'/home/a/my photo.jpg'", "/home/a/my photo.jpg"),
    ('"/home/a/p.jpg"', "/home/a/p.jpg"),
    (r"/home/a/my\ photo.jpg", "/home/a/my photo.jpg"),
    ("  /home/a/p.jpg \n", "/home/a/p.jpg"),
    ("file:///home/a/my%20photo.jpg", "/home/a/my photo.jpg"),
])
def test_clean_path_handles_drag_and_drop_forms(raw, expected):
    assert clean_path(raw) == Path(expected)


def test_clean_path_expands_home():
    assert clean_path("~/x.jpg") == Path.home() / "x.jpg"


def test_damaged_book_is_reported_not_a_traceback(env):
    broken = env.books_dir / "broken"
    broken.mkdir(parents=True)
    (broken / "book.yaml").write_text("title: [unclosed\n")
    ui = Scripted([])
    run_wizard(ui, env)  # must not raise
    assert "broken" in ui.all_said and "book.yaml" in ui.all_said
