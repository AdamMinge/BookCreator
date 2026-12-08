# Picture model spike (picture models, Task 1), 2026-12-08

**Result: the GPU measurements are missing, so no candidate can be offered yet.** The card was
never free during the spike. ComfyUI held 4.5–4.8 GB of the 8 GB card for the whole 2-hour wait
(09:16 to 11:19). It was not touched. So no candidate made a picture, and nothing about seconds,
VRAM, checker pass rates or picture quality was measured, not even klein 4B's baseline. **This is
not a verdict on the models.** Without measurements, no model meets the pass criteria, and
nothing in the Registry facts below is an offered model. The plan should not go on to Task 2
until the spike's GPU part has run (see "To finish the spike").

What is done:

- the candidates were confirmed on Hugging Face and in diffusers;
- the three new candidates were downloaded at pinned revisions (79.0 GB);
- every component's weights were checked against its diffusers or transformers class on the CPU;
- the GGUF transformer and the Lightning LoRA of Qwen-Image-Edit-2511 were loaded on the CPU;
- the whole test flow was run with a fake engine;
- the script is ready to measure everything once the card is free.

The script is `scripts/spike_picture_models.py`. Run it by hand; the app and the tests never
import it. Its subcommands are `facts`, `download`, `dryrun`, `run`, `check` and `sheet` (see its
docstring). The pictures, the per-picture numbers (`<candidate>/results.jsonl`), the checker's
verdicts (`checks.jsonl`), the GPU waits (`events.jsonl`) and the comparison sheet (`index.html`)
are in the scratch area `/tmp/claude-1000/s/169074202270/scratchpad/picture-spike/` and are not
committed.

## Candidates

Each was checked on its Hugging Face model card and API (no token, `HfApi(token=False)`) and in
diffusers 0.43.0, the pinned version and the latest release on PyPI on 2026-12-08.

