# BookCreator

Make custom printed children's picture books: story idea + photos of the children in,
print-ready PDF out. Images are drawn **locally** (free, photos never leave your machine) in a
soft, simple picture-book style.

## Setup

Needs an NVIDIA GPU (8 GB VRAM is enough), [uv](https://docs.astral.sh/uv/), and the WeasyPrint
system libraries (on Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`).

```bash
uv sync --extra local --group dev     # Python 3.12 is pinned
# story writer: Codex CLI login, or OPENAI_API_KEY, or ANTHROPIC_API_KEY, or a local Ollama model
```

The first `illustrate` or `character add` downloads about 10 GB of models to the Hugging Face cache.

## Usage

```bash
uv run bookcreator init max-and-leo --title "Max and Leo" --language en     # -> books/max-and-leo
cd books/max-and-leo
uv run bookcreator character add Max ~/photos/max.jpg --description "blond bowl-cut hair, brown eyes" --outfit "blue striped shirt"
uv run bookcreator character add Leo ~/photos/leo.jpg --description "dark curly hair, dark eyes" --outfit "light blue shirt"
uv run bookcreator character approve Max 2          # pick the preview you like
uv run bookcreator story "Max and Leo find a lost kitten in the forest" --pages 12
#   -> scenes/001.yaml ... edit them by hand if you like
uv run bookcreator illustrate                       # all pages; re-run skips unchanged ones
uv run bookcreator illustrate --scene 7             # redraw just page 7 (new random seed)
uv run bookcreator build                            # -> build/book.pdf
uv run bookcreator status                           # what exists, what to do next
```

Every command also accepts `--book <folder>` instead of running inside the book folder.

## Notes

- All text is typeset by the layout step, never drawn by the image model, so you can edit any
  line in `scenes/*.yaml` and re-run `build` without redrawing.
- Scenes hold 1-3 children, placed `left | center | right`. Keep `image.action` short and concrete.
- Only the story idea, first names and appearance text go to the story model. Photos never do.
- Page sizes: `square21` (21x21 cm) and `a5`, with 3 mm bleed; images are upscaled to 300 DPI.
- Tests: `uv run pytest` (no GPU needed); `uv run pytest -m gpu` for the real-model tests.
