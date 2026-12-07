# Local only: a local story model, no paid providers — design

Date: 2026-12-07. Sub-project 2 of 5. The author chose "A. Remove every paid provider" and
pre-approved the remaining decisions ("i approve your action so no wait for me"); the calls made
here are marked as such.

## Why

The author wants to make whole books on this computer without paying anyone. Today the story
text needs Anthropic, OpenAI or the Codex CLI (all paid), and pictures can use OpenAI (paid).
Ollama is supported for text but must be installed and configured by hand.

## Goals

1. Story text (outline, story, page plan, "Write from description") comes from a local model run
   by the app's local AI engine (the app-managed Ollama of the scene-stability design, §4b).
2. A choice of tested story models in Settings, each labelled by its trade (faster / better
   writing, slower), installed with one button.
3. The app has no paid provider left: no OpenAI (text or pictures), no Anthropic, no Codex CLI,
   no API-key settings, no "may be charged" wording.
4. Books made before this change open and keep working: their pictures and references stay up
   to date; a book that named a removed provider now uses the local ones.

## Non-goals

- A new picture model (sub-project 3), page text styling (sub-project 4).
- Fine-tuning or training any model.
- Deleting API keys the author stored in the OS keyring (the app stops reading them; the README
  says how to remove them).

## Anti-goals

- A story request that fails with "out of memory" because pictures are being made.
- Existing books reading as out of date.
- Any request leaving the computer for story or pictures.

## Constraints

- 8 GB GPU shared with the picture engine (FLUX.2 klein, up to ~7.6 GB in a batch) and the
  picture checker. Story models in 4-bit GGUF: ~5–6 GB for 8–9B models.
- `tests/test_fingerprint_pins.py` unchanged; `PROMPT_VERSION` not bumped. Staleness logic that
  reads an old "openai" provider value (`recorded_provider`, `photo_paths_used`) keeps working
  for old books.
- Old `book.yaml` with `text_provider: anthropic|openai|codex|ollama` or `image_provider: openai`
  loads; old prefs files load.
- Tests use fake providers only.

## Approaches considered

- **Runtime for the story model:** (a) the app-managed Ollama, shared with the checker —
  GGUF 4-bit, JSON mode, model pulls with progress, CPU offload when the GPU is busy (**chosen**,
  my call); (b) transformers in the GPU worker — no extra runtime but slower generation, NF4,
  and our own download/streaming code; (c) llama-cpp-python — CUDA wheels are a build burden.
- **Old providers:** remove the code (**chosen by the author**, "A") vs. hide behind a switch.

## Design

### 1. One text provider: "local"

- `text_provider` becomes `"local"` for every book and in prefs. Loading maps any other value
  (anthropic, openai, codex, ollama) to "local"; `text_model` becomes the chosen story model id
  (an Ollama-era free model name is kept when the engine has that model installed, else the
  default story model).
- The backend is the existing Ollama client (`text/ollama.py`), pointed at the engine's URL,
  with `format: "json"` for the JSON-answer calls, `stream: true` (progress to the UI as words
  written), a timeout of 30 minutes, and the model's recommended options.
- Before a story request: an idle picture worker is released. If a picture batch is running,
  the request runs with the model on the CPU (`num_gpu: 0`) — slower, never out of memory — and
  the Story step says "Pictures are being made, so the story is written more slowly."
  A picture batch that starts while a story request runs on the GPU waits for it to finish
  (the shared GPU hand-off of the engine).

### 2. Story models

- A fixed list in `engine/models.py` with purpose "story". Task 1 of the plan is a measured
  spike that picks 2–3 of these candidates by Polish and English story quality, valid-JSON rate
  through the real planner prompts, words per second and peak memory:
  `qwen3:8b`, `qwen3.5:9b` (if published), `gemma3:12b` (partly on the CPU), and the Polish
  model Bielik 11B (an Ollama-hub GGUF build) — tags confirmed against the Ollama library.
- Settings, "Story model": a `Select` of the installed story models with their labels (e.g.
  "Qwen3 8B — faster", "Gemma 3 12B — better writing, slower"), and the model rows of the
  "Local AI engine" section with Install/Remove. A book uses the app's chosen story model unless
  its own setting names another installed one.
- Thinking modes are off for JSON calls unless the spike shows they help.

### 3. Removing paid providers

- Delete: `text/anthropic.py`, `text/openai.py`, `text/codex.py`, `images/openai.py`, the
  `anthropic` dependency, the Secrets section and API-key routes, the OpenAI options in book
  settings and prefs (`openai_model`, `openai_quality`, `openai_concurrency`), provider pickers,
  cost wording ("may be charged", estimates in money) and `use_photos_with_openai` controls.
- Keep for loading only (ignored, never written by new code): `use_photos_with_openai` and the
  OpenAI fields of `GenerationSettings` where old files carry them (dropped on the next save
  only if that does not change a fingerprint; else kept).
- `image_provider` is "local" for every book; an old "openai" value loads as "local".
- Request limits stay (they stop runaway batches); their wording loses money.
- First run: with no engine or no story model, the Story step shows "Install the local AI
  engine and a story model in Settings" with a button that opens that section.
- README: providers section rewritten (local only), privacy section updated, how to remove old
  keys from the keyring.

## Evaluation

The story-model spike writes the same short book (12 pages, Polish and English, a girl and her
dog) through the app's real outline → story → plan calls with each candidate, and records:
valid answers on the first try, retries, total time, words per second, peak GPU memory, and a
read-through quality note per language. Pass for the default: ≥ 90% valid first answers, the
whole book in ≤ 15 minutes, Polish without obvious grammar errors in a read-through.

## Left to the builder

- Exact labels and the story progress wording.
- How the old-provider migration is written (a model validator on load is expected).
- Which `GenerationSettings` fields can be dropped without changing fingerprints (check the
  pins).

## Calls I made (for the author to check)

- The app's own Ollama runs both the story model and the picture checker.
- While pictures are being made, the story is written on the CPU instead of waiting.
- Old API keys stay in the keyring until the author removes them; the app no longer reads them.
- The picture engine's Python packages stay an install option (`uv sync --extra local`) for
  development speed; the README makes it the normal install.
