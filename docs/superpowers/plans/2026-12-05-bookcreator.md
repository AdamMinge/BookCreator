# BookCreator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the GUI-first BookCreator desktop app from scratch. It covers settings, a book library, characters, LLM-assisted story and page planning, multi-version illustration with selection, picture-book and comic layout, and PDF export, and it makes going back safe.

**Architecture:** A Python core owns models, storage, staleness, prompts, providers, jobs and rendering, independent of any UI. A FastAPI backend exposes it on 127.0.0.1 with a per-launch token and pushes job events over WebSocket. A Svelte + TypeScript UI, built to static files, runs inside a pywebview window. Local GPU image work runs in a supervised subprocess.

**Tech Stack:**
- Python 3.12: Pydantic 2, PyYAML, Pillow, httpx, anthropic, FastAPI, uvicorn, pywebview[qt], keyring, WeasyPrint
- Optional local images: torch, diffusers
- Tests: pytest, pypdf
- Web UI: Node 22, Svelte 5, Vite, TypeScript, Vitest, @testing-library/svelte, Playwright

**Spec:** [docs/superpowers/specs/2026-12-05-bookcreator-design.md](../specs/2026-12-05-bookcreator-design.md)

## Global Constraints

- **Python:** `requires-python = ">=3.12,<3.13"`. The package lives in `src/bookcreator`; tests in `tests/`; the web UI source in `web/`, built to `src/bookcreator/web_dist/` (git-ignored).
- **Verified platform:** Linux (RTX 4060 Laptop, 8 GB). Keep code portable, with no Linux-only APIs outside the file lock (use `fcntl` behind a small helper).
- **The default test run makes no paid requests and no GPU calls.** GPU tests carry `@pytest.mark.gpu`, and the default `addopts` is `-m 'not gpu' --import-mode=importlib`.
- **Torch and diffusers are optional.** They are imported lazily only inside the local provider and the GPU worker. The app starts and works in OpenAI mode without them.
- **API keys:** they never appear in book files, exports, logs, error messages, or process arguments. Order of precedence: environment variable, then OS keyring, then session-only.
- **No silent fallback** from local to OpenAI. No silently dropped references. Text is never silently clipped.
- **Global settings never change an existing book.** A book stores snapshots of its style and format presets and of its generation settings.
- **Storage:**
  - Every write is atomic (temp file + `os.replace`).
  - Candidates are immutable.
  - A selection is a pointer, never a copy.
  - Old versions are never deleted automatically.
- **IDs:** match `^[a-z0-9][a-z0-9-]{0,63}$`. Paths stored in a book are relative and must resolve inside the book folder.
- **Defaults from the spec:**

  | Setting | Default |
  | --- | --- |
  | Versions per illustration | 3 |
  | Versions per character design | 3 |
  | Pilot illustrations | 3 |
  | Request limit per run | 100 |
  | OpenAI image concurrency | 2 |
  | Content pages | 12 |
  | Bleed | 3 mm |
  | Safe margin | 10 mm |
  | Minimum font | 11 pt |
  | Print DPI target | 300 |
  | Minimum window | 1280×800 |
  | Books folder | `~/Documents/BookCreator` |
  | App config folder | `~/.config/bookcreator` (via `platformdirs`) |

- **Character reference views** are `canonical`, `face`, `body`, `three_quarter`. Views are generated only from the canonical image.
- **Text LLM providers** are `anthropic`, `openai`, `codex`, `ollama`. Image providers are `openai` and `local`.
- **Story text** (narration and dialogue) is in the book's language. Scene and visual descriptions are always in English.

## Review Focus

1. **Polish and other non-ASCII text, and very long dialogue in narrow comic panels.** Glyphs must render, overflow must be reported rather than clipped, and preview HTML must equal export HTML (pinned in Task 14 and Task 16).
2. **Editing a character or scene while a batch is generating.** Results that complete afterwards are kept as candidates but are stale and never auto-selected (pinned in Task 10).
3. **App killed or closed during an OpenAI request.** The request is marked `unknown`, is not resubmitted on resume, and still counts toward the run limit (pinned in Task 10).
4. **No working OS keyring** (no Secret Service). Settings offers a session key, and nothing secret is written to disk (pinned in Task 5).
5. **A book folder moved, or opened by a second app instance.** The library offers Locate, and the second instance is read-only with a visible banner (pinned in Task 3 and Task 6).

---

## File Structure

```text
pyproject.toml                       deps, scripts, pytest config
src/bookcreator/
  app.py                             launcher: start backend thread, open pywebview window
  context.py                         AppContext: config dir, prefs, secrets, library, provider factories
  core/models.py                     all Pydantic models (book, presets, story, plan, candidates, state)
  core/validate.py                   validate_plan(spec, draft, plan) -> list[str]
  core/store.py                      BookStore: files, lock, revisions, candidates, selections
  core/staleness.py                  fingerprints, status, progress, accept-as-is
  presets/loader.py                  built-in + user presets
  presets/builtin/styles/*.yaml, formats/*.yaml, samples/*.png
  settings/prefs.py                  Preferences load/save, new-book defaults
  settings/secrets.py                env > keyring > session key resolution
  settings/library.py                library index of book folders
  text/base.py, anthropic.py, openai.py, codex.py, ollama.py, factory.py
  story/planner.py                   outline, story, page plan via LLM with JSON retries
  images/base.py                     ImageRequest, ImageResult, Capabilities, GenerationError, ImageProvider
  images/fake.py                     FakeImageProvider (tests/e2e injection only)
  images/openai.py                   OpenAI Images API provider
  images/local.py                    local engine provider (from Task 1 result)
  images/prompts.py                  design/view/scene/cover request assembly
  jobs/queue.py                      JobQueue, run records, limit, pause/cancel/resume
  jobs/gpu_worker.py                 subprocess entry; GpuWorkerClient
  services/characters.py             identity flow, packages
  services/illustrations.py          pilot, batches, selection
  render/geometry.py                 page boxes and template slots
  render/html.py                     book/page HTML (preview == print)
  render/fit.py                      text fitting and overflow measurement via WeasyPrint
  render/checks.py                   export checklist
  render/export.py                   PDF/HTML export
  render/fonts/                      bundled fonts
  api/server.py                      create_app, security middleware, static UI
  api/events.py                      WebSocket hub
  api/routes/{settings,library,books,characters,story,plan,images,layout,export,jobs,presets}.py
web/                                 Svelte app (src/lib/api.ts, src/routes/*, src/components/*)
tests/                               pytest; tests/fakes.py shared fake LLM/engine
spikes/local_engine/                 throwaway GPU test (Task 1)
docs/superpowers/spikes/2026-12-05-local-engine.md
packaging/bookcreator.desktop
```

---

### Task 1: Local engine test on the author's GPU (throwaway)

**Files:**
- Create: `spikes/local_engine/run.py`, `spikes/local_engine/cast/` (two generated cast references)
- Create: `docs/superpowers/spikes/2026-12-05-local-engine.md`

**Interfaces:**
- Produces: a written verdict naming the local engine (model ID, quantization, offload mode, steps, seconds per image, peak VRAM), or the fallback "SDXL + IP-Adapter face". Task 17 implements whichever is chosen.

This is a spike: there are no unit tests, and the code is not imported by the package. It needs the GPU and the author's judgment.

- [ ] **Step 1: Pick candidates.** Read the Hugging Face model cards of the current FLUX.2 Klein / FLUX.2 [dev] quantized builds and Qwen-Image-Edit. Choose up to two that claim multi-image reference editing through diffusers and could fit 8 GB with CPU offload. Record the model IDs, licenses, and the claimed VRAM in the doc.
- [ ] **Step 2: Install.** Run `uv pip install torch diffusers transformers accelerate safetensors` (plus `bitsandbytes` or `gguf` if the chosen quantization needs it) into `.venv`.
- [ ] **Step 3: Write the spike script.** Write `spikes/local_engine/run.py --model <id> --out spikes/local_engine/out/<model>`. The script:
  - generates two character designs from text: a small boy with a blond bowl cut and brown eyes in a blue striped shirt; a smaller boy with dark curls in a green sweater
  - generates three scenes using both designs as references: a face close-up of boy 1; boy 2 running across a forest stream; both boys sharing a brass lantern at dusk
  - uses 1024 px, in a hand-painted anime film look
  - logs the seconds per image and `torch.cuda.max_memory_allocated()`
- [ ] **Step 4: Run each candidate.** Run `.venv/bin/python spikes/local_engine/run.py --model <id> ...`.
  - Expected: 5 PNGs per model, plus a timing/VRAM line printed per image.
  - An out-of-memory error is a recorded result, not a blocker.
- [ ] **Step 5: Ask the author.** Show the author the output folders. Ask which (if any) keeps both boys recognizably consistent across the three scenes, and whether the time per image is acceptable. Record the verdict and the numbers in the doc. If none is acceptable, record "fallback: SDXL + IP-Adapter plus-face (one face reference per character, ≤3 humans)".
- [ ] **Step 6: Commit.**
```bash
git add spikes/local_engine/run.py docs/superpowers/spikes/2026-12-05-local-engine.md
git commit -m "spike: evaluate local multi-reference image engines on 8 GB GPU"
```
  The executor does not wait for the author's verdict before continuing with Tasks 2–16. Task 17 needs the verdict.

### Task 2: Project skeleton, models and presets

