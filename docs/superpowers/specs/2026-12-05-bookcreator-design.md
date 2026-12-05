# BookCreator — design

Status: draft for approval (2026-12-05)

## Intent and why

A personal CLI tool that makes custom printed children's books for the author's sister's sons. From a short story idea and a photo of each child, it writes the story as scene files, draws every page in a soft, simple, Ghibli-like picture-book style with the real children recognizable as characters, and assembles a print-ready PDF. One book may feature several children (for example two brothers).

It is for a handful of family books, used by one person. It is not a product.

## Goals

- Story idea in, print-ready PDF out, through a short sequence of CLI commands.
- Children recognizable and consistent across all pages, including two or more in one scene.
- One fixed, simple "children's picture book, Ghibli-like" look across the whole book.
- Free per book: images are generated locally on the author's machine (RTX 4060 laptop, 8 GB VRAM, 30 GB RAM).
- Everything is plain files in one folder per book, so any step can be inspected, hand-edited, and re-run alone (e.g. regenerate page 7 only).
- Pleasant terminal UX (Rich output, progress bars, clear next-step hints).

## Non-goals (v1)

- No GUI or web app. No accounts, database, or server.
- No comic layout in v1 (it is milestone 2, see below).
- No per-child LoRA training in v1 (optional later upgrade).
- No hosted image API in v1 (the image backend is an interface, so one can be added later).
- No multi-user, sharing, or ordering/printing integration.

## Anti-goals (a failure even if it technically works)

- Children's photos leaving the machine. The image step runs locally. The story step sends only a text story idea, never photos or surnames.
- Text drawn by the image model (misspelled, uneditable). All text is typeset by the layout step.
- A fully automatic black box. The author must be able to review and edit the story and the characters before images are generated.
- A book where the children look different on every page.

## Constraints

- Hardware: 8 GB VRAM. SDXL-class models fit (with CPU offload); Flux is too slow. Spike measured about 15–30 s per image (1024x768).
- System Python is 3.14, which ML libraries do not support well. The project pins Python 3.12 using `uv`.
- Style models are community LoRAs. v1 default is `rajfct/sdxl_ghibli` (MIT license, trigger word `studghib`). Style presets are named generically in the UI ("picture-book"); the studio's name is not used in output or filenames.
- Spike-confirmed limits: SDXL follows complex actions weakly ("riding a giant cat" became "sitting next to a cat"); skin tone can drift from the photo; clothes drift unless fixed in the prompt.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Local SDXL + style LoRA + IP-Adapter Plus Face with per-child attention masks, in one pass | Free, fast, no training. Likeness is "good", not exact. Children are pinned to regions of the frame. |
| B (later, optional) | A plus a LoRA trained per child from 10–20 photos | Much better likeness and outfit consistency, handles overlap. ~30 min setup per child, needs more photos. |
| C | Hosted image API | Best polish and prompt-following, no GPU work. Costs money, photos leave the machine. |

Chosen: **A**, with B as a possible upgrade. Reason: the spike (see Evidence) showed A gives two clearly distinct, recognizable children in the target style at ~27 s per scene.

Layout formats: the author wants both (1) a picture book (image with text below) and (2) a comic (panels with speech bubbles). Decision: build picture book first, comic as milestone 2. Both read the same scene files and images.

## Evidence from the spike

Throwaway code in `spike/` (not part of the product). Results:

- Plain SDXL + face adapter: likeness decent but style drifts between pages (watercolor vs inked), eye colour varies.
- Three SDXL style LoRAs compared (StoryBook Redmond V2, KappaNeuro Ghibli, rajfct sdxl_ghibli) with simplified prompts ("simple flat colors, soft shapes, minimal detail, clean children's picture book illustration"): `studghib` was the best match for "simple, soft, Ghibli-like".
- Two real photos (blond bowl cut; dark curls) through IP-Adapter Plus Face with left/right masks: two distinct, recognizable children in three of three seeds, ~27 s each. Face crop is needed when the face is off-centre.
- Library notes: `peft` is required for LoRAs; in current diffusers use `pipe.vae.enable_tiling()`; `enable_model_cpu_offload()` is needed for 8 GB; input photos may be AVIF/WebP with a `.jpg` name, so detect format by content.

## Design

### Pipeline (each step is a CLI command and can be re-run alone)

```
init  →  character  →  story  →  [review/edit]  →  illustrate  →  build
```

