import json
import threading

import httpx
import pytest

from bookcreator.core.models import GenerationSettings
from bookcreator.text.base import TextError
from bookcreator.text.factory import make_text_backend

# ------------------------------------------------------------------ the local story model

from bookcreator.engine.models import MODELS, story_models  # noqa: E402
from bookcreator.text import base as text_base  # noqa: E402
from bookcreator.text.base import BadAnswer  # noqa: E402
from bookcreator.text.local import (  # noqa: E402
    CUT_OFF,
    TIMEOUT,
    TOO_LONG,
    LocalTextBackend,
    chars_per_token,
    context_size,
)

STORY = MODELS["qwen3.5:9b"]


class StubEngine:
    """The engine as the local backend sees it: a URL once it runs, and unloading."""

    def __init__(self, url="http://127.0.0.1:1", installed=("qwen3.5:9b",)):
        self.url = url
        self.waited: list = []
        self.models = self
        self._installed = set(installed)

    def ensure_running(self):
        from bookcreator.engine.runtime import NOT_INSTALLED, EngineError

        if self.url is None:
            raise EngineError(NOT_INSTALLED)
        return self.url

    def running_url(self):
        return self.url

    def runnable(self):
        return self.url is not None

    def installed(self, model_id):  # as `engine.models.installed`
        return model_id in self._installed

    def wait_unloaded(self, model=None, timeout=None):
        self.waited.append(model)
        return True


def test_every_book_is_written_by_a_story_model_of_the_engine():
    """The only backend there is. The book's own story model when it names an installed one,
    else the one chosen in Settings; an old book that named a paid provider is local too."""
    old = GenerationSettings.model_validate({"text_provider": "anthropic", "text_model": "claude-x"})
    backend = make_text_backend(old, engine=StubEngine(), story_model="qwen3.5:9b")
    assert isinstance(backend, LocalTextBackend) and backend.model is STORY
    with pytest.raises(TextError, match="story model"):
        make_text_backend(old, engine=StubEngine(installed=()), story_model="qwen3.5:9b")
    with pytest.raises(TextError):
        make_text_backend(old, engine=StubEngine(url=None))


def chunks(*pieces, done_reason="stop"):
    """An `/api/chat` stream: one line per piece, then the closing line."""
    lines = [json.dumps({"message": {"role": "assistant", "content": p}, "done": False}) for p in pieces]
    lines.append(json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": done_reason}))
    return ("\n".join(lines) + "\n").encode()


def local(respond, engine=None, **kwargs) -> tuple[LocalTextBackend, list]:
    seen: list = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, request.url.path, body))
        return respond(request, body)

    backend = LocalTextBackend(engine or StubEngine(), STORY, transport=httpx.MockTransport(handler), **kwargs)
    return backend, seen


def test_the_one_story_model_and_its_options():
    assert [m.id for m in story_models()] == ["qwen3.5:9b"]
    assert STORY.tag == "qwen3.5:9b" and STORY.purpose == "story"
    assert STORY.name == "Qwen3.5 9B — recommended"
    assert STORY.bytes == 6_550_825_550
    assert STORY.json_mode is True and STORY.think is False
    assert STORY.options == {"temperature": 0.7, "top_p": 0.9, "num_ctx": 8192}
    assert MODELS["checker"].purpose == "checker"  # the checker is not a story model


def test_the_local_backend_posts_the_model_json_mode_and_options_and_streams():
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks('{"a": ', '"one two"', "}")))
    assert backend.complete("the system", "the user") == '{"a": "one two"}'
    ((method, path, body),) = seen
    assert (method, path) == ("POST", "/api/chat")
    assert body["model"] == "qwen3.5:9b"
    assert body["stream"] is True and body["think"] is False and body["format"] == "json"
    assert body["options"] == {"temperature": 0.7, "top_p": 0.9, "num_ctx": 8192}
    assert body["messages"] == [{"role": "system", "content": "the system"}, {"role": "user", "content": "the user"}]
    assert TIMEOUT == 1800


def test_a_model_without_json_mode_gets_no_format():
    from dataclasses import replace

    seen: list = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, content=chunks("{}"))

    plain = replace(STORY, json_mode=False)
    LocalTextBackend(StubEngine(), plain, transport=httpx.MockTransport(handler)).complete("s", "u")
    assert "format" not in seen[0]