**Files:**
- Modify: `pyproject.toml` (replace dependencies and scripts)
- Modify: `.gitignore` (add `src/bookcreator/web_dist/`, `web/node_modules/`, `spikes/**/out/`)
- Create: `src/bookcreator/__init__.py`, `core/__init__.py`, `core/models.py`, `core/validate.py`, `presets/__init__.py`, `presets/loader.py`, `presets/builtin/styles/{anime-film,watercolor,storybook,ink-comic,flat-vector}.yaml`, `presets/builtin/formats/{square-picture-book,a4-picture-book,a4-comic}.yaml`
- Test: `tests/test_models.py`, `tests/test_presets.py`

**Interfaces:**
- Produces (`core/models.py`, all `extra="forbid"`):

  **Shared types**
  - `Id`: a constrained string matching the ID pattern in Global Constraints.
  - `TemplateId = Literal["image_above_text","image_beside_text","full_page_caption","spread","comic_1","comic_2","comic_3","comic_4"]`.

  **Presets**
  - `StylePreset(id, name, description, prompt: str, avoid: str, palette: list[str], sample: str | None, local: dict = {}, openai_prompt: str = "", version: int = 1)`.
  - `Typography(font: Literal["serif","sans","comic"]="serif", body_pt: float=16, min_pt: float=11, line_height: float=1.35)`.
  - `ComicSettings(panels_min: int=1, panels_max: int=4, gutter_mm: float=4, reading: Literal["ltr","rtl"]="ltr")`.
  - `FrontMatter(cover=True, title_page=True, dedication=False, end_page=False, back_cover=False)`.
  - `FormatPreset(id, name, description, kind: Literal["picture_book","comic"], page_sizes: dict[str, tuple[float,float]], default_page_size: str, bleed_mm=3, safe_margin_mm=10, templates: list[TemplateId], typography: Typography, comic: ComicSettings | None, front_matter: FrontMatter, version: int = 1)`.

  **Book settings**
  - `GenerationSettings(text_provider, text_model: str|None, image_provider: Literal["openai","local"], openai_model: str, openai_quality: Literal["low","medium","high"]="medium", local_engine: str, design_versions=3, illustration_versions=3, pilot_count=3, max_requests_per_run=100, share_photos_with_openai: bool=False)`.
  - `Character(id, name, kind: Literal["human","animal","other"]="human", role="", description="", personality="", outfits: dict[str,str]={"everyday": ""}, default_outfit="everyday", photos: list[str]=[], use_photos_with_openai: bool=False)`.
  - `StoryInputs(premise="", tone="", themes: list[str]=[], must_include: list[str]=[], avoid: list[str]=[])`.
  - `BookSpec(schema_version: Literal[1]=1, id, title, language="en", audience="", age_range: tuple[int,int]|None, content_pages=12, page_size, dedication="", end_text="", story: StoryInputs, characters: list[Character], style: StylePreset, format: FormatPreset, generation: GenerationSettings)`.

  **Story**
  - `Line(speaker: Id, text: str)`.
  - `CastMember(character_id: Id, outfit: str)`.
  - `OutlineBeat(id, summary)`.
  - `Outline(title_suggestion: str, beats: list[OutlineBeat], continuity: list[str])`.
  - `Beat(id, narration="", lines: list[Line]=[], action: str, location="", time="day", cast: list[CastMember]=[])`.
  - `StoryDraft(outline: Outline, beats: list[Beat])`.

  **Page plan**
  - `Crop(focus_x: float=.5, focus_y: float=.5, zoom: float=1)`, with focus in 0–1 and zoom in 1–4.
  - `Bubble(id, line_index: int, x, y, w, h, tail_x, tail_y)`: normalized 0–1 panel coordinates; the body must fit inside the panel.
  - `Panel(id, beat_ids: list[Id], illustration_id: Id, narration="", lines: list[Line]=[], bubbles: list[Bubble]=[], crop: Crop)`.
  - `Page(id, template: TemplateId, panels: list[Panel])`.
  - `Illustration(id, kind: Literal["scene","cover","back_cover"]="scene", description: str, cast: list[CastMember]=[], aspect_ratio: float)`.
  - `PagePlan(pages: list[Page], illustrations: list[Illustration])`.

  **Candidates and state**
  - `Target(kind: Literal["design","view","illustration"], id: Id, role: str | None = None)`, with property `key -> str` (`"design/max"`, `"view/max/face"`, `"illustration/p3"`) and `Target.parse(key)`.
  - `Candidate(id, target: str, path: str, created_at: str, fingerprint: str, metadata: dict)`.
  - `ReferenceSet(revision: str, files: dict[str,str], hashes: dict[str,str], fingerprint: str)`.
  - `BookState(current: dict[str,str]={}, approvals: dict[str,str]={}, selections: dict[str,str]={}, selection_history: list[dict[str,str]]=[], references: dict[str, ReferenceSet]={}, accepted_stale: dict[str,str]={}, pilot_ok: str | None = None)`.
- Produces (`core/validate.py`): `validate_plan(spec: BookSpec, draft: StoryDraft, plan: PagePlan) -> list[str]`. It returns user-readable errors; an empty list means valid.
- Produces (`presets/loader.py`): `list_styles(user_dir: Path) -> list[StylePreset]`, `list_formats(user_dir: Path) -> list[FormatPreset]`, `save_user_style(user_dir, preset)`, `save_user_format(user_dir, preset)`, `delete_user_preset(user_dir, kind, id)`. User presets override built-ins with the same id. Deleting a built-in raises `PresetError`.

- [ ] **Step 1: Rewrite `pyproject.toml`.**
  - Dependencies: `pydantic>=2.6`, `pyyaml>=6`, `pillow>=11.3`, `httpx>=0.27`, `anthropic>=0.40`, `fastapi>=0.115`, `uvicorn[standard]>=0.30`, `pywebview[qt]>=5`, `keyring>=25`, `platformdirs>=4`, `weasyprint>=62`.
  - `local` extra: `torch`, `diffusers`, `transformers`, `accelerate`, `safetensors`.
  - dev group: `pytest>=8`, `pypdf>=4`, `httpx`.
  - script: `bookcreator = "bookcreator.app:main"`.
  - Keep the current pytest `addopts`.

  Run `uv sync --group dev`. Expected: exit 0.
- [ ] **Step 2: Write failing model tests** in `tests/test_models.py`:
  - `test_character_default_outfit_must_exist`: `Character(id="max", name="Max", outfits={"a": ""}, default_outfit="b")` raises `ValidationError`.
  - `test_ids_reject_paths`: `Character(id="../x", name="X")` raises.
  - `test_bubble_must_fit_panel`: `Bubble(id="b", line_index=0, x=.8, y=0, w=.4, h=.2, tail_x=.5, tail_y=.5)` raises.
  - `test_target_key_roundtrip`: `Target.parse("view/max/face") == Target(kind="view", id="max", role="face")`.
  - `test_validate_plan_counts_spread_as_two_pages`: with `content_pages=2`, one `spread` page gives `[]`.
  - `test_validate_plan_reports_unknown_speaker_and_outfit`: the errors mention `"unknown speaker zed"` and `"unknown outfit"`.
  - `test_validate_plan_requires_beats_in_order`: panels covering `b2` then `b1` give an error containing `"order"`.
  - `test_validate_comic_panel_count_matches_template`: a `comic_3` page with 2 panels gives an error.
  - `test_validate_cover_not_counted`: a cover illustration not used by any page is valid.

  Run `uv run pytest tests/test_models.py -q`. Expected: FAIL (ImportError).
- [ ] **Step 3: Implement `core/models.py` and `core/validate.py`.** Validation rules, from the spec:
  - Page count: `spread` counts 2, everything else counts 1, and the total equals `content_pages`.
  - Templates must be in `spec.format.templates`.
  - Comic templates `comic_N` need N panels within `panels_min..panels_max`; picture-book templates need 1 panel.
  - Every panel's illustration exists.
  - Every beat appears in at least one panel, and in non-decreasing order.
  - Speakers and cast are declared characters; outfits exist.
  - Duplicate IDs are rejected.
- [ ] **Step 4: Run the model tests.** Run `uv run pytest tests/test_models.py -q`. Expected: all pass.
- [ ] **Step 5: Write failing preset tests** in `tests/test_presets.py`:
  - `test_builtins_load`: 5 styles with ids `{"anime-film","watercolor","storybook","ink-comic","flat-vector"}` and 3 formats; `a4-comic.kind == "comic"`.
  - `test_user_preset_overrides_and_appears`: after saving a user style with id `watercolor`, `list_styles` returns the user version, and a new id `my-style` is listed.
  - `test_cannot_delete_builtin`.
  - `test_invalid_user_file_is_skipped_with_warning`: a broken YAML in the user dir does not break listing, and is logged.

  Run `uv run pytest tests/test_presets.py -q`. Expected: FAIL.
- [ ] **Step 6: Implement `presets/loader.py` and the built-in YAML files.**
  - Style prompts describe the look in words, never naming a studio.
  - The square picture book is `21×21 cm` with templates `image_above_text, image_beside_text, full_page_caption, spread`.
  - The A4 picture book has the same templates.
  - The A4 comic has `comic_1..comic_4` with `ComicSettings()`.
  - The `sample` field is null until Task 18 generates the samples.
- [ ] **Step 7: Run the preset tests.** Run `uv run pytest -q`. Expected: all pass.
- [ ] **Step 8: Commit.**
```bash
git add -A pyproject.toml uv.lock .gitignore src tests
git commit -m "feat: book, story, plan and preset models"
```

### Task 3: Book store

**Files:**
- Create: `src/bookcreator/core/store.py`, `tests/test_store.py`