1. `bookcreator init <slug>` creates the book folder and `book.yaml` (title, language, page size, style preset, layout).
2. `bookcreator character add <name> <photo...>` copies the photos, detects/crops the face, asks (or takes flags) for a short fixed description (hair, eyes, skin tone, outfit), and generates a few stylized preview images for the author to approve. Stores `character.yaml`.
3. `bookcreator story "<idea>"` asks a text LLM for an outline, then scene files, using the character descriptions. The author reviews/edits the YAML.
4. `bookcreator illustrate [--scene N] [--seed S] [--all]` generates one image per scene locally; re-run for a single bad page.
5. `bookcreator build` typesets pages, adds cover, upscales images to print resolution, writes the PDF.
6. `bookcreator status` shows what exists, what is stale, and the suggested next command.

### Book folder

```
books/<slug>/
  book.yaml
  characters/<name>/{photos/, face.png, character.yaml, previews/}
  scenes/001.yaml … NNN.yaml
  images/001.png … (raw)   images/print/001.png (upscaled)
  build/book.pdf
```

### Scene file (one beat = one page in picture-book layout)

```yaml
id: 3
narration: "Max and Leo found a small white cat in the forest."
dialog:
  - {speaker: Max, text: "Look, a kitten!"}
  - {speaker: Leo, text: "Let's take it home."}
image:
  setting: "quiet forest with tall trees, soft morning light"
  action: "two boys kneel and pet a small white cat"   # short, concrete
  characters:
    - {name: Max, position: left}
    - {name: Leo, position: right}
  seed: null
```

Rules: prompts are short and concrete (SDXL weak at complex actions). Positions are `left | center | right` (1–3 characters). Each character's fixed outfit comes from `character.yaml` and is injected into every prompt.

### Image generation

- Backend interface `ImageBackend.generate(scene, characters, size, seed) -> Image`; v1 implementation is local SDXL (`stabilityai/stable-diffusion-xl-base-1.0`) + `rajfct/sdxl_ghibli` LoRA (weight ~0.9) + `h94/IP-Adapter` `ip-adapter-plus-face_sdxl_vit-h` (scale ~0.5), DPM++ Karras, 30 steps, CFG ~6.
- One face reference per character; each gets a region mask for its position (left/center/right) via diffusers `IPAdapterMaskProcessor`.
- Prompt = style trigger + setting + action + per-character appearance/outfit + the "simple flat colors…" style suffix; fixed negative prompt.
- Image size is chosen from the layout (SDXL-friendly buckets) and later upscaled for print.
- Image step does not render text; no speech bubbles or captions inside images.

### Story generation

- `TextBackend` interface. Default: Claude API (cents per book). Optional: local Ollama (weaker stories on 8 GB). Sends only the story idea, character first names, ages and appearance descriptions, never photos.
- Two stages: outline (title, ~12–16 beats) then scene YAML. Output is validated against the scene schema; invalid output is retried, then reported.
- Output language follows `book.yaml` (author may want a language other than English).

### Layout and print (picture book)

- HTML+CSS typeset to PDF with WeasyPrint (fonts, bleed, page size via CSS).
- Template: image on top, narration text below, dialog lines styled inline. Square or portrait page presets (e.g. 21x21 cm, A5), 3 mm bleed, 300 DPI target.
- Upscale step (Real-ESRGAN or similar) from ~1 MP generated images to print resolution.
- Front cover: title + first/hero image. Back cover optional.
- Output interior PDF (+ cover PDF).

### Milestone 2: comic layout

Same scene files and images. A page holds 3–4 beats in a panel grid, bubbles with tails pointing at the speaker (position known from the scene's `position` and mask), narration boxes. Needs per-panel image sizes and bubble placement; designed then, not now.

### Tech stack (my call, correctable)

Python 3.12 (uv), Typer + Rich, Pydantic for schemas, PyYAML/ruamel for files, diffusers/torch/peft/transformers, Pillow, WeasyPrint, Anthropic SDK for the default story backend. Tests: pytest, with the image backend faked in tests.

## Calls I made (not discussed; please check)

- Cover included in v1; back cover optional.
- Character "preview" step so the author approves the look and fixed outfit before scenes are drawn.
- Characters are limited to 1–3 per scene in v1, placed by left/center/right masks.
- Style preset is generic-named; models are downloaded on first use to the Hugging Face cache.
- Story LLM default is Claude API (needs a key); a local Ollama option exists but is not the default.
- Book language is configurable.

## Left to the builder

- Exact prompt wording and per-character prompt templates; tuning IP-Adapter scale and LoRA weight.
- CLI flags and Rich UX details; error messages.
- Page-size presets and typography (font choice, spacing).
- Choice of upscaler.
- Retry/resume behaviour for long runs; caching of unchanged scenes.

## Open risks

- Likeness is "good, not exact"; skin tone may drift. Mitigation: put skin tone in the character description; B (per-child LoRA) later.
- Weak action following; mitigation: short concrete prompts, per-page regenerate with `--seed`.
- 1–3 character limit and fixed left/center/right placement constrain composition.
- Memory on 8 GB; mitigation: CPU offload, VAE tiling, one scene at a time.