def test_the_context_grows_only_for_a_large_request():
    assert context_size("s" * 100, "u" * 1000, 8192) == 8192
    assert context_size("", "u" * 4 * 4400, 8192) == 8192  # the largest real request since Task 4b
    assert context_size("", "u" * 4 * 9000, 8192) == 16384
    assert context_size("", "u" * 4 * 18000, 8192) == 24576
    assert context_size("", "u" * 4 * 40000, 8192) == 24576  # the most; the engine says if it is too long
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks("{}")))
    backend.complete("s", "u" * 4 * 9000)
    assert seen[0][2]["options"]["num_ctx"] == 16384


def test_progress_is_the_words_written_and_the_stream_checks_for_a_stop():
    calls: list = []
    hooks = text_base.RunHooks(checkpoint=lambda: calls.append("check"), written=lambda n: calls.append(n))
    clock = iter(range(0, 1000)).__next__  # each reading is a second later
    backend, _ = local(
        lambda request, body: httpx.Response(200, content=chunks('{"text": ', '"Ola idzie', ' do lasu"}')),
        clock=lambda: float(clock()),
    )
    with text_base.run_hooks(hooks):
        backend.complete("s", "u")
    assert calls[0] == "check"  # before the request
    words = [c for c in calls if isinstance(c, int)]
    assert words and words == sorted(words) and words[-1] == 5  # text, Ola, idzie, do, lasu
    assert calls.count("check") >= 2  # also while the answer streams


def test_a_stop_while_the_answer_streams_closes_the_stream():
    closed = threading.Event()

    class Stream(httpx.SyncByteStream):
        def __iter__(self):
            for piece in ('{"a": ', '"b', '"}'):
                yield (json.dumps({"message": {"content": piece}, "done": False}) + "\n").encode()

        def close(self):
            closed.set()

    class Stopped(Exception):
        pass

    def stop():
        raise Stopped

    reads = iter([0.0, 0.0, 5.0, 10.0, 15.0, 20.0]).__next__
    backend, _ = local(lambda request, body: httpx.Response(200, stream=Stream()), clock=lambda: reads())
    first = [True]

    def checkpoint():
        if first[0]:
            first[0] = False
            return
        stop()

    with text_base.run_hooks(text_base.RunHooks(checkpoint=checkpoint)), pytest.raises(Stopped):
        backend.complete("s", "u")
    assert closed.is_set()


def test_a_repeat_limit_is_a_bad_answer_that_can_be_asked_again():
    backend, _ = local(
        lambda request, body: httpx.Response(500, json={"error": "prediction aborted, token repeat limit reached"})
    )
    with pytest.raises(BadAnswer) as info:
        backend.complete("s", "u")
    assert isinstance(info.value, TextError)
    line = json.dumps({"error": "prediction aborted, token repeat limit reached"}) + "\n"
    backend, _ = local(lambda request, body: httpx.Response(200, content=line.encode()))
    with pytest.raises(BadAnswer):
        backend.complete("s", "u")


@pytest.mark.parametrize(
    ("status", "error", "says"),
    [
        (400, "Failed to initialize samplers: std::exception", "cannot give"),
        (404, "model 'qwen3.5:9b' not found", "Install it in Settings"),
        (500, "something else broke", "500"),
    ],
)
def test_engine_errors_are_plain_text_errors(status, error, says):
    backend, _ = local(lambda request, body: httpx.Response(status, json={"error": error}))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert not isinstance(info.value, BadAnswer)
    assert says in str(info.value)


def test_a_cut_off_answer_is_asked_again_with_more_room_then_is_a_clear_error():
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks('{"a": "b', done_reason="length")))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert [body["options"]["num_ctx"] for _, _, body in seen] == [8192, 16384, 24576]
    assert str(info.value) == CUT_OFF and not isinstance(info.value, BadAnswer)
    assert "cut off" in CUT_OFF and "Try fewer pages" in CUT_OFF and "Try again" not in CUT_OFF


def test_one_larger_context_is_enough_when_it_holds_the_answer():
    def respond(request, body):
        if body["options"]["num_ctx"] == 8192:
            return httpx.Response(200, content=chunks('{"a": "b', done_reason="length"))
        return httpx.Response(200, content=chunks('{"a": "b"}'))

    backend, seen = local(respond)
    assert backend.complete("s", "u") == '{"a": "b"}'
    assert [body["options"]["num_ctx"] for _, _, body in seen] == [8192, 16384]


