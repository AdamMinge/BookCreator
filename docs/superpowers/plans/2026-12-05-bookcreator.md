# BookCreator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python CLI that turns a story idea plus photos of children into a print-ready picture-book PDF, with all images generated locally in a soft Ghibli-like style.

**Architecture:** One folder per book holding plain YAML/PNG files. A thin Typer CLI calls small modules (schemas, project, prompts, image backend, story backend, layout). Image and text generation sit behind interfaces so tests run with fakes and no GPU. Only the SDXL backend touches torch.

**Tech Stack:** Python 3.12 (uv), Typer, Rich, Pydantic v2, PyYAML, Pillow, OpenCV (face crop), WeasyPrint, Anthropic SDK, httpx (Ollama); optional extra `local`: torch, diffusers, transformers, accelerate, peft, safetensors; pytest.

**Spec:** `docs/superpowers/specs/2026-12-05-bookcreator-design.md`

## Global Constraints

- Python 3.12, pinned with `uv` (system Python is 3.14; do not use it).
- Hardware target: 8 GB VRAM. SDXL must use `enable_model_cpu_offload()` and `pipe.vae.enable_tiling()` (not `pipe.enable_vae_tiling()`, removed in current diffusers).
- `peft` is required for LoRA loading.
- Image models: `stabilityai/stable-diffusion-xl-base-1.0`; LoRA `rajfct/sdxl_ghibli` file `sdxl_ghibli.safetensors`, trigger `studghib`, weight 0.9; IP-Adapter `h94/IP-Adapter` subfolder `sdxl_models`, file `ip-adapter-plus-face_sdxl_vit-h.safetensors`, image encoder subfolder `models/image_encoder`, scale 0.5; scheduler DPM++ Karras; 30 steps; CFG 6.0.
- Style suffix (verbatim): `simple flat colors, soft shapes, minimal detail, clean children's picture book illustration, gentle pastel palette`.
- Negative prompt (verbatim): `photo, photorealistic, 3d render, realistic, detailed texture, deformed, text, watermark, dark, harsh outlines`.
- Positions are `left | center | right`; 1–3 characters per scene, no two on the same position.
- All text is typeset by the layout step. The image step never draws text, bubbles or captions.
- Photos never leave the machine. Text-LLM requests contain only the story idea, character first names, descriptions and outfits.
- Detect input image format by content, not extension (AVIF/WebP saved as `.jpg` occur).
- User-facing style preset name is `picture-book`; no studio name in output, filenames or CLI text.
- Print: page presets `square21` (21x21 cm) and `a5`; 3 mm bleed; 300 DPI target; image fills the top 70% of the page, text the bottom 30%.
- Book language is configurable (`book.yaml: language`); text and fonts must handle non-ASCII (e.g. Polish diacritics).

## Review Focus

Most likely first. Each line has a test in the owning task.

1. Photo with no detectable face: fall back to a centre crop and warn, never crash (Task 3).
2. Scene references an undefined character, or has >3 characters / duplicate positions: clear error naming scene and character, before any image is generated (Tasks 1, 2, 8).
3. LLM returns malformed or wrong-shaped output: retry, then clear error; never overwrite existing hand-edited scenes without `--force`; missing `ANTHROPIC_API_KEY` gives a clear message (Task 7).
4. Text with `&`, `<`, quotes, very long lines and non-ASCII names: HTML-escaped, renders, does not overflow the text area (Task 9).
5. Interrupted `illustrate` (Ctrl-C, OOM): finished images are kept, no corrupt partial file, re-run resumes only missing/stale scenes (Task 8).

---

## File Structure

```
pyproject.toml, .gitignore, README.md
src/bookcreator/
  __init__.py
  schemas.py          # Pydantic models (Scene, CharacterSpec, BookConfig...)
  project.py          # BookProject: paths, load/save, validate, status
  imageio.py          # open_image (content-sniffed), face crop
  prompts.py          # prompt text + region boxes -> GenerationRequest
  backends/
    base.py           # ImageBackend protocol, GenerationRequest, CharacterRef
    fake.py           # FakeImageBackend (tests)
    sdxl_local.py     # local SDXL + LoRA + IP-Adapter masks
  text/
    base.py           # TextBackend protocol
    claude.py, ollama.py
  story.py            # idea -> outline -> validated scenes
  illustrate.py       # run backend over scenes, atomic writes, staleness
  layout/
    pages.py          # PageSpec presets, image_size_for
    picture_book.py   # HTML + PDF, cover, upscale
  cli.py              # Typer app
tests/                # mirrors modules; conftest.py has tmp project fixture
```

