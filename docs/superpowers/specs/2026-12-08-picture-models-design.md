# A better, selectable local picture model: design

Date: 2026-12-08. This is sub-project 3 of 5, after "scene stability" and "local only + better stories", both merged.

The author chose approach 1: test candidates first, then offer two or three models in Settings. Earlier the author had pre-approved decisions ("go step by step, i approve your action so no wait for me"). Calls I made are marked *my call*.

## Why

The author wants pictures that look better than the current engine's, and wants to choose the picture model. Slower pictures are fine.

The books are gifts for family and friends and are never sold. So models whose licence allows only personal or non-commercial use are allowed.

The author did not say what disappoints them most. *My call:* "better" is judged on the problems the author raised before, then on general quality:

1. **The right cast.** The right characters, nobody extra, and people and animals never swapped.
2. **Real animals look like animals**, not like people with animal heads.
3. **The same characters from page to page.** This depends on the reference images.
4. **Detail and closeness to the book's art style.**

## What exists today

- **The one engine.** `images/local.py` holds a single engine, FLUX.2 klein 4B (`ENGINE_ID = "flux2-klein-4b"`). It runs with the transformer and text encoder in NF4 and `enable_model_cpu_offload`, in a separate GPU worker (`jobs/gpu_worker.py`). It takes about 12 s per picture with a peak of about 3.1 GiB. Reference images are passed as a list, up to `max_references(ref_size)`.
- **Quality presets.** `QUALITY_PRESETS` (fast/balanced/best) change only the picture and reference sizes; the steps stay at 4, because klein is distilled. There is also "custom" (steps, size, ref_size).
- **The model setting.** `GenerationSettings.local_engine: str = ""` means klein. Any other value is refused with a message. In the UI this is the free-text "Picture model" field.
- **Download.** `images/local_setup.py` downloads the one pinned repo revision with `snapshot_download`, in its own subprocess, resumable, with a Download button.
- **Picture fingerprints.** The quality a picture was made with enters its fingerprint only when it differs from the book's setting (`recorded_quality` / `local_quality` in `core/staleness.py`). `tests/test_fingerprint_pins.py` pins the fingerprints.
- **The style LoRA.** A style can name one (`style.local`: repo, file, revision, weight, trigger), loaded with `load_lora_weights`. LoRAs are built for one base model.
- **Checking pictures.** The picture checker (qwen3-vl in the app's Ollama engine) and the app-wide GPU lease are in place. A picture batch holds the card while its worker is loaded.
- **The machine.** An RTX 4060 Laptop with 8 GB, 30 GB of RAM and about 650 GB of free disk.

## Goals

1. **Measure.** Measure 4–6 candidate models on this machine with the app's real scenes, and pick the default and 1–2 alternatives.
2. **Choose in Settings.** Settings has a "Picture model" choice: a Select of the installed models, each with a label naming its trade-off (for example "Fast", "Detailed, slower"), its download size, its licence in one line, and Install/Remove.
3. **One model per book.** Each book keeps its own picture model. A new book takes the app's choice. Changing a book's model marks its pictures and references as out of date, the same way a quality change does.
4. **Quality per model.** Fast/Balanced/Best mean the right thing for each model (steps, size, guidance), not one table for all.
5. **No regression.** Today's klein 4B stays available, and books that use it keep their pictures up to date.

## Non-goals

- Training or fine-tuning models, or making LoRAs.
- Page text styling (sub-project 4).
- Running models outside the app's own Python worker (no ComfyUI, no external servers).
- A different checker model.

## Anti-goals

- Existing books reading as out of date after the update.
- A picture batch failing out of memory on the 8 GB card. A model that cannot run reliably here is not offered.
- Pictures that keep characters consistent less well than klein 4B. Better detail is worth nothing if Ruby changes face every page.
- Any download or request the author did not start. Nothing is downloaded until the author presses Install.
- Storing a Hugging Face token or any other credential in the app.

## Constraints

- **Fingerprints.** `tests/test_fingerprint_pins.py` stays unchanged, and `PROMPT_VERSION` is not bumped. A new field enters the fingerprint inputs only when it is not the default; the default model is klein 4B, "".
- **Old books load.** Old `book.yaml` and prefs files load, and models stay `extra="forbid"`.
- **Tests.** Tests use fake providers only.
- **The card is shared.** It is shared through the existing GPU lease with the story model (about 6.5 GB) and the checker. Only one model is ever loaded on it.
- **Licences.** Personal or non-commercial licences are allowed. Each model's licence is shown in one line in Settings and noted in the README.
- **Gated models.** Some models, such as klein 9B, need the author to accept their licence on Hugging Face and to be signed in. *My call:* the app never asks for or stores a token. The download uses the author's own Hugging Face login if there is one (`hf auth login`, which `huggingface_hub` reads by itself). For a gated model, Settings shows "Accept the licence at <link> and sign in with `hf auth login`, then press Install." A failed gated download says the same.

## Approaches considered

1. **Test first, then offer 2–3 models in Settings.** The author chose this one. It is the most work, but the choice rests on measurements on the author's own card.
2. **Only add klein base 4B as a "Best, slower" setting.** It needs little code, but the pictures may not be noticeably better.
3. **A ComfyUI server as the engine.** It runs many compressed (GGUF) models, but the app would depend on a separate program the author must install and keep running. Dropped.

## Design

### 1. The spike (the first task)

**Candidates.** Confirm each on Hugging Face and in the diffusers docs before downloading:
- FLUX.2 klein 4B, the current engine, as the baseline;
- FLUX.2 klein base 4B, undistilled, around 50 steps with CFG;
- FLUX.2 klein 9B, gated and non-commercial. **It is skipped for now:** the author went on without a Hugging Face login (2026-12-08). It can be tested later, once the author signs in. The registry still supports gated models and their status;
- Qwen-Image-Edit-2511, or a newer Qwen-Image editing model if one exists, compressed so it runs on 8 GB through diffusers (NF4 or GGUF, if diffusers can load it), with its Lightning LoRA where that helps;
- any newer model found in the search that takes several reference images and runs in diffusers on 8 GB. Reports mention a "FLUX 3 klein" and "HiDream-O1"; include them only if confirmed.

A candidate that cannot run in this app's diffusers worker on 8 GB is recorded as such and dropped.

**Test set.** These are the app's own prompts (`images/prompts.py`), built from small fixed test books, with references made by each candidate itself (the design → references → scene flow):
- **The two boys** from the first engine spike. They show whether faces stay the same.
- **A woman and her real-animal dog.** This shows whether the dog looks like a real dog, and the cast count.
- **A three-character comic scene** with two people and a cat.
- **One scene in a distinct art style** (watercolour) for each, to see how closely the style is followed.

**Recorded per candidate:**
- seconds per picture at each quality preset;
- peak VRAM and RAM;
- the download size;
- the licence;
- whether the download is gated;
- the picture checker's verdict on every scene (the app's real checker, run as a measurement);
- a read-through note on the four "better" criteria.

