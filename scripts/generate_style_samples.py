"""Generate the built-in style sample pictures with the local GPU engine (a one-off script).

    uv run --extra local python scripts/generate_style_samples.py [--only ID ...] [--out DIR]

For each built-in style it builds a throwaway book, asks the app's own prompt builder
(`images.prompts.scene_request`) for the same neutral scene with no references, and makes the
picture with the app's own local provider (`images.local.make_provider`, a `GpuWorkerClient`)
at the Balanced quality setting. The result is downscaled to 512 px on its long side (Pillow
LANCZOS), stripped of all metadata, and saved to `src/bookcreator/presets/builtin/samples/<id>.png`.
The style's `sample:` field is set to `samples/<id>.png`.

It needs the `local` extra and the downloaded model, and uses the GPU only. Nothing is paid for.
"""

from __future__ import annotations

import argparse
import io
import re
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image

from bookcreator.core.models import (
    BookSpec,
    GenerationSettings,
    Illustration,
    Page,
    PagePlan,
    Panel,
    StoryInputs,
)
from bookcreator.core.store import BookStore
from bookcreator.images.local import default_models_dir, make_provider
from bookcreator.images.prompts import scene_request
from bookcreator.presets.loader import BUILTIN_DIR, list_formats, list_styles

SCENE = (
    "a child and a grandparent reading a picture book under a tree on a sunny afternoon, "
    "a small dog nearby"
)
QUALITY = "balanced"  # 4 steps, 1024 px
LONG_SIDE = 512
SAMPLES = BUILTIN_DIR / "samples"
STYLES = BUILTIN_DIR / "styles"

# The seed that made each committed sample. 7 is the first try; a style whose picture showed
# lettering (a book is in the scene, and klein invents pseudo-text on covers) was redone with
# seed 8, then 9: at most 3 tries per style, the cleanest one kept. Tries made:
#   anime-film  7 (caption lines in the book), 8 (clean, kept), 9 (clean)
#   flat-vector 7 (clean, kept)
#   ink-comic   7, 8, 9 all show pseudo-lettering on the book; 8 kept (smallest, least readable)
#   storybook   7 (pseudo-title), 8 (pseudo-title), 9 (clean, kept)
#   watercolor  7 (letter-like scribbles on the shirt), 8 (kept: only a faint mark on a cover),
#               9 (scribble signature bottom right)
SEEDS: dict[str, int] = {
    "anime-film": 8,
    "flat-vector": 7,
    "ink-comic": 8,
    "storybook": 9,
    "watercolor": 8,
}


def make_store(root: Path, style) -> BookStore:
    fmt = next(f for f in list_formats(root / "user") if f.kind == "picture_book")
    spec = BookSpec(
        id="style-sample", title="Style sample", page_size=fmt.default_page_size,
        story=StoryInputs(), characters=[], style=style, format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="gpt-image-1",
            local_engine="", local_quality=QUALITY,
        ),
    )  # fmt: skip
    store = BookStore.create(root / "book", spec)
    scene = Illustration(id="scene-sample", description=SCENE, aspect_ratio=1.0, cast=[])
    page = Page(
        id="pg-sample", template="image_above_text",
        panels=[Panel(id="pn-sample", beat_ids=["b1"], illustration_id=scene.id)],
    )  # fmt: skip
    store.save_revision("plan", PagePlan(pages=[page], illustrations=[scene]))
    return store


def to_sample(png: bytes) -> bytes:
    """512 px on the long side, LANCZOS, no metadata."""
    with Image.open(io.BytesIO(png)) as img:
        img = img.convert("RGB")
        scale = LONG_SIDE / max(img.size)
        size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        small = img.resize(size, Image.Resampling.LANCZOS)
    clean = Image.frombytes("RGB", small.size, small.tobytes())
    # a fresh image built from the pixels alone: no info, no EXIF, no text chunks
    out = io.BytesIO()
    clean.save(out, "PNG", optimize=True)
    return out.getvalue()


def set_sample_field(style_id: str) -> None:
    path = STYLES / f"{style_id}.yaml"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^sample:.*$", f"sample: samples/{style_id}.png", text, count=1)
    path.write_text(text, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="style ids to make (default: all)")
    ap.add_argument("--seed", type=int, help="override the recorded seed (for a retry)")
    ap.add_argument("--out", default=str(SAMPLES), help="folder for the PNGs")
    ap.add_argument("--no-yaml", action="store_true", help="do not touch the style files")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    work = Path(tempfile.mkdtemp(prefix="style-samples-"))
    try:
        styles = {s.id: s for s in list_styles(work / "user")}
        wanted = args.only or sorted(SEEDS)
        provider = None
        for style_id in wanted:
            store = make_store(work / style_id, styles[style_id])
            request = scene_request(store.spec, store, "scene-sample")
            assert not request.references
            request.seed = args.seed if args.seed is not None else SEEDS[style_id]
            if provider is None:
                provider = make_provider(store.spec, default_models_dir())
            print(f"--- {style_id} seed={request.seed} {request.width}x{request.height}")
            print(request.prompt)
            started = time.monotonic()
            result = provider.generate(request)
            seconds = time.monotonic() - started
            (out / f"{style_id}.png").write_bytes(to_sample(result.png))
            print(f"{style_id}: {seconds:.1f} s, settings={result.settings}", flush=True)
            store.close()
            if not args.no_yaml:
                set_sample_field(style_id)
        if provider is not None:
            provider.release()
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