**Interfaces:**
- Consumes: the models from Task 2.
- Produces:
  - **Errors and helpers:** `class BookError(Exception)` (a user-readable message); `atomic_write(path: Path, data: bytes | str) -> None`; `sha256_file(path) -> str`.
  - **Opening and closing:**
    - `BookStore.create(root: Path, spec: BookSpec) -> BookStore`; raises if `root` exists and is non-empty.
    - `BookStore.open(root: Path) -> BookStore`; becomes read-only if another process holds `.bookcreator.lock`. Raises `BookError("Not a BookCreator book")` for a missing or old-version `book.yaml`, without writing anything.
    - Attributes: `root`, `spec`, `state`, `read_only: bool`, `close()`.
  - **Paths:** `path(rel: str) -> Path` rejects absolute paths and paths that escape the book.
  - **Settings and state:**
    - `save_spec(spec)` raises `BookError` containing "changed on disk" if `book.yaml`'s hash differs from the last read or write.
    - `reload()`.
    - `save_state()`.
  - **Revisions:**
    - `save_revision(kind: Literal["story","plan"], model) -> str` writes `story/<rev>.json` or `plan/<rev>.json` and sets `state.current[kind]`.
    - `load_revision(kind, rev=None) -> StoryDraft | PagePlan | None`.
    - `list_revisions(kind) -> list[dict(rev, created_at)]`.
    - `restore_revision(kind, rev)`.
  - **Candidates:**
    - `add_candidate(target: Target, staged: Path, metadata: dict) -> Candidate` decodes and re-encodes the image as PNG, writes the PNG and a JSON sidecar, and returns the candidate. Directory by target kind: design → `characters/<id>/designs/`, view → `characters/<id>/views/<role>/`, illustration → `images/<id>/`.
    - `candidates(target_key) -> list[Candidate]`, oldest first; candidates are read from the sidecars on open.
  - **Selection:**
    - `select(target_key, candidate_id)`.
    - `undo_selection()`.
    - `selected(target_key) -> Candidate | None`.
  - **Character files:** `import_photo(character_id, source: Path) -> str` copies a photo into `characters/<id>/photos/` and returns its relative path.
  - **Read-only books:** every mutating method raises `BookError` containing "read-only".

- [ ] **Step 1: Write the failing tests** in `tests/test_store.py`, using `tmp_path` and `BookSpec` built from the built-in presets:
  - `test_create_reopen_roundtrip`: the spec and the current revisions survive close and reopen.
  - `test_second_open_is_read_only`: the second `open` has `read_only is True`, and `save_spec` raises "read-only".
  - `test_external_edit_detected`: editing `book.yaml` on disk makes `save_spec` raise "changed on disk" and leaves the file unchanged.
  - `test_legacy_folder_untouched`: a folder with `title: Old` in `book.yaml` raises `BookError`, and the directory listing and mtimes are unchanged.
  - `test_path_escape_rejected`: `"../x"`, `"/etc/passwd"`, and `"images/../../x"` all raise.
  - `test_new_candidate_never_changes_selection`: add A, select A, add B; `selected` is A. Select B, then undo; `selected` is A.
  - `test_candidates_survive_reopen_and_ids_unique`: 20 candidates have 20 distinct IDs, and all are present after reopen.
  - `test_add_candidate_rejects_non_image`: a staged text file raises `BookError`, and no sidecar is written.
  - `test_revisions_immutable_and_restorable`: two story saves keep both files; `restore_revision` makes the first current.
  - `test_atomic_write_leaves_no_temp_on_error`.

  Run `uv run pytest tests/test_store.py -q`. Expected: FAIL (ImportError).
- [ ] **Step 2: Implement `core/store.py`.**
  - Lock: `fcntl.flock(LOCK_EX|LOCK_NB)` on `.bookcreator.lock`, held while open.
  - Revision IDs: `r` plus a UTC timestamp plus 6 hex characters. Candidate IDs: `c` plus 12 hex characters.
  - Do not keep image handles open.
- [ ] **Step 3: Run the tests.** Run `uv run pytest tests/test_store.py -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: book folder store with revisions and selections"`.

### Task 4: Fingerprints, staleness and progress

**Files:**
- Create: `src/bookcreator/core/staleness.py`, `tests/test_staleness.py`

**Interfaces:**
- Consumes: `BookStore`, the models.
- Produces:
  - `PROMPT_VERSION = 1`.
  - `fingerprint(obj) -> str`: SHA-256 of canonical JSON (`sort_keys`, compact, `ensure_ascii=False`).
  - `style_image_fields(style: StylePreset) -> dict`, containing `prompt`, `avoid`, `palette`, `local`, and `openai_prompt`.
  - `reference_inputs_fingerprint(store, character_id) -> str`, covering the description, kind, outfits, photo file hashes, and style image fields. This is the fingerprint stored in `ReferenceSet` at approval.
  - `illustration_fingerprint(store, illustration_id) -> str`, covering:
    - the illustration's description, cast, and aspect ratio
    - for each cast member: the description, outfit text, and the approved `ReferenceSet.hashes`
    - the style image fields and `PROMPT_VERSION`

    It does not include provider, model, or narration.
  - `Status = Literal["missing","fresh","stale","accepted"]`.
  - `references_status(store, character_id) -> Status`.
  - `illustration_status(store, illustration_id) -> Status`. A selected candidate is fresh when its fingerprint matches the current one, and `accepted` when `state.accepted_stale[key]` equals the current fingerprint.
  - `accept_stale(store, target_key)`.
  - `book_progress(store) -> dict`, with keys `step` (the next unfinished step: `"characters"|"story"|"pages"|"illustrations"|"layout"|"export"`), `chosen`, `total`, `stale`, and `label` (for example `"Illustrations 7/12 chosen"`).

- [ ] **Step 1: Write the failing tests.** Each row of the spec's staleness table is one test, built on a store with an approved two-character reference set (fake PNG files) and a 2-page plan:
  - `test_narration_edit_keeps_images_fresh`
  - `test_scene_description_edit_stales_only_that_illustration`
  - `test_character_description_edit_stales_references_and_their_scenes_not_others`
  - `test_new_reference_bytes_stale_scenes_with_that_character`
  - `test_style_change_stales_references_and_all_illustrations`
  - `test_provider_change_keeps_choices_fresh`
  - `test_replan_keeps_unchanged_illustrations_fresh`: the same illustration ID and inputs in a new plan revision stay fresh.
  - `test_accept_as_is_until_inputs_change_again`
  - `test_progress_label`: with 1 of 2 chosen, the label is `"Illustrations 1/2 chosen"` and the step is `"illustrations"`.

  Run `uv run pytest tests/test_staleness.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement `core/staleness.py`.**
- [ ] **Step 3: Run the tests.** Run `uv run pytest tests/test_staleness.py -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: track stale work from fingerprints"`.

### Task 5: Preferences, secrets and library

**Files:**
- Create: `src/bookcreator/settings/{__init__,prefs,secrets,library}.py`, `src/bookcreator/context.py`, `tests/test_settings.py`

**Interfaces:**
- Produces (`settings/prefs.py`):
  - `Preferences(text_provider: str|None=None, text_model: str|None=None, image_provider="openai", openai_model="gpt-image-2.5-flare", openai_quality="medium", local_engine="", design_versions=3, illustration_versions=3, pilot_count=3, max_requests_per_run=100, openai_concurrency=2, default_format="square-picture-book", default_style="anime-film", default_language="en", default_audience="children", default_content_pages=12, books_dir: str, cache_dir: str)`.
  - `load_prefs(config_dir) -> Preferences` and `save_prefs(config_dir, prefs)`, stored in `prefs.yaml`.
  - `new_book_spec(prefs, title, format_id, style_id, user_dir, **overrides) -> BookSpec`, which snapshots the presets and generation settings.
- Produces (`settings/secrets.py`):
  - `SECRET_ENV = {"openai_api_key": "OPENAI_API_KEY", "anthropic_api_key": "ANTHROPIC_API_KEY"}`.
  - `SecretInfo(source: Literal["env","keyring","session"], hint: str)`, where the hint is the last 4 characters.
  - `class Secrets`:
    - `get(name) -> str|None`
    - `info(name) -> SecretInfo|None`
    - `set(name, value, persist: bool) -> SecretInfo`: with `persist=False`, the key is kept in memory only. With `persist=True` and no working keyring, it raises `SecretStoreUnavailable`.
    - `delete(name)`
    - `keyring_available() -> bool`
  - The keyring service name is `"bookcreator"`.
- Produces (`settings/library.py`):
  - `LibraryEntry(path, title, format_name, cover: str|None, progress_label, missing: bool)`.
  - `class Library(config_dir)` with `entries() -> list[LibraryEntry]`, `add(path)`, `remove(path)`, and `relocate(old, new)`.
  - Entries are re-read from each book's `book.yaml` and `state.json` at listing time, using a read-only peek that takes no lock. A missing folder gives `missing=True`.
- Produces (`context.py`): `AppContext(config_dir: Path, prefs: Preferences, secrets: Secrets, library: Library, presets_dir: Path, text_factory: Callable[[BookSpec, Secrets], TextBackend], image_factory: Callable[[BookSpec, Secrets], ImageProvider], open_books: dict)` and `default_context() -> AppContext`.

