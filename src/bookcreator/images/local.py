"""The local GPU image engine: FLUX.2-klein-4B, as the Task 1 spike ran it and the author accepted.

Configuration (the spike's, docs/superpowers/spikes/2026-12-05-local-engine.md): the transformer
and the Qwen3-4B text encoder quantized to NF4 (bitsandbytes), `enable_model_cpu_offload()`, VAE
tiling, guidance 1.0, reference images passed as a list. The quality setting picks the steps,
the picture size and the reference size (`QUALITY_PRESETS`); "balanced" is the spike's 4 steps,
1024 px, 512 px references.

There is NO SDXL + IP-Adapter engine. The spike named it as the fallback in case klein's
consistency was rejected; it was accepted, so the fallback was never built. A book that names
another engine (for example "sdxl") is refused with a message, never quietly given klein.

Two halves, two processes:
  * the main process uses the constants, `local_capabilities`, `local_options` and
    `make_provider` (a `GpuWorkerClient`). Nothing here imports torch or diffusers;
  * the GPU worker builds `LocalEngine` ("bookcreator.images.local:LocalEngine"), whose
    `build_pipeline` imports them lazily. The worker runs with HF_HUB_OFFLINE=1 and loads with
    `local_files_only=True`: making a picture never downloads anything.
"""

from __future__ import annotations

import gc
import importlib.util
import logging
import os
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bookcreator.images.base import Capabilities, GenerationError, ImageRequest
from bookcreator.jobs.gpu_worker import GpuWorkerClient

if TYPE_CHECKING:
    from bookcreator.core.models import BookSpec, GenerationSettings

log = logging.getLogger(__name__)

ENGINE_ID = "flux2-klein-4b"
ENGINE_NAME = "FLUX.2 klein 4B"
ENGINE_SPEC = "bookcreator.images.local:LocalEngine"
MODEL_REPO = "black-forest-labs/FLUX.2-klein-4B"  # Apache-2.0, not gated
MODEL_REVISION = "e7b7dc27f91deacad38e78976d1f2b499d76a294"
# The diffusers files of that revision and their sizes (about 16 GB). Only these are downloaded;
# the repo's single-file checkpoint and sample pictures are not needed.
MODEL_FILES: dict[str, int] = {
    "model_index.json": 446,
    "scheduler/scheduler_config.json": 486,
    "text_encoder/config.json": 1536,
    "text_encoder/generation_config.json": 214,
    "text_encoder/model-00001-of-00002.safetensors": 4967215360,
    "text_encoder/model-00002-of-00002.safetensors": 3077766632,
    "text_encoder/model.safetensors.index.json": 32855,
    "tokenizer/added_tokens.json": 707,
    "tokenizer/chat_template.jinja": 4168,
    "tokenizer/merges.txt": 1671853,
    "tokenizer/special_tokens_map.json": 613,
    "tokenizer/tokenizer.json": 11422654,
    "tokenizer/tokenizer_config.json": 5404,
    "tokenizer/vocab.json": 2776833,
    "transformer/config.json": 541,
    "transformer/diffusion_pytorch_model.safetensors": 7751109744,
    "vae/config.json": 821,
    "vae/diffusion_pytorch_model.safetensors": 168120878,
}

MODELS_DIR_ENV = "BOOKCREATOR_MODELS_DIR"  # tells the worker where the models are
INSTALL_COMMAND = "uv sync --extra local"
# Import names the engine needs (all installed by the `local` extra). Checked with find_spec,
# which locates a package without importing it.
REQUIRED_MODULES = (
    "torch",
    "diffusers",
    "transformers",
    "accelerate",
    "bitsandbytes",
    "huggingface_hub",
    "safetensors",
    "peft",
)

