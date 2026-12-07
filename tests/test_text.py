import json

import httpx
import pytest

from bookcreator.core.models import GenerationSettings
from bookcreator.text.anthropic import AnthropicTextBackend
from bookcreator.text.base import TextError, scrub
from bookcreator.text.codex import CodexCliBackend
from bookcreator.text.factory import available_text_providers, make_text_backend
from bookcreator.text.ollama import OllamaTextBackend
from bookcreator.text.openai import OpenAITextBackend


class FakeSecrets:
    """Stands in for Secrets: only `get` is used."""

    def __init__(self, **keys):
        self.keys = keys

    def get(self, name):
        return self.keys.get(name)


def generation(provider, model=None):
    return GenerationSettings(
        text_provider=provider,
        text_model=model,
        image_provider="openai",
        openai_model="m",
        local_engine="",
    )


@pytest.fixture(autouse=True)
def no_codex(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)


def test_factory_uses_explicit_key_not_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    backend = make_text_backend(generation("openai"), FakeSecrets(openai_api_key="sk-explicit"))
    assert isinstance(backend, OpenAITextBackend) and backend.api_key == "sk-explicit"
    # No explicit key: the environment is not consulted by the backend or the factory.
    with pytest.raises(TextError, match="OpenAI"):
        make_text_backend(generation("openai"), FakeSecrets())
    with pytest.raises(TextError, match="Anthropic"):
        make_text_backend(generation("anthropic"), FakeSecrets())


def test_factory_builds_each_provider(monkeypatch):
    anthropic = make_text_backend(generation("anthropic"), FakeSecrets(anthropic_api_key="k"))
    assert isinstance(anthropic, AnthropicTextBackend) and anthropic.model == "claude-sonnet-5-5"
    assert make_text_backend(generation("openai"), FakeSecrets(openai_api_key="k")).model == "gpt-5"
    chosen = make_text_backend(generation("openai", "gpt-x"), FakeSecrets(openai_api_key="k"))
    assert chosen.model == "gpt-x"
    ollama = make_text_backend(generation("ollama", "llama3.1"), FakeSecrets())
    assert isinstance(ollama, OllamaTextBackend) and ollama.model == "llama3.1"
    with pytest.raises(TextError, match="model"):
        make_text_backend(generation("ollama"), FakeSecrets())
    with pytest.raises(TextError, match="nope"):
        make_text_backend(generation("nope"), FakeSecrets())


def test_available_providers_order_and_ollama_never_detected(monkeypatch):
    assert available_text_providers(FakeSecrets()) == []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/codex")
    keys = FakeSecrets(openai_api_key="k", anthropic_api_key="k")
    assert available_text_providers(keys) == ["anthropic", "openai", "codex"]
    assert available_text_providers(FakeSecrets(openai_api_key="k")) == ["openai", "codex"]
    assert "ollama" not in available_text_providers(keys)


def test_error_never_contains_key():
    key = "sk-proj-abcdef1234567890"

    def respond(request):
        assert request.headers["authorization"] == f"Bearer {key}"
        return httpx.Response(
            401, json={"error": {"message": f"Incorrect API key provided: {key[:11]}***7890."}}
        )

    backend = OpenAITextBackend(key, transport=httpx.MockTransport(respond))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert "sk-" not in str(info.value) and key not in str(info.value)
    assert "401" in str(info.value)


def test_other_openai_errors_are_scrubbed_too():
    key = "sk-proj-abcdef1234567890"

    def respond(request):
        return httpx.Response(429, json={"error": {"message": f"slow down {key}"}})

    backend = OpenAITextBackend(key, transport=httpx.MockTransport(respond))
    with pytest.raises(TextError) as info:
        backend.complete("s", "u")
    assert key not in str(info.value) and "sk-" not in str(info.value)
    assert "429" in str(info.value)