- [ ] **Step 1: Write the failing tests** in `tests/test_settings.py`, using `tmp_path` and a monkeypatched keyring backend:
  - `test_prefs_roundtrip_and_no_secrets_in_file`: after `set("openai_api_key","sk-secret",persist=True)` with an in-memory keyring, `"sk-secret"` is absent from every file under `config_dir`.
  - `test_env_wins_and_is_labeled`: with `OPENAI_API_KEY` set, `info().source == "env"`.
  - `test_no_keyring_offers_session`: with the `keyring.backends.fail.Keyring` backend, `keyring_available()` is False and `set(persist=True)` raises `SecretStoreUnavailable`. `set(persist=False)` then `get` returns the value, and nothing is written to disk.
  - `test_new_book_snapshots_presets`: editing the user style after creating the spec does not change `spec.style`.
  - `test_global_change_does_not_change_existing_book`: changing `prefs.illustration_versions` leaves the stored book's `generation.illustration_versions` unchanged.
  - `test_library_missing_and_relocate`: after the folder is moved, the entry has `missing=True`; after `relocate`, it has `missing=False` and the title is read.

  Run `uv run pytest tests/test_settings.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the settings modules and the context.** Directories come from `platformdirs.user_config_dir("bookcreator")`, and `books_dir` defaults to `~/Documents/BookCreator`.
- [ ] **Step 3: Run the tests.** Run `uv run pytest tests/test_settings.py -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: preferences, keyring secrets and book library"`.

### Task 6: Backend API, security and desktop launcher

**Files:**
- Create: `src/bookcreator/api/{__init__,server,events}.py`, `api/routes/{__init__,settings,library,books,presets}.py`, `src/bookcreator/app.py`, `tests/test_api_core.py`

**Interfaces:**
- Consumes: `AppContext`, `BookStore`, `Library`, the presets, `staleness.book_progress`.
- Produces:
  - **App factory:** `create_app(ctx: AppContext, token: str, port: int) -> FastAPI`.
  - **Security** applies to every request except `GET /` with a valid `?token=`, which sets an HttpOnly, SameSite=Strict cookie and serves `index.html`:
    - a valid token is required, from the `X-BookCreator-Token` header or the cookie
    - `Host` must be `127.0.0.1:<port>` or `localhost:<port>`
    - `Origin`, if present, must equal `http://<host>:<port>`

    Failures return 403.
  - **Static files:** `web_dist` is served at `/`. If it is missing, `/` returns an HTML page saying "Web UI not built: run `npm --prefix web ci && npm --prefix web run build`".
  - **Events:** `EventHub` with `publish(book_id: str|None, event: dict)`; the WebSocket at `/api/events` (token checked) streams JSON.
  - **Routes:**
    - Settings: `GET/PUT /api/settings`, `GET /api/secrets`, `PUT /api/secrets/{name}` (body `{value, persist}`), `DELETE /api/secrets/{name}`, `POST /api/settings/test-text`, `POST /api/settings/test-images`, `POST /api/settings/clear-cache`.
      - Clearing the cache deletes only `prefs.cache_dir` contents (thumbnails, and downloaded models if `{models: true}`), never book folders.
      - Secrets responses include only the `source` and the `hint`.
      - The image test checks only authentication and model access, via a models-list or other no-cost call; it never generates an image.
    - Library: `GET /api/library`, `POST /api/library/open` (`{path}`), `POST /api/library/relocate`, `DELETE /api/library` (`{path, delete_files: bool}`).
    - Books:
      - `POST /api/books` (`{title, format_id, style_id, language, audience, content_pages}`) returns `{book_id}`.
      - `GET /api/books/{book_id}` returns `{spec, state, read_only, progress, statuses}`.
      - `PUT /api/books/{book_id}/spec` returns 409 with a "changed on disk" message, or 422 with per-field errors in the shape `[{loc, msg}]`.
      - `POST /api/books/{book_id}/close`.
    - Presets: `GET /api/presets`, `PUT /api/presets/{kind}/{id}`, `DELETE /api/presets/{kind}/{id}`, `POST /api/presets/open-folder`.
    - `book_id` is the book's spec id, which is unique within the open books.
  - **Open books:** `services/__init__.py` defines `OpenBook(store: BookStore, ctx: AppContext, queue: JobQueue | None = None)`. `ctx.open_books: dict[str, OpenBook]` holds the open books, and Task 10 attaches the queue when a book opens.
  - **Launcher:** `app.main()`:
    1. Picks a free port and creates a `secrets.token_urlsafe(32)` token.
    2. Runs uvicorn in a background thread bound to `127.0.0.1`.
    3. Calls `webview.create_window("BookCreator", url_with_token, min_size=(1280, 800))` and `webview.start(gui="qt")`.
    4. On window close, calls `ctx.shutdown()`: if jobs are active, it asks via a JS confirm in the UI before closing (see Task 7), then closes the stores and stops uvicorn.

- [ ] **Step 1: Write the failing tests** in `tests/test_api_core.py`, using FastAPI `TestClient` with `base_url="http://127.0.0.1:5555"`:
  - `test_requires_token` returns 403 without a token.
  - `test_rejects_foreign_origin_and_host`: `Origin: http://evil.test` gives 403, and `Host: evil.test` gives 403.
  - `test_token_cookie_flow`: `GET /?token=...` sets the cookie, and later `/api/library` calls succeed with the cookie alone.
  - `test_create_book_lists_in_library`: `POST /api/books`, then `GET /api/library` contains the title, with `progress_label` set.
  - `test_spec_validation_errors_are_field_level`: a PUT with `content_pages: 0` returns 422 with `loc` ending in `content_pages`.
  - `test_external_edit_returns_409`.
  - `test_second_instance_read_only`: a second `create_app` opening the same folder reports `read_only: true`.
  - `test_secrets_never_echoed`: after PUT with `sk-abcdef1234`, `GET /api/secrets` returns `hint == "1234"`, and the response body never contains `sk-abcdef`.
  - `test_events_websocket_requires_token`.

  Run `uv run pytest tests/test_api_core.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the server, events, routes, and `app.py`.**
- [ ] **Step 3: Run the tests.** Run `uv run pytest -q`. Expected: all pass.
- [ ] **Step 4: Smoke-test the launcher manually.** Run `uv run bookcreator`. Expected: a window opens showing the "Web UI not built" page. Closing the window exits the process.
- [ ] **Step 5: Commit.** `git commit -m "feat: token-protected local API and desktop window"`.

### Task 7: Web UI shell: library, settings, new book, workspace frame

**Files:**
- Create: `web/` (Vite Svelte-TS project: `package.json`, `vite.config.ts` with `build.outDir = ../src/bookcreator/web_dist`, `src/main.ts`, `src/App.svelte`, `src/lib/api.ts`, `src/lib/events.ts`, `src/lib/stores.ts`, `src/routes/{Library,Settings,NewBook,Book}.svelte`, `src/components/{Sidebar,ActivityPanel,FieldError,SaveState,ConfirmDialog,PresetPicker}.svelte`, `src/styles/theme.css`)
- Test: `web/src/**/*.test.ts`

**Interfaces:**
- Consumes: the Task 6 HTTP API.
- Produces:
  - **API client** (`api.ts`):
    - `api.get<T>(path)`, `api.put<T>(path, body)`, `api.post<T>(path, body)`, `api.del(path)`.
    - Each call throws `ApiError {status, message, fields?: Record<string,string>}`.
  - **Events** (`events.ts`): `subscribe(bookId|null, handler) -> unsubscribe`.
  - **Routing:** hash routes `#/`, `#/settings`, `#/new`, and `#/book/<id>/<step>`, where `step` is one of `settings|characters|story|pages|illustrations|layout|export`.
  - **Autosave:** `autosave(fn, delayMs=600)` produces `SaveState` values `"saved"|"saving"|"unsaved"|"error"`.
  - **Sidebar** shows a status icon and stale count per step from `GET /api/books/{id}`.
  - **Book settings form** has autosave and field errors. While a field is invalid, its value stays in the form and is not sent.
  - **Read-only banner** when `read_only` is true.
  - **Next-step hint** from `progress.step`.
  - **Window close:** `window.bookcreatorBeforeClose()` returns `"finish"|"cancel"|"stay"` via `ConfirmDialog` when jobs are active. The launcher calls it through `window.evaluate_js` on the close event.

- [ ] **Step 1: Scaffold the project.** Run `npm create vite@latest web -- --template svelte-ts`, then add `vitest`, `@testing-library/svelte`, and `jsdom`, and set `"test": "vitest run"`. Run `npm --prefix web run build`. Expected: files appear in `src/bookcreator/web_dist/`.
- [ ] **Step 2: Write failing component tests** with a mocked `api`:
  - `Library.test.ts`: renders cards with title and `progress_label`; a missing book shows "Locate…"; clicking New book navigates to `#/new`.
  - `Settings.test.ts`: a secret with source `env` shows "from environment" and disables editing. Keyring failure (a 409 with `code: "no_keyring"`) offers "Use for this session only".
  - `NewBook.test.ts`: submits the format and style ids chosen in the `PresetPicker`, then navigates to the book.
  - `autosave.test.ts`: after an invalid field, no PUT is sent and the state is `"unsaved"`. After a valid edit, a single PUT is sent after the debounce.
  - `Sidebar.test.ts`: a stale count is rendered as a badge.

  Run `npm --prefix web test`. Expected: FAIL.
- [ ] **Step 3: Implement the views and components.** Apply the visual design from the spec: calm and image-first, a light theme, visible focus, and keyboard navigation. Below 1100 px width, the inspector panels collapse. Add the launcher close hook in `app.py`.
- [ ] **Step 4: Run the tests and build.** Run `npm --prefix web test && npm --prefix web run build && uv run pytest -q`. Expected: all pass.
- [ ] **Step 5: Check by hand.** Run `uv run bookcreator`, then create a book, change a setting, close the app, reopen it, and confirm the setting persisted. Expected: it persisted.
- [ ] **Step 6: Commit.** `git commit -m "feat: desktop UI shell with library, settings and book workspace"`.

### Task 8: Text providers and story planning

