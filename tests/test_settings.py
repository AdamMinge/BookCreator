import os
import shutil

import keyring
import keyring.backend
import keyring.backends.fail
import keyring.errors
import pytest
import yaml

from bookcreator.core.models import Character, GenerationSettings
from bookcreator.core.store import LOCK_FILE, BookError, BookStore
from bookcreator.presets.loader import list_styles, save_user_style
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, load_prefs, new_book_spec, save_prefs
from bookcreator.settings.secrets import SECRET_ENV, SecretInfo, Secrets, SecretStoreUnavailable
from bookcreator.text.base import TextError

SECRET = "sk-secret-1234"


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.items[(service, username)]
        except KeyError:
            raise keyring.errors.PasswordDeleteError("not found") from None


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in SECRET_ENV.values():
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def memory_keyring():
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture
def no_keyring():
    previous = keyring.get_keyring()
    keyring.set_keyring(keyring.backends.fail.Keyring())
    yield
    keyring.set_keyring(previous)


def all_text(directory) -> str:
    return "".join(
        p.read_bytes().decode("utf-8", "replace") for p in directory.rglob("*") if p.is_file()
    )


# ------------------------------------------------------------------------ prefs


def test_prefs_roundtrip_and_no_secrets_in_file(tmp_path, memory_keyring):
    config = tmp_path / "config"
    assert load_prefs(config).design_versions == 3  # nothing on disk yet: defaults
    prefs = load_prefs(config).model_copy(update={"illustration_versions": 5, "pilot_count": 2})
    save_prefs(config, prefs)
    assert load_prefs(config) == prefs

    secrets = Secrets()
    info = secrets.set("openai_api_key", SECRET, persist=True)
    assert info == SecretInfo(source="keyring", hint=SECRET[-4:])
    assert memory_keyring.items[("bookcreator", "openai_api_key")] == SECRET
    assert (config / "prefs.yaml").is_file()
    assert SECRET not in all_text(config)
    assert SECRET not in repr(info) and SECRET not in repr(secrets)


def test_prefs_defaults_and_validation(tmp_path):
    prefs = Preferences()
    assert prefs.image_provider == "openai"
    assert prefs.default_style == "anime-film"
    assert prefs.books_dir.endswith(os.path.join("Documents", "BookCreator"))
    with pytest.raises(ValueError):
        Preferences(design_versions=0)
    # a damaged file does not stop the app: defaults come back and the file is kept aside
    config = tmp_path / "config"
    config.mkdir()
    (config / "prefs.yaml").write_text("design_versions: [oops\n")
    assert load_prefs(config) == Preferences()
    assert (config / "prefs.yaml.corrupt").exists()


# ---------------------------------------------------------------------- secrets


def test_env_wins_and_is_labeled(monkeypatch, memory_keyring):
    secrets = Secrets()
    secrets.set("openai_api_key", "sk-from-keyring-0000", persist=True)
    assert secrets.info("openai_api_key").source == "keyring"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env-ABCD")
    info = secrets.info("openai_api_key")
    assert info == SecretInfo(source="env", hint="ABCD")
    assert secrets.get("openai_api_key") == "sk-from-env-ABCD"
    monkeypatch.delenv("OPENAI_API_KEY")
    assert secrets.get("openai_api_key") == "sk-from-keyring-0000"


def test_keyring_beats_session(memory_keyring):
    secrets = Secrets()
    secrets.set("anthropic_api_key", "session-key-aaaa", persist=False)
    assert secrets.info("anthropic_api_key").source == "session"
    memory_keyring.items[("bookcreator", "anthropic_api_key")] = "stored-key-bbbb"
    assert secrets.info("anthropic_api_key") == SecretInfo(source="keyring", hint="bbbb")


def test_no_keyring_offers_session(tmp_path, no_keyring, monkeypatch):
    monkeypatch.chdir(tmp_path)
    secrets = Secrets()
    assert secrets.keyring_available() is False
    with pytest.raises(SecretStoreUnavailable) as excinfo:
        secrets.set("openai_api_key", SECRET, persist=True)
    assert SECRET not in str(excinfo.value)
    assert secrets.get("openai_api_key") is None

    info = secrets.set("openai_api_key", SECRET, persist=False)
    assert info == SecretInfo(source="session", hint=SECRET[-4:])
    assert secrets.get("openai_api_key") == SECRET
    assert list(tmp_path.iterdir()) == []  # nothing written to disk

    secrets.delete("openai_api_key")
    assert secrets.get("openai_api_key") is None
    assert secrets.info("openai_api_key") is None