### Task 1: Scaffold and schemas

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/bookcreator/__init__.py`, `src/bookcreator/schemas.py`, `tests/test_schemas.py`

**Interfaces:**
- Produces (in `schemas.py`):
  - `Position = Literal["left","center","right"]`
  - `DialogLine(speaker: str, text: str)`
  - `SceneCharacter(name: str, position: Position)`
  - `SceneImage(setting: str, action: str, characters: list[SceneCharacter], seed: int | None = None)`; validator: 1–3 characters, unique positions
  - `Scene(id: int, narration: str, dialog: list[DialogLine] = [], image: SceneImage)`
  - `CharacterSpec(name: str, description: str, outfit: str, approved_preview: str | None = None)`
  - `BookConfig(title: str, language: str = "en", page_size: Literal["square21","a5"] = "square21", style: str = "picture-book", layout: Literal["picture-book"] = "picture-book")`

- [ ] **Step 1: `git init`; create `.gitignore` (`.venv/`, `books/`, `spike/`, `__pycache__/`, `*.egg-info/`); `pyproject.toml` with `requires-python = ">=3.12,<3.13"`, console script `bookcreator = bookcreator.cli:app`, core deps from Tech Stack, optional extra `local`, dev group `pytest` and `pypdf` (used by Task 9). Run `uv sync --extra local --group dev`. Expected: env builds on Python 3.12.
- [ ] **Step 2: Write failing tests** in `tests/test_schemas.py`:
  - `test_scene_roundtrips_from_spec_yaml` — parse the spec's example scene (id 3, Max left / Leo right) via `Scene.model_validate`.
  - `test_more_than_three_characters_rejected`, `test_duplicate_position_rejected`, `test_zero_characters_rejected` — each `pytest.raises(ValidationError)`.
  - `test_book_config_defaults` — `language == "en"`, `page_size == "square21"`, `style == "picture-book"`.
- [ ] **Step 3: Run** `uv run pytest tests/test_schemas.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4: Implement** `schemas.py` as specified.
- [ ] **Step 5: Run** the tests. Expected: PASS.
- [ ] **Step 6: Commit** `git add -A && git commit -m "feat: scaffold project and schemas"`.

### Task 2: Book project folder, validation, status

**Files:**
- Create: `src/bookcreator/project.py`, `tests/conftest.py`, `tests/test_project.py`

**Interfaces:**
- Consumes: schemas from Task 1.
- Produces `class ProjectError(Exception)` and `class BookProject`:
  - `BookProject.create(root: Path, title: str, **config) -> BookProject` (makes `book.yaml`, `characters/`, `scenes/`, `images/`, `images/print/`, `build/`; error if exists)
  - `BookProject.open(root: Path) -> BookProject`
  - `.config: BookConfig`
  - `.scene_path(id: int) -> Path` (`scenes/003.yaml`), `.image_path(id) -> Path` (`images/003.png`), `.print_image_path(id) -> Path`, `.character_dir(name: str) -> Path`
  - `.load_scenes() -> list[Scene]` (sorted by id), `.save_scene(scene: Scene) -> None`
  - `.load_character(name) -> CharacterSpec`, `.save_character(spec) -> None`, `.list_characters() -> list[str]`
  - `.validate() -> None` raises `ProjectError` naming scene id and character if a scene uses an undefined character
  - `.status() -> list[tuple[str, str]]` rows like `("characters", "2 (Max, Leo)")`, `("scenes", "12")`, `("images", "5/12 done")`, plus a `next` row with the suggested command
- `conftest.py` fixture `project(tmp_path) -> BookProject` with characters Max and Leo.

- [ ] **Step 1: Write failing tests:** `test_create_makes_layout`, `test_create_existing_raises`, `test_scene_save_load_roundtrip` (preserves order and values), `test_validate_unknown_character_names_scene_and_character` (message contains `scene 3` and `Zed`), `test_status_suggests_next_command` (no characters → mentions `character add`; characters but no scenes → mentions `story`; scenes but missing images → mentions `illustrate`; all images → mentions `build`).
- [ ] **Step 2: Run** `uv run pytest tests/test_project.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `project.py`. Use PyYAML `safe_load`/`safe_dump` with `sort_keys=False`, `allow_unicode=True`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: book project folder, validation, status`.