# Which approved reference images a scene sends per character: the full canonical design (the
# outfit and build) and the face close-up. Both are single figures on a plain background, which
# avoids the stray marks a multi-view sheet carried into the spike's scenes.
LOCAL_ROLES = ("canonical", "face")
# The most reference images per picture, by reference size. Measured on the RTX 4060 Laptop
# (8 GB; Task 17 report): four characters (8 references) fit in memory but came out wrong in
# 4 of 4 tries (a ghost face, a duplicated or merged character), three were right in 3 of 3.
# 768 px references take far more memory (6 of them peak at about 7.6 GB), so only 4.
REFERENCE_LIMITS = ((512, 6), (768, 4))
MAX_REFERENCES = REFERENCE_LIMITS[0][1]  # at the default 512 px: three characters
KINDS = frozenset({"human", "animal", "other"})  # a general image model; a dog was checked
GUIDANCE = 1.0  # klein is guidance-distilled
PROMPT_TOKENS = 512  # klein's default text length
MAX_PROMPT_TOKENS = 1024  # longer prompts are refused, never cut

# The quality setting: longer takes more time for more detail. Measured on the RTX 4060 Laptop
# (see the Task 17 report). Labels name the trade, never a time.
# klein is distilled for 4 steps: 6 and 8 steps looked the same as 4 (and 2 was softer), and
# 768 px references did not keep faces better than 512 px, so the presets change the picture
# size (and with it the detail) and the reference size, not the steps.
QUALITY_PRESETS: dict[str, dict[str, Any]] = {
    "fast": {"steps": 4, "size": 768, "ref_size": 384, "label": "Fast: quicker, less detail"},
    "balanced": {"steps": 4, "size": 1024, "ref_size": 512, "label": "Balanced"},
    "best": {"steps": 4, "size": 1280, "ref_size": 512, "label": "Best: slower, more detail"},
}
DEFAULT_QUALITY = "balanced"


def model_bytes() -> int:
    """The size of the model download (all files of the pinned revision)."""
    return sum(MODEL_FILES.values())


# ------------------------------------------------------------- capabilities


def max_references(ref_size: int) -> int:
    """The most reference images the engine takes at `ref_size` px."""
    for largest, count in REFERENCE_LIMITS:
        if ref_size <= largest:
            return count
    return REFERENCE_LIMITS[-1][1]


def local_capabilities(engine_name: str, ref_size: int = 512) -> Capabilities:
    """What the local engine takes. `engine_name` "" is the default engine (klein)."""
    if engine_name not in ("", ENGINE_ID):
        raise GenerationError(
            f"The local engine {engine_name!r} is not available. This version of BookCreator has "
            f"one local engine, {ENGINE_NAME} ({ENGINE_ID!r}). Choose it in the book's settings.",
            "invalid",
        )
    return Capabilities(max_references(ref_size), set(KINDS), None, True)


def quality_settings(generation: GenerationSettings) -> dict[str, Any]:
    """The steps, picture size and reference size the book's quality setting stands for."""
    name = generation.local_quality
    if name == "custom":
        return {
            "quality": "custom",
            "steps": generation.local_steps,
            "size": generation.local_size,
            "ref_size": generation.local_ref_size,
        }
    preset = QUALITY_PRESETS.get(name, QUALITY_PRESETS[DEFAULT_QUALITY])
    return {
        "quality": name if name in QUALITY_PRESETS else DEFAULT_QUALITY,
        "steps": preset["steps"],
        "size": preset["size"],
        "ref_size": preset["ref_size"],
    }


_LORA_REPO = re.compile(r"[\w.-]+/[\w.-]+")
_LORA_REVISION = re.compile(r"[0-9a-f]{40}")


def _style_lora(style_local: dict) -> dict[str, Any]:
    """The LoRA a style's `local` dict names (`repo`, `file`, `weight`, `trigger`, `revision`).

    Only a Hugging Face repo ("owner/name"), a .safetensors file (never a pickle) and a full
    commit id (so the weights cannot change under a book) are accepted; anything else is
    `GenerationError("invalid")`."""
    if not isinstance(style_local, dict) or not style_local.get("repo"):
        return {}
    repo = str(style_local["repo"])
    file = str(style_local.get("file") or "")
    revision = str(style_local.get("revision") or "")
    if not _LORA_REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        raise GenerationError(
            f"The art style's LoRA repo {repo!r} is not a Hugging Face repo like "
            "\"owner/name\". Fix the style's LoRA.",
            "invalid",
        )
    if not file.endswith(".safetensors") or file.startswith("/") or ".." in file.split("/"):
        raise GenerationError(
            f"The art style's LoRA file {file!r} must be a .safetensors file in its repo "
            "(other formats can run code when loaded). Fix the style's LoRA.",
            "invalid",
        )
    if not _LORA_REVISION.fullmatch(revision):
        raise GenerationError(
            f"The art style's LoRA revision {revision!r} must be a full 40-character commit id, "
            "so the weights cannot change under a book. Fix the style's LoRA.",
            "invalid",
        )
    return {
        "repo": repo,
        "file": file,
        "weight": float(style_local.get("weight", 1.0)),
        "trigger": str(style_local.get("trigger") or ""),
        "revision": revision,
    }