**Files:**
- Create: `src/bookcreator/text/{__init__,base,anthropic,openai,codex,ollama,factory}.py`, `src/bookcreator/story/{__init__,planner}.py`, `tests/fakes.py`, `tests/test_text.py`, `tests/test_planner.py`

**Interfaces:**
- Produces:
  - **Text backends:** `TextBackend` Protocol: `complete(system: str, user: str) -> str`. Restore the four backends from commit `9955397:src/bookcreator/text/`, with these changes:
    - API keys are passed in constructors (from `Secrets`), never read inside the backends.
    - Errors raise `TextError(message)` without the key.
    - The Anthropic default model is `"claude-sonnet-5-5"`, and the OpenAI text default is `"gpt-5"`.
  - **Factory:** `make_text_backend(spec_generation: GenerationSettings, secrets: Secrets) -> TextBackend` and `available_text_providers(secrets) -> list[str]`, in the order anthropic, openai, codex. Ollama is never auto-detected.
  - **Fake:** `tests/fakes.py` provides `ScriptedLLM(replies: list[str])`, which records `calls`.
  - **Planner:**
    - `ask_json(llm, system, prompt, parse: Callable[[object], T], attempts=3) -> T`. It retries with the parse error appended and raises `PlanningError` after the last attempt.
    - `generate_outline(spec: BookSpec, llm) -> Outline`.
    - `write_story(spec, outline, llm) -> StoryDraft`.
    - `plan_pages(spec, draft, llm) -> PagePlan`, which adds the cover illustration (and back cover if `front_matter.back_cover`) and initial bubbles. Bubble defaults: top area, alternating left (`x=.04`) and right (`x=.52`), `w=.44`, `h=.2`, `tail` toward the panel center.
    - `suggest_missing_characters(draft) -> list[str]`: speaker or cast IDs referenced but not declared. The LLM may propose `new_characters` in its JSON; the planner returns them as suggestions and never adds them to the spec.
  - **Rules in prompts:** story text is in `spec.language`; `action`, `location`, and illustration `description` are in English; only declared character IDs are used; no text in artwork.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_text.py`:
    - `test_factory_uses_explicit_key_not_env`
    - `test_error_never_contains_key`: a mocked 401 response gives a message without `sk-`.
    - `test_codex_missing_reports_install_hint`
  - `tests/test_planner.py`:
    - `test_outline_retry_after_malformed_json`: replies `["nope", '{"title_suggestion":"T","beats":[{"id":"b1","summary":"s"}],"continuity":[]}']` succeed in 2 calls, and the second prompt contains "rejected".
    - `test_plan_exact_page_count_picture_book` with 12 pages.
    - `test_plan_comic_panels_and_bubbles`: each panel with lines gets one bubble per line inside the panel bounds.
    - `test_plan_adds_cover_not_counted`.
    - `test_unknown_character_rejected_then_reported`: three invalid replies raise `PlanningError`, and the message names the unknown ID.
    - `test_title_not_overwritten`: `spec.title` is unchanged, and the suggestion lives only in the outline.
    - `test_new_character_suggestion_returned_not_added`.

  Run `uv run pytest tests/test_text.py tests/test_planner.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the text backends and the planner.** The planner validates with `validate_plan` inside `parse`, so invalid plans trigger retries.
- [ ] **Step 3: Run the tests.** Run `uv run pytest tests/test_text.py tests/test_planner.py -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: LLM story outline, script and page planning"`.

### Task 9: Image provider contract, fake and OpenAI provider

**Files:**
- Create: `src/bookcreator/images/{__init__,base,fake,openai,prompts}.py`, `tests/test_images.py`

**Interfaces:**
- Produces (`images/base.py`):
  - `Reference(path: str, sha256: str, character_id: str, role: str)`.
  - `ImageRequest(operation: Literal["design","view","scene","cover"], prompt: str, avoid: str, references: list[Reference], width: int, height: int, seed: int|None, options: dict)`.
  - `ImageResult(png: bytes, width, height, provider, model, settings: dict, usage: dict, request_id: str, seed: int|None)`.
  - `Capabilities(max_references: int, kinds: set[str], sizes: list[tuple[int,int]] | None, seeds: bool)`, with `check(request, kinds: list[str]) -> None`. It raises `GenerationError(kind="invalid")` with an actionable message when there are too many references, a kind is unsupported, or a reference file is missing or its hash changed.
  - `GenerationError(message, kind: Literal["auth","invalid","transient","unknown"])`.
  - `ImageProvider` Protocol: `name: str`, `capabilities: Capabilities`, `generate(request) -> ImageResult`, `release() -> None`.
- Produces (`images/fake.py`): `FakeImageProvider(delay=0.0, fail: dict[int, GenerationError] = {})`. It draws a PNG whose color derives from the prompt hash and labels the reference count in metadata. It is used only via injected factories.
- Produces (`images/openai.py`): `OpenAIImageProvider(api_key: str, model: str, quality: str, client: httpx.Client | None = None)`.
  - Requests without references go to `POST /v1/images/generations` (JSON). Requests with references go to `POST /v1/images/edits` (multipart, one `image[]` part per reference in order).
  - Always `n=1`. Sizes are `{1024x1024, 1536x1024, 1024x1536}`, chosen by aspect.
  - Status handling:

    | Response | `GenerationError` kind |
    | --- | --- |
    | 401, 403 | `auth` |
    | 400 | `invalid` |
    | 429, connect errors | `transient` |
    | read timeout or protocol error after send, 5xx | `unknown` |

  - The b64 payload is decoded and verified with Pillow.
  - `capabilities = Capabilities(16, {"human","animal","other"}, sizes, False)`.
- Produces (`images/prompts.py`):
  - `aspect_size(aspect: float, provider: str) -> tuple[int,int]`.
  - `design_request(spec, store, character_id) -> ImageRequest`. It includes photos as references only if `provider == "local"`, or `character.use_photos_with_openai` is set.
  - `view_request(spec, store, character_id, canonical_candidate_id, role) -> ImageRequest`. Its only reference is the canonical image.
  - `scene_request(spec, store, illustration_id) -> ImageRequest`. For each cast member it includes the ID, description, outfit text, and approved references labeled by character and role. OpenAI gets `face`, `body`, and `three_quarter`; local roles come from its capabilities. It raises `BookError` naming the character if references are not approved or are stale. The prompt ends with "Render no text, letters, captions or speech bubbles." The request carries `fingerprint` in `options["fingerprint"]`.

- [ ] **Step 1: Write the failing tests** in `tests/test_images.py`, using `httpx.MockTransport`:
  - `test_text_only_uses_generations_json`
  - `test_references_use_edits_multipart_in_order`: the part filenames and order match the references.
  - `test_status_mapping` (parametrized 401/400/429/500 to the kinds above) and `test_read_timeout_is_unknown`.
  - `test_invalid_b64_is_unknown_not_crash`
  - `test_too_many_references_rejected_before_send`: the transport is never called.
  - `test_scene_request_includes_every_cast_member_labeled`: 2 characters give 6 references, with `character_id` values `{max, leo}`.
  - `test_scene_request_blocks_unapproved_character`
  - `test_photos_not_sent_to_openai_without_opt_in`
  - `test_view_request_only_canonical_reference`
  - `test_import_does_not_load_torch`: after importing `bookcreator.images.openai`, `"torch" not in sys.modules`.

  Run `uv run pytest tests/test_images.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the image modules.**
- [ ] **Step 3: Run the tests.** Run `uv run pytest tests/test_images.py -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: image provider contract and OpenAI images"`.

### Task 10: Job queue, GPU worker and job API

**Files:**
- Create: `src/bookcreator/jobs/{__init__,queue,gpu_worker}.py`, `api/routes/jobs.py`, `tests/test_jobs.py`
- Add to `tests/fakes.py`: `SlowFakeEngine` (worker engine with configurable delay and crash).

**Interfaces:**
- Consumes: `BookStore`, `ImageProvider`, `EventHub`, `staleness`.
- Produces (`jobs/queue.py`):
  - `JobState = Literal["pending","running","paused","cancelled","complete","failed","unknown"]`.
  - `ImageWork(target: Target, request: ImageRequest, fingerprint: str)`.
  - `TextWork(kind: str, run: Callable[[], object], commit: Callable[[object], None])`.
  - `class JobQueue(store, provider_factory: Callable[[], ImageProvider], hub: EventHub, limit: int, concurrency: int)`:
    - `async submit_images(label, items: list[ImageWork]) -> run_id`
    - `async submit_text(label, work: TextWork) -> run_id`
    - `pause()`, `resume()`, `cancel()`
    - `snapshot() -> dict`, containing runs, counts, current item, and errors
    - `async reconcile()`, called on book open
  - Run records go to `jobs/<run_id>.jsonl` (append-only events), and each run's request count is persisted.
  - The limit is checked before every provider call, including retries. Transient errors retry at most 2 times with backoff of 2 s and 8 s.
  - `auth` and `invalid` errors stop the run. `unknown` marks the item unknown and is never retried automatically; `POST /api/books/{id}/jobs/{run}/retry-unknown` retries explicitly.
  - Completed results go to `store.add_candidate` with `metadata.fingerprint = work.fingerprint`. A result is never selected automatically.
  - Events: `{"type":"job", run_id, label, state, done, total, current, error}`.
- Produces (`jobs/gpu_worker.py`):
  - `main()`: the module entry `python -m bookcreator.jobs.gpu_worker --engine <module:Class>`. It reads JSON lines `{"id","request","staging"}` on stdin, writes the PNG to `staging`, and replies `{"id","ok":true,"metadata"}` or `{"id","ok":false,"kind","message"}` on stdout. It logs to stderr and exits when stdin closes, which is how it detects that its parent is gone.
  - `class GpuWorkerClient(ImageProvider)` wraps a `subprocess.Popen`. It keeps the process alive across a batch, and `release()` stops it. A worker crash mid-request gives `GenerationError(kind="unknown")`.