### Task 3: Image IO and face crop

**Files:**
- Create: `src/bookcreator/imageio.py`, `tests/test_imageio.py`

**Interfaces:**
- Produces:
  - `open_image(path: Path) -> Image.Image` — RGB, sniffs format by content (AVIF/WebP/PNG/JPEG regardless of extension); raises `ValueError` with the path on unreadable input
  - `crop_face(img: Image.Image) -> tuple[Image.Image, bool]` — returns `(crop, found)`; OpenCV Haar cascade (`cv2.data.haarcascades`), largest face, expanded ~60% for hair/shoulders, square-ish; if none found returns a centre square crop and `found=False`

- [ ] **Step 1: Write failing tests:** `test_open_image_ignores_extension` (save a WebP and a PNG as `x.jpg`, both open); `test_open_image_garbage_raises_valueerror_with_path`; `test_crop_face_no_face_falls_back_to_center_crop` (solid-grey image → `found is False`, result square, no exception); `test_crop_face_offcenter_face` using a fixture image `tests/data/face.png` (add a small public-domain-free synthetic face is not reliable, so mark this test `@pytest.mark.skipif` unless `tests/data/face.png` exists; the author drops one photo there locally; it is gitignored).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** both functions; fallback path logs nothing (caller warns).
- [ ] **Step 4: Run.** Expected: PASS (face test skipped if no fixture).
- [ ] **Step 5: Commit** `feat: image io and face crop`.

### Task 4: Image backend interface, prompts, fake backend

**Files:**
- Create: `src/bookcreator/backends/__init__.py`, `backends/base.py`, `backends/fake.py`, `src/bookcreator/prompts.py`, `tests/test_prompts.py`

**Interfaces:**
- Produces in `backends/base.py`:
  - `@dataclass CharacterRef(name: str, face: Image.Image, position: Position, appearance: str)`
  - `@dataclass GenerationRequest(prompt: str, negative_prompt: str, characters: list[CharacterRef], width: int, height: int, seed: int)`
  - `class ImageBackend(Protocol): def generate(self, req: GenerationRequest) -> Image.Image`
  - `FakeImageBackend` in `fake.py`: returns a solid image of the requested size, records calls in `.calls`; optional `fail_on: set[int]` seeds to raise `RuntimeError` (used by Task 8)
- Produces in `prompts.py`:
  - `STYLE_TRIGGER = "studghib"`, `STYLE_SUFFIX`, `NEGATIVE_PROMPT` (verbatim from Global Constraints)
  - `region_boxes(positions: list[Position], width: int, height: int) -> list[tuple[int,int,int,int]]` — aligned with input order; 1 char → full frame; 2 → halves; 3 → thirds; characters are assigned left→right by position order
  - `build_request(scene: Scene, specs: dict[str, CharacterSpec], faces: dict[str, Image.Image], size: tuple[int,int], seed: int) -> GenerationRequest` — prompt = `studghib, {setting}, {action}, {each "name: description, outfit"}, STYLE_SUFFIX`; the scene's `seed` overrides the passed seed if set