def local_options(spec: BookSpec) -> dict[str, Any]:
    """What a request for the local engine carries in `options["local"]` (JSON, for the worker).

    Snapshotted with the request, so a run resumed after a settings change still makes what its
    fingerprint says."""
    return {
        "engine": spec.generation.local_engine or ENGINE_ID,
        **quality_settings(spec.generation),
        "lora": _style_lora(spec.style.local),
    }


# ------------------------------------------------------------------ readiness


def missing_dependencies(find_spec: Callable[[str], Any] = importlib.util.find_spec) -> list[str]:
    """The required packages that are not installed. Imports none of them."""
    missing = []
    for name in REQUIRED_MODULES:
        try:
            found = find_spec(name)
        except (ImportError, ValueError):
            found = None
        if found is None:
            missing.append(name)
    return missing


def repo_dir(models_dir: Path) -> Path:
    """The Hugging Face cache folder of the model inside `models_dir`."""
    return Path(models_dir) / f"models--{MODEL_REPO.replace('/', '--')}"


def snapshot_dir(models_dir: Path) -> Path:
    return repo_dir(models_dir) / "snapshots" / MODEL_REVISION


def model_status(models_dir: Path) -> str:
    """"ready" when every file of the pinned revision is there at its size, "partial" when a
    download started (some files, or the folder), else "missing"."""
    snapshot = snapshot_dir(models_dir)
    present, complete = 0, True
    for name, size in MODEL_FILES.items():
        try:
            actual = (snapshot / name).stat().st_size  # follows the cache's links to the blobs
        except OSError:
            complete = False
            continue
        present += 1
        if actual != size:
            complete = False
    if complete:
        return "ready"
    if present or repo_dir(models_dir).exists():
        return "partial"
    return "missing"


OPENAI_ALTERNATIVE = (
    "Or choose OpenAI as the image provider (in the book's settings, or in Settings for new "
    "books); BookCreator never switches by itself."
)


def deps_message(missing: list[str]) -> str:
    return (
        f"The local image engine is not ready: it needs extra packages ({', '.join(missing)}). "
        f"In the BookCreator folder, run: {INSTALL_COMMAND} then restart BookCreator. "
        + OPENAI_ALTERNATIVE
    )


def model_message(status: str) -> str:
    size = f"about {model_bytes() / 1e9:.0f} GB"
    if status == "partial":
        what = f"its model ({ENGINE_NAME}, {size}) is not downloaded completely"
        action = "Open Settings, Image AI, and click Download to finish it."
    else:
        what = f"its model ({ENGINE_NAME}, {size}) is not downloaded yet"
        action = "Open Settings, Image AI, and click Download."
    return f"The local image engine is not ready: {what}. {action} {OPENAI_ALTERNATIVE}"


NO_GPU_MESSAGE = (
    "The local image engine is not ready: no NVIDIA GPU with CUDA was found. It needs one with "
    "8 GB of memory or more. " + OPENAI_ALTERNATIVE
)


# ------------------------------------------------------------------- provider


