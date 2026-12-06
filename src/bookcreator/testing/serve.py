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
from pathlib import Path

import uvicorn

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, use_fake_providers
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.settings.secrets import Secrets

HOST = "127.0.0.1"


def build_context(data_dir: Path) -> AppContext:
    """A context whose files all live in `data_dir`, running on the fake providers."""
    data_dir = Path(data_dir)
    config = data_dir / "config"
    prefs = Preferences(
        text_provider="anthropic",  # the fake text backend ignores it; the book just needs a name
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
    return use_fake_providers(ctx)


def main(port: int, token: str, data_dir: str | Path, fresh: bool = False) -> None:
    """Serve until interrupted. `fresh` empties `data_dir` first (a clean run every time)."""
    data_dir = Path(data_dir)
    if fresh and data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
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