- [ ] **Step 1: Write failing tests:** `test_region_boxes_one_two_three` (exact boxes for 1024x768: full; `(0,0,512,768)`/`(512,0,1024,768)`; thirds), `test_region_boxes_follow_input_order` (input `["right","left"]` returns the right box first), `test_prompt_contains_trigger_setting_outfit_and_suffix`, `test_prompt_has_no_text_rendering_words` (no "caption", "speech bubble", "text" in prompt), `test_scene_seed_overrides_default`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: image backend interface, prompts, fake backend`.

### Task 5: Local SDXL backend

**Files:**
- Create: `src/bookcreator/backends/sdxl_local.py`, `tests/test_sdxl_local.py`

**Interfaces:**
- Consumes: `GenerationRequest`, `region_boxes` (Task 4).
- Produces `class SdxlLocalBackend(ImageBackend)` with `__init__(self, lora_weight: float = 0.9, ip_scale: float = 0.5)`, lazy model load on first `generate`, and `generate(req) -> Image.Image`. Imports torch/diffusers inside methods so the package imports without the `local` extra.
- Behavior (from the spike): load CLIP vision encoder from `h94/IP-Adapter`/`models/image_encoder` fp16; SDXL pipeline fp16 variant; DPM++ Karras scheduler; `load_ip_adapter` plus-face; LoRA adapter `g`; `enable_model_cpu_offload()`; `vae.enable_tiling()`. For N characters: `IPAdapterMaskProcessor().preprocess(masks, height, width)` with masks built from `region_boxes`, reshaped to `[1, N, H, W]`; `set_ip_adapter_scale([[scale]*N])`; call with `ip_adapter_image=[[faces...]]` and `cross_attention_kwargs={"ip_adapter_masks": masks}`. One character: still use one mask (full frame).

- [ ] **Step 1: Write the smoke test** `test_generates_two_character_image`, marked `@pytest.mark.gpu` (register marker in `pyproject.toml`, deselected by default with `-m "not gpu"`): builds a 2-character request from two synthetic faces, calls `generate`, asserts the result is a PIL image of the requested size. Also `test_import_without_torch_is_lazy` (not gpu): importing the module and constructing the backend does not import `torch` (check `"torch" not in sys.modules` in a subprocess).
- [ ] **Step 2: Run** `uv run pytest tests/test_sdxl_local.py -m "not gpu" -v`. Expected: lazy test FAILS (module missing).
- [ ] **Step 3: Implement** as described. Reference the spike scripts `spike/spike2.py` and `spike/spike3.py` for the working call shapes.
- [ ] **Step 4: Run** lazy test (PASS), then `uv run pytest tests/test_sdxl_local.py -m gpu -v` on the author's machine. Expected: PASS in under ~2 minutes after first-time model download.
- [ ] **Step 5: Commit** `feat: local SDXL backend with masked face references`.

### Task 6: Character add and previews

**Files:**
- Create: `src/bookcreator/characters.py`, `tests/test_characters.py`

**Interfaces:**
- Consumes: `BookProject`, `open_image`, `crop_face`, `build_request`-style prompts, `ImageBackend`.
- Produces:
  - `add_character(project: BookProject, name: str, photos: list[Path], description: str, outfit: str, backend: ImageBackend | None, previews: int = 3, warn: Callable[[str], None] = print) -> CharacterSpec` — copies photos to `characters/<name>/photos/` (re-saved as PNG, so format is normalized), writes `face.png` from the first photo with `crop_face`, calls `warn(...)` when no face found, saves `character.yaml`, and (if backend given) writes `previews/1..N.png` of the character alone in a neutral scene
  - `approve_preview(project, name: str, index: int) -> None` — sets `approved_preview` in `character.yaml`; error if file missing
  - `load_face(project, name) -> Image.Image`

- [ ] **Step 1: Write failing tests** (FakeImageBackend): `test_add_character_writes_files` (photos normalized to PNG, `face.png`, `character.yaml` with description/outfit), `test_add_character_accepts_webp_named_jpg`, `test_no_face_warns_and_still_succeeds` (grey photo → warning collected), `test_previews_generated_with_backend` (3 files; backend saw prompt containing outfit), `test_add_existing_character_raises`, `test_approve_preview_missing_raises`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: character add with face crop and previews`.

### Task 7: Story generation (text backends)

**Files:**
- Create: `src/bookcreator/text/__init__.py`, `text/base.py`, `text/claude.py`, `text/ollama.py`, `src/bookcreator/story.py`, `tests/test_story.py`

