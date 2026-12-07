"""The end-to-end server empties its data folder only when that is safe."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from bookcreator.testing import serve


def test_fresh_refuses_a_folder_that_is_not_ours_to_empty(tmp_path, monkeypatch):
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "book.txt").write_text("keep me")
    # tmp_path is under the system temp dir, so make "the system temp dir" somewhere else
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "elsewhere"))
    with pytest.raises(SystemExit) as refused:
        serve.prepare_data_dir(precious, fresh=True)
    assert "refus" in str(refused.value).lower()
    assert (precious / "book.txt").read_text() == "keep me"


def test_fresh_refuses_the_home_folder_and_the_root(monkeypatch):
    for place in (Path.home(), Path("/")):
        with pytest.raises(SystemExit):
            serve.prepare_data_dir(place, fresh=True)


def test_fresh_empties_a_folder_under_the_temp_dir(tmp_path):
    data = Path(tempfile.gettempdir()) / "bookcreator-test-serve-fresh"
    try:
        data.mkdir(exist_ok=True)
        (data / "old.txt").write_text("old")
        serve.prepare_data_dir(data, fresh=True)
        assert data.is_dir() and not (data / "old.txt").exists()
    finally:
        import shutil

        shutil.rmtree(data, ignore_errors=True)


def test_fresh_empties_a_folder_this_module_marked_earlier(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "elsewhere"))
    mine = tmp_path / "mine"
    serve.prepare_data_dir(mine, fresh=False)  # creates it and marks it
    (mine / "old.txt").write_text("old")
    serve.prepare_data_dir(mine, fresh=True)
    assert mine.is_dir() and not (mine / "old.txt").exists()
    assert (mine / serve.MARKER).is_file()  # still ours afterwards


def test_without_fresh_nothing_is_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "elsewhere"))
    other = tmp_path / "other"
    other.mkdir()
    (other / "keep.txt").write_text("keep")
    serve.prepare_data_dir(other, fresh=False)
    assert (other / "keep.txt").exists()


def test_the_fake_pictures_take_as_long_as_the_delay_file_says(tmp_path):
    ctx = serve.build_context(tmp_path)
    provider = ctx.image_factory(None, None)
    assert provider.delay == 0.0
    delay_file = tmp_path / serve.IMAGE_DELAY_FILE
    delay_file.write_text("0.25\n")
    assert provider.delay == 0.25
    delay_file.write_text("not a number")
    assert provider.delay == 0.0
    delay_file.unlink()
    assert provider.delay == 0.0
    assert ctx.image_factory(None, None) is provider  # numbering of versions never repeats


def test_the_e2e_server_checks_pictures_with_the_fake_checker_and_its_answers_file(tmp_path):
    import json

    from bookcreator.images.checker import CheckResult
    from bookcreator.testing.fake_providers import CHECK_ANSWERS_FILE, FakePictureChecker

    ctx = serve.build_context(tmp_path)
    try:
        assert ctx.picture_checker() is None  # the fake engine is not installed yet
        # but a "local" book's story is written (by the fake writer) all the same
        from types import SimpleNamespace

        from bookcreator.engine import story_model_missing

        assert story_model_missing(ctx, SimpleNamespace(text_provider="local")) is False
        ctx.engine.install()
        checker = ctx.picture_checker()
        assert isinstance(checker, FakePictureChecker) and ctx.picture_checker() is checker
        picture = tmp_path / "images" / "ill-1" / "c1.png"
        assert checker.check(picture, []) == CheckResult("passed", [])
        (tmp_path / CHECK_ANSWERS_FILE).write_text(json.dumps({"ill-1": {"status": "failed", "problems": ["x"]}}))
        assert checker.check(picture, []) == CheckResult("failed", ["x"])
    finally:
        ctx.shutdown()


def test_the_fake_story_takes_as_long_as_the_text_delay_file_says_and_stops_with_its_run(tmp_path):
    import time

    from bookcreator.text.base import RunHooks, run_hooks

    ctx = serve.build_context(tmp_path)
    try:
        assert ctx.prefs.text_provider == "local"
        llm = ctx.text_factory(None, None)
        started = time.monotonic()
        assert llm.complete("s", "u") == "OK"
        assert time.monotonic() - started < 0.2  # no file: no delay
        (tmp_path / serve.TEXT_DELAY_FILE).write_text("0.3\n")
        words: list[int] = []
        with run_hooks(RunHooks(written=words.append)):
            assert llm.complete("s", "u") == "OK"
        assert words and words == sorted(words)

        class Stopped(Exception):
            pass

        def stop():
            raise Stopped

        with run_hooks(RunHooks(checkpoint=stop)), pytest.raises(Stopped):
            llm.complete("s", "u")
    finally:
        ctx.shutdown()
