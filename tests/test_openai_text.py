"""Stories written by OpenAI, when the author chooses it: the setting, the requests, the wiring."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import GenerationSettings
from bookcreator.engine import story_model_missing
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, load_prefs, new_book_spec
from bookcreator.text.base import BadAnswer, RunHooks, TextError, run_hooks
from bookcreator.text.openai import OpenAITextBackend

KEY = "sk-proj-abcdefghij1234"


# ------------------------------------------------------------------- the setting


def test_text_is_local_until_the_author_chooses_openai(tmp_path):
    assert GenerationSettings().story_writer == "local"
    assert (Preferences().story_writer, Preferences().openai_text_model) == ("local", "gpt-6-luna")
    chosen = new_book_spec(Preferences(story_writer="openai"), "B", "square-picture-book", "anime-film", tmp_path)
    assert chosen.generation.story_writer == "openai"


def test_an_old_file_that_names_openai_stays_local(tmp_path):
    old = {"text_provider": "openai", "text_model": "gpt-5", "image_provider": "openai"}
    assert GenerationSettings.model_validate(old).story_writer == "local"
    (tmp_path / "prefs.yaml").write_text("text_provider: openai\ntext_model: gpt-5\n", encoding="utf-8")
    prefs = load_prefs(tmp_path)
    assert (prefs.story_writer, prefs.text_provider) == ("local", "local")
    assert new_book_spec(prefs, "B", "square-picture-book", "anime-film", tmp_path).generation.story_writer == "local"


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


def make_book(client) -> str:
    made = client.post("/api/books", json={"title": "Moon", "format_id": "square-picture-book", "style_id": "anime-film"})
    assert made.status_code in (200, 201), made.text
    return made.json()["book_id"]


def test_the_writer_is_chosen_in_settings_and_changed_per_book(client):
    book = make_book(client)
    assert client.put("/api/settings", json={"story_writer": "openai"}).json()["story_writer"] == "openai"
    # a book that exists keeps its own choice until it is changed there
    assert client.get(f"/api/books/{book}").json()["spec"]["generation"]["story_writer"] == "local"
    changed = client.put(f"/api/books/{book}/settings", json={"generation": {"story_writer": "openai"}})
    assert changed.json()["spec"]["generation"]["story_writer"] == "openai"


@pytest.mark.parametrize("bad", ["", "gpt 6", "../models", "a/b", "x" * 101])
def test_a_model_name_that_cannot_be_one_is_refused(client, bad):
    answer = client.put("/api/settings", json={"openai_text_model": bad})
    assert answer.status_code == 422 and "openai_text_model" in answer.text


# ------------------------------------------------------------------ the requests


def sse(*pieces: str, finish: str | None = "stop", done: bool = True, **delta) -> httpx.Response:
    events = [{"choices": [{"index": 0, "delta": {"content": p}, "finish_reason": None}]} for p in pieces]
    if delta:
        events.append({"choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
    if finish:
        events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    lines = [f"data: {json.dumps(e)}\n\n" for e in events] + (["data: [DONE]\n\n"] if done else [])
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode())


def failed(status: int, message: str = "no", code: str | None = None, **headers: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": message, "code": code}}, headers=headers)


class Server:
    """Answers with `answers` in turn (the last one again and again) and keeps the requests."""

    def __init__(self, *answers) -> None:
        self.answers, self.requests, self.slept = list(answers), [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def backend(self, **options) -> OpenAITextBackend:
        return OpenAITextBackend(KEY, "gpt-6-luna", transport=httpx.MockTransport(self), sleep=self.slept.append, **options)


def test_a_request_asks_for_streamed_json_that_openai_does_not_store():
    server = Server(sse('{"a": ', '"Dzień dobry"}'))
    assert server.backend().complete("You write.", "Answer in JSON.") == '{"a": "Dzień dobry"}'
    (request,) = server.requests
    assert str(request.url) == "https://api.openai.com/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content) == {
        "model": "gpt-6-luna",
        "messages": [{"role": "system", "content": "You write."}, {"role": "user", "content": "Answer in JSON."}],
        "stream": True,
        "store": False,
        "response_format": {"type": "json_object"},
    }


def test_plain_text_does_not_ask_for_json():
    server = Server(sse("A golden retriever."))
    assert server.backend().plain_text().complete("s", "u") == "A golden retriever."
    assert "response_format" not in json.loads(server.requests[0].content)


def test_the_run_sees_the_words_written():
    seen = []
    with run_hooks(RunHooks(written=seen.append)):
        Server(sse("one two ", "three")).backend().complete("s", "u")
    assert seen[-1] == 3


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (failed(401, f"Incorrect API key provided: {KEY}", "invalid_api_key"), "refused the API key"),
        (failed(403, "no access"), "not allowed"),
        (failed(404, "The model does not exist", "model_not_found"), "gpt-6-luna"),
        (failed(429, "You exceeded your current quota", "insufficient_quota"), "credit"),
        (failed(400, f"bad {KEY} request"), "bad"),
    ],
)
def test_what_trying_again_cannot_fix_is_said_at_once(answer, words):
    server = Server(answer)
    with pytest.raises(TextError) as caught:
        server.backend().complete("s", "u")
    assert words in str(caught.value) and KEY not in str(caught.value)
    assert len(server.requests) == 1 and server.slept == []


@pytest.mark.parametrize("trouble", [failed(429), failed(500), failed(503), httpx.ConnectError("x"), httpx.ReadTimeout("x")])
def test_a_busy_or_lost_server_is_asked_again(trouble):
    server = Server(trouble, trouble, sse("{}"))
    assert server.backend().complete("s", "u") == "{}"
    assert len(server.requests) == 3
    server = Server(trouble)
    with pytest.raises(TextError):
        server.backend().complete("s", "u")
    assert len(server.requests) == 3


def test_it_waits_as_long_as_the_server_asks_but_not_forever():
    server = Server(failed(429, **{"retry-after": "7"}), failed(429, **{"retry-after": "9000"}), sse("{}"))
    server.backend().complete("s", "u")
    assert 7 <= sum(server.slept) <= 7 + 60 + 1


def test_an_answer_that_is_not_whole_is_not_used():
    with pytest.raises(TextError, match="cut off"):
        Server(sse('{"a"', finish="length")).backend().complete("s", "u")
    with pytest.raises(TextError, match="stopped before"):
        Server(sse('{"a"', finish=None, done=False)).backend().complete("s", "u")
    with pytest.raises(TextError, match="declined"):
        Server(sse(refusal="I cannot help with that.")).backend().complete("s", "u")
    with pytest.raises(TextError, match="declined"):
        Server(sse("x", finish="content_filter")).backend().complete("s", "u")
    with pytest.raises(BadAnswer):  # asked again by `ask_json`
        Server(sse()).backend().complete("s", "u")


class Stopped(Exception):
    pass


def test_a_stopped_run_stops_in_the_middle_of_an_answer_and_of_a_wait():
    looks = []

    def checkpoint():
        looks.append(1)
        if len(looks) > 2:
            raise Stopped

    times = iter(range(1000))
    server = Server(sse(*["word "] * 50))
    with run_hooks(RunHooks(checkpoint=checkpoint)), pytest.raises(Stopped):
        server.backend(clock=lambda: next(times)).complete("s", "u")
    assert len(server.requests) == 1

    looks.clear()
    server = Server(failed(503))
    with run_hooks(RunHooks(checkpoint=checkpoint)), pytest.raises(Stopped):
        server.backend().complete("s", "u")
    assert len(server.requests) == 1


def test_the_connection_test_writes_nothing():
    server = Server(httpx.Response(200, json={"id": "gpt-6-luna"}))
    assert "gpt-6-luna" in server.backend().check()
    (request,) = server.requests
    assert (request.method, str(request.url)) == ("GET", "https://api.openai.com/v1/models/gpt-6-luna")
    with pytest.raises(TextError, match="refused the API key"):
        Server(failed(401)).backend().check()


def test_the_key_is_not_in_the_repr():
    assert KEY not in repr(Server(sse("{}")).backend())


# --------------------------------------------------------------------- the wiring


def spec_for(ctx, writer: str):
    return new_book_spec(ctx.prefs.model_copy(update={"story_writer": writer}), "B", "square-picture-book",
                         "anime-film", ctx.presets_dir)


def test_an_openai_book_is_written_by_the_chosen_model_with_the_saved_key(ctx):
    ctx.openai_key.set(KEY)
    ctx.prefs = ctx.prefs.model_copy(update={"openai_text_model": "gpt-7-luna"})
    backend = ctx.text_factory(spec_for(ctx, "openai"))
    assert isinstance(backend, OpenAITextBackend)
    assert (backend.model, backend.api_key) == ("gpt-7-luna", KEY)
    with pytest.raises(TextError, match="Install the local AI engine"):  # a saved key changes no local book
        ctx.text_factory(spec_for(ctx, "local"))


def test_without_a_key_it_says_where_to_add_one(ctx):
    with pytest.raises(TextError) as caught:
        ctx.text_factory(spec_for(ctx, "openai"))
    assert str(caught.value) == "Add your OpenAI API key in Settings, Stories."


def test_an_openai_book_needs_a_key_and_not_the_engine(ctx):
    openai, local = spec_for(ctx, "openai").generation, spec_for(ctx, "local").generation
    assert story_model_missing(ctx, openai) is True
    ctx.openai_key.set(KEY)
    assert story_model_missing(ctx, openai) is False
    assert story_model_missing(ctx, local) is True


@pytest.mark.parametrize(("writer", "on_card"), [("local", True), ("openai", False)])
def test_only_a_local_story_takes_the_graphics_card(client, ctx, monkeypatch, writer, on_card):
    from bookcreator.jobs.queue import JobQueue

    seen = []

    async def submit_text(self, label, work):
        seen.append(work)
        return "run-1"

    monkeypatch.setattr(JobQueue, "submit_text", submit_text)
    book = make_book(client)
    client.put(f"/api/books/{book}/settings", json={"generation": {"story_writer": writer}})
    assert client.post(f"/api/books/{book}/story/outline").json() == {"run_id": "run-1"}
    assert [w.local_gpu for w in seen] == [on_card]