class LocalImageProvider(GpuWorkerClient):
    """The local engine as the queue sees it: a GPU worker client with klein's capabilities.

    Building one starts nothing (the worker starts with the first picture), so the queue can make
    one just to read its capabilities."""

    def __init__(
        self, engine_name: str, models_dir: Path, ref_size: int = 512, python: str | None = None
    ):
        super().__init__(
            ENGINE_SPEC,
            capabilities=local_capabilities(engine_name, ref_size),
            name="local",
            python=python,
            env={
                MODELS_DIR_ENV: str(models_dir),
                "HF_HUB_OFFLINE": "1",  # loading never downloads
                "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",  # less fragmentation
            },
        )
        self.models_dir = Path(models_dir)

    def check(self) -> str:
        """The Settings "Test" button: readiness, never a picture."""
        from bookcreator.images.local_setup import readiness

        ready = readiness(self.models_dir)
        if not ready["ready"]:
            raise GenerationError(ready["message"], "invalid")
        return ready["message"]


def make_provider(spec: BookSpec, models_dir: Path) -> LocalImageProvider:
    """The provider for a local book, or `GenerationError("invalid")` saying what is missing.

    Cheap (no worker, no model load). Never returns another provider."""
    engine_name = spec.generation.local_engine
    ref_size = quality_settings(spec.generation)["ref_size"]
    local_capabilities(engine_name, ref_size)  # refuses an engine that does not exist
    _style_lora(spec.style.local)  # and a LoRA it would not load
    status = model_status(models_dir)
    missing = missing_dependencies()
    if missing:
        raise GenerationError(deps_message(missing), "invalid")
    if status != "ready":
        raise GenerationError(model_message(status), "invalid")
    return LocalImageProvider(engine_name, models_dir, ref_size)


def default_models_dir() -> Path:
    from bookcreator.settings.prefs import MODELS_DIR, Preferences

    return Path(Preferences().cache_dir).expanduser() / MODELS_DIR


# --------------------------------------------------------------- worker side


def build_pipeline(models_dir: Path) -> Any:
    """Load klein from `models_dir` the way the spike did (in the worker; imports torch)."""
    models_dir = Path(models_dir)
    status = model_status(models_dir)
    if status != "ready":
        raise GenerationError(model_message(status), "invalid")
    missing = missing_dependencies()
    if missing:
        raise GenerationError(deps_message(missing), "invalid")
    import torch

    if not torch.cuda.is_available():
        raise GenerationError(NO_GPU_MESSAGE, "invalid")

    from diffusers import BitsAndBytesConfig, Flux2KleinPipeline, Flux2Transformer2DModel
    from transformers import AutoModelForCausalLM
    from transformers import BitsAndBytesConfig as TransformersBitsAndBytesConfig

    files = {"cache_dir": str(models_dir), "revision": MODEL_REVISION, "local_files_only": True}
    nf4 = {
        "load_in_4bit": True,
        "bnb_4bit_quant_type": "nf4",
        "bnb_4bit_compute_dtype": torch.bfloat16,
    }
    started = time.monotonic()
    transformer = Flux2Transformer2DModel.from_pretrained(
        MODEL_REPO,
        subfolder="transformer",
        quantization_config=BitsAndBytesConfig(**nf4),
        torch_dtype=torch.bfloat16,
        **files,
    )
    # The Qwen3-4B text encoder is 8 GB in bf16, too big for an 8 GB card with model offload.
    text_encoder = AutoModelForCausalLM.from_pretrained(
        MODEL_REPO,
        subfolder="text_encoder",
        quantization_config=TransformersBitsAndBytesConfig(**nf4),
        dtype=torch.bfloat16,
        **files,
    )
    pipe = Flux2KleinPipeline.from_pretrained(
        MODEL_REPO,
        transformer=transformer,
        text_encoder=text_encoder,
        torch_dtype=torch.bfloat16,
        **files,
    )
    pipe.enable_model_cpu_offload()
    pipe.vae.enable_tiling()
    pipe.set_progress_bar_config(disable=True)
    log.info("Loaded %s in %.1f s", MODEL_REPO, time.monotonic() - started)
    return pipe


def _torch_generator(seed: int) -> Any:
    import torch

    return torch.Generator("cpu").manual_seed(seed)


def _is_out_of_memory(exc: BaseException) -> bool:
    return type(exc).__name__ == "OutOfMemoryError" or "out of memory" in str(exc).lower()


