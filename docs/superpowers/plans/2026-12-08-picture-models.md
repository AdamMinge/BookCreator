# Picture Models Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure candidate local picture models on the author's 8 GB card. Then offer the winners next to FLUX.2 klein 4B, as a picture model chosen in Settings and kept per book.

**Architecture:**
- **Spike.** A spike (Task 1) measures the candidates with the app's real prompts and the app's real checker, and picks the models.
- **Registry and worker.** A registry (`images/picture_models.py`) describes every model. The GPU worker builds the requested model's pipeline through its family.
- **Downloads.** The download worker installs any registry model into its own folder.
- **Pictures and books.** A picture records the model it was made with. The book's model enters staleness only when it is not klein 4B, so pins and old books stay unchanged.

**Tech Stack:** Python 3.12, diffusers / torch / bitsandbytes (the `local` extra), FastAPI, Svelte 5 + TS, Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-08-picture-models-design.md`

## Global Constraints

- `tests/test_fingerprint_pins.py` is unchanged; `PROMPT_VERSION` is not bumped. A new field enters fingerprint inputs only when it is not the default (klein 4B, `""`).
- Old `book.yaml` and prefs files load; models stay `extra="forbid"`; `local_engine: ""` always means klein 4B.
- Tests use fake providers only; no test downloads a model or needs a GPU.
- Nothing downloads until the author presses Install. The app never asks for or stores a Hugging Face token.
- A model that cannot run reliably on 8 GB is not offered. Klein 4B always stays, as "Fast".
- UI copy: plain words; WCAG (text ≥ 4.5:1, every control labelled); the in-page `Select` for choices.
- Never write to `output/` (read only) or `~/.ollama`. Never stop another program that uses the GPU.
- Commit with explicit paths. End commit messages with "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>".
- Full check: `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test`.

## Review Focus

1. **A book whose model is not installed** (the model was removed, or the book came from another computer) shows "Install <model> in Settings" at Illustrations. It never silently uses another model, and the batch never starts and then fails. Test: Task 5.
2. **Remove while busy.** Removing a model while a batch uses it is refused with a clear message. The worker never has its files deleted under it. Test: Task 4.
3. **Interrupted downloads.** A download cancelled, or failing with 401/403 (gated), leaves the status "partial" or "needs a licence". It never reads as "installed". Test: Task 4.
4. **Old pictures stay up to date.** A book on klein 4B with old pictures (no engine recorded) shows nothing out of date. A book switched to another model shows its pictures and designs as out of date, and switching back makes them up to date again. Test: Task 3.
5. **LoRA on another model.** A style whose LoRA is made for klein 4B, used with another model, makes pictures without the LoRA and shows the note. It never fails the batch. Test: Task 2.

---

### Task 1: Spike: measure the candidate picture models

**Files:**
- Create: `scripts/spike_picture_models.py`, `docs/superpowers/notes/2026-12-08-picture-model-spike.md`.

- [ ] **Step 1: Confirm the candidates.** Check Hugging Face model cards and the diffusers docs for each candidate:
  - FLUX.2 klein 4B (baseline, today's settings);
  - FLUX.2 klein base 4B;
  - Qwen-Image-Edit-2511, or a newer Qwen-Image edit model;
  - any newer model that takes several reference images and has a diffusers pipeline. Reports name "FLUX 3 klein" and "HiDream-O1"; include them only if confirmed.

  Klein 9B is skipped, because there is no Hugging Face login. For each, record the repo, pinned revision, licence, gated status and size.
- [ ] **Step 2: Download into a scratch folder.** Use `~/.cache/bookcreator-t8/models/` with pinned revisions, never the app's own models folder. Bump `torch`/`diffusers`/`bitsandbytes` or add `gguf` only if a candidate needs it, and record the bump.
- [ ] **Step 3: Run the test set on each candidate.** Use 3 fixed seeds, the same for all candidates, and quality presets fast/balanced/best (or the model's own equivalents). Build every prompt with the app's `images/prompts.py` from four small fixed test books:
  - two boys (faces across scenes);
  - a woman and her real-animal dog (`animal_body: real`);
  - a comic scene with two people and a cat;
  - one scene in a watercolour style.

  For each candidate, make the references itself first (design → references → scenes). Then run the app's real checker (`images/checker.py`, through the engine in `~/.cache/bookcreator-t6`) on every scene. Only one model may be on the card at a time.
- [ ] **Step 4: Record per candidate:**
  - seconds per picture per preset;
  - peak VRAM (sampled with `nvidia-smi`) and peak RAM;
  - download size, licence and gated status;
  - checker pass rate;
  - any out-of-memory failures in three full runs;
  - a read-through on: cast right, real animals, consistency, detail and style.

  Write a side-by-side HTML comparison sheet to `/tmp/claude-1000/s/169074202270/scratchpad/picture-spike/index.html`.
- [ ] **Step 5: Pick.** A model is offered only if all of these hold:
  - no OOM in 3 runs;
  - a checker pass rate at least klein 4B's;
  - at most about 180 s per picture at Balanced;
  - no worse than klein 4B on cast, animals and consistency, and better on detail or style.

  Klein 4B stays as "Fast". Record each offered model's registry facts: repo, revision, file list with sizes, family, quantization/offload, presets (steps, size, ref_size, guidance), max references, LoRA base, label, licence line, gated flag and licence link. **If no candidate passes, write that plainly; the plan stops after this task.**
- [ ] **Step 5b: GPU etiquette.** If more than 1 GB of the card is used by another program, wait and recheck every 5 minutes, for at most 2 hours per attempt. Never stop another program. Record the waits.
- [ ] **Step 6: Commit** the script and the notes: `docs: picture model spike`.

### Task 2: The picture-model registry and model families in the worker

**Files:**
- Create: `src/bookcreator/images/picture_models.py`. If a family does not fit in `local.py`, also create `src/bookcreator/images/families/<family>.py` for it.
- Modify: `src/bookcreator/images/local.py` (klein becomes a registry entry; `local_capabilities`, `quality_settings` and `local_options` read the entry), `src/bookcreator/images/engine_options.py`, `src/bookcreator/jobs/gpu_worker.py` (a request carries the engine id; the worker releases the loaded model before loading another), `pyproject.toml` (only the bumps Task 1 recorded).
- Test: `tests/test_local.py`, `tests/test_picture_models.py`.

**Interfaces:**
- Produces:
  - `PictureModel` (a frozen dataclass): `id: str`, `name: str`, `label: str`, `licence: str`, `licence_url: str`, `gated: bool`, `repo: str`, `revision: str`, `files: dict[str, int]`, `family: str`, `presets: dict[str, dict]` (keys fast/balanced/best, each with steps/size/ref_size/guidance/label), `max_refs: tuple[tuple[int, int], ...]`, `lora_base: str`, `seconds_per_picture: dict[str, float]`.
  - `MODELS: dict[str, PictureModel]`, `DEFAULT_ID = "flux2-klein-4b"`, and `RECOMMENDED_ID`, the spike's pick.
  - `model_for(engine: str) -> PictureModel`: `""` → klein 4B. An unknown id raises `GenerationError(..., "invalid")` with today's message wording.
  - `local_options(spec)` gains `"engine": <id>` only when `spec.generation.local_engine != ""`.
- [ ] **Step 1: Write the failing tests.**
  - Klein 4B's entry equals today's constants: repo, revision, files and presets.
  - `model_for("")` is klein 4B; `model_for("sdxl")` raises the existing message.
  - `quality_settings` uses the book's model presets.
  - `local_options` for a `""` book is unchanged byte for byte, and gains `engine` for another model.
  - The worker, given requests for two engines in a row, releases the first pipeline before building the second. Use a fake family.
  - **LoRA on another model:** a style LoRA whose `base` (missing means klein 4B) differs from the model's `lora_base` is dropped from the options, and `lora_note(spec) -> str | None` returns "This style's LoRA is made for FLUX.2 klein 4B; it is not used with <name>."
  - Each spike-picked model has an entry with the Task 1 values.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3: Implement.** Use the Task 1 notes for each picked family's pipeline build (quantization, offload, references, guidance). Add `style.local.base: str = ""`, accepted by `lora_problems`.
- [ ] **Step 4:** Run the full check. On a free GPU, also make one klein 4B picture through the worker with the same seed as before. It must be visually equal, and its time within ±10%. Commit: `feat(images): a registry of local picture models`.

### Task 3: Pictures record their model; staleness and per-book choice

**Files:**
- Modify: `src/bookcreator/core/staleness.py` (`_quality_value`, `recorded_quality`, `local_quality`), `src/bookcreator/core/staleness_view.py` (designs/references follow the same rule), `src/bookcreator/settings/prefs.py` (fresh prefs get `RECOMMENDED_ID`; existing `""` is kept), `src/bookcreator/services/books.py` or wherever `new_book` copies prefs.
- Test: `tests/test_staleness*.py`, `tests/test_settings.py`, `tests/test_fingerprint_pins.py` (unchanged, must pass).
- [ ] **Step 1: Write the failing tests.**
  - A picture's recorded quality includes `engine` from `metadata["local"]["engine"]`; a missing value means klein 4B. `local_quality(spec)` includes `engine` only when `local_engine != ""`.
  - A `""` book with old pictures (no engine recorded) has nothing stale.
  - Switching the book to another model makes its pictures, designs and references stale, with the changed-inputs reason "picture model". Switching back makes them up to date again.
  - A freshly created prefs file has `local_engine == RECOMMENDED_ID`. An existing prefs file with `""` keeps `""`.
  - Copies of the real books (from `output/` into the scratchpad, read-only) load with staleness unchanged.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Commit: `feat: pictures record their model; changing a book's model marks them out of date`.