| Candidate | Repo @ revision | Licence | Gated | Size | diffusers 0.43.0 | Status |
|---|---|---|---|---|---|---|
| FLUX.2 klein 4B (baseline) | `black-forest-labs/FLUX.2-klein-4B` @ `e7b7dc27f91d` | Apache-2.0 | no | 16.0 GB used (app's folder) | `Flux2KleinPipeline` | Ready; not measured (GPU busy) |
| FLUX.2 klein base 4B | `black-forest-labs/FLUX.2-klein-base-4B` @ `a3b4f4849157` | Apache-2.0 | no | 16.0 GB downloaded | `Flux2KleinPipeline` (`is_distilled: false`, real CFG) | Downloaded, CPU-checked; not measured |
| Qwen-Image 2.1 Turbo (the newer Qwen-Image editing model) | `Qwen/Qwen-Image-2.1-Turbo` @ `fc13ba1986fc` | Qwen Research License: non-commercial, defined as "research or evaluation purposes only" | no | 32.5 GB downloaded | `QwenImage21Pipeline` (sample sigmas supported) | Downloaded, CPU-checked; not measured |
| Qwen-Image-Edit-2511 | `Qwen/Qwen-Image-Edit-2511` @ `6f3ccc0b56e4` (all but the transformer) + `unsloth/Qwen-Image-Edit-2511-GGUF` @ `52838251db24` (Q4_K_M) + `lightx2v/Qwen-Image-Edit-2511-Lightning` @ `107d238d68b8` (4-step LoRA, bf16) | Apache-2.0 (all three repos) | no | 30.6 GB downloaded | `QwenImageEditPlusPipeline`, `GGUFQuantizationConfig` | Downloaded; GGUF and LoRA load on the CPU; not measured |
| FLUX.2 klein 9B | `black-forest-labs/FLUX.2-klein-9B` @ `1498bcb8aaeb` | FLUX Non-Commercial | **yes** | 52.9 GB repo | `Flux2KleinPipeline` | Skipped: gated (no Hugging Face login) |
| FLUX 3 Image Klein (5.6B, released 2026-10-15; "FLUX 3 klein" in the reports) | `black-forest-labs/flux-3-image-klein` @ `3b767ff9b526` (and `-base` @ `617a460237d5`) | FLUX Kommunity licence | **yes** | 43.3 GB repo | No: `Flux3DistilledModularPipeline` needs diffusers from git; not in 0.43.0 | Skipped: gated. Confirmed to exist; up to 10 references; BFL says the INT8 build runs on 8 GB |
| HiDream-O1-Image (8B; "HiDream-O1" in the reports) | `HiDream-ai/HiDream-O1-Image` @ `0b0901d99f20` | MIT | no | 35.2 GB repo | No: its own transformers code; diffusers PR #13749 is still open | Dropped: no diffusers pipeline (spec: "a diffusers pipeline") |
| Qwen-Image 2.1 (undistilled) | `Qwen/Qwen-Image-2.1` @ `d26bb61231c3` | Qwen Research License | no | 33.1 GB repo | `QwenImage21Pipeline` | Not run: same model as the Turbo at 40 steps instead of 8; the Turbo is the one that can meet 3 min |

Notes on the candidates:

- **Ungated copies of gated models exist** (for example `unsloth/flux-3-image-klein-GGUF` and
  `-FP8`). They were not used: the gate is where the author accepts the licence, and the plan
  skips gated models until the author signs in.
- **FLUX.2 klein base 4B shares its text encoder with klein 4B.** The two
  `text_encoder/*.safetensors` files have the same SHA-256 (LFS oids `8c0506e7…`, `82f2bd83…`).
  The registry could reuse klein 4B's copy and save 8 GB.
- **Qwen-Image 2.1** has a 7B transformer and a Qwen3-VL 8B text encoder. It takes up to 10
  reference images and is new since the design was written (released 2026-09-30, Turbo
  2026-10-12). The Turbo uses 8 steps from the checkpoint's own sigmas and no CFG.
- **The Qwen Research License** allows only non-commercial use, and it defines that as "research
  or evaluation purposes only". It is stricter than "personal use". Making gift books may not be
  covered, so the author must decide before it is offered.
- **Qwen-Image-Edit-2511** is 20B. Its bf16 transformer is 40.9 GB, and the GGUF Q4_K_M is 12.8 GB,
  which is still bigger than the card. Only diffusers group offload (streaming the transformer
  block by block from RAM) can run it. The first engine spike's route (bitsandbytes 4-bit) failed
  to offload on 8 GB. GGUF is the route diffusers supports for that, so it was used here.

## Package changes (for Task 2; not committed)

- **`gguf==0.19.0`** was added to the venv with `uv pip install gguf`. It is needed only to load
  the GGUF transformer of Qwen-Image-Edit-2511. `pyproject.toml` and `uv.lock` are unchanged.
  `uv run` keeps the package, because its sync does not remove extra packages.
- **No torch, diffusers, transformers or bitsandbytes bump** was needed. diffusers 0.43.0 has
  `QwenImage21Pipeline` (with the Turbo's `sample_sigmas`), `QwenImageEditPlusPipeline`,
  `GGUFQuantizationConfig` and `from_single_file` for both Qwen transformers.
- **torchvision is not needed.** Both Qwen pipelines load a Qwen-VL processor whose video
  processor imports torchvision. torchvision is not in the `local` extra, and no build of it
  exists for torch 2.15 (the newest is 0.29.x, which is for torch 2.14). The script builds the
  processor without its video processor instead (`_image_only_processor`: a subclass whose
  `__init__` takes only `image_processor` and `tokenizer`). This was checked on the CPU: both
  processors tokenize an image prompt. The registry's Qwen families need the same subclass.

## Set-up

- **Machine.** RTX 4060 Laptop, 8 GB (7.62 GiB usable); 30 GB RAM (about 18–19 GB free during
  the spike, with 6 GB of swap in use); torch 2.15.0+cu132, diffusers 0.43.0, transformers
  5.26.0, bitsandbytes 0.50.2, accelerate 1.16.0, peft 0.22.0, gguf 0.19.0 (added).
- **Downloads.** All new downloads went to `~/.cache/bookcreator-t8/models/` (a Hugging Face cache
  folder) at pinned revisions, with `token=False` and `HF_HUB_DISABLE_IMPLICIT_TOKEN=1`. There
  were 79.0 GB in 29 minutes (about 45 MB/s). Klein 4B was read from the app's folder
  (`~/.cache/bookcreator/models`), which was not written to.
- **The flow.** For each candidate and seed, the script makes a throwaway book per test book.
  These parts are the app's own:
  - books: `new_book_spec`, `BookStore.create`, `OpenBook.open`;
  - characters: `services.characters.create_character`, with name, kind, description, looks,
    outfits and animal_body;
  - designs and views: the job queue, through `characters.generate_designs` and
    `generate_views`, with the candidate behind `ctx.image_factory`;
  - choosing and approving: `select_candidate` (the latest one) and `approve_references`;
  - scenes: a saved `PagePlan`, and the requests from `services.illustrations._build_requests`,
    which calls `images.prompts.scene_request`.

  So every prompt is the app's: the style line, the real-animal lines, the cast line, the
  labelled reference list and the "avoid" text. A design or view takes a seed derived from the
  run's seed and what it is; a scene takes the run's seed. Every candidate gets the same seeds.
  The candidate gets the app's local capabilities: canonical and face references per character,
  and up to 6 references.
- **The test books (`BOOKS`).**
  - "boys": Ben and Leo (the first engine spike's two boys), `anime-film`, 2 scenes: a kitchen
    close-up and stepping stones over a stream.
  - "dog": Anna, a woman, and Ruby, a golden retriever (`animal_body: real`), `storybook`, 2
    scenes: a park walk on a lead, and the porch with Ruby lying at Anna's feet.
  - "comic": Max, a man; Zoe, a girl; and Pip, an orange tabby cat (real), `a4-comic` with
    `ink-comic`, 1 scene: a kitchen with a burnt cake. It carries 6 references.
  - "watercolour": Mia, a girl, `watercolor`, 1 scene: a garden after rain.

  That is 8 characters (8 designs and 24 views) and 6 scenes per full run.
- **Seeds and presets.** The seeds are 7, 101 and 2026, three full runs. Seed 7 also makes every
  scene at Fast and Best, reusing the Balanced references. Each candidate maps the app's quality
  name to its own preset (steps, size, reference size and guidance; see "Registry facts").
- **The checker.** `scripts/spike_picture_models.py check` runs the app's `PictureChecker`
  (`qwen3-vl:4b-instruct` in the app's engine, cache `~/.cache/bookcreator-t6`). It checks each
  scene against the cast that the request carries (`options["check_cast"]`). It runs in its own
  process after the picture model's process has ended, so only one model is on the card at a
  time.
- **Measuring.** Each picture records:
  - its time;
  - torch's peak allocated and reserved memory;
  - the card's peak used memory (`nvidia-smi`, sampled every 0.25 s);
  - the process's peak RSS;
  - whether it ran out of memory (recorded; the run goes on).
- **The GPU wait.** `run` and `check` wait while another program holds more than 1 GiB of the
  card. They check every 5 minutes, for 2 hours at most per attempt, and never stop another
  program.

## What was checked without the GPU (`dryrun`)

For each component, the config builds its diffusers or transformers class on the meta device, and
the downloaded weights are compared with the keys that class expects:

| Candidate | Component | Class | Params | Weights | Keys (file / model / missing) |
|---|---|---|---|---|---|
| klein 4B | transformer | `Flux2Transformer2DModel` | 3.88B | 7.75 GB bf16 | 169 / 169 / 0 |
| | text encoder | `Qwen3ForCausalLM` | 4.41B | 8.04 GB bf16 | 398 / 399 (tied `lm_head`) |
| | VAE | `AutoencoderKLFlux2` | 0.08B | 0.17 GB | 251 / 251 / 0 |
| klein base 4B | transformer | `Flux2Transformer2DModel` | 3.88B | 7.75 GB bf16 | 169 / 169 / 0 |
| | text encoder | `Qwen3ForCausalLM` | 4.41B | 8.04 GB (same files as klein 4B) | 398 / 399 |
| | VAE | `AutoencoderKLFlux2` | 0.08B | 0.17 GB | 251 / 251 / 0 |
| Qwen-Image 2.1 Turbo | transformer | `QwenImage21Transformer2DModel` | 7.12B | 14.23 GB bf16 | 297 / 297 / 0 |
| | text encoder | `Qwen3VLForConditionalGeneration` | 8.77B | 17.53 GB bf16 | 750 / 750 |
| | VAE | `AutoencoderKLQwenImage21` | 0.34B | 0.68 GB | 238 / 238 / 0 |
| Qwen-Image-Edit-2511 | transformer | `QwenImageTransformer2DModel` (GGUF Q4_K_M) | 20B | 12.84 GB: 525 Q4_K, 194 Q5_K, 121 Q8_0, 3 Q6_K, 1089 F32 tensors | loads with `from_single_file` on the CPU in 27.7 s at 13.0 GB RSS (14.8 GB peak); one unused marker key |
| | Lightning LoRA | 4-step, bf16 | | 0.85 GB | 1440 tensors load onto the GGUF transformer (`load_lora_adapter`) |
| | text encoder | `Qwen2_5_VLForConditionalGeneration` | 8.29B | 16.58 GB bf16 | 729 / 729 (old key names; transformers renames them on load) |
| | VAE | `AutoencoderKLQwenImage` | 0.13B | 0.25 GB | 194 / 194 / 0 |

The flow itself (books, characters, designs, views, approval, scene requests, logging and the
sheet) was run end to end with `run --fake`, which uses grey pictures and no model. Every prompt
was built.

## The GPU wait (Step 5b)

`run klein-4b` waited from 09:16 to 11:19 (2 h 3 min) and then gave up. It checked every 5
minutes, 26 times in `klein-4b/events.jsonl`. The waiting run was restarted once, at 09:44, to
change the order of the runs. It was given only the rest of the 2 hours. A separate `nvidia-smi` log took 27 samples from 09:06 to 11:16
(`gpu-wait.log`). The card never held less than 4,521 MiB:

- **09:06 to about 09:45.** ComfyUI, pid 400381 (`python main.py --listen 0.0.0.0 --port 8188`),
  held 4,472 MiB.
- **From about 09:46.** ComfyUI was restarted, by someone other than the spike, as pid 1105013
  (`... --disable-auto-launch`). It held 4,792 MiB (4,841 MiB on the card).

Nothing was stopped, signalled or touched. The checker engine was never started, and no picture
model was loaded on the card.

## Not measured (needs the card)

For every candidate, klein 4B included:

- seconds per picture per preset;
- peak VRAM and RAM while making pictures;
- out-of-memory failures in three runs;
- the checker's pass rate;
- the read-through on cast, real animals, consistency, detail and style.

These open questions can only be answered on the card:

- **Qwen-Image 2.1 Turbo.** Does the NF4 Qwen3-VL text encoder (about 6 GB with the bf16 vision
  tower) fit next to the activations? How long do 8 steps take, with 6 references at 768 px?
- **Qwen-Image-Edit-2511.** Does group offload work with GGUF parameters and a peft LoRA on them?
  The CPU load worked, but the first engine spike's bitsandbytes route failed at exactly this
  step. Streaming 12.8 GB over PCIe each step may make it slower than 3 minutes per picture.
- **klein base 4B.** 28 steps with real CFG are 14 times klein's transformer passes. The time
  decides whether Balanced can be 28 steps or must be fewer.

## To finish the spike

When no other program holds more than 1 GB of the card, run each command one at a time (each
waits up to 2 hours for the card):

```
S="uv run --extra local python scripts/spike_picture_models.py"
for c in klein-4b klein-base-4b qwen21-turbo qwen-edit-2511; do $S run $c --seeds 7; $S check $c; done
for c in klein-4b klein-base-4b qwen21-turbo qwen-edit-2511; do $S run $c --seeds 101,2026 --balanced-only; $S check $c; done
$S sheet   # /tmp/claude-1000/s/169074202270/scratchpad/picture-spike/index.html
```

The first pass (seed 7, with the Fast and Best sweep) gives a side-by-side comparison of all four.
The second pass completes the three full runs.

These are estimates only, not measurements: 126 pictures per candidate (96 designs and views, 30
scenes), about 30 minutes for klein 4B and several hours for each of the others.

`gguf` must stay installed in the venv (see "Package changes"). The downloads are in
`~/.cache/bookcreator-t8/models/`.

## Registry facts

**No candidate passes, because none was measured.** No model is offered yet.

Below are the facts the spike fixed for each candidate, so that the registry entries can be
written once the measurements exist:

- repo, pinned revision and files;
- family;
- quantization and offload;
- licence, gated flag and licence link;
- LoRA base;
- proposed presets.

The presets, the most references and the labels are proposals, to be confirmed by the
measurements. The seconds per picture are not measured.

### klein-4b (baseline, stays as "Fast")

- **Repo.** `black-forest-labs/FLUX.2-klein-4B` @ `e7b7dc27f91deacad38e78976d1f2b499d76a294`.
- **Files.** Today's `MODEL_FILES` in `images/local.py`, unchanged (16.0 GB). They are already in
  the app's models folder.
- **Family.** `klein` (`Flux2KleinPipeline`).
- **Quantization and offload.** NF4 transformer and NF4 Qwen3-4B text encoder (bitsandbytes),
  `enable_model_cpu_offload`, VAE tiling.
- **Presets.** Today's `QUALITY_PRESETS`:
  - fast: 4 steps, 768, ref 384, guidance 1.0;
  - balanced: 4 steps, 1024, ref 512, guidance 1.0;
  - best: 4 steps, 1280, ref 512, guidance 1.0.
- **Most references.** 6 at ref 512, 4 at ref 768 (`REFERENCE_LIMITS`).
- **LoRA base.** `flux2-klein-4b` (an empty base means this one).
- **Label.** "Fast".
- **Licence line.** "Apache-2.0: free to use, also commercially."
- **Gated.** No.
- **Licence link.** https://huggingface.co/black-forest-labs/FLUX.2-klein-4B
- **Seconds per picture.** Not measured in this spike. The first engine spike measured about 12 s
  at Balanced, with about 3.1 GiB peak allocated.

### klein-base-4b (candidate "Detailed, slower"; not measured)

- **Repo.** `black-forest-labs/FLUX.2-klein-base-4B` @ `a3b4f4849157f664bdbc776fd7453c2783562f4d`.
- **Files** (16.0 GB; the 7.75 GB single-file `flux-2-klein-base-4b.safetensors` is not needed):

  | File | Bytes |
  |---|---|
  | `model_index.json` | 422 |
  | `scheduler/scheduler_config.json` | 486 |
  | `text_encoder/config.json` | 1536 |
  | `text_encoder/generation_config.json` | 214 |
  | `text_encoder/model-00001-of-00002.safetensors` | 4967215360 |
  | `text_encoder/model-00002-of-00002.safetensors` | 3077766632 |
  | `text_encoder/model.safetensors.index.json` | 32855 |
  | `tokenizer/added_tokens.json` | 707 |
  | `tokenizer/chat_template.jinja` | 4168 |
  | `tokenizer/merges.txt` | 1671853 |
  | `tokenizer/special_tokens_map.json` | 613 |
  | `tokenizer/tokenizer.json` | 11422654 |
  | `tokenizer/tokenizer_config.json` | 5404 |
  | `tokenizer/vocab.json` | 2776833 |
  | `transformer/config.json` | 531 |
  | `transformer/diffusion_pytorch_model.safetensors` | 7751109744 |
  | `vae/config.json` | 821 |
  | `vae/diffusion_pytorch_model.safetensors` | 168120878 |

  The text encoder files are byte-identical to klein 4B's.
- **Family.** `klein` with real CFG (`Flux2KleinPipeline`; `is_distilled` is false). The
  negative prompt is the pipeline's empty one, and the style's "avoid" stays in the prompt.
- **Quantization and offload.** As klein 4B.
- **Proposed presets** (the card says 50 steps, guidance 4.0):
  - fast: 20 steps, 1024, ref 512, guidance 4.0;
  - balanced: 28 steps, 1024, ref 512, guidance 4.0;
  - best: 50 steps, 1024, ref 512, guidance 4.0.
- **Most references.** 6 (as klein 4B; to be confirmed).
- **LoRA base.** `flux2-klein-base-4b`. A klein 4B LoRA is made for the distilled model.
- **Label.** "Detailed, slower" (proposed).
- **Licence line.** "Apache-2.0: free to use, also commercially."
- **Gated.** No.
- **Licence link.** https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B
- **Seconds per picture.** Not measured.

### qwen21-turbo (candidate; not measured; licence needs the author's decision)

- **Repo.** `Qwen/Qwen-Image-2.1-Turbo` @ `fc13ba1986fcb905854dc8de2f52eee395f49b5b`.
- **Files** (32.5 GB):

  | File | Bytes |
  |---|---|
  | `LICENSE` | 7831 |
  | `model_index.json` | 578 |
  | `processor/chat_template.jinja` | 5292 |
  | `processor/processor_config.json` | 1300 |
  | `processor/tokenizer.json` | 11422650 |
  | `processor/tokenizer_config.json` | 705 |
  | `scheduler/scheduler_config.json` | 486 |
  | `text_encoder/config.json` | 1542 |
  | `text_encoder/generation_config.json` | 241 |
  | `text_encoder/model.safetensors` | 17534340584 |
  | `transformer/config.json` | 370 |
  | `transformer/diffusion_pytorch_model-00001-of-00002.safetensors` | 9968332504 |
  | `transformer/diffusion_pytorch_model-00002-of-00002.safetensors` | 4261951904 |
  | `transformer/diffusion_pytorch_model.safetensors.index.json` | 30283 |
  | `vae/config.json` | 2172 |
  | `vae/diffusion_pytorch_model.safetensors` | 675508656 |

- **Family.** `qwen21` (`QwenImage21Pipeline`, `use_kv_cache=True`). The processor is built
  without its video processor, so torchvision is not needed. References are passed as a list;
  `output_resolution` is the reference size.
- **Quantization and offload.** NF4 transformer (7.1B); NF4 Qwen3-VL text encoder (8.8B) with the
  vision tower kept in bf16 (`llm_int8_skip_modules=["visual"]`); `enable_model_cpu_offload`.
- **Proposed presets** (8 steps from the checkpoint's own sigmas, no CFG):
  - fast: 8 steps, 768, ref 512, guidance 1.0;
  - balanced: 8 steps, 1024, ref 768, guidance 1.0;
  - best: 8 steps, 1280, ref 1024, guidance 1.0.
- **Most references.** The model takes up to 10; 6 is proposed (the app's cast limit). To be
  confirmed for memory.
- **LoRA base.** `qwen-image-2.1`.
- **Label.** "Detailed, slower" (proposed).
- **Licence line.** "Qwen Research License: non-commercial only (research or evaluation)." The
  author must decide whether gift books fit.
- **Gated.** No.
- **Licence link.** https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo/blob/main/LICENSE
- **Seconds per picture.** Not measured.

### qwen-edit-2511 (candidate; not measured; may not fit the 3-minute limit)

- **Repo.** `Qwen/Qwen-Image-Edit-2511` @ `6f3ccc0b56e431dc6a0c2b2039706d7d26f22cb9`, without the
  41 GB bf16 transformer, plus:
  - `unsloth/Qwen-Image-Edit-2511-GGUF` @ `52838251db242ddd8e8d0118de36c71006d7c397`;
  - `lightx2v/Qwen-Image-Edit-2511-Lightning` @ `107d238d68b8387e32843d0b4a2e24ceb0d3ad86`.
- **Files** (30.6 GB):

  | File | Bytes |
  |---|---|
  | `model_index.json` | 516 |
  | `processor/added_tokens.json` | 605 |
  | `processor/chat_template.jinja` | 1017 |
  | `processor/merges.txt` | 1671853 |
  | `processor/preprocessor_config.json` | 826 |
  | `processor/special_tokens_map.json` | 613 |
  | `processor/tokenizer.json` | 11421896 |
  | `processor/tokenizer_config.json` | 4727 |
  | `processor/video_preprocessor_config.json` | 910 |
  | `processor/vocab.json` | 2776833 |
  | `scheduler/scheduler_config.json` | 485 |
  | `text_encoder/config.json` | 3146 |
  | `text_encoder/generation_config.json` | 244 |
  | `text_encoder/model-00001-of-00004.safetensors` | 4968243304 |
  | `text_encoder/model-00002-of-00004.safetensors` | 4991495816 |
  | `text_encoder/model-00003-of-00004.safetensors` | 4932751040 |
  | `text_encoder/model-00004-of-00004.safetensors` | 1691924384 |
  | `text_encoder/model.safetensors.index.json` | 57655 |
  | `tokenizer/added_tokens.json` | 605 |
  | `tokenizer/chat_template.jinja` | 2427 |
  | `tokenizer/merges.txt` | 1671853 |
  | `tokenizer/special_tokens_map.json` | 613 |
  | `tokenizer/tokenizer_config.json` | 4686 |
  | `tokenizer/vocab.json` | 3383407 |
  | `transformer/config.json` | 362 |
  | `vae/config.json` | 730 |
  | `vae/diffusion_pytorch_model.safetensors` | 253806966 |
  | `unsloth/Qwen-Image-Edit-2511-GGUF:qwen-image-edit-2511-Q4_K_M.gguf` | 12842830432 |
  | `lightx2v/Qwen-Image-Edit-2511-Lightning:Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` | 849608296 |

- **Family.** `qwen-edit` (`QwenImageEditPlusPipeline`).
  - The prompt is encoded with the text encoder brought onto the card, which then goes back to
    RAM.
  - A design with no references edits a plain grey canvas, as in the first engine spike.
  - The references' latent size is set from `ref_size`; the pipeline's default is 1024².
- **Quantization and offload.**
  - Transformer: GGUF Q4_K_M (`from_single_file` + `GGUFQuantizationConfig`), group offload at
    block level with CUDA streams.
  - Lightning 4-step LoRA, loaded with peft and not fused.
  - Text encoder: Qwen2.5-VL 8.3B in NF4, vision tower in bf16.
  - VAE: kept on the card.
  - Needs `gguf`.
- **Proposed presets** (Lightning 4 steps, `true_cfg_scale` 1.0):
  - fast: 4 steps, 768, ref 768;
  - balanced: 4 steps, 1024, ref 1024;
  - best: 4 steps, 1328, ref 1024.
- **Most references.** The card shows 1–3. The script allows 6 (the app's limit); this is untested.
- **LoRA base.** `qwen-image-edit-2511`.
- **Label.** "Detailed, slowest" (proposed).
- **Licence line.** "Apache-2.0: free to use, also commercially" (the base model, the GGUF and the
  LoRA).
- **Gated.** No.
- **Licence link.** https://huggingface.co/Qwen/Qwen-Image-Edit-2511
- **Seconds per picture.** Not measured.