def _round16(value: float) -> int:
    return max(16, int(round(value / 16)) * 16)


def load_reference(path: str, ref_size: int) -> Any:
    """A reference image as RGB at about `ref_size`² pixels, in its own shape (multiples of 16)."""
    from PIL import Image

    with Image.open(path) as img:
        img.load()
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
            img = flat
        else:
            img = img.convert("RGB")
    width, height = img.size
    scale = (ref_size * ref_size / (width * height)) ** 0.5
    return img.resize((_round16(width * scale), _round16(height * scale)), Image.Resampling.LANCZOS)


def _options(raw: Any) -> dict[str, Any]:
    """The request's local options, with the balanced preset for anything not given."""
    raw = raw if isinstance(raw, dict) else {}
    preset = QUALITY_PRESETS[DEFAULT_QUALITY]
    return {
        "quality": str(raw.get("quality") or DEFAULT_QUALITY),
        "steps": int(raw.get("steps") or preset["steps"]),
        "ref_size": int(raw.get("ref_size") or preset["ref_size"]),
        # checked again here: the worker loads nothing the app would have refused
        "lora": _style_lora(raw.get("lora")) if isinstance(raw.get("lora"), dict) else {},
    }


class LocalEngine:
    """The GPU worker's engine. The pipeline loads on the first picture and stays for the batch.

    `pipeline_factory` and `generator_factory` replace diffusers and torch in tests.
    """

    def __init__(
        self,
        pipeline_factory: Callable[[], Any] | None = None,
        generator_factory: Callable[[int], Any] | None = None,
        models_dir: Path | None = None,
    ):
        self._factory = pipeline_factory
        self._generator = generator_factory or _torch_generator
        env_dir = os.environ.get(MODELS_DIR_ENV)
        self.models_dir = Path(models_dir or env_dir or default_models_dir())
        self._pipe: Any = None
        self._lora: dict[str, Any] = {}

    # -- the pipeline

    def _pipeline(self) -> Any:
        if self._pipe is None:
            self._pipe = self._factory() if self._factory else build_pipeline(self.models_dir)
        return self._pipe

    def _cuda(self) -> Any:
        """torch.cuda for the real pipeline (memory figures); None with an injected one."""
        if self._factory is not None:
            return None
        try:
            import torch
        except ImportError:
            return None
        return torch.cuda if torch.cuda.is_available() else None

    def _apply_lora(self, pipe: Any, lora: dict[str, Any]) -> None:
        if lora == self._lora:
            return
        if self._lora:
            pipe.unload_lora_weights()
            self._lora = {}
        if not lora:
            return
        kwargs: dict[str, Any] = {
            "adapter_name": "style",
            "cache_dir": str(self.models_dir),
            "local_files_only": True,
            "use_safetensors": True,  # never a pickle
            "weight_name": lora["file"],
            "revision": lora["revision"],
        }
        try:
            pipe.load_lora_weights(lora["repo"], **kwargs)
        except Exception as exc:
            log.warning("Cannot load the style LoRA %s: %s", lora["repo"], exc)
            raise GenerationError(
                f"The art style's LoRA ({lora['repo']} {lora.get('file') or ''}) cannot be loaded: "
                f"{type(exc).__name__}. It must be in {self.models_dir} (BookCreator never "
                "downloads while making pictures). Remove it from the style, or download it there.",
                "invalid",
            ) from None
        pipe.set_adapters(["style"], adapter_weights=[float(lora.get("weight", 1.0))])
        self._lora = dict(lora)

    # -- one picture

    @staticmethod
    def _prompt(request: ImageRequest, lora: dict[str, Any]) -> str:
        parts = []
        if lora.get("trigger"):
            parts.append(lora["trigger"])
        parts.append(request.prompt)
        if request.avoid.strip():
            # klein has no negative prompt at guidance 1.0: say it in the prompt instead
            parts.append(f"Avoid: {request.avoid.strip()}")
        return "\n".join(parts)

    @staticmethod
    def _sequence_length(pipe: Any, prompt: str) -> int:
        """Klein's text length for `prompt`: the default 512 tokens, more if needed (never cut)."""
        tokenizer = getattr(pipe, "tokenizer", None)
        if tokenizer is None:
            return PROMPT_TOKENS
        text = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        count = len(tokenizer(text)["input_ids"])
        if count <= PROMPT_TOKENS:
            return PROMPT_TOKENS
        if count > MAX_PROMPT_TOKENS:
            raise GenerationError(
                f"This picture's description is too long for the local engine ({count} tokens; "
                f"it takes {MAX_PROMPT_TOKENS}). Shorten the scene or character descriptions.",
                "invalid",
            )
        return -(-count // 64) * 64

    def generate(self, request: dict[str, Any], staging: Path) -> dict[str, Any]:
        req = ImageRequest.from_dict(request)
        options = _options(req.options.get("local"))
        pipe = self._pipeline()
        self._apply_lora(pipe, options["lora"])
        prompt = self._prompt(req, options["lora"])
        sequence = self._sequence_length(pipe, prompt)

        references = []
        for ref in req.references:
            try:
                references.append(load_reference(ref.path, options["ref_size"]))
            except (OSError, ValueError) as exc:
                raise GenerationError(
                    f"The reference image for {ref.character_id} ({ref.role}) cannot be read: "
                    f"{type(exc).__name__}.",
                    "invalid",
                ) from None

        width, height = _round16(req.width), _round16(req.height)
        seed = req.seed if req.seed is not None else random.randrange(2**31)
        kwargs: dict[str, Any] = {
            "prompt": prompt,
            "width": width,
            "height": height,
            "num_inference_steps": options["steps"],
            "guidance_scale": GUIDANCE,
            "generator": self._generator(seed),
            "max_sequence_length": sequence,
        }
        if references:
            kwargs["image"] = references  # labeled in the prompt, in the same order

        cuda = self._cuda()
        if cuda is not None:
            cuda.reset_peak_memory_stats()
        started = time.monotonic()
        out_of_memory = False
        try:
            image = pipe(**kwargs).images[0]
        except Exception as exc:
            if not _is_out_of_memory(exc):
                raise
            log.warning("Out of GPU memory: %s", exc)
            out_of_memory = True  # raised below, once this traceback (and its tensors) is gone
        if out_of_memory:
            self._free_memory(after_failure=True)
            raise GenerationError(
                "The local image engine ran out of GPU memory making this picture "
                f"({len(references)} reference images, {width}x{height} px, quality "
                f"{options['quality']}). Close other programs that use the GPU, or choose a faster "
                "quality setting or fewer characters in this scene, then try again.",
                "invalid",
            )
        seconds = time.monotonic() - started
        usage: dict[str, Any] = {"seconds": round(seconds, 1)}
        if cuda is not None:
            usage["peak_vram_gib"] = round(cuda.max_memory_allocated() / 2**30, 2)
            usage["peak_reserved_gib"] = round(cuda.max_memory_reserved() / 2**30, 2)
        image.save(staging, "PNG")
        return {
            "model": f"{MODEL_REPO}@{MODEL_REVISION[:12]}",
            "seed": seed,
            "settings": {
                "engine": ENGINE_ID,
                "quality": options["quality"],
                "steps": options["steps"],
                "guidance": GUIDANCE,
                "width": width,
                "height": height,
                "ref_size": options["ref_size"],
                "references": len(references),
                "lora": options["lora"].get("repo") or None,
                "quantization": "nf4",
            },
            "usage": usage,
        }

    # -- memory

    def _free_memory(self, after_failure: bool = False) -> None:
        if after_failure and self._pipe is not None:
            # a call that failed half way can leave a model on the GPU: put them all back
            free = getattr(self._pipe, "maybe_free_model_hooks", None)
            if callable(free):
                try:
                    free()
                except Exception:
                    log.warning("Could not move the models back after a failure", exc_info=True)
        gc.collect()
        cuda = self._cuda()
        if cuda is not None:
            cuda.empty_cache()

    def release(self) -> None:
        """Drop the pipeline and give the GPU memory back."""
        self._pipe = None
        self._lora = {}
        self._free_memory()
