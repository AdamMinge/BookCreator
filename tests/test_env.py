import os

import pytest
from typer.testing import CliRunner

from bookcreator import cli
from bookcreator.settings import load_env
from bookcreator.text.factory import available_providers


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "BOOKCREATOR_TEXT_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("BOOKCREATOR_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.chdir(tmp_path)


def test_loads_dotenv_from_current_folder(tmp_path):
    (tmp_path / ".env").write_text('OPENAI_API_KEY="sk-from-dotenv"\n# comment\nBOOKCREATOR_TEXT_PROVIDER=openai\n')
    load_env()
    assert os.environ["OPENAI_API_KEY"] == "sk-from-dotenv"
    assert os.environ["BOOKCREATOR_TEXT_PROVIDER"] == "openai"


def test_real_environment_wins_over_dotenv(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-shell")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=from-file\n")
    load_env()
    assert os.environ["OPENAI_API_KEY"] == "from-shell"


def test_user_level_env_is_a_fallback_and_project_env_beats_it(tmp_path):
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / ".env").write_text("OPENAI_API_KEY=user-level\nANTHROPIC_API_KEY=user-anthropic\n")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=project-level\n")
    load_env()
    assert os.environ["OPENAI_API_KEY"] == "project-level"
    assert os.environ["ANTHROPIC_API_KEY"] == "user-anthropic"


def test_missing_or_broken_dotenv_is_harmless(tmp_path):
    load_env()  # no files at all
    (tmp_path / ".env").write_bytes(b"\xff\xfe not text \x00")
    load_env()  # must not raise


def test_cli_loads_dotenv_so_providers_are_detected(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-x\n")
    monkeypatch.setattr("bookcreator.text.factory.shutil.which", lambda name: None)
    r = CliRunner().invoke(cli.app, ["init", "demo"])
    assert r.exit_code == 0
    assert available_providers() == ["openai"]


def test_cli_output_never_prints_key_values(tmp_path):
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-super-secret\n")
    r = CliRunner().invoke(cli.app, ["init", "demo"])
    assert "sk-super-secret" not in r.output
