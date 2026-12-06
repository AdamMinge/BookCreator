# BookCreator

Make custom printed children's picture books: story idea + photos of the children in,
print-ready PDF out. Images are drawn **locally** (free, photos never leave your machine) in a
soft, simple picture-book style.

## Setup

Needs an NVIDIA GPU (8 GB VRAM is enough), [uv](https://docs.astral.sh/uv/), and the WeasyPrint
system libraries (on Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`).

```bash
uv sync --extra local     # Python 3.12 is pinned; drop --extra local for OpenAI images only (no torch)
cp .env.example .env      # then add OPENAI_API_KEY or ANTHROPIC_API_KEY (or skip it and use Codex CLI)
```

`--extra local` installs the pinned local GPU stack (torch 2.15 with CUDA, diffusers, bitsandbytes,
...). A plain `uv sync` removes it again, so keep passing `--extra local` (also to `uv run`).
The local model (FLUX.2 klein 4B, about 16 GB) is never downloaded by itself: Settings > Image AI >
Local GPU engine shows what is installed and has the Download button (it can be cancelled and
continued later). Without the extra, the app runs with OpenAI images and says what to install.

## Usage — guided mode (recommended)

```bash
uv run bookcreator
```

One command walks you through everything and can be stopped and resumed any time (run it again and pick the book):

1. **The children** — a photo, a short description (hair, eyes, skin) and a fixed outfit for each child. It checks that a face is found, draws three storybook previews, and you pick the best.
2. **The story** — tell it the idea; it writes the pages. You can accept, ask for another version, or edit the text.
3. **The pictures** — it draws every page locally (about 30 s each).
4. **Check the pictures** — it opens the folder; redraw any pages you don't like.
5. **The book** — it builds `books/<name>/build/book.pdf` and opens it.

Run it from the folder where you want a `books/` folder to live.

### Choosing the story writer and API keys

Put keys in a `.env` file in the folder you run `bookcreator` from (copy `.env.example`; it is git-ignored). A per-user
`~/.config/bookcreator/.env` also works, and real environment variables always win over both. Keys are never printed.

The first time, the wizard uses whatever it finds, in this order: Anthropic API key, OpenAI API key, or your
**Codex CLI login** (no API key needed). If several are available it asks and remembers the choice in
`~/.config/bookcreator/settings.yaml`. Set `BOOKCREATOR_TEXT_PROVIDER=openai` (or `anthropic`, `codex`, `ollama`) to override.

## Usage — single commands (for scripting)

```bash
uv run bookcreator init max-and-leo --title "Max and Leo" --language en     # -> books/max-and-leo
cd books/max-and-leo
uv run bookcreator character add Max ~/photos/max.jpg --description "blond bowl-cut hair, brown eyes" --outfit "blue striped shirt"
uv run bookcreator character add Leo ~/photos/leo.jpg --description "dark curly hair, dark eyes" --outfit "light blue shirt"
uv run bookcreator character approve Max 2
uv run bookcreator story "Max and Leo find a lost kitten in the forest" --pages 12 --provider codex
uv run bookcreator illustrate                       # all pages; re-run skips unchanged ones
uv run bookcreator illustrate --scene 7             # redraw just page 7 (new random seed)
uv run bookcreator build                            # -> build/book.pdf
uv run bookcreator status                           # what exists, what to do next
```

Every command also accepts `--book <folder>` instead of running inside the book folder.

## Development: test mode with fake providers

`BOOKCREATOR_FAKE_PROVIDERS=1 uv run bookcreator` starts the desktop app with fake text and image
providers: no keys, no GPU and no cost, so a whole book (characters, story, pages, pictures,
layout, PDF) can be walked through. The text is a deterministic stand-in and every picture is a
flat colour that changes with each version. The window shows a "Test mode: fake providers" banner
and a warning is logged. **Development only**: it is read in one place (`context.default_context`),
exactly `1` switches it on, and it is off by default.

## Notes

- All text is typeset by the layout step, never drawn by the image model, so you can edit any
  line in `scenes/*.yaml` and re-run `build` without redrawing.
- Scenes hold 1-3 children, placed `left | center | right`. Keep `image.action` short and concrete.
- Only the story idea, first names and appearance text go to the story model. Photos never do.
- Page sizes: `square21` (21x21 cm) and `a5`, with 3 mm bleed; images are upscaled to 300 DPI.
- Tests: `uv run pytest` (no GPU needed); `uv run pytest -m gpu` for the real-model tests.