def test_a_prompt_too_long_for_the_context_is_sent_again_with_more_room():
    def respond(request, body):
        if body["options"]["num_ctx"] < 24576:
            return httpx.Response(400, json={"error": "the input length exceeds the context length"})
        return httpx.Response(200, content=chunks("{}"))

    backend, seen = local(respond)
    assert backend.complete("s", "u") == "{}"
    assert [body["options"]["num_ctx"] for _, _, body in seen] == [8192, 16384, 24576]
    backend, seen = local(lambda request, body: httpx.Response(400, json={"error": "prompt longer than num_ctx"}))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert str(info.value) == TOO_LONG and "Try fewer pages" in TOO_LONG and len(seen) == 3


def test_a_400_that_names_a_repeat_option_is_no_bad_answer():
    backend, seen = local(lambda request, body: httpx.Response(400, json={"error": "invalid repeat_penalty value"}))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert not isinstance(info.value, BadAnswer) and len(seen) == 1


def test_a_book_not_in_english_counts_three_characters_a_token():
    assert chars_per_token("en") == chars_per_token("en-GB") == 4
    assert chars_per_token("pl") == chars_per_token(None) - 1 == 3
    prompt = "u" * 3 * 6000  # 4500 tokens in English, 6000 in Polish (with 3072 for the answer)
    assert context_size("", prompt, 8192, chars_per_token("en")) == 8192
    assert context_size("", prompt, 8192, chars_per_token("pl")) == 16384
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks("{}")), language="pl")
    backend.complete("s", prompt)
    assert seen[0][2]["options"]["num_ctx"] == 16384


def test_a_stream_that_ends_early_is_an_error():
    line = json.dumps({"message": {"content": '{"a"'}, "done": False}) + "\n"
    backend, _ = local(lambda request, body: httpx.Response(200, content=line.encode()))
    with pytest.raises(TextError, match="stopped before"):
        backend.complete("s", "u")


def test_no_engine_or_no_connection_says_to_install_or_start_it():
    backend, _ = local(lambda request, body: httpx.Response(200), engine=StubEngine(url=None))
    with pytest.raises(TextError, match="Install"):
        backend.complete("s", "u")

    def refuse(request, body):
        raise httpx.ConnectError("refused", request=request)

    backend, _ = local(refuse)
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert "local AI engine" in str(info.value) and "Settings" in str(info.value)


def test_a_slow_answer_stops_after_the_timeout():
    readings = iter([0.0, 0.0, TIMEOUT + 1, TIMEOUT + 2, TIMEOUT + 3]).__next__
    backend, _ = local(lambda request, body: httpx.Response(200, content=chunks("a", "b")), clock=lambda: readings())
    with pytest.raises(TextError, match="30 minutes"):
        backend.complete("s", "u")


class RecordingCard:
    """The graphics card as the backend sees it (`engine.gpu.StoryCard`)."""

    def __init__(self, busy=None):
        self.owner = None
        self.calls: list = []
        self.busy = busy

    def take(self, owner):
        self.calls.append("take")
        if self.busy is not None and self.owner is None:
            raise TextError(self.busy)
        self.owner = owner

    def holds(self, owner):
        return self.owner is owner

    def give_back(self, owner):
        self.calls.append("give_back")
        if self.owner is owner:
            self.owner = None


def test_the_backend_takes_the_card_before_its_requests_and_gives_it_back_after_unloading():
    card = RecordingCard()
    engine = StubEngine()

    def respond(request, body):
        card.calls.append(request.url.path)
        return httpx.Response(200, content=chunks("{}")) if request.url.path == "/api/chat" else httpx.Response(200, json={})

    backend, _ = local(respond, engine=engine, gpu=card)
    backend.complete("s", "u")
    backend.complete("s", "u")
    assert card.calls == ["take", "/api/chat", "take", "/api/chat"] and card.holds(backend)
    backend.release()
    assert card.calls[-2:] == ["/api/generate", "give_back"] and card.owner is None
    assert engine.waited == ["qwen3.5:9b"]