**Interfaces:**
- Produces:
  - `class TextBackend(Protocol): def complete(self, system: str, user: str) -> str`
  - `ClaudeTextBackend(model: str = "claude-sonnet-5-5")`: reads `ANTHROPIC_API_KEY`; raises `RuntimeError("ANTHROPIC_API_KEY is not set ...")` with a how-to-fix message at construction if missing
  - `OllamaTextBackend(model: str, host: str = "http://localhost:11434")` via httpx `/api/chat`
  - `class StoryError(Exception)`
  - `generate_story(project: BookProject, idea: str, backend: TextBackend, pages: int = 14, force: bool = False, max_attempts: int = 3) -> list[Scene]` — stage 1 asks for a JSON outline (`title`, `beats[]`); stage 2 asks for a JSON list of scene objects matching `Scene`; parses (tolerating a fenced ```json block), validates every scene with Pydantic and `project.validate()`-style character check, retries with the error message appended, then raises `StoryError`; saves scenes and updates `book.yaml` title only after full success; refuses if `scenes/` is non-empty and `force` is False (`StoryError` mentioning `--force`)
  - The prompts include only: idea, language, character names/descriptions/outfits, scene schema, page count. Never photo paths or image data.

- [ ] **Step 1: Write failing tests** with a scripted `FakeTextBackend` (list of canned replies): `test_valid_story_saves_scenes_and_title`, `test_fenced_json_accepted`, `test_malformed_reply_retries_then_succeeds` (second reply valid), `test_always_malformed_raises_story_error_and_saves_nothing`, `test_unknown_character_in_reply_is_rejected_and_retried`, `test_existing_scenes_not_overwritten_without_force`, `test_force_replaces_scenes`, `test_prompt_contains_no_photo_paths` (assert the strings `photos/`, `.png`, `.jpg` absent from every request), `test_claude_backend_missing_key_message` (monkeypatch env).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Claude backend uses the `anthropic` SDK `messages.create`; keep `max_tokens` high enough for a 14-scene book.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: story generation with validation and retry`.

### Task 8: Illustrate

**Files:**
- Create: `src/bookcreator/illustrate.py`, `tests/test_illustrate.py`

**Interfaces:**
- Consumes: `BookProject`, `build_request`, `load_face`, `ImageBackend`, `image_size_for` (Task 9 — until it exists use a `size` parameter default of `(1216, 832)`).
- Produces `illustrate(project: BookProject, backend: ImageBackend, scene_ids: list[int] | None = None, seed: int | None = None, force: bool = False, size: tuple[int,int] = (1216, 832), on_progress: Callable[[int,int,int], None] = lambda *_: None) -> list[int]` returning the ids generated.
  - Calls `project.validate()` first (before any generation).
  - Skips scenes whose image exists and whose input hash is unchanged; the hash (of scene YAML content + character specs + seed + size) is stored in `images/003.json` next to the PNG; `force` or `scene_ids`+`seed` regenerates.
  - Writes via temp file then `os.replace`, so an interrupted run never leaves a corrupt PNG; images finished before an exception stay.

- [ ] **Step 1: Write failing tests** (FakeImageBackend): `test_generates_all_missing`, `test_second_run_skips_unchanged`, `test_edited_scene_regenerates_only_that_scene`, `test_single_scene_with_seed`, `test_undefined_character_fails_before_any_generation` (backend `.calls` empty), `test_failure_midway_keeps_finished_images_and_resumes` (backend fails on scene 3 → scenes 1–2 exist, no `003.png`, no stray tmp file; rerun with a good backend generates only 3+), `test_progress_callback_called`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: illustrate with resume and staleness`.

### Task 9: Picture-book layout

**Files:**
- Create: `src/bookcreator/layout/__init__.py`, `layout/pages.py`, `layout/picture_book.py`, `tests/test_layout.py`

**Interfaces:**
- Produces in `pages.py`:
  - `@dataclass PageSpec(width_mm: float, height_mm: float, bleed_mm: float = 3.0, dpi: int = 300)` and `PAGE_SIZES = {"square21": PageSpec(210,210), "a5": PageSpec(148,210)}`
  - `image_size_for(page: PageSpec) -> tuple[int,int]` — nearest SDXL bucket (multiples of 64, ~1 MP) to the aspect of the image area (full page width + bleed × 70% of page height)
- Produces in `picture_book.py`:
  - `render_page_html(scene: Scene, image_src: str, page: PageSpec) -> str` — image fills the top 70%, narration and dialog below; all text passed through `html.escape`; CSS `overflow: hidden` plus font-size shrink via a length-based size class so long text fits the 30% area
  - `render_book_html(project: BookProject, page: PageSpec, print_images: bool = True) -> str` — cover page then scene pages; CSS `@page { size: ...; bleed: 3mm; }`
  - `upscale_to(img: Image.Image, target_width_px: int) -> Image.Image` — Lanczos resize (never downsize); v1 upscaler
  - `build_pdf(project: BookProject, out: Path | None = None) -> Path` — upscales each image to `page.width_mm+2*bleed` at 300 DPI into `images/print/`, renders HTML, writes `build/book.pdf` via WeasyPrint; raises `ProjectError` listing scenes with missing images
  - Cover: title from `book.yaml` over the first scene image.

- [ ] **Step 1: Write failing tests:** `test_image_size_for_square_is_1216x832`; `test_image_size_multiples_of_64`; `test_html_escapes_special_characters` (narration `Tom & "Jerry" <b>` appears escaped, no raw `<b>`); `test_polish_diacritics_preserved` (`Zażółć gęślą jaźń` in HTML and in the PDF text via a PDF text extractor if available, else HTML only); `test_long_text_uses_small_size_class`; `test_upscale_never_downsizes`; `test_build_pdf_creates_file_with_expected_page_count` (FakeImageBackend images for 3 scenes → PDF has cover + 3 pages, page size ≈ 216x216 mm including bleed, check with `pypdf` as a dev dependency); `test_build_pdf_lists_missing_images`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Use a bundled font with Latin-Extended coverage (e.g. DejaVu Serif or Nunito, shipped under `src/bookcreator/layout/fonts/`, license file alongside). Verify WeasyPrint system libraries (pango) with `uv run python -c "import weasyprint"`; if it fails, install the OS package noted in README.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: picture-book layout and PDF build`.

### Task 10: CLI

**Files:**
- Create: `src/bookcreator/cli.py`, `tests/test_cli.py`, `README.md`
- Modify: `src/bookcreator/illustrate.py` (default size from `image_size_for(page)`)

**Interfaces:**
- Consumes: everything above.
- Produces a Typer `app` with commands, run from inside or via `--book <path>` (default: current directory containing `book.yaml`; `init` creates `books/<slug>`):
  - `init <slug> --title TEXT [--language en] [--page-size square21|a5]`
  - `character add <name> <photo>... --description TEXT --outfit TEXT [--no-previews]` and `character approve <name> <index>`
  - `story "<idea>" [--pages 14] [--ollama MODEL] [--force]`
  - `illustrate [--scene N] [--seed S] [--force]`
  - `build [--out PATH]`
  - `status`
  - Rich progress for `illustrate`, Rich table for `status`, and a "next:" hint after each command. Errors (`ProjectError`, `StoryError`) print a red message and exit code 1, no traceback.
- Backends are built by factory functions (`make_image_backend()`, `make_text_backend(ollama: str | None)`) so tests monkeypatch them with fakes.

- [ ] **Step 1: Write failing tests** with `typer.testing.CliRunner` and patched factories: `test_init_creates_book`, `test_status_shows_next_hint`, `test_character_add_then_story_then_illustrate_then_build` (full flow, fakes, ends with `build/book.pdf` existing), `test_illustrate_single_scene_only_touches_that_image`, `test_errors_exit_1_without_traceback` (undefined character → exit code 1, output has no `Traceback`), `test_cli_output_has_no_studio_name` (output never contains `ghibli`).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** CLI and README (setup with `uv sync --extra local`, first-run model download ~10 GB, command walkthrough, hardware notes, privacy note).
- [ ] **Step 4: Run** `uv run pytest -m "not gpu" -v`. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: CLI`.

### Task 11: Real end-to-end on the author's machine

**Files:**
- Create: `tests/test_e2e_gpu.py`

- [ ] **Step 1: Write** `test_two_character_book_end_to_end`, marked `gpu`: init a book, add two characters from the author's photos (path from env `BOOKCREATOR_TEST_PHOTOS`, skip if unset), write 3 hand-written scenes (one with both characters), run `illustrate` with the real backend and `build`; assert 3 images exist, the PDF exists and has 4 pages.
- [ ] **Step 2: Run** `uv run pytest -m gpu tests/test_e2e_gpu.py -v` with the env var set. Expected: PASS; the author reviews the images and PDF by eye (likeness, style consistency) and notes tuning needs (IP-Adapter scale, LoRA weight, per-child skin tone wording).
- [ ] **Step 3: Commit** `test: gpu end-to-end smoke test`.

---

## Self-review notes

- Spec coverage: pipeline commands (Tasks 2, 6–10), scene schema (1), local SDXL with masks (4–5), story with Claude/Ollama (7), layout/bleed/DPI/cover/upscale (9), privacy and no-text-in-images (Global Constraints, tests in 4 and 7), resume/regenerate-one-page (8), non-ASCII (9). Comic layout, per-child LoRA and hosted backend are non-goals and have no tasks.
- Not covered on purpose: Real-ESRGAN (v1 uses Lanczos upscaling; the spec left the upscaler to the builder), back cover (optional in spec).
- Type names used across tasks: `Scene`, `CharacterSpec`, `CharacterRef`, `GenerationRequest`, `ImageBackend`, `TextBackend`, `BookProject`, `PageSpec` match their defining tasks.