- Produces (`api/routes/jobs.py`): `GET /api/books/{id}/jobs`, `POST .../jobs/pause`, `POST .../jobs/resume`, `POST .../jobs/cancel`, `POST .../jobs/{run}/retry-unknown`, and `POST /api/gpu/release`.

- [ ] **Step 1: Write the failing tests** in `tests/test_jobs.py` (pytest with `asyncio.run`, the fake provider, and the fake engine):
  - `test_batch_creates_candidates_and_never_selects`
  - `test_limit_counts_retries_and_survives_resume`: with limit 3 and the first call transient, 3 provider calls are made, the 4th item is not attempted, and after a re-created queue and resume no further calls are made.
  - `test_pause_stops_after_current_item`
  - `test_cancel_keeps_completed_candidates`
  - `test_unknown_outcome_not_retried_on_resume`
  - `test_auth_error_stops_run`
  - `test_edit_during_batch_result_is_stale`: change the scene description while item 1 is running. The candidate is stored, `illustration_status` is `"stale"` for that candidate, and the selection is untouched.
  - `test_reconcile_marks_interrupted_running_as_unknown`: a `running` record without a result, left after a simulated crash, becomes `unknown`.
  - `test_gpu_worker_roundtrip_and_crash`: `GpuWorkerClient` with `tests.fakes:SlowFakeEngine` returns a PNG. With the crash flag, it raises a `GenerationError` of kind `"unknown"`, and the next request starts a new worker.
  - `test_worker_exits_when_parent_closes_stdin`.
  - `test_api_progress_events`: a WebSocket client receives `done` going from 0 to N.

  Run `uv run pytest tests/test_jobs.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the queue, the worker, and the routes.**
- [ ] **Step 3: Run the tests.** Run `uv run pytest -q`. Expected: all pass.
- [ ] **Step 4: Commit.** `git commit -m "feat: resumable job queue with request limits and GPU worker"`.

### Task 11: Characters: identity flow, packages and Characters UI

**Files:**
- Create: `src/bookcreator/services/{__init__,characters}.py`, `api/routes/characters.py`, `tests/test_characters.py`, `web/src/routes/steps/Characters.svelte`, `web/src/components/{CandidateGrid,CompareView,PhotoInput}.svelte`, `web/src/routes/steps/Characters.test.ts`

**Interfaces:**
- Consumes: `prompts.design_request` and `prompts.view_request`, `JobQueue.submit_images`, `BookStore`, `staleness`.
- Produces (`services/characters.py`):
  - `async generate_designs(book, character_id, count: int | None) -> run_id`
  - `async generate_views(book, character_id, canonical_candidate_id, roles: list[str] | None) -> run_id`. It stores the canonical choice as a selection on `design/<id>`.
  - `approve_references(book, character_id) -> str`. It copies the selected canonical image and the three views into `characters/<id>/references/<rev>/` and records `ReferenceSet` with `reference_inputs_fingerprint`. It raises if any role is unselected.
  - `export_character(book, character_id, dest: Path)`: a zip containing `character.json` (version 1, character without photos, style id) and `references/{canonical,face,body,three_quarter}.png`.
  - `import_character(book, src: Path) -> str`. It rejects unexpected entries, path traversal, more than 50 MB uncompressed, or non-images. It renames the ID if it clashes, and snapshots everything into this book.
  - `book` is the `OpenBook` from Task 6, with its queue attached by Task 10.
- Produces (routes):
  - `POST /api/books/{id}/characters` (create), `PUT .../characters/{cid}`, `DELETE .../characters/{cid}`
  - `POST .../characters/{cid}/photos` (multipart)
  - `POST .../characters/{cid}/designs`, `POST .../characters/{cid}/views`, `POST .../characters/{cid}/approve`
  - `GET .../candidates?target=<key>`, `POST .../select`, `POST .../undo-selection`
  - `GET /api/books/{id}/files/<path>`, which serves book files with path checks (thumbnails use `?w=256`, cached under the cache dir)
  - `POST .../characters/import`, `GET .../characters/{cid}/export`
- Produces (UI): character cards with fields, outfits editor, photos (with "Use photos with OpenAI" toggle), Generate designs, `CandidateGrid` (click to select, undo toast), `CompareView` (2–4 side by side, zoom), view slots, Approve, stale badge with reason, Import/Export.

- [ ] **Step 1: Write failing backend tests** in `tests/test_characters.py`, with the fake provider wired through the context factory:
  - `test_design_to_approval_flow`: generate 3 designs, generate views from design 2, select each view, approve. `references_status` is `"fresh"`, and the approved canonical bytes equal design 2.
  - `test_approval_requires_all_roles`
  - `test_scene_request_after_approval_uses_new_reference_hashes`
  - `test_package_roundtrip_independent_snapshot`: after exporting and then importing into another book, editing the source book's description does not change the imported one.
  - `test_package_rejects_traversal_and_extra_entries`: `../evil.png` and `extra.txt` cause rejection, and no files are written outside the book.
  - `test_description_only_works_without_photos`

  Run `uv run pytest tests/test_characters.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the service and the routes.**
- [ ] **Step 3: Run the backend tests.** Run `uv run pytest tests/test_characters.py -q`. Expected: all pass.
- [ ] **Step 4: Write a failing UI test** in `Characters.test.ts` (mocked API):
  - Selecting a candidate calls `POST select` and shows "Undo".
  - Approve is disabled until all four roles are selected.
  - A stale character shows its reason text.

  Run `npm --prefix web test`. Expected: FAIL.
- [ ] **Step 5: Implement the UI.** Run `npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 6: Commit.** `git commit -m "feat: character designs, approved references and packages"`.

### Task 12: Story and Pages steps (API + UI)

**Files:**
- Create: `api/routes/story.py`, `api/routes/plan.py`, `tests/test_story_api.py`, `web/src/routes/steps/{Story,Pages}.svelte`, `web/src/components/{RevisionHistory,PageList}.svelte`, `web/src/routes/steps/{Story,Pages}.test.ts`

**Interfaces:**
- Consumes: the planner (Task 8), `JobQueue.submit_text`, `BookStore` revisions, `validate_plan`.
- Produces (routes):
  - **Story:**
    - `PUT /api/books/{id}/story-inputs`
    - `POST .../story/outline` (a job)
    - `POST .../story/write` (a job; it uses the current outline)
    - `PUT .../story` (inline edits produce a new working revision; text-only changes keep images fresh, per Task 4)
    - `GET .../story/revisions`, `POST .../story/restore`, `POST .../story/approve`
  - **Plan:**
    - `POST .../plan/generate` (a job)
    - `PUT .../plan`: the full plan is validated with `validate_plan`. It returns 422 with the error list and keeps the previous plan on failure.
    - `POST .../plan/approve`
  - **Plan operations** (each validates and returns 422 on failure, leaving state unchanged): `POST .../plan/pages/move` (`{page_id, to_index}`), `POST .../plan/pages/{pid}/template`, `POST .../plan/pages/{pid}/split`, `POST .../plan/pages/merge`.
  - Approvals are recorded in `state.approvals` as the revision ID. Editing creates a new revision, and the approval then reads "changes not approved".
- Produces (UI):
  - **Story:** premise form, Generate outline, editable beats (narration, lines with speaker dropdown, action), revision history with restore, Approve, and missing-character suggestions with a link to Characters.
  - **Pages:** page count, Plan pages, page list with template chips, drag reorder, illustration description and cast editing, and validation messages.

- [ ] **Step 1: Write failing API tests** in `tests/test_story_api.py`, with `ScriptedLLM` injected:
  - `test_failed_generation_keeps_current_draft`
  - `test_invalid_reorder_rolls_back`: moving a page so the beats go out of order returns 422, and the plan revision is unchanged.
  - `test_regenerate_keeps_old_revision_restorable`
  - `test_narration_edit_does_not_stale_images` (end-to-end through the API)
  - `test_approval_cleared_by_edit_label`

  Run `uv run pytest tests/test_story_api.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the routes.** Run `uv run pytest tests/test_story_api.py -q`. Expected: pass.
- [ ] **Step 3: Write failing UI tests:**
  - Story: editing narration autosaves through `PUT story`, and Restore calls the restore endpoint.
  - Pages: a 422 from move shows the error and restores the previous order.

  Run `npm --prefix web test`. Expected: FAIL.