def test_a_backend_that_never_took_the_card_leaves_the_model_alone():
    card = RecordingCard()
    card.owner = object()  # another run writes a story
    backend, seen = local(lambda request, body: httpx.Response(200, json={}), gpu=card)
    assert "ready" in backend.check()
    backend.release()  # the connection test's release
    assert seen == [] and card.owner is not None


def test_a_busy_card_is_a_plain_error_and_nothing_is_asked():
    card = RecordingCard(busy="Pictures are being made on the graphics card. Try again when they are done.")
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks("{}")), gpu=card)
    with pytest.raises(TextError, match="Pictures are being made"):
        backend.plain_text().complete("s", "u")
    assert seen == []


def test_release_unloads_the_story_model_and_waits_for_it():
    engine = StubEngine()
    backend, seen = local(lambda request, body: httpx.Response(200, json={}), engine=engine)
    backend.release()
    assert seen == [("POST", "/api/generate", {"model": "qwen3.5:9b", "keep_alive": 0})]
    assert engine.waited == ["qwen3.5:9b"]
    stopped = StubEngine(url=None)
    LocalTextBackend(stopped, STORY).release()  # nothing runs: nothing to do
    assert stopped.waited == []


def test_check_says_the_model_is_ready_without_generating():
    backend, seen = local(lambda request, body: httpx.Response(200))
    assert "Qwen3.5 9B" in backend.check()
    assert seen == []


def test_the_local_backend_never_goes_through_the_authors_proxy(behind_a_proxy):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            data = chunks("{}")
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        engine = StubEngine(url=f"http://127.0.0.1:{server.server_address[1]}")
        assert LocalTextBackend(engine, STORY).complete("s", "u") == "{}"
    finally:
        server.shutdown()
        server.server_close()


def test_the_factory_makes_the_local_backend_with_the_chosen_story_model():
    engine = StubEngine()
    backend = make_text_backend(GenerationSettings(), engine=engine, story_model="qwen3.5:9b")
    assert isinstance(backend, LocalTextBackend) and backend.model.id == "qwen3.5:9b"
    # a book naming a model that is no story model gets the chosen one
    backend = make_text_backend(GenerationSettings(text_model="gpt-5"), engine=engine, story_model="qwen3.5:9b")
    assert backend.model.id == "qwen3.5:9b"
    card = RecordingCard()
    backend = make_text_backend(GenerationSettings(), engine=engine, story_model="qwen3.5:9b", gpu=card, language="pl")
    assert backend.language == "pl" and backend._gpu is card and backend.plain_text()._gpu is card


def test_the_apps_text_backend_for_a_local_book_takes_the_apps_card(tmp_path):
    from bookcreator.engine.gpu import StoryCard
    from bookcreator.settings.prefs import new_book_spec

    from bookcreator.context import AppContext
    from bookcreator.settings.library import Library
    from bookcreator.settings.prefs import Preferences

    presets = tmp_path / "presets"
    ctx = AppContext(tmp_path / "config", Preferences(), Library(tmp_path / "config"), presets, engine=StubEngine())
    spec = new_book_spec(Preferences(text_provider="local"), "Local", "square-picture-book", "anime-film", presets)
    backend = ctx.text_factory(spec)
    assert isinstance(backend, LocalTextBackend) and isinstance(backend._gpu, StoryCard)
    assert backend._gpu._lease is ctx.gpu and backend.language == spec.language


def test_the_factory_says_what_to_install():
    with pytest.raises(TextError, match="Install the local AI engine"):
        make_text_backend(GenerationSettings(), engine=StubEngine(url=None), story_model="qwen3.5:9b")
    with pytest.raises(TextError, match="story model"):
        make_text_backend(GenerationSettings(), engine=StubEngine(installed=()), story_model="qwen3.5:9b")
    with pytest.raises(TextError, match="Install the local AI engine"):
        make_text_backend(GenerationSettings())  # no engine at all


def test_a_plain_text_answer_is_asked_without_json():
    backend, seen = local(lambda request, body: httpx.Response(200, content=chunks("A golden dog.")))
    assert backend.plain_text().complete("s", "u") == "A golden dog."
    assert "format" not in seen[0][2]
    backend.complete("s", "u")
    assert seen[1][2]["format"] == "json"  # the backend itself still asks for JSON