def test_openai_complete_sends_system_and_user():
    seen = {}

    def respond(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    backend = OpenAITextBackend("k", model="gpt-5", transport=httpx.MockTransport(respond))
    assert backend.complete("sys", "usr") == "hello"
    assert seen["model"] == "gpt-5"
    assert seen["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]


def test_openai_network_failure_is_a_text_error():
    def respond(request):
        raise httpx.ConnectError("no route")

    backend = OpenAITextBackend("k", transport=httpx.MockTransport(respond))
    with pytest.raises(TextError, match="OpenAI"):
        backend.complete("s", "u")


def test_ollama_complete_and_errors():
    def respond(request):
        body = json.loads(request.content)
        assert body["model"] == "llama3.1" and body["stream"] is False
        return httpx.Response(200, json={"message": {"content": "hi"}})

    backend = OllamaTextBackend("llama3.1", transport=httpx.MockTransport(respond))
    assert backend.complete("s", "u") == "hi"

    def refuse(request):
        raise httpx.ConnectError("refused")

    down = OllamaTextBackend("llama3.1", transport=httpx.MockTransport(refuse))
    with pytest.raises(TextError, match="Ollama"):
        down.complete("s", "u")


def test_anthropic_uses_injected_client_and_key():
    class Block:
        def __init__(self, type, text=""):
            self.type, self.text = type, text

    class Messages:
        def create(self, **kwargs):
            self.kwargs = kwargs
            return type("Msg", (), {"content": [Block("text", "a"), Block("thinking"), Block("text", "b")]})()

    class Client:
        messages = Messages()

    backend = AnthropicTextBackend("sk-ant-key", client=Client())
    assert backend.complete("sys", "usr") == "ab"
    assert Client.messages.kwargs["model"] == "claude-sonnet-5-5"
    assert Client.messages.kwargs["system"] == "sys"
    assert Client.messages.kwargs["messages"] == [{"role": "user", "content": "usr"}]


def test_anthropic_errors_become_text_errors_without_the_key():
    class Messages:
        def create(self, **kwargs):
            raise RuntimeError("bad key sk-ant-key-123456")

    class Client:
        messages = Messages()

    with pytest.raises(TextError) as info:
        AnthropicTextBackend("sk-ant-key-123456", client=Client()).complete("s", "u")
    assert "sk-ant" not in str(info.value)


def test_codex_missing_reports_install_hint():
    with pytest.raises(TextError) as info:
        CodexCliBackend()
    assert "codex" in str(info.value).lower() and "install" in str(info.value).lower()
    with pytest.raises(TextError, match="(?i)install"):
        make_text_backend(generation("codex"), FakeSecrets())


def test_codex_failure_is_a_text_error(tmp_path):
    script = tmp_path / "codex"
    script.write_text("#!/bin/sh\necho boom >&2\nexit 3\n")
    script.chmod(0o755)
    backend = CodexCliBackend(executable=str(script))
    with pytest.raises(TextError, match="boom"):
        backend.complete("s", "u")


def test_codex_reads_the_answer_file(tmp_path):
    script = tmp_path / "codex"
    # The answer path follows the -o flag.
    script.write_text(
        '#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\ncat > /dev/null\necho "an answer" > "$2"\n'
    )
    script.chmod(0o755)
    assert CodexCliBackend(executable=str(script)).complete("s", "u").strip() == "an answer"


def test_scrub_removes_keys_but_not_ordinary_words():
    assert scrub("a risk-free, disk-based task-force") == "a risk-free, disk-based task-force"
    assert scrub("key sk-proj-abc_DEF-123 end") == "key *** end"
    assert scrub("(sk-ant-abc123)") == "(***)"
    assert scrub("token sk-abc and own", "own") == "token *** and ***"


def test_codex_failure_detail_is_scrubbed(tmp_path):
    script = tmp_path / "codex"
    script.write_text("#!/bin/sh\necho 'bad key sk-proj-abc123SECRET' >&2\nexit 3\n")
    script.chmod(0o755)
    with pytest.raises(TextError) as info:
        CodexCliBackend(executable=str(script)).complete("s", "u")
    assert "sk-" not in str(info.value) and "bad key" in str(info.value)


def test_ollama_on_this_computer_is_not_asked_through_the_authors_proxy(behind_a_proxy):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            data = json.dumps({"message": {"content": "hello"}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        backend = OllamaTextBackend("llama3.1", host=f"http://localhost:{server.server_address[1]}")
        assert backend.complete("s", "u") == "hello"
    finally:
        server.shutdown()
        server.server_close()