- [ ] **Step 4: Implement the UI.** Run `npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 5: Commit.** `git commit -m "feat: story and page planning workspace"`.

### Task 13: Illustrations step: pilot, batches, selection, continuity

**Files:**
- Create: `src/bookcreator/services/illustrations.py`, `api/routes/images.py`, `tests/test_illustrations.py`, `web/src/routes/steps/Illustrations.svelte`, `web/src/components/{IllustrationCard,ContinuityView,BatchConfirm}.svelte`, `web/src/routes/steps/Illustrations.test.ts`

**Interfaces:**
- Consumes: `prompts.scene_request`, `JobQueue.submit_images`, `staleness`, and `CandidateGrid`/`CompareView` (Task 11).
- Produces (`services/illustrations.py`):
  - `pilot_ids(plan: PagePlan, count: int) -> list[str]`. It picks scene illustrations: the one with the most cast members first, then a single-character one, then one in a different location. There are no duplicates, and fewer are returned when fewer exist.
  - `batch_estimate(book, ids, versions) -> {requests, paid: bool, provider}`.
  - `async generate(book, ids: list[str], versions: int | None) -> run_id`. Before queuing anything it checks capabilities for every request, so it fails without starting if any request is invalid.
  - `mark_pilot_ok(book)` stores the fingerprint digest of the pilot. `pilot_ok(book) -> bool` turns false when a pilot illustration's inputs change.
  - `generate_remaining(book)` raises unless `pilot_ok`, or is called with `skip_pilot=True`.
  - `cleanup_unused(book, dry_run: bool) -> list[str]` lists or deletes unselected candidates that no reference set or selection history uses. The UI always calls it with `dry_run=True` first and shows the count in a confirmation.
- Produces (routes): `GET /api/books/{id}/illustrations` (each with `status`, selected candidate, candidate count, and fingerprint reason), `POST .../illustrations/estimate`, `POST .../illustrations/generate` (`{ids, versions}`), `POST .../illustrations/pilot`, `POST .../illustrations/pilot-ok`, `POST .../illustrations/remaining` (`{skip_pilot}`), `POST .../accept-stale` (`{target}`), and `PUT .../illustrations/{iid}` (description and cast edit).
- Produces (UI): a grid with the cover first and status badges. Pilot and Generate all buttons show a `BatchConfirm` ("This will make 36 image requests to OpenAI (paid)"). The detail view uses `CandidateGrid`, `CompareView`, Generate more, edit description, and Accept as is. `ContinuityView` shows all chosen images in reading order.

- [ ] **Step 1: Write failing tests** in `tests/test_illustrations.py`:
  - `test_pilot_picks_shared_single_and_varied_without_duplicates`
  - `test_pilot_small_plan_returns_available`
  - `test_remaining_blocked_until_pilot_ok_or_skip`
  - `test_pilot_ok_cleared_when_pilot_scene_changes`
  - `test_capability_failure_queues_nothing`: a scene with 4 humans and a local capability of max 3 gives an error naming the scene, and the job count stays 0.
  - `test_estimate_counts_versions`
  - `test_cleanup_keeps_selected_references_and_history`

  Run `uv run pytest tests/test_illustrations.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the service and the routes.** Run `uv run pytest -q`. Expected: pass.
- [ ] **Step 3: Write failing UI tests:** confirm shows the request count and "paid" for OpenAI; Accept as is calls the endpoint and the badge changes to accepted.

  Run `npm --prefix web test`. Expected: FAIL.
- [ ] **Step 4: Implement the UI.** Run `npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 5: Commit.** `git commit -m "feat: pilot and batch illustration with version selection"`.

### Task 14: Picture-book renderer, checks and export

**Files:**
- Create: `src/bookcreator/render/{__init__,geometry,html,fit,checks,export}.py`, `render/fonts/` (Noto Serif, Noto Sans, and Comic Neue, regular and bold, with OFL license files), `api/routes/export.py`, `tests/test_render.py`

**Interfaces:**
- Consumes: `BookStore`, the models, `staleness`.
- Produces:
  - **Geometry** (`geometry.py`):
    - `PageBox(trim_w_mm, trim_h_mm, bleed_mm, safe_mm)`.
    - `page_box(spec) -> PageBox`.
    - `Slot(kind: Literal["image","text","caption"], x_mm, y_mm, w_mm, h_mm, panel_id: str | None)`.
    - `template_slots(template: TemplateId, box: PageBox, side: Literal["left","right"], spec) -> list[Slot]`.

    Image slots on edge pages extend into the bleed. Text slots stay inside the safe margin, with an extra inner margin (gutter side, +5 mm) for facing pages. A spread renders as two pages: one image spanning both, with the crop offset per page, and text on the slot of the configured side.
  - **HTML** (`html.py`): `render_html(store, mode: Literal["preview","print"], draft=False, font_sizes: dict[str,float] | None = None) -> str`.
    - The page sequence is cover, title page, dedication (if enabled), content pages, end page (if enabled), back cover (if enabled).
    - All text is escaped, and the fonts are referenced with `@font-face` from `render/fonts`.
    - Images are the selected candidates' original files, with `object-fit: cover` and `object-position` from the crop focus and the zoom applied by `transform: scale`.
    - In draft mode, missing images become a labeled placeholder box.
    - Preview mode differs from print only by the image URL scheme (`/api/books/{id}/files/...` versus `file://`). The test asserts the two outputs are equal after normalizing image URLs.
  - **Fitting** (`fit.py`): `fit_text(store, html_builder) -> tuple[dict[str,float], list[dict]]`. Each text block (`data-fit="<block_id>"`, a fixed-height container) is rendered with WeasyPrint. It measures the laid-out content height against the box height by walking `doc.pages[i]._page_box` descendants for the element. Font sizes shrink in 0.5 pt steps from `typography.body_pt` to `typography.min_pt`. It returns the chosen sizes and overflow issues `{code:"text_overflow", severity:"error", page_id, block_id}`.
  - **Checks** (`checks.py`): `check_book(store, draft=False) -> list[dict]` with codes:
    - `missing_image`, `unchosen_image`, `stale_image`: errors, or warnings in draft mode; an `accepted` status is not an issue.
    - `text_overflow` (error).
    - `low_resolution`: a warning when the effective DPI (source pixels / printed inches) is below `0.75 × 300`, reporting both values.
    - `bubble_overflow`: a warning when a bubble's text overflows its bubble.

    Each issue has `{code, severity, message, step, target, page_id}`, where `step` is the workspace step to open.
  - **Export** (`export.py`): `export_book(store, draft=False, formats={"pdf","html"}) -> ExportResult(dir: Path, pdf: Path | None, html: Path | None, issues)`.
    - It refuses (raises `BookError` listing the issues) when there are errors and `draft=False`.
    - It writes into `exports/<timestamp>[-draft]/` through a temp directory renamed at the end, so a cancelled or failed export leaves earlier exports intact.
    - It records `export_fingerprint` (selected candidate hashes, plan revision, typography, crops) in the result JSON.
  - **Routes:**
    - `GET /api/books/{id}/preview?page=<n>` returns HTML (the same builder in preview mode, with the fitted sizes).
    - `GET .../checks`.
    - `POST .../export` (a job) returns `{run_id}`; its result carries paths.
    - `POST .../open-path` (`{path}`) opens a file or folder inside the book with `xdg-open`, after a path check.

- [ ] **Step 1: Write the failing tests** in `tests/test_render.py`. The fixture is a 2-character book with selected fake candidates (2400×2400 px so DPI is fine, unless a test overrides it):
  - `test_picture_book_page_sequence_and_size`: with cover, title, and 12 content pages, the PDF has 14 pages, and the page 1 mediabox is `(210+6) mm` square.
  - `test_spread_consumes_two_pages`
  - `test_unicode_text_extractable`: `"Zażółć gęślą jaźń"` appears in the PDF text.
  - `test_html_escapes_markup`: narration `"<b>&"` appears as `&lt;b&gt;&amp;`.
  - `test_preview_equals_print_modulo_image_urls`
  - `test_text_shrinks_before_overflow`: a 150-word narration fits at a size ≥ the minimum and below the body size. A 2000-word narration produces `text_overflow` for that page, and `export_book` raises.
  - `test_stale_selection_blocks_final_but_draft_allowed`
  - `test_accepted_stale_does_not_block`
  - `test_low_resolution_warning_reports_dpi`: a 600 px image on a 21 cm page reports about 72 DPI, as a warning, and does not block.
  - `test_failed_export_keeps_previous_export`

  Run `uv run pytest tests/test_render.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the render modules.** Run `uv run pytest tests/test_render.py -q`. Expected: pass.
- [ ] **Step 3: Commit.** `git commit -m "feat: picture-book rendering, checks and PDF export"`.

### Task 15: Layout and Export steps (UI)

**Files:**
- Create: `api/routes/layout.py`, `tests/test_layout_api.py`, `web/src/routes/steps/{Layout,Export}.svelte`, `web/src/components/{PagePreview,CropHandles,TextEditor,IssueList}.svelte`, `web/src/lib/undo.ts`, tests beside them

**Interfaces:**
- Consumes: the preview, checks, and export routes (Task 14); the plan routes (Task 12).
- Produces (routes):
  - `PUT /api/books/{id}/layout/panels/{panel_id}` (`{narration?, lines?, crop?, bubbles?}`) saves a new plan revision via the store and returns the validation result.
  - `PUT .../layout/pages/{page_id}/template`.
  - Layout edits never stale images, except template changes that change an illustration's aspect ratio. Those update `Illustration.aspect_ratio`, which stales that illustration, and the UI warns before applying.
- Produces (UI):
  - `PagePreview` renders `GET preview?page=n` in a sandboxed iframe (`sandbox="allow-same-origin"`, no scripts) scaled to fit. Spreads are shown side by side.
  - `CropHandles` overlay: drag the focal point, use the wheel for zoom, with normalized coordinates.
  - `TextEditor` side panel for narration and lines.
  - `undo.ts` provides an `UndoStack<T>` with `push`, `undo`, `redo`, and `canUndo`, holding up to 100 entries per session. Ctrl+Z and Ctrl+Shift+Z are bound.
  - While a new preview renders, the old one is dimmed with "Updating preview…".
  - Export step: an `IssueList` grouped by severity, where each issue navigates to `#/book/<id>/<step>`, focusing the target. The Draft toggle, the Export button (a job with progress), and Open/Show in folder follow.

- [ ] **Step 1: Write failing tests.**
  - `tests/test_layout_api.py`:
    - `test_crop_edit_persists_and_keeps_image_fresh`
    - `test_template_change_with_new_aspect_stales_and_warns`: the response includes `stales: ["<illustration_id>"]`.
  - `undo.test.ts`: push, undo, and redo sequences behave correctly.
  - `Layout.test.ts`: a crop drag sends a PUT with the normalized focus, and Ctrl+Z restores the previous crop and sends a PUT.
  - `Export.test.ts`: clicking a `stale_image` issue navigates to the Illustrations step.

  Run `uv run pytest tests/test_layout_api.py -q && npm --prefix web test`. Expected: FAIL.
