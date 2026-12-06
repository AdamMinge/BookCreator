"""The built-in styles ship with a real sample picture each, and the app serves it (behind the token)."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.presets.loader import BUILTIN_DIR, list_styles
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

TOKEN = "t0ken-for-tests"
PORT = 5557
BASE = f"http://127.0.0.1:{PORT}"
STYLE_IDS = ["anime-film", "flat-vector", "ink-comic", "storybook", "watercolor"]


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic", books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets"
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as c:
        c.headers.update({"X-BookCreator-Token": TOKEN})
        yield c
    ctx.shutdown()


def test_every_builtin_style_names_a_sample_picture_that_exists(tmp_path):
    styles = {s.id: s for s in list_styles(tmp_path)}
    assert sorted(styles) == STYLE_IDS
    for style_id in STYLE_IDS:
        assert styles[style_id].sample == f"samples/{style_id}.png"
        assert (BUILTIN_DIR / "samples" / f"{style_id}.png").is_file()


@pytest.mark.parametrize("style_id", STYLE_IDS)
def test_a_builtin_sample_is_a_clean_512_px_png(style_id):
    path = BUILTIN_DIR / "samples" / f"{style_id}.png"
    with Image.open(path) as img:
        assert img.format == "PNG" and max(img.size) == 512
        assert not img.info and not img.getexif()  # no metadata (prompts, tool versions, ...)
    assert path.stat().st_size < 1_000_000


def test_the_api_serves_each_builtin_sample_with_the_token(client):
    for style in client.get("/api/presets").json()["styles"]:
        assert style["sample_url"] == f"/api/presets/samples/{style['id']}.png"
        served = client.get(style["sample_url"])
        assert served.status_code == 200 and served.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(served.content)).size[0] <= 512
    assert client.get("/api/presets/samples/storybook.png", headers={"X-BookCreator-Token": ""}).status_code in (
        401,
        403,
    )