**Output.** A comparison sheet: one HTML page in the scratch area with the pictures side by side, plus notes in `docs/superpowers/notes/`.

**Pick.** The default and 1–2 alternatives, each with a label and its quality presets. *My call:* klein 4B stays as the "Fast" choice whatever wins. The new default must be no worse than klein 4B on criteria 1–3 and better on 4. The author is shown the comparison sheet and can override the pick.

**The GPU.** The spike waits for the card to be free and never stops another program, as before.

### 2. Picture models as a registry

`images/picture_models.py` (*my call* on the name) holds one entry per model:
- id, display name, label and licence line;
- whether it is gated, and the licence link;
- repo, pinned revision, the file list with sizes;
- the pipeline family;
- how it is quantized and offloaded;
- its quality presets (steps, size, ref_size, guidance);
- its capabilities (most references, roles);
- the LoRA base it accepts.

Klein 4B's entry is today's constants, unchanged. `local.py` becomes the klein family's builder. Each family has a `build_pipeline(models_dir, entry)` and a `generate(...)` behind one worker interface, so `GpuWorkerClient` is unchanged except that it carries the engine id. The worker loads one model at a time; a request for another model releases the current one first.

### 3. Download and install

The existing download worker downloads any registry entry into its own folder (`models_dir/<id>`), resumable and cancellable.
- **Installed models.** Today's klein files stay where they are, so nothing is downloaded again.
- **Status.** Each model has a status: not installed, partial, installed, or needs a licence (a gated model that failed with 401/403).
- **Remove.** Remove deletes that model's folder, after the author confirms.
- **The default model.** The book's model must be installed before pictures can be made. Without it, the Illustrations step shows "Install <model> in Settings" with a button, the same pattern as the story model.

