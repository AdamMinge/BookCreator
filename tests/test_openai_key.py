"""The author's OpenAI key: in the system keyring (or memory), and never shown again."""

import logging

import pytest
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, use_fake_providers
from bookcreator.settings.library import Library
from bookcreator.settings.openai_key import KeyStoreError, OpenAIKey
from bookcreator.settings.prefs import Preferences

KEY = "sk-proj-abcdefghij1234"
ENTRY = ("bookcreator", "openai_api_key")


def test_a_key_is_kept_in_the_keyring_and_found_by_the_next_start(system_keyring):
    store = OpenAIKey()
    assert store.get() is None
    assert store.status() == {"saved": False, "where": None, "hint": ""}
    store.set(f"  {KEY}\n")  # as pasted
    assert system_keyring.kept == {ENTRY: KEY}
    again = OpenAIKey()
    assert again.get() == KEY
    assert again.status() == {"saved": True, "where": "keyring", "hint": "1234"}


def test_without_a_working_keyring_the_key_lasts_until_the_app_closes(system_keyring, caplog):
    system_keyring.refuses = True
    store = OpenAIKey()
    with caplog.at_level(logging.DEBUG):
        store.set(KEY)
    assert store.get() == KEY
    assert store.status() == {"saved": True, "where": "session", "hint": "1234"}
    assert OpenAIKey().get() is None
    assert KEY not in caplog.text


def test_a_new_key_wins_over_the_old_one_the_keyring_would_not_replace(system_keyring):
    OpenAIKey().set("sk-old-old-old-0000")
    store = OpenAIKey()
    system_keyring.refuses = True
    store.set(KEY)
    system_keyring.refuses = False
    assert store.get() == KEY


def test_delete_forgets_the_key_everywhere(system_keyring):
    store = OpenAIKey()
    store.set(KEY)
    store.delete()
    assert store.get() is None and system_keyring.kept == {}
    store.delete()  # nothing there: nothing to do


def test_a_key_the_keyring_will_not_delete_is_not_reported_as_removed(system_keyring):
    store = OpenAIKey()
    store.set(KEY)
    system_keyring.refuses = True
    with pytest.raises(KeyStoreError):
        store.delete()
    assert store.status()["saved"] is True


@pytest.mark.parametrize("bad", ["", "   ", "two words", "sk-ąę-not-ascii", "sk-a\nsk-b", "x" * 600])
def test_what_cannot_be_a_key_is_refused_without_repeating_it(bad):
    with pytest.raises(ValueError) as caught:
        OpenAIKey().set(bad)
    assert not bad.strip() or bad not in str(caught.value)


def test_a_short_key_gives_no_hint_and_the_repr_shows_nothing():
    store = OpenAIKey()
    store.set("sk-1234")
    assert store.status()["hint"] == ""
    store.set(KEY)
    assert KEY not in repr(store) and "1234" not in repr(store)


# ----------------------------------------------------------------------- the API


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    ctx = AppContext(
        config_dir=config,
        prefs=Preferences(books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")),
        library=Library(config),
        presets_dir=config / "presets",
    )
    yield ctx
    ctx.shutdown()


@pytest.fixture
def client(ctx, tmp_path):
    with TestClient(create_app(ctx, "t", 5555, web_dist=tmp_path / "nope"),
                    base_url="http://127.0.0.1:5555", headers={"X-BookCreator-Token": "t"}) as c:
        yield c


def test_the_key_can_be_saved_described_and_removed_but_never_read(client, ctx, tmp_path):
    saved = client.put("/api/openai-key", json={"value": KEY})
    assert saved.json() == {"saved": True, "where": "keyring", "hint": "1234"}
    assert client.get("/api/openai-key").json() == saved.json()
    assert ctx.openai_key.get() == KEY
    client.put("/api/settings", json={"default_audience": "everyone"})  # writes prefs.yaml
    for answer in (saved, client.get("/api/openai-key"), client.get("/api/settings")):
        assert KEY not in answer.text
    for path in tmp_path.rglob("*"):
        assert not path.is_file() or KEY.encode() not in path.read_bytes()
    assert client.delete("/api/openai-key").json() == {"saved": False, "where": None, "hint": ""}


def test_a_refused_key_is_not_repeated(client):
    for body in ({"value": f"{KEY} {KEY}"}, {"value": ""}, {"value": [KEY]}, {"other": KEY}):
        answer = client.put("/api/openai-key", json=body)
        assert answer.status_code == 422, body
        assert KEY not in answer.text


def test_a_keyring_that_will_not_delete_says_so(client, system_keyring):
    client.put("/api/openai-key", json={"value": KEY})
    system_keyring.refuses = True
    answer = client.delete("/api/openai-key")
    assert answer.status_code == 409 and "keyring" in answer.json()["message"]


def test_test_mode_never_touches_the_keyring(ctx, system_keyring):
    OpenAIKey().set(KEY)
    use_fake_providers(ctx)
    assert ctx.openai_key.get() is None
    ctx.openai_key.set("sk-other-other-9999")
    assert ctx.openai_key.status()["where"] == "session"
    assert system_keyring.kept == {ENTRY: KEY}
