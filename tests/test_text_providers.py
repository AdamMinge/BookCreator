import subprocess
from pathlib import Path

import httpx
import pytest

from bookcreator import settings as settings_mod
from bookcreator.text import factory
from bookcreator.text.claude import ClaudeTextBackend
from bookcreator.text.codex import CodexCliBackend
from bookcreator.text.ollama import OllamaTextBackend
from bookcreator.text.openai import OpenAITextBackend


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "BOOKCREATOR_TEXT_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BOOKCREATOR_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(factory.shutil, "which", lambda name: None)


# --- OpenAI -----------------------------------------------------------------
def test_openai_missing_key_message():
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAITextBackend()


def test_openai_sends_model_messages_and_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, json=json)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    out = OpenAITextBackend(model="m1").complete("SYS", "USR")
    assert out == "hello"
    assert seen["url"].endswith("/chat/completions")
    assert seen["headers"]["Authorization"] == "Bearer sk-test"
    assert seen["json"]["model"] == "m1"
    assert seen["json"]["messages"] == [{"role": "system", "content": "SYS"}, {"role": "user", "content": "USR"}]


def test_openai_http_error_is_runtimeerror_with_reason(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(
        404, json={"error": {"message": "model not found"}}, request=httpx.Request("POST", url)))
    with pytest.raises(RuntimeError, match="model not found"):
        OpenAITextBackend().complete("s", "u")


# --- Codex CLI --------------------------------------------------------------
def test_codex_missing_binary_message():
    with pytest.raises(RuntimeError, match="codex"):
        CodexCliBackend()


def test_codex_runs_exec_with_prompt_on_stdin_and_reads_output_file(monkeypatch):
    monkeypatch.setattr(factory.shutil, "which", lambda name: "/usr/bin/codex")
    import bookcreator.text.codex as codex_mod
    monkeypatch.setattr(codex_mod.shutil, "which", lambda name: "/usr/bin/codex")
    seen = {}

    def fake_run(cmd, input=None, capture_output=None, text=None, timeout=None, **kw):
        seen["cmd"], seen["input"] = cmd, input
        Path(cmd[cmd.index("-o") + 1]).write_text("the answer")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(codex_mod.subprocess, "run", fake_run)
    assert CodexCliBackend().complete("SYS", "USR") == "the answer"
    assert seen["cmd"][:2] == ["/usr/bin/codex", "exec"]
    assert "--skip-git-repo-check" in seen["cmd"] and "read-only" in seen["cmd"]
    assert "SYS" in seen["input"] and "USR" in seen["input"]


def test_codex_failure_is_runtimeerror_with_stderr(monkeypatch):
    import bookcreator.text.codex as codex_mod
    monkeypatch.setattr(codex_mod.shutil, "which", lambda name: "/usr/bin/codex")
    monkeypatch.setattr(codex_mod.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "not logged in"))
    with pytest.raises(RuntimeError, match="not logged in"):
        CodexCliBackend().complete("s", "u")


# --- settings ---------------------------------------------------------------
def test_settings_default_and_roundtrip():
    assert settings_mod.load_settings().text_provider is None
    settings_mod.save_settings(settings_mod.Settings(text_provider="openai", text_model="gpt-x"))
    loaded = settings_mod.load_settings()
    assert (loaded.text_provider, loaded.text_model) == ("openai", "gpt-x")


def test_settings_file_is_per_user_not_per_book(tmp_path):
    settings_mod.save_settings(settings_mod.Settings(text_provider="codex"))
    assert (tmp_path / "cfg" / "settings.yaml").is_file()


# --- factory ----------------------------------------------------------------
def test_factory_explicit_provider(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert isinstance(factory.make_text_backend("openai"), OpenAITextBackend)
    assert isinstance(factory.make_text_backend("anthropic"), ClaudeTextBackend)
    assert isinstance(factory.make_text_backend("ollama", model="llama3"), OllamaTextBackend)


def test_factory_uses_saved_settings_then_env_override(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    settings_mod.save_settings(settings_mod.Settings(text_provider="openai", text_model="gpt-x"))
    b = factory.make_text_backend()
    assert isinstance(b, OpenAITextBackend) and b.model == "gpt-x"
    monkeypatch.setenv("BOOKCREATOR_TEXT_PROVIDER", "anthropic")
    assert isinstance(factory.make_text_backend(), ClaudeTextBackend)


def test_factory_autodetects_in_order(monkeypatch):
    monkeypatch.setattr(factory.shutil, "which", lambda name: "/usr/bin/codex")
    import bookcreator.text.codex as codex_mod
    monkeypatch.setattr(codex_mod.shutil, "which", lambda name: "/usr/bin/codex")
    assert isinstance(factory.make_text_backend(), CodexCliBackend)
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert isinstance(factory.make_text_backend(), OpenAITextBackend)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert isinstance(factory.make_text_backend(), ClaudeTextBackend)


def test_factory_nothing_available_lists_options():
    with pytest.raises(RuntimeError) as e:
        factory.make_text_backend()
    for word in ("anthropic", "openai", "codex", "ollama"):
        assert word in str(e.value).lower()


def test_factory_unknown_provider():
    with pytest.raises(ValueError, match="nope"):
        factory.make_text_backend("nope")