def test_keyring_errors_do_not_leak_the_key(memory_keyring, monkeypatch):
    def boom(*args):
        raise keyring.errors.KeyringError(f"cannot store {args[-1]}")

    monkeypatch.setattr(memory_keyring, "set_password", boom)
    with pytest.raises(SecretStoreUnavailable) as excinfo:
        Secrets().set("openai_api_key", SECRET, persist=True)
    assert SECRET not in str(excinfo.value)
    assert SECRET not in repr(excinfo.value)

    monkeypatch.setattr(memory_keyring, "get_password", boom)
    assert Secrets().get("openai_api_key") is None  # a broken keyring reads as "not set"


def test_delete_removes_stored_key_and_unknown_names_fail(memory_keyring):
    secrets = Secrets()
    secrets.set("openai_api_key", SECRET, persist=True)
    secrets.delete("openai_api_key")
    secrets.delete("openai_api_key")  # deleting twice is fine
    assert secrets.get("openai_api_key") is None
    assert memory_keyring.items == {}
    with pytest.raises(ValueError):
        secrets.get("nope")
    with pytest.raises(ValueError):
        secrets.set("openai_api_key", "  ", persist=False)


def test_short_keys_are_not_echoed_as_hints(memory_keyring):
    info = Secrets().set("openai_api_key", "abcd", persist=False)
    assert info.hint == ""


# ------------------------------------------------------------------- new books


def test_new_book_snapshots_presets(tmp_path):
    user = tmp_path / "user"
    style = next(s for s in list_styles(user) if s.id == "anime-film")
    save_user_style(user, style.model_copy(update={"prompt": "original prompt"}))
    prefs = Preferences(books_dir=str(tmp_path), cache_dir=str(tmp_path))
    spec = new_book_spec(prefs, "My First Book!", "square-picture-book", "anime-film", user)
    assert spec.id == "my-first-book"
    assert spec.style.prompt == "original prompt"
    assert spec.format.id == "square-picture-book"
    assert spec.page_size == spec.format.default_page_size
    assert spec.content_pages == prefs.default_content_pages

    save_user_style(user, style.model_copy(update={"prompt": "changed later"}))
    assert spec.style.prompt == "original prompt"
    assert new_book_spec(prefs, "Other", "square-picture-book", "anime-film", user).style.prompt == (
        "changed later"
    )


def test_new_book_overrides_and_errors(tmp_path):
    prefs = Preferences(text_provider="anthropic", image_provider="local", local_engine="sdxl")
    user = tmp_path / "user"
    spec = new_book_spec(
        prefs,
        "Titel",
        "a4-picture-book",
        "storybook",
        user,
        language="de",
        id="titel-1",
        characters=[Character(id="max", name="Max")],
        generation={"illustration_versions": 2},
    )
    assert (spec.language, spec.id, spec.characters[0].id) == ("de", "titel-1", "max")
    assert spec.generation.illustration_versions == 2
    assert spec.generation.image_provider == "local"
    assert spec.generation.local_engine == "sdxl"
    assert spec.generation.text_provider == "anthropic"
    with pytest.raises(BookError):
        new_book_spec(prefs, "T", "no-such-format", "storybook", user)
    with pytest.raises(BookError):
        new_book_spec(prefs, "T", "a4-picture-book", "no-such-style", user)
    with pytest.raises(BookError):
        new_book_spec(prefs, "T", "a4-picture-book", "storybook", user, page_size="B99")
    assert new_book_spec(prefs, "!!!", "a4-picture-book", "storybook", user).id == "book"


def test_global_change_does_not_change_existing_book(tmp_path):
    user = tmp_path / "user"
    prefs = Preferences(illustration_versions=3)
    spec = new_book_spec(prefs, "Book", "square-picture-book", "anime-film", user)
    with BookStore.create(tmp_path / "book", spec) as store:
        prefs = prefs.model_copy(update={"illustration_versions": 7, "openai_quality": "high"})
        save_prefs(tmp_path / "config", prefs)
        store.reload()
        assert store.spec.generation.illustration_versions == 3
        assert store.spec.generation.openai_quality == "medium"
    with BookStore.open(tmp_path / "book") as again:
        assert again.spec.generation == GenerationSettings.model_validate(
            spec.generation.model_dump()
        )


# ---------------------------------------------------------------------- library


@pytest.fixture
def make_book(tmp_path):
    def make(name: str, title: str):
        spec = new_book_spec(Preferences(), title, "square-picture-book", "anime-film", tmp_path)
        BookStore.create(tmp_path / name, spec).close()
        return tmp_path / name

    return make


