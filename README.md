# BookCreator

A desktop app for making picture books and comics with AI. You describe the characters, the app
writes the story and the pages, makes the pictures, lays out the text and exports a PDF.

It runs on your computer in its own window. Pictures are made either with OpenAI (paid, needs a
key) or by a local GPU engine (free, nothing leaves your computer). The story is written by
Anthropic, OpenAI, a logged-in Codex CLI or a local Ollama model.

## Install

You need:

- [uv](https://docs.astral.sh/uv/) (it installs the pinned Python 3.12 by itself)
- [Node.js](https://nodejs.org/) 20 or newer, to build the interface once
- the WeasyPrint system libraries (Debian/Ubuntu: `sudo apt install libpango-1.0-0 libpangoft2-1.0-0`)
- for the local image engine only: an NVIDIA GPU with 8 GB or more of memory

```bash
uv sync                        # add --extra local for the local GPU engine (see below)
npm --prefix web ci            # the interface's dependencies
npm --prefix web run build     # builds the interface into src/bookcreator/web_dist
```

## Run

```bash
uv run bookcreator             # add --debug to log what the app does, including window closing
```

To start it from the application menu, run `packaging/install-desktop-entry.sh` once (after
`uv sync`). It writes `~/.local/share/applications/bookcreator.desktop`, pointing at this
checkout's `.venv/bin/bookcreator`, and installs an icon. Nothing is installed system-wide.

## Settings and keys

Open Settings in the app. There you choose the folder for your books, the language and defaults,
which text and image providers to use, and the keys.

- **Keys** are kept in the operating system's keyring and are never shown again or written to a
  file. Environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) win over the keyring. On a
  computer without a working keyring the app says so and offers to keep the key for this session
  only: it is forgotten when the app closes.
- **Codex CLI** needs no key if `codex` is installed and logged in.
- **Your data**: books are folders in the books folder (default `~/Documents/BookCreator`), made
  of plain files. Preferences and your own style and format presets are in
  `~/.config/bookcreator`. Photos stay on this computer unless you tick "Use photos with OpenAI"
  for a character.

Style and format presets can be duplicated, edited and deleted under Presets. The built-in ones
are read-only. A book keeps its own copy of its presets, so editing a preset changes nothing in
an existing book until you choose "Update from preset" in the book's settings, which says which
pictures that makes out of date.

## Local GPU engine (optional)

```bash
uv sync --extra local          # torch with CUDA, diffusers, bitsandbytes ... (large)
uv run --extra local bookcreator
```

A plain `uv sync` removes the extra again, so keep passing `--extra local`.

Settings > Image AI > Local GPU engine shows what is ready and what is missing: the GPU, the
installed packages and the model. The model (FLUX.2 klein 4B, about 16 GB) is never downloaded
by itself: press Download, which can be cancelled and continued later.

- **Quality** is Fast, Balanced or Best: more detail takes more time and memory.
- **Characters**: at most 3 characters in one picture. Four fit in memory but came out wrong in
  every try on an 8 GB card, so the app refuses them and says so.
- A book that uses the local engine never falls back to OpenAI: if something is missing, it says what.

## Limits

- Reference pictures reduce inconsistency between pages, but they do not guarantee that a
  character looks the same everywhere. Look at every picture and choose; nothing is chosen for you.
- The PDF is for printing at home or at a print shop that accepts RGB PDFs. There is no PDF/X and
  no CMYK conversion.

## Development

```bash
uv run pytest -q                           # backend tests; no keys, no GPU, nothing paid
npm --prefix web test                      # interface tests
npm --prefix web run check                 # types
npx --prefix web playwright test           # end to end: two whole books in a real browser
```

The end-to-end tests start `bookcreator.testing.serve` with fake providers and a temporary data
folder; install the browser once with `npx --prefix web playwright install chromium`.

`BOOKCREATOR_FAKE_PROVIDERS=1 uv run bookcreator` starts the desktop app with fake text and image
providers (no keys, no GPU, no cost) and a "Test mode" banner; books made in it are marked
"Made in test mode". **Development only**: it is read in one place (`context.default_context`),
exactly `1` switches it on, and it is off by default.
