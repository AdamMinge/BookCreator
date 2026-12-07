"""The backend with fake providers, for the end-to-end tests (`npx --prefix web playwright test`).

DEVELOPMENT ONLY. It serves the built web UI and the API on a fixed port with a fixed token, with
the same fake text and image providers as the test-mode switch of the desktop app (`use_fake_providers`),
and keeps everything (preferences, presets, books, caches) under one folder, so a run never
touches the real library:

    uv run python -m bookcreator.testing.serve --port 5183 --token e2e-token --data-dir /tmp/e2e

The fake story writer answers from the prompts (so the number of pages asked for is the number
planned) and the pictures are flat colours that differ with every request.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import tempfile
import time
from pathlib import Path

import uvicorn

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, use_fake_providers
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.settings.secrets import Secrets
from bookcreator.testing.fake_providers import CHECK_ANSWERS_FILE, FakeStoryLLM, fake_checker
from bookcreator.testing.fakes import VaryingImageProvider
from bookcreator.text import base as text_run

HOST = "127.0.0.1"
IMAGE_DELAY_FILE = "image-delay"  # in the data folder: seconds each fake picture takes (see below)
TEXT_DELAY_FILE = "text-delay"  # in the data folder: seconds each fake story request takes
# CHECK_ANSWERS_FILE, in the data folder: what the fake picture checker answers, per illustration
# (see `FakePictureChecker`); read at every check, so a test can write it while the server runs.
# Pictures are checked once the (fake) local AI engine is installed and "Check pictures" is on.


class DelayedImageProvider(VaryingImageProvider):
    """The fake pictures, each taking as long as the number of seconds in `delay_file` says (none
    if there is no such file), read at every picture. A test that must catch a run while it is going
    (pause, cancel) writes the file, and removes it when it is done; the other tests stay fast."""

    def __init__(self, delay_file: Path) -> None:
        self._delay_file = Path(delay_file)
        super().__init__()

    @property
    def delay(self) -> float:  # type: ignore[override]
        try:
            return max(0.0, float(self._delay_file.read_text(encoding="utf-8").strip()))
        except (OSError, ValueError):
            return 0.0

    @delay.setter
    def delay(self, value: float) -> None:  # the base class sets it; the file decides
        pass


def _seconds(path: Path) -> float:
    try:
        return max(0.0, float(path.read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        return 0.0


class DelayedStoryLLM(FakeStoryLLM):
    """The fake story writer, each request taking as long as the number of seconds in
    `delay_file` says (none without the file). Meanwhile it "writes" a word every tenth of a
    second and stops when its run is stopped, as the local story model does, so a test or a
    screenshot can catch a story run while it goes ("Writing part 2 of 3… 40 words written.")."""

    def __init__(self, delay_file: Path) -> None:
        super().__init__()
        self._delay_file = Path(delay_file)

    def complete(self, system: str, user: str) -> str:
        delay = _seconds(self._delay_file)
        deadline = time.monotonic() + delay
        words = 0
        while time.monotonic() < deadline:
            text_run.checkpoint()
            words += 1
            text_run.written(words)
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        return super().complete(system, user)


def build_context(data_dir: Path) -> AppContext:
    """A context whose files all live in `data_dir`, running on the fake providers."""
    data_dir = Path(data_dir)
    config = data_dir / "config"
    prefs = Preferences(
        text_provider="local",  # the fake text backend stands in for the local story model
        books_dir=str(data_dir / "books"),
        cache_dir=str(data_dir / "cache"),
    )
    ctx = AppContext(
        config_dir=config,
        prefs=prefs,
        secrets=Secrets(),
        library=Library(config),
        presets_dir=config / "presets",
    )
    use_fake_providers(ctx)
    images = DelayedImageProvider(data_dir / IMAGE_DELAY_FILE)
    ctx.text_factory = lambda spec, secrets: DelayedStoryLLM(data_dir / TEXT_DELAY_FILE)
    ctx.local_text_needs_engine = False  # the fake writer needs no engine (installed or not)
    ctx.image_factory = lambda spec, secrets: images
    checker = fake_checker(answers_file=data_dir / CHECK_ANSWERS_FILE)
    ctx.checker_factory = lambda: checker
    return ctx


MARKER = ".bookcreator-e2e-data"  # written into a data folder by `prepare_data_dir`


def _under_temp_dir(path: Path) -> bool:
    temp = Path(tempfile.gettempdir()).resolve()
    resolved = path.resolve()
    return resolved != temp and temp in resolved.parents


def prepare_data_dir(data_dir: Path, fresh: bool) -> None:
    """Make `data_dir` ready, marking a folder this module made. `fresh` empties it first, but only
    when it is somewhere under the system temp folder or carries this module's own marker: a typo
    must never delete the author's books (SystemExit says why it refused)."""
    data_dir = Path(data_dir)
    marker = data_dir / MARKER
    if fresh and data_dir.exists():
        if not (_under_temp_dir(data_dir) or marker.is_file()):
            raise SystemExit(
                f"Refusing to empty {data_dir}: it is not under {tempfile.gettempdir()} and was not "
                "made by this server. Choose a folder in the temp folder, or empty it yourself."
            )
        shutil.rmtree(data_dir)
    existed = data_dir.exists()
    data_dir.mkdir(parents=True, exist_ok=True)
    if not existed or not any(data_dir.iterdir()):
        marker.write_text("made by bookcreator.testing.serve; --fresh may empty this folder\n", encoding="utf-8")


def main(port: int, token: str, data_dir: str | Path, fresh: bool = False) -> None:
    """Serve until interrupted. `fresh` empties `data_dir` first (a clean run every time), see
    `prepare_data_dir`."""
    data_dir = Path(data_dir)
    prepare_data_dir(data_dir, fresh)
    ctx = build_context(data_dir)
    config = uvicorn.Config(
        create_app(ctx, token, port),
        host=HOST,
        port=port,
        log_level="warning",
        access_log=False,
        ws="websockets-sansio",
    )
    try:
        uvicorn.Server(config).run()
    finally:
        ctx.shutdown()


def _cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--fresh", action="store_true", help="empty the data folder first")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    main(args.port, args.token, args.data_dir, args.fresh)


if __name__ == "__main__":
    _cli()