def test_library_missing_and_relocate(tmp_path, make_book):
    library = Library(tmp_path / "config")
    assert library.entries() == []
    book = make_book("book", "Fox Tale")
    library.add(book)
    library.add(book)  # adding twice does not duplicate
    [entry] = library.entries()
    assert entry.title == "Fox Tale"
    assert entry.format_name == "Square picture book"
    assert entry.missing is False
    assert entry.progress_label == "Add your characters"
    assert entry.cover is None
    assert entry.content_pages == 12
    assert entry.path == book

    moved = tmp_path / "moved"
    shutil.move(book, moved)
    [entry] = library.entries()
    assert entry.missing is True
    assert entry.title == "book"  # nothing to read; falls back to the folder name
    assert entry.content_pages is None

    library.relocate(book, moved)
    [entry] = library.entries()
    assert entry.missing is False
    assert entry.title == "Fox Tale"
    assert entry.path == moved
    # persisted across instances
    assert [e.title for e in Library(tmp_path / "config").entries()] == ["Fox Tale"]

    library.remove(moved)
    assert library.entries() == []
    assert moved.exists()  # the book itself is never deleted


def test_library_peek_takes_no_lock_and_writes_nothing(tmp_path, make_book):
    book = make_book("book", "Quiet")
    (book / LOCK_FILE).unlink()
    library = Library(tmp_path / "config")
    library.add(book)
    before = sorted(p.relative_to(book) for p in book.rglob("*"))
    with BookStore.open(book) as open_store:  # holds the lock in this very process
        assert open_store.read_only is False
        [entry] = library.entries()
        assert entry.title == "Quiet"
        assert open_store.read_only is False
    (book / LOCK_FILE).unlink()
    library.entries()
    assert sorted(p.relative_to(book) for p in book.rglob("*")) == before
    assert not (book / LOCK_FILE).exists()


def test_library_unreadable_book_does_not_crash(tmp_path, make_book):
    good = make_book("good", "Good")
    bad = make_book("bad", "Bad")
    (bad / "book.yaml").write_text("not: a book\n")
    broken_state = make_book("broken-state", "Broken State")
    (broken_state / "state.json").write_text("{nope")
    library = Library(tmp_path / "config")
    for path in (good, bad, broken_state):
        library.add(path)
    entries = {e.path.name: e for e in library.entries()}
    assert entries["good"].title == "Good"
    for name in ("bad", "broken-state"):
        assert entries[name].missing is False
        assert entries[name].progress_label.startswith("Cannot read")
        assert entries[name].title == name


def test_library_normalizes_paths(tmp_path, make_book):
    library = Library(tmp_path / "config")
    book = make_book("book", "Fox Tale")
    (tmp_path / "elsewhere").mkdir()
    library.add(book)
    library.add(tmp_path / "elsewhere" / ".." / "book")  # the same folder, spelled differently
    assert [e.path for e in library.entries()] == [book.resolve()]
    library.remove(tmp_path / "elsewhere" / ".." / "book")
    assert library.entries() == []
    # an index written with an unnormalized spelling still matches
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "library.yaml").write_text(
        yaml.safe_dump({"books": [str(tmp_path / "elsewhere" / ".." / "book")]})
    )
    library.add(book)
    assert [e.path for e in library.entries()] == [book.resolve()]
    moved = make_book("moved", "Fox Tale")
    library.relocate(tmp_path / "elsewhere" / ".." / "book", tmp_path / "elsewhere" / ".." / "moved")
    assert [e.path for e in library.entries()] == [moved.resolve()]
    assert library.paths() == [moved.resolve()]


def test_library_unreadable_label_is_one_short_line(tmp_path, make_book):
    bad = make_book("bad", "Bad")
    (bad / "book.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "id": "BAD ID", "title": 5, "page_size": 7})
    )
    library = Library(tmp_path / "config")
    library.add(bad)
    [entry] = library.entries()
    assert entry.progress_label.startswith("Cannot read this book")
    assert "\n" not in entry.progress_label
    assert len(entry.progress_label) <= 120


def test_library_add_rejects_non_books_and_survives_a_damaged_index(tmp_path, make_book):
    library = Library(tmp_path / "config")
    (tmp_path / "plain").mkdir()
    with pytest.raises(BookError):
        library.add(tmp_path / "plain")
    with pytest.raises(BookError):
        library.relocate(tmp_path / "a", tmp_path / "plain")
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "library.yaml").write_text("books: [oops\n")
    assert library.entries() == []
    library.add(make_book("book", "Fine"))
    assert [e.title for e in library.entries()] == ["Fine"]
    assert yaml.safe_load((tmp_path / "config" / "library.yaml").read_text())["books"]