### Task 4: Install, remove and status for each picture model

**Files:**
- Modify: `src/bookcreator/images/local_setup.py` (download any registry entry into `models_dir/<id>`; klein keeps its current folder; statuses), `src/bookcreator/api/routes/local.py` (per-model routes).
- Test: `tests/test_local.py`, plus an API test file.

**Interfaces:**
- Produces:
  - `GET /local/models` returns `[{id, name, label, licence, licence_url, gated, size_bytes, status: "not_installed"|"partial"|"installed"|"needs_licence", downloading: bool}]`.
  - `POST /local/models/{id}/install` with `{size_bytes}`.
  - `POST /local/models/{id}/install/cancel`.
  - `DELETE /local/models/{id}`, which refuses with 409 while a batch uses that model.
  - Events `{"type": "local_download", "model": id, state, done, total, message}`.
  - The existing `/local/download*` routes stay, as klein's.
- [ ] **Step 1: Write the failing tests.**
  - Statuses are computed from the files present.
  - A gated download that fails with 401/403 gives `needs_licence`, with the message "Accept the licence at <licence_url> and sign in with `hf auth login`, then press Install."
  - A cancel leaves `partial`.
  - Klein's files in today's folder read as `installed`, with no new download.
  - Remove deletes only that model's folder.
  - Remove while a batch of any open book uses the model gives 409.
  - The download subprocess gets no token argument and no token variable from the app.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Commit: `feat(local): install, remove and status for each picture model`.