- [ ] **Step 2: Implement the routes and the UI.** Run `uv run pytest -q && npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 3: Check by hand** with fake providers: run `BOOKCREATOR_FAKE_PROVIDERS=1 uv run bookcreator` and make a 4-page picture book end to end. That variable is read only in `context.default_context()`, which logs a warning and shows a "Test mode: fake providers" banner, and it is documented as development-only. Expected: the PDF opens with the chosen images and text.
- [ ] **Step 4: Commit.** `git commit -m "feat: layout preview, crop and text editing, export screen"`.

### Task 16: Comics: panel templates and speech bubbles

**Files:**
- Modify: `render/geometry.py`, `render/html.py`, `render/fit.py`, `render/checks.py`
- Create: `web/src/components/BubbleHandles.svelte`, `tests/test_comics.py`, `web/src/components/BubbleHandles.test.ts`

**Interfaces:**
- Consumes: Tasks 14–15.
- Produces:
  - **Templates:** comic templates `comic_1..comic_4`:
    - `comic_1`: one large panel.
    - `comic_2`: two stacked panels.
    - `comic_3`: one wide panel on top, two below.
    - `comic_4`: a 2×2 grid.

    `ComicSettings.gutter_mm` sets the gaps. The reading order is the panel order, mirrored for `rtl`. An optional caption box at the top of a panel holds the narration.
  - **Bubbles:** inline SVG in each panel, with a rounded-rect body plus a triangular tail path to `(tail_x, tail_y)`. The text is an HTML block positioned over the body (so it is fitted and extractable). The speaker name is not shown.
  - **Checks:** text overflow inside a bubble is `bubble_overflow` (a warning). A bubble body more than 50% outside the panel's safe area is a warning.
  - **UI:** `BubbleHandles` overlay on `PagePreview` per panel, for dragging the bubble body and dragging the tail target. It saves through `PUT layout/panels/{id}` with `bubbles`, and works with the undo stack.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_comics.py`:
    - `test_comic_reading_order_in_pdf_text`: panel texts appear in order A, B, C in the extracted text for `ltr`.
    - `test_comic_page_count_and_size_a4`
    - `test_bubble_positions_roundtrip_and_render_coordinates`: a bubble at `x=.1, y=.2` renders with the SVG/body left at 10% of the panel width.
    - `test_long_dialogue_in_narrow_panel_reports_bubble_overflow`: the glyphs `"ąę"` are still in the HTML.
    - `test_comic_preview_equals_print`.
  - `BubbleHandles.test.ts`: a drag sends normalized coordinates clamped inside the panel.

  Run `uv run pytest tests/test_comics.py -q && npm --prefix web test`. Expected: FAIL.
- [ ] **Step 2: Implement the comic templates and bubbles.** Run `uv run pytest -q && npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 3: Commit.** `git commit -m "feat: comic panels and draggable speech bubbles"`.

### Task 17: Local image provider

**Files:**
- Create: `src/bookcreator/images/local.py`, `api/routes/local.py` (readiness and download), `tests/test_local.py`, `tests/test_local_gpu.py` (`@pytest.mark.gpu`)

**Interfaces:**
- Consumes: the Task 1 verdict, `GpuWorkerClient` (Task 10), `ImageRequest`.
- Produces:
  - **Engine:** `class LocalEngine` (the worker engine class, `bookcreator.images.local:LocalEngine`), with `generate(request_dict, staging: Path) -> dict` and `release()`.
    - It implements the engine named in the Task 1 doc, with the steps, offload, and quantization recorded there.
    - If the verdict was the fallback, it runs SDXL plus IP-Adapter plus-face: one approved face reference per character, regional masks by the character's planned left-to-right order, and no adapter when there are no references.
    - The style preset's `local` dict supplies an optional LoRA (`repo`, `file`, `weight`, `trigger`).
  - **Capabilities:** `local_capabilities(engine_name) -> Capabilities`, which declares the real limits. For the fallback: 3 references, `{"human"}`, seeds `True`.
  - **Readiness:** `readiness() -> {deps: bool, gpu: str | None, vram_gb, models: {id: "missing"|"partial"|"ready"}}`, computed without importing torch in the main process, via a short subprocess.
  - **Model download:** `POST /api/local/download` streams progress events. It uses `huggingface_hub.snapshot_download` in the worker with a tqdm-to-event bridge.
  - **Factory:** `context.image_factory` returns a `GpuWorkerClient(engine="bookcreator.images.local:LocalEngine")` for `local`. It never returns OpenAI for a local book.

- [ ] **Step 1: Write failing tests** in `tests/test_local.py` (no GPU, with a fake pipeline injected into `LocalEngine(pipeline_factory=...)`):
  - `test_no_reference_request_skips_adapter`
  - `test_approved_references_passed_in_order_with_labels`
  - `test_capabilities_reject_animal_or_too_many`: per the chosen engine.
  - `test_missing_deps_message_suggests_openai_without_fallback`
  - `test_main_process_never_imports_torch`: `readiness()` leaves `torch` out of `sys.modules`.

  `tests/test_local_gpu.py`: `test_real_engine_generates_two_character_scene` writes a 1024 px PNG.

  Run `uv run pytest tests/test_local.py -q`. Expected: FAIL.
- [ ] **Step 2: Implement the local engine, readiness, and download route,** plus the Settings UI readiness panel (deps, GPU, models, Download button with progress). Run `uv run pytest -q && npm --prefix web test && npm --prefix web run build`. Expected: pass.
- [ ] **Step 3: Run the opt-in GPU test.** Run `uv run pytest -m gpu tests/test_local_gpu.py -q`. Expected: pass on the author's machine. Record the time per image in the ledger.
- [ ] **Step 4: Commit.** `git commit -m "feat: local GPU image provider"`.

### Task 18: Preset editor, end-to-end test, desktop entry and acceptance

**Files:**
- Create: `web/src/routes/PresetEditor.svelte`, `web/e2e/full-book.spec.ts` (Playwright), `src/bookcreator/testing/serve.py` (starts the backend with fake providers for e2e), `packaging/bookcreator.desktop`, `packaging/install-desktop-entry.sh`
- Modify: `README.md` (rewrite), `presets/builtin/samples/*.png` and style `sample` fields
- Test: `tests/test_presets_api.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - **Preset editor:** Duplicate, edit, delete, and open folder for style and format presets. It validates against the preset models with field errors, and shows "Built-in presets can be duplicated, not edited". A book's settings show "based on <preset>" with an **Update from preset** action that re-snapshots and reports which items become stale.
  - **E2E server:** `bookcreator.testing.serve:main(port, token, data_dir)` runs uvicorn with `FakeImageProvider` and `ScriptedLLM` replies built from the requested page count.
  - **Desktop entry:** `install-desktop-entry.sh` writes `~/.local/share/applications/bookcreator.desktop` with `Exec=<repo>/.venv/bin/bookcreator` and an icon.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_presets_api.py`:
    - `test_duplicate_edit_user_preset`
    - `test_update_from_preset_reports_stale`
    - `test_book_unchanged_when_preset_deleted`
  - `web/e2e/full-book.spec.ts`, launching `serve.py`:
    - Create a picture book, add 2 characters, generate designs, select, generate views, approve, generate outline and story, plan 4 pages, run the pilot and mark it OK, generate the remaining illustrations, and choose versions.
    - Go back: edit one character's description, check that its scenes show stale, regenerate one and accept the other as-is.
    - Export a PDF and assert the file exists with 6 pages.
    - Repeat for a 2-page comic, dragging one bubble and reopening the book to see the bubble in its saved position.

  Run `uv run pytest tests/test_presets_api.py -q && npx --prefix web playwright test`. Expected: FAIL.
- [ ] **Step 2: Implement the preset editor, `serve.py`, and the desktop entry.** Rewrite the README:
  - install (uv, Node, WeasyPrint system libs, the optional `--extra local`)
  - `npm --prefix web ci && npm --prefix web run build`
  - desktop entry
  - keys and keyring
  - local models
  - limitations: references reduce but do not guarantee consistency; no PDF/X/CMYK

  Run `uv run pytest -q && npm --prefix web test && npx --prefix web playwright test`. Expected: all pass.
- [ ] **Step 3: Generate style samples.** With the author's chosen provider, generate one sample image per built-in style (the same neutral scene), and save them to `presets/builtin/samples/<id>.png` at 512 px. This is an explicit paid or GPU run, done only with the author's go-ahead.
- [ ] **Step 4: Run the acceptance with the author.** Following the spec's acceptance section, the author makes one picture book and one comic with two recurring characters in the real app, including going back. Record what failed and fix it in this task, or record it as a follow-up.
- [ ] **Step 5: Commit.** `git commit -m "feat: preset editor, desktop entry and end-to-end coverage"`.

## Final review and evidence

- [ ] **Map requirements to evidence.** Map each spec requirement and anti-goal to a task's test or a manual check. Record any unverified visual-quality claims as unverified.
- [ ] **Run the whole-branch review.** Run one fresh whole-branch review with the spec, this plan, the ledger, and the Review Focus list. Fix Critical and Important findings with failing tests first.
- [ ] **Run the full verification.** Run `uv run pytest -q && npm --prefix web test && npm --prefix web run build && npx --prefix web playwright test`. Expected: all pass. Do not merge or push without the author's instruction.