def test_library_shows_the_chosen_cover(tmp_path, make_book):
    from PIL import Image

    from bookcreator.core.models import (
        Illustration,
        Page,
        PagePlan,
        Panel,
        Target,
    )

    book = make_book("book", "Covered")
    with BookStore.open(book) as store:
        plan = PagePlan(
            pages=[Page(id="p1", template="full_page_caption", panels=[
                Panel(id="pn1", beat_ids=[], illustration_id="cover")])],
            illustrations=[Illustration(id="cover", kind="cover", description="d", aspect_ratio=1)],
        )
        store.save_revision("plan", plan)
        staged = tmp_path / "staged.png"
        Image.new("RGB", (4, 4), "red").save(staged)
        candidate = store.add_candidate(Target(kind="illustration", id="cover"), staged, {})
        store.select("illustration/cover", candidate.id)
    library = Library(tmp_path / "config")
    library.add(book)
    [entry] = library.entries()
    assert entry.cover == candidate.path
    assert (book / entry.cover).is_file()


# ---------------------------------------------------------------------- context


def test_default_context_reads_but_does_not_write(tmp_path):
    from bookcreator.context import AppContext, default_context
    from bookcreator.images.base import GenerationError
    from bookcreator.images.openai import OpenAIImageProvider

    config = tmp_path / "config"
    ctx = default_context(config)
    assert isinstance(ctx, AppContext)
    assert ctx.prefs == load_prefs(config)
    assert ctx.presets_dir == config / "presets"
    assert ctx.open_books == {}
    assert not config.exists()
    spec = new_book_spec(
        ctx.prefs, "T", "square-picture-book", "anime-film", ctx.presets_dir,
        generation={"text_provider": "anthropic"},
    )

    class NoKeys:
        def get(self, name):
            return None

    with pytest.raises(TextError, match="Anthropic"):
        ctx.text_factory(spec, NoKeys())  # the real factory: no key, so it says so

    class Keys:
        def get(self, name):
            return "sk-test-key-123456" if name == "openai_api_key" else None

    with pytest.raises(GenerationError, match="OpenAI API key") as info:
        ctx.image_factory(spec, NoKeys())
    assert info.value.kind == "auth"
    provider = ctx.image_factory(spec, Keys())
    assert isinstance(provider, OpenAIImageProvider)
    assert (provider.model, provider.quality) == (spec.generation.openai_model, spec.generation.openai_quality)
    assert "sk-test" not in repr(provider)
    local = spec.model_copy(deep=True)
    local.generation.image_provider = "local"
    ctx.prefs = ctx.prefs.model_copy(update={"cache_dir": str(tmp_path / "cache")})  # no model there
    with pytest.raises(GenerationError, match="local image engine is not ready") as info:
        ctx.image_factory(local, Keys())  # never OpenAI for a local book
    assert info.value.kind == "invalid"
    assert default_context(config).open_books is not ctx.open_books


def test_new_books_write_their_stories_with_the_local_story_model(tmp_path, monkeypatch):
    class Keys:
        def __init__(self, **keys):
            self.keys = keys

        def get(self, name):
            return self.keys.get(name)

    monkeypatch.setattr("shutil.which", lambda name: "/bin/codex")
    args = ("T", "square-picture-book", "anime-film", tmp_path)

    def provider(secrets, prefs=None):
        return new_book_spec(prefs or Preferences(), *args, secrets=secrets).generation.text_provider

    assert Preferences().text_provider == "local"
    # keys or a Codex CLI no longer pick a paid provider for a new book
    assert provider(Keys(openai_api_key="k", anthropic_api_key="k")) == "local"
    assert provider(Keys()) == "local"
    assert provider(Keys(), Preferences(text_provider=None)) == "local"  # an old prefs file's null
    # an old preference for another provider is kept until those providers are removed
    assert provider(Keys(openai_api_key="k"), Preferences(text_provider="ollama")) == "ollama"


def test_the_story_model_pref_defaults_to_the_recommended_model_and_old_files_load(tmp_path):
    assert Preferences().story_model == "qwen3.5:9b"
    assert Preferences(story_model="no-such-model").story_model == "qwen3.5:9b"
    assert Preferences(story_model="checker").story_model == "qwen3.5:9b"  # not a story model
    config = tmp_path / "config"
    config.mkdir()
    (config / "prefs.yaml").write_text("text_provider: anthropic\ntext_model: null\n", encoding="utf-8")
    old = load_prefs(config)
    assert (old.text_provider, old.story_model) == ("anthropic", "qwen3.5:9b")
    save_prefs(config, old.model_copy(update={"story_model": "qwen3.5:9b"}))
    assert load_prefs(config).story_model == "qwen3.5:9b"


def test_check_pictures_pref_defaults_true_and_round_trips(tmp_path):
    assert Preferences().check_pictures is True
    config = tmp_path / "config"
    save_prefs(config, Preferences(check_pictures=False))
    assert load_prefs(config).check_pictures is False
    save_prefs(config, load_prefs(config).model_copy(update={"check_pictures": True}))
    assert load_prefs(config).check_pictures is True