### 4. Settings and Book settings

- **Settings.** The "Picture model" section replaces the free-text field with:
  - a row per registry model: name, label, size, licence line, and the gated note when it applies, with Install/Remove and download progress;
  - a "Picture model" Select of the installed models;
  - the quality Select, whose labels come from the chosen model's presets.
- **Book settings.** The same Select for the book's own model and quality.
- **Changing a book's model.** Book settings warns: "Pictures and character designs made with the old model will be marked as out of date."

### 5. Fingerprints and staleness

- **What a picture records.** A picture's recorded quality gains the model id: `recorded_quality` reads `metadata["local"]["engine"]`, and a missing value means klein 4B.
- **What the book asks for.** `local_quality(spec)` includes `local_engine` only when it is not "".
- **The result.** Old pictures (no engine recorded) under a klein book compare equal, so the pins and real books are unchanged. A picture made with another model than the book's now reads as out of date. Character designs and references follow the same rule.

### 6. LoRA

A style's LoRA records the base it was made for (`style.local.base`; an empty base means klein 4B, so old presets are unchanged). With a model whose LoRA base differs, the LoRA is not loaded. Book settings and the Illustrations step say "This style's LoRA is made for <base>; it is not used with <model>." A picture is never refused for this.

### 7. Picture checker and GPU lease

No change in kind:
- the checker still checks each picture and remakes it up to 2 more times;
- the batch's worker is released before the check, as today.

A slower model makes remakes slower. *My call:* the 2-remake limit stays, and the batch confirmation's time estimate uses the chosen model's measured seconds per picture.

## Evaluation

- **Spike pass for a model to be offered:**
  - it runs the whole test set on 8 GB with no out-of-memory error, three times in a row;
  - its checker pass rate is at least klein 4B's;
  - it takes at most about 3 minutes per picture at Balanced.
- **Shipping pass:**
  - the full check is green;
  - copies of the author's two real books load with staleness unchanged;
  - a real picture batch with the new default runs end to end on a scratch book.

## Answers to the builder check (*my calls*)

- **The default and "".**
  - `local_engine: ""` always means klein 4B in books and prefs, so old books and prefs are unchanged.
  - Fresh prefs get the spike's default as an explicit id.
  - Existing prefs with "" are not changed silently. Settings marks the recommended model, so the author can switch with one choice.
  - A book whose model is not installed is blocked at Illustrations with "Install <model> in Settings". It never falls back to another model.
- **If the spike finds nothing better.** The registry, Settings and fingerprint work is built only if at least one model besides klein 4B passes. Otherwise the work stops after the spike, and the notes go to the author.
- **The author's review.** The build does not wait for it: the author pre-approved decisions. The author sees the comparison sheet, and the choice in Settings lets them use any offered model.
- **Seeds.** 3 seeds per scene per candidate, the same seeds for every candidate.
- **Spike downloads** are covered by the author's choice of approach 1. They go to a scratch models folder, never into the app's own folder.
- **Pinned packages.** The spike may bump torch, diffusers or bitsandbytes, or add `gguf`, if a candidate needs it. Any bump ships only with a klein 4B check: the same scenes and seeds give visually equal pictures within ±10% time.
- **Switching a book's model.** Book settings warns and does not block.

## Left to the builder

- The exact registry fields, and the family interface.
- The exact quality numbers per model (from the spike).
- The labels and the licence wording.
- How the download progress for several models is shown.

## Calls I made (for the author to check)

- "Better" is judged on the cast being right, real animals, consistency, then detail and style.
- Klein 4B always stays, as "Fast".
- The app never asks for or stores a Hugging Face token; gated models use your own `hf auth login`.
- Changing a book's model marks its pictures and designs as out of date.
- A style LoRA is used only with the model it was made for.
- The spike limit is about 3 minutes per picture at Balanced.