### Task 5: Settings, Book settings, Illustrations and the batch estimate

**Files:**
- Modify: `web/src/components/LocalEngineSection.svelte` (model rows and the Select), `web/src/routes/Settings.svelte`, `web/src/routes/steps/BookSettings.svelte` (the model Select, quality labels from the model, the switch warning, the LoRA note), `web/src/routes/steps/Illustrations.svelte` (an install hint and disabled "Make pictures" when the book's model is not installed), `web/src/components/BatchConfirm.svelte` (time from `seconds_per_picture`), `web/src/lib/api.ts`, `types.ts`, the forms, the fixtures. Backend: whatever route the hint and the estimate need.
- Test: vitest files for each component; an e2e step that opens Settings and Book settings with two models listed.
- [ ] **Step 1: Write the failing tests.**
  - **Settings.**
    - It lists each model with name, label, size, licence line, Install/Remove and progress, and the gated note when it applies.
    - The "Picture model" Select offers only installed models and marks the recommended one with "(recommended)".
  - **Book settings.**
    - It has the same Select, plus quality labels from the chosen model.
    - Changing the model shows: "Pictures and character designs made with the old model will be marked as out of date."
    - It shows the LoRA note from `lora_note`.
  - **Illustrations.** With the book's model not installed, it shows "Install <name> in Settings" with a button, and "Make pictures" is disabled, linked by `aria-describedby`.
  - **Backend refusal.** A picture batch, design or reference request for a book whose model is not installed is refused before any work starts (409, "Install <name> in Settings"). It never falls back to klein 4B (pytest).
  - **BatchConfirm.** It shows an estimated time from the model's `seconds_per_picture` for the book's quality.
  - **Free-text field.** No free-text picture model field remains.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Take screenshots of Settings, Book settings and Illustrations (not installed) into `/tmp/claude-1000/s/169074202270/scratchpad/picture-t5/`, and look at them. Commit: `feat(web): choose the picture model in Settings and per book`.

### Task 6: README and a real batch

**Files:** `README.md`.
- [ ] **Step 1: README.**
  - The picture models table: name, label, size, licence (personal use where it applies), speed on an 8 GB card.
  - How to install and switch.
  - Gated models need `hf auth login`, and the app never stores a token.
  - Switching a book's model marks its pictures as out of date.
- [ ] **Step 2: A real batch.** When the GPU is free, run a real picture batch with the recommended model on a scratch book (never `output/`): 1 character design and 2 scenes, including the checker. Record the times and a note on how the pictures look in the spike notes.
- [ ] **Step 3: Commit** the README and the notes: `docs: picture models in the README`.

---

## Final: whole-branch review and evidence

- [ ] One fresh whole-branch review on the most capable model, with this plan and the spec. One fix wave, then one scoped re-review.
- [ ] Full verification; report the counts.
- [ ] `superpowers:finishing-a-development-branch`. Do not push or merge without the author's instruction.
