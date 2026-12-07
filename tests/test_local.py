"""The local GPU image provider, without a GPU: a fake pipeline stands in for diffusers.

The real engine runs in `tests/test_local_gpu.py` (`-m gpu`).
"""

import json
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    BookSpec,
    CastMember,
    Character,
    GenerationSettings,
    Illustration,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryInputs,
    Target,
)
from bookcreator.core.staleness import (
    illustration_fingerprint,
    illustration_stale_reason,
    illustration_status,
    reference_input_parts,
    reference_inputs_fingerprint,
    references_stale_reason,
    references_status,
)
from bookcreator.core.store import BookStore, sha256_file
from bookcreator.images import local, local_setup
from bookcreator.images.base import GenerationError, ImageRequest, Reference
from bookcreator.images.local import (
    ENGINE_ID,
    LOCAL_ROLES,
    MODEL_REPO,
    MODEL_REVISION,
    QUALITY_PRESETS,
    LocalEngine,
    LocalImageProvider,
    local_capabilities,
    local_options,
)
from bookcreator.images.prompts import design_request, scene_request
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.settings.secrets import Secrets

WAIT = 10.0
LOCAL_CAPS = local_capabilities(ENGINE_ID)
REVISION = "0123456789abcdef0123456789abcdef01234567"  # a full commit id
COLORS = {"canonical": "red", "face": "green", "body": "blue", "three_quarter": "yellow"}


# ---------------------------------------------------------------------- fakes


class OutOfMemoryError(RuntimeError):
    """Named like `torch.cuda.OutOfMemoryError`, which the engine must recognise."""


class FakeTokenizer:
    def __call__(self, text, **kwargs):
        return {"input_ids": text.split()}

    def apply_chat_template(self, messages, **kwargs):
        return messages[0]["content"]


class FakePipe:
    """Records what the engine asks of diffusers' `Flux2KleinPipeline`."""

    def __init__(self, fail=None):
        self.calls: list[dict] = []
        self.lora_calls: list[tuple] = []
        self.fail = list(fail or [])
        self.tokenizer = FakeTokenizer()

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise self.fail.pop(0)
        return SimpleNamespace(images=[Image.new("RGB", (kwargs["width"], kwargs["height"]), "white")])

    def load_lora_weights(self, repo, **kwargs):
        self.lora_calls.append(("load", repo, kwargs))

    def set_adapters(self, names, adapter_weights=None):
        self.lora_calls.append(("set", tuple(names), tuple(adapter_weights or ())))

    def unload_lora_weights(self):
        self.lora_calls.append(("unload",))


def engine_with(pipe: FakePipe) -> LocalEngine:
    return LocalEngine(pipeline_factory=lambda: pipe, generator_factory=lambda seed: ("gen", seed))


def small_manifest(monkeypatch) -> dict[str, int]:
    """Pretend the pinned model is three tiny files (the real one is about 16 GB)."""
    manifest = {"model_index.json": 10, "transformer/model.safetensors": 300, "vae/model.safetensors": 200}
    monkeypatch.setattr(local, "MODEL_FILES", manifest)
    return manifest


def write_model(models_dir: Path, manifest: dict[str, int], only=None) -> None:
    snapshot = local.snapshot_dir(models_dir)
    for name, size in manifest.items():
        if only is not None and name not in only:
            continue
        path = snapshot / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)


# -------------------------------------------------------------------- book helpers


def png(path: Path, color, size=(64, 96)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def approve(store: BookStore, character_id: str) -> None:
    """An approved set with all four roles, each in its own colour."""
    rev = f"ref-{character_id}"
    files, hashes = {}, {}
    for role, color in COLORS.items():
        rel = f"characters/{character_id}/references/{rev}/{role}.png"
        png(store.root / rel, color, (64, 64) if role == "face" else (64, 96))
        files[role] = rel
        hashes[role] = sha256_file(store.root / rel)
    store.state.references[character_id] = ReferenceSet(
        revision=rev,
        files=files,
        hashes=hashes,
        fingerprint=reference_inputs_fingerprint(store, character_id),
        inputs=reference_input_parts(store, character_id),
    )
    store.save_state()


def make_spec(tmp_path, provider="local", style_local=None) -> BookSpec:
    style = list_styles(tmp_path / "user")[0]
    if style_local is not None:
        style = style.model_copy(update={"local": style_local})
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    return BookSpec(
        id="local-book",
        title="Local Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[
            Character(id="max", name="Max", description="A tall boy with red hair"),
            Character(id="leo", name="Leo", description="A small yellow dog", kind="animal"),
        ],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider=provider, openai_model="gpt-image-1", local_engine=""
        ),
    )


def make_plan() -> PagePlan:
    both = [CastMember(character_id="max", outfit="everyday"), CastMember(character_id="leo", outfit="everyday")]
    return PagePlan(
        pages=[Page(id="pg1", template="image_above_text",
                    panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-both")])],
        illustrations=[Illustration(id="ill-both", description="Max and Leo splash in a puddle",
                                    cast=both, aspect_ratio=1.0)],
    )  # fmt: skip


def make_store(tmp_path, provider="local", style_local=None) -> BookStore:
    store = BookStore.create(tmp_path / f"book-{provider}", make_spec(tmp_path, provider, style_local))
    store.save_revision("plan", make_plan())
    approve(store, "max")
    approve(store, "leo")
    return store


def choose(store: BookStore, tmp_path: Path) -> None:
    target = Target(kind="illustration", id="ill-both")
    request = scene_request(store.spec, store, "ill-both", capabilities=LOCAL_CAPS)
    staged = png(tmp_path / "chosen.png", "purple")
    metadata = {
        "fingerprint": request.options["fingerprint"],
        "fingerprint_parts": request.options["fingerprint_parts"],
        "provider": store.spec.generation.image_provider,
    }
    if "local" in request.options:  # what the queue records with a local picture
        metadata["local"] = request.options["local"]
    candidate = store.add_candidate(target, staged, metadata)
    store.select(target.key, candidate.id)


def set_generation(store: BookStore, **changes) -> None:
    spec = store.spec.model_copy(deep=True)
    spec.generation = spec.generation.model_copy(update=changes)
    store.save_spec(spec)


def request_for(spec: BookSpec, prompt="a fox in a meadow", references=(), width=1024, height=1536, seed=5):
    return ImageRequest(
        "design", prompt, "gore", list(references), width, height, seed=seed,
        options={"local": local_options(spec)},
    )  # fmt: skip


# ---------------------------------------------------------------------- engine


def test_no_reference_request_skips_adapter(tmp_path):
    pipe = FakePipe()
    out = tmp_path / "out.png"
    meta = engine_with(pipe).generate(request_for(make_spec(tmp_path)).to_dict(), out)

    call = pipe.calls[0]
    assert "image" not in call  # text only: no reference conditioning at all
    assert (call["width"], call["height"]) == (1024, 1536)
    assert call["num_inference_steps"] == 4 and call["guidance_scale"] == 1.0  # the spike's setting
    assert call["generator"] == ("gen", 5)
    # klein has no negative prompt at guidance 1.0, so "avoid" goes into the prompt, not away
    assert call["prompt"].startswith("a fox in a meadow") and "Avoid: gore" in call["prompt"]
    with Image.open(out) as img:
        assert img.format == "PNG" and img.size == (1024, 1536)
    assert meta["seed"] == 5 and meta["model"] == f"{MODEL_REPO}@{MODEL_REVISION[:12]}"
    assert meta["settings"]["references"] == 0 and meta["settings"]["quality"] == "balanced"
    assert pipe.lora_calls == []  # the style names no LoRA


def test_approved_references_passed_in_order_with_labels(tmp_path):
    with make_store(tmp_path) as store:
        request = scene_request(store.spec, store, "ill-both", capabilities=LOCAL_CAPS)
        roles = [(r.character_id, r.role) for r in request.references]
        assert LOCAL_ROLES == ("canonical", "face")  # one full design and one face per character
        assert roles == [("max", "canonical"), ("max", "face"), ("leo", "canonical"), ("leo", "face")]
        assert (
            "Reference image 1: Max, the person — approved design; Reference image 2: Max, the person — face; "
            "Reference image 3: Leo, the animal — approved design; Reference image 4: Leo, the animal — face."
        ) in request.prompt
        local_capabilities(ENGINE_ID).check(request, request.options["kinds"])

        pipe = FakePipe()
        meta = engine_with(pipe).generate(request.to_dict(), tmp_path / "scene.png")

    images = pipe.calls[0]["image"]
    assert isinstance(images, list) and len(images) == 4
    colors = [img.getpixel((0, 0)) for img in images]
    assert colors == [(255, 0, 0), (0, 128, 0), (255, 0, 0), (0, 128, 0)]  # canonical, face, ...
    ref_size = QUALITY_PRESETS["balanced"]["ref_size"]
    assert images[1].size == (ref_size, ref_size)  # the square face at the reference size
    w, h = images[0].size  # the 2:3 design keeps its shape at about the same area
    assert w % 16 == 0 and h % 16 == 0 and abs(w * h - ref_size**2) / ref_size**2 < 0.1 and h > w
    assert meta["settings"]["references"] == 4


def test_capabilities_reject_animal_or_too_many(tmp_path):
    caps = local_capabilities(ENGINE_ID)
    assert caps.seeds is True and caps.max_references == local.MAX_REFERENCES
    assert local_capabilities("") == caps  # "" means the default engine
    # klein draws animals (checked on the GPU), so an animal is not refused
    caps.check(ImageRequest("scene", "x", "", [], 1024, 1024), ["human", "animal"])

    ref = png(tmp_path / "r.png", "red")
    one = Reference(str(ref), sha256_file(ref), "max", "face")
    too_many = ImageRequest("scene", "x", "", [one] * (caps.max_references + 1), 1024, 1024)
    with pytest.raises(GenerationError) as info:
        caps.check(too_many, ["human"])
    assert info.value.kind == "invalid" and f"at most {caps.max_references}" in info.value.message

    # larger references take much more GPU memory: fewer of them
    assert local_capabilities("", ref_size=768).max_references < caps.max_references
    assert local_capabilities("", ref_size=384).max_references == caps.max_references

    # the SDXL + IP-Adapter fallback was never built: asking for it is refused, not substituted
    with pytest.raises(GenerationError) as info:
        local_capabilities("sdxl")
    assert info.value.kind == "invalid" and "sdxl" in info.value.message


def test_a_scene_with_too_many_characters_is_refused_before_anything_is_queued(tmp_path):
    caps = local_capabilities(ENGINE_ID)
    characters = caps.max_references // len(LOCAL_ROLES) + 1
    refs = []
    for i in range(characters):
        for role in LOCAL_ROLES:
            path = png(tmp_path / f"{i}-{role}.png", "red")
            refs.append(Reference(str(path), sha256_file(path), f"c{i}", role))
    with pytest.raises(GenerationError) as info:
        caps.check(ImageRequest("scene", "x", "", refs, 1024, 1024), ["human"])
    assert f"needs {len(refs)} reference images" in info.value.message
    assert "Take a character, place or thing out of this picture" in info.value.message


def test_out_of_memory_is_a_clear_error_and_the_engine_carries_on(tmp_path):
    pipe = FakePipe(fail=[OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")])
    engine = engine_with(pipe)
    request = request_for(make_spec(tmp_path)).to_dict()
    with pytest.raises(GenerationError) as info:
        engine.generate(request, tmp_path / "a.png")
    assert info.value.kind == "invalid" and "out of GPU memory" in info.value.message
    engine.generate(request, tmp_path / "b.png")  # the next picture still works
    assert (tmp_path / "b.png").is_file()


def test_seed_is_chosen_and_reported_when_none_is_given(tmp_path):
    pipe = FakePipe()
    meta = engine_with(pipe).generate(request_for(make_spec(tmp_path), seed=None).to_dict(), tmp_path / "a.png")
    assert isinstance(meta["seed"], int) and pipe.calls[0]["generator"] == ("gen", meta["seed"])


def test_long_prompts_are_never_cut_silently(tmp_path):
    pipe = FakePipe()
    engine = engine_with(pipe)
    spec = make_spec(tmp_path)
    engine.generate(request_for(spec, prompt="word " * 700).to_dict(), tmp_path / "a.png")
    assert pipe.calls[0]["max_sequence_length"] >= 700  # longer than klein's default 512
    with pytest.raises(GenerationError) as info:
        engine.generate(request_for(spec, prompt="word " * 5000).to_dict(), tmp_path / "b.png")
    assert info.value.kind == "invalid" and "too long" in info.value.message
    assert info.value.message.endswith("Shorten the scene, character or place descriptions.")


def test_style_lora_is_loaded_pinned_and_triggered(tmp_path):
    lora = {"repo": "someone/storybook-lora", "file": "style.safetensors", "weight": 0.7,
            "trigger": "storybook style", "revision": REVISION}  # fmt: skip
    pipe = FakePipe()
    engine = engine_with(pipe)
    spec = make_spec(tmp_path, style_local=lora)
    engine.generate(request_for(spec).to_dict(), tmp_path / "a.png")
    engine.generate(request_for(spec).to_dict(), tmp_path / "b.png")

    loads = [c for c in pipe.lora_calls if c[0] == "load"]
    assert len(loads) == 1  # loaded once for the batch
    _, repo, kwargs = loads[0]
    assert repo == "someone/storybook-lora" and kwargs["weight_name"] == "style.safetensors"
    assert kwargs["revision"] == REVISION and kwargs["local_files_only"] is True  # never downloads
    assert kwargs["use_safetensors"] is True  # never a pickle
    assert ("set", ("style",), (0.7,)) in pipe.lora_calls
    assert pipe.calls[0]["prompt"].startswith("storybook style")

    engine.generate(request_for(make_spec(tmp_path)).to_dict(), tmp_path / "c.png")  # no LoRA now
    assert pipe.lora_calls[-1] == ("unload",)
    assert not pipe.calls[-1]["prompt"].startswith("storybook style")


def test_an_empty_style_local_loads_no_lora(tmp_path):
    pipe = FakePipe()
    engine_with(pipe).generate(request_for(make_spec(tmp_path, style_local={})).to_dict(), tmp_path / "a.png")
    assert pipe.lora_calls == []


def test_release_drops_the_pipeline_and_the_next_picture_loads_it_again(tmp_path):
    built = []

    def factory():
        built.append(FakePipe())
        return built[-1]

    engine = LocalEngine(pipeline_factory=factory, generator_factory=lambda seed: seed)
    request = request_for(make_spec(tmp_path)).to_dict()
    engine.generate(request, tmp_path / "a.png")
    engine.generate(request, tmp_path / "b.png")
    assert len(built) == 1  # loaded once per batch
    engine.release()
    engine.generate(request, tmp_path / "c.png")
    assert len(built) == 2


def test_the_real_pipeline_never_downloads_and_needs_a_gpu(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    models = tmp_path / "models"
    with pytest.raises(GenerationError) as info:
        local.build_pipeline(models)
    assert info.value.kind == "invalid" and "not downloaded" in info.value.message

    write_model(models, manifest)
    no_gpu = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
    monkeypatch.setitem(sys.modules, "torch", no_gpu)
    monkeypatch.setattr(local, "missing_dependencies", lambda: [])
    with pytest.raises(GenerationError) as info:
        local.build_pipeline(models)
    assert info.value.kind == "invalid" and "NVIDIA GPU" in info.value.message


# ------------------------------------------------------------- quality setting


def test_quality_presets_differ_and_balanced_is_the_spike_setting(tmp_path):
    assert set(QUALITY_PRESETS) == {"fast", "balanced", "best"}
    balanced = QUALITY_PRESETS["balanced"]
    assert (balanced["steps"], balanced["size"], balanced["ref_size"]) == (4, 1024, 512)
    settings = [tuple(p[k] for k in ("steps", "size", "ref_size")) for p in QUALITY_PRESETS.values()]
    assert len(set(settings)) == 3  # every preset really changes something
    assert all(p["label"] for p in QUALITY_PRESETS.values())

    spec = make_spec(tmp_path)
    assert local_options(spec)["quality"] == "balanced"
    spec.generation.local_quality = "custom"
    spec.generation.local_steps, spec.generation.local_size, spec.generation.local_ref_size = 6, 768, 768
    options = local_options(spec)
    assert (options["steps"], options["size"], options["ref_size"]) == (6, 768, 768)


def test_requests_carry_the_quality_and_its_size(tmp_path):
    with make_store(tmp_path) as store:
        set_generation(store, local_quality="fast")
        request = design_request(store.spec, store, "max")
        fast = QUALITY_PRESETS["fast"]
        assert request.options["local"]["steps"] == fast["steps"]
        assert request.options["local"]["ref_size"] == fast["ref_size"]
        # about size x size pixels in the picture's shape, multiples of 64
        assert abs(request.width * request.height - fast["size"] ** 2) / fast["size"] ** 2 < 0.15
        assert request.width % 64 == 0 and request.height % 64 == 0
    with make_store(tmp_path / "o", provider="openai") as store:
        assert "local" not in design_request(store.spec, store, "max").options


def test_quality_change_marks_local_pictures_stale(tmp_path):
    with make_store(tmp_path) as store:
        choose(store, tmp_path)
        assert illustration_status(store, "ill-both") == "fresh"
        set_generation(store, local_quality="best")
        assert illustration_status(store, "ill-both") == "stale"
        assert "quality setting" in illustration_stale_reason(store, "ill-both")
        assert references_status(store, "max") == "fresh"  # references are identity anchors
        set_generation(store, local_quality="balanced")
        assert illustration_status(store, "ill-both") == "fresh"


def test_quality_change_leaves_openai_books_alone(tmp_path):
    with make_store(tmp_path, provider="openai") as store:
        choose(store, tmp_path)
        before = illustration_fingerprint(store, "ill-both")
        set_generation(store, local_quality="best")
        assert illustration_status(store, "ill-both") == "fresh"
        assert references_status(store, "max") == "fresh"
        assert illustration_fingerprint(store, "ill-both") == before


def test_the_default_quality_keeps_older_pictures_fresh(tmp_path):
    with make_store(tmp_path, provider="openai") as store:
        choose(store, tmp_path)
        set_generation(store, image_provider="local")  # balanced: what every local book made so far
        assert illustration_status(store, "ill-both") == "fresh"


# ------------------------------------------------------------- provider factory


def make_ctx(root: Path) -> AppContext:
    config = root / "config"
    prefs = Preferences(books_dir=str(root / "books"), cache_dir=str(root / "cache"), text_provider="anthropic")
    return AppContext(
        config_dir=config, prefs=prefs, secrets=Secrets(), library=Library(config), presets_dir=config / "presets"
    )


class OpenAIKey:
    def get(self, name):
        return "sk-test-key-123456" if name == "openai_api_key" else None


def test_missing_deps_message_suggests_openai_without_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "missing_dependencies", lambda: ["torch", "diffusers"])
    ctx = make_ctx(tmp_path)
    with pytest.raises(GenerationError) as info:
        ctx.image_factory(make_spec(tmp_path), OpenAIKey())  # an OpenAI key is there, and unused
    message = info.value.message
    assert info.value.kind == "invalid"
    assert "uv sync --extra local" in message and "torch" in message
    assert "OpenAI" in message and "image provider" in message  # an alternative, not a switch


def test_a_local_book_without_the_model_says_so_and_never_falls_back(tmp_path, monkeypatch):
    small_manifest(monkeypatch)
    monkeypatch.setattr(local, "missing_dependencies", lambda: [])
    ctx = make_ctx(tmp_path)
    with pytest.raises(GenerationError) as info:
        ctx.image_factory(make_spec(tmp_path), OpenAIKey())
    assert info.value.kind == "invalid"
    assert "not downloaded" in info.value.message and "Settings" in info.value.message


def test_factory_gives_a_cheap_gpu_worker_client_when_ready(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    monkeypatch.setattr(local, "missing_dependencies", lambda: [])
    ctx = make_ctx(tmp_path)
    write_model(ctx.models_dir, manifest)
    provider = ctx.image_factory(make_spec(tmp_path), OpenAIKey())
    try:
        assert isinstance(provider, LocalImageProvider)
        assert provider.engine == "bookcreator.images.local:LocalEngine"
        assert provider.pid is None  # building it starts nothing (capabilities checks build one)
        assert provider.capabilities == local_capabilities(ENGINE_ID)
        custom = make_spec(tmp_path)
        custom.generation.local_quality, custom.generation.local_ref_size = "custom", 768
        assert ctx.image_factory(custom, OpenAIKey()).capabilities.max_references == 4
        env = provider.extra_env
        assert env["HF_HUB_OFFLINE"] == "1" and env[local.MODELS_DIR_ENV] == str(ctx.models_dir)
    finally:
        provider.release()


def test_partial_model_reads_partial(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    models = tmp_path / "models"
    assert local.model_status(models) == "missing"
    write_model(models, manifest, only={"model_index.json"})
    assert local.model_status(models) == "partial"
    write_model(models, manifest)
    assert local.model_status(models) == "ready"
    (local.snapshot_dir(models) / "vae/model.safetensors").write_bytes(b"short")  # truncated
    assert local.model_status(models) == "partial"


# --------------------------------------------------------------------- readiness


def fake_python(tmp_path: Path, payload: dict | str, code: int = 0, delay: float = 0) -> Path:
    out = payload if isinstance(payload, str) else json.dumps(payload)
    script = tmp_path / "fake-python"
    wait = f"exec sleep {delay}\n" if delay else ""  # exec: the probe itself hangs
    script.write_text(f"#!/bin/sh\n{wait}echo '{out}'\nexit {code}\n")
    script.chmod(0o755)
    return script


GPU_PROBE = {"deps": True, "missing": [], "gpu": "Fake GPU 8GB", "vram_gb": 8.0, "versions": {"torch": "x"}}


def test_main_process_never_imports_torch(tmp_path):
    python = fake_python(tmp_path, GPU_PROBE)
    code = textwrap.dedent(f"""
        import json, sys
        from pathlib import Path
        from bookcreator.images.local_setup import readiness
        result = readiness(Path({str(tmp_path / "models")!r}), python={str(python)!r})
        assert "torch" not in sys.modules and "diffusers" not in sys.modules, "torch was imported"
        print(json.dumps(result))
    """)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["deps"] is True and result["gpu"] == "Fake GPU 8GB" and result["vram_gb"] == 8.0
    assert result["models"] == {MODEL_REPO: "missing"}
    assert result["download_bytes"] == sum(local.MODEL_FILES.values())


def test_readiness_without_deps_says_what_to_run(tmp_path):
    python = fake_python(tmp_path, {"deps": False, "missing": ["torch"], "gpu": None, "vram_gb": None})
    result = local_setup.readiness(tmp_path / "models", python=str(python))
    assert result["deps"] is False and result["gpu"] is None
    assert "uv sync --extra local" in result["message"] and "OpenAI" in result["message"]


@pytest.mark.parametrize("payload,code", [("not json", 0), (GPU_PROBE, 3)])
def test_readiness_survives_a_broken_probe(tmp_path, payload, code):
    python = fake_python(tmp_path, payload, code)
    result = local_setup.readiness(tmp_path / "models", python=str(python))
    assert result["deps"] is False and result["gpu"] is None and result["message"]


def test_readiness_probe_has_a_time_limit(tmp_path):
    python = fake_python(tmp_path, GPU_PROBE, delay=5)
    started = time.monotonic()
    result = local_setup.readiness(tmp_path / "models", python=str(python), timeout=0.5)
    assert time.monotonic() - started < 4 and "did not answer" in result["message"]


def test_probe_reports_missing_packages_without_importing_them():
    result = local_setup.probe(find_spec=lambda name: None)
    assert result["deps"] is False and "torch" in result["missing"] and result["gpu"] is None
    assert "torch" not in sys.modules


# ---------------------------------------------------------------------- download


def test_download_runs_snapshot_download_pinned_with_progress(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    models = tmp_path / "models"
    seen = {}

    def fake_snapshot_download(repo_id, *, revision, cache_dir, allow_patterns, tqdm_class, **kwargs):
        seen.update(repo_id=repo_id, revision=revision, cache_dir=cache_dir, allow=set(allow_patterns))
        bar = tqdm_class(total=0, initial=0, unit="B", unit_scale=True, desc="Reconstructing (incomplete total...)")
        bar.total = sum(manifest.values())
        snapshot = local.snapshot_dir(Path(cache_dir))
        for name, size in manifest.items():
            path = snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
            bar.update(size)
        bar.close()
        return str(snapshot)

    events: list[dict] = []
    local_setup.run_download(models, events.append, snapshot_download=fake_snapshot_download)
    assert seen == {"repo_id": MODEL_REPO, "revision": MODEL_REVISION, "cache_dir": str(models), "allow": set(manifest)}
    done = [e["done"] for e in events if e["state"] == "running"]
    assert done == sorted(done) and done[-1] == sum(manifest.values())
    assert events[-1]["state"] == "done" and local.model_status(models) == "ready"


def test_download_failure_is_reported_not_raised(tmp_path, monkeypatch):
    small_manifest(monkeypatch)

    def broken(*args, **kwargs):
        raise OSError("network is down")

    events: list[dict] = []
    local_setup.run_download(tmp_path / "models", events.append, snapshot_download=broken)
    assert events[-1]["state"] == "failed" and "network is down" in events[-1]["message"]


FAKE_DOWNLOADER = textwrap.dedent("""
    import json, sys, time
    from pathlib import Path
    snapshot, hold = Path(sys.argv[1]), Path(sys.argv[2])
    files = json.loads(sys.argv[3])
    done = 0
    for name, size in files.items():
        path = snapshot / name
        if not path.exists():
            if hold.exists() and done:
                time.sleep(60)  # hang mid-download until cancelled
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
        done += size
        print(json.dumps({"state": "running", "done": done, "total": sum(files.values())}), flush=True)
    print(json.dumps({"state": "done"}), flush=True)
""")


def fake_downloader(tmp_path, manifest):
    hold = tmp_path / "hold"
    hold.touch()

    def command(models_dir: Path) -> list[str]:
        snapshot = local.snapshot_dir(models_dir)
        return [sys.executable, "-c", FAKE_DOWNLOADER, str(snapshot), str(hold), json.dumps(manifest)]

    return command, hold


def wait_for(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_download_is_cancellable_reads_partial_and_resumes(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    models = tmp_path / "models"
    command, hold = fake_downloader(tmp_path, manifest)
    events: list[dict] = []
    download = local_setup.ModelDownload(publish=events.append, command=command)

    download.start(models)
    wait_for(lambda: any(e.get("done") for e in events))
    with pytest.raises(local_setup.DownloadError):
        download.start(models)  # one download at a time
    assert download.status()["state"] == "running"
    download.cancel()
    wait_for(lambda: download.status()["state"] == "cancelled")
    assert local.model_status(models) == "partial"

    hold.unlink()
    download.start(models)  # picks up where it stopped
    wait_for(lambda: download.status()["state"] == "done")
    assert local.model_status(models) == "ready"
    assert events[-1]["type"] == "local_download" and events[-1]["state"] == "done"


def test_download_api_needs_the_shown_size_and_never_starts_by_itself(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    monkeypatch.setattr(local, "missing_dependencies", lambda: [])
    ctx = make_ctx(tmp_path)
    command, hold = fake_downloader(tmp_path, manifest)
    hold.unlink()
    ctx.local_download = local_setup.ModelDownload(publish=lambda e: None, command=command)
    probe = fake_python(tmp_path, GPU_PROBE)
    monkeypatch.setattr(local_setup, "PROBE_PYTHON", str(probe))
    app = create_app(ctx, "tok", 5557, web_dist=tmp_path / "no-dist")
    with TestClient(app, base_url="http://127.0.0.1:5557") as client:
        client.headers.update({"X-BookCreator-Token": "tok"})
        ready = client.get("/api/local/readiness").json()
        assert ready["models"] == {MODEL_REPO: "missing"} and ready["download"]["state"] == "idle"
        assert ready["download_bytes"] == sum(manifest.values())

        refused = client.post("/api/local/download", json={"size_bytes": 1})
        assert refused.status_code == 409 and ctx.local_download.status()["state"] == "idle"
        started = client.post("/api/local/download", json={"size_bytes": sum(manifest.values())})
        assert started.status_code == 202
        wait_for(lambda: ctx.local_download.status()["state"] == "done")
        assert client.get("/api/local/readiness").json()["models"] == {MODEL_REPO: "ready"}
        assert client.post("/api/local/download/cancel").status_code == 200  # nothing to cancel: fine
    ctx.shutdown()


def test_app_shutdown_stops_a_running_download(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    ctx = make_ctx(tmp_path)
    command, hold = fake_downloader(tmp_path, manifest)
    ctx.local_download = local_setup.ModelDownload(publish=lambda e: None, command=command)
    ctx.local_download.start(ctx.models_dir)
    wait_for(lambda: ctx.local_download.status()["done"] > 0)
    ctx.shutdown()
    assert ctx.local_download.status()["state"] == "cancelled"


def test_worker_client_passes_extra_env_but_never_keys(monkeypatch):
    from bookcreator.jobs.gpu_worker import _worker_env

    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    env = _worker_env({"HF_HUB_OFFLINE": "1"})
    assert env["HF_HUB_OFFLINE"] == "1" and "OPENAI_API_KEY" not in env


def test_threads_are_not_left_behind():
    assert not [t for t in threading.enumerate() if t.name.startswith("local-download")]


def test_models_cannot_be_deleted_while_they_download(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    ctx = make_ctx(tmp_path)
    command, hold = fake_downloader(tmp_path, manifest)
    ctx.local_download = local_setup.ModelDownload(publish=lambda e: None, command=command)
    app = create_app(ctx, "tok", 5558, web_dist=tmp_path / "no-dist")
    with TestClient(app, base_url="http://127.0.0.1:5558") as client:
        client.headers.update({"X-BookCreator-Token": "tok"})
        ctx.local_download.start(ctx.models_dir)
        wait_for(lambda: ctx.local_download.status()["done"] > 0)
        refused = client.post("/api/settings/clear-cache", json={"models": True})
        assert refused.status_code == 409 and refused.json()["code"] == "downloading"
        assert local.model_status(ctx.models_dir) == "partial"
    ctx.shutdown()


# ------------------------------------------------------------------ fix round 1


def test_switching_provider_keeps_pictures_fresh_whatever_the_quality(tmp_path):
    with make_store(tmp_path, provider="openai") as store:  # an OpenAI book snapshotted "best"
        set_generation(store, local_quality="best")
        choose(store, tmp_path)
        set_generation(store, image_provider="local")
        assert illustration_status(store, "ill-both") == "fresh"
        assert references_status(store, "max") == "fresh"
    with make_store(tmp_path / "l") as store:  # a local book made at "best", switched to OpenAI
        set_generation(store, local_quality="best")
        choose(store, tmp_path)
        set_generation(store, image_provider="openai")
        assert illustration_status(store, "ill-both") == "fresh"
        set_generation(store, image_provider="local")
        assert illustration_status(store, "ill-both") == "fresh"
        set_generation(store, local_quality="fast")  # local to local: the quality counts
        assert illustration_status(store, "ill-both") == "stale"
        assert illustration_stale_reason(store, "ill-both") == "The quality setting changed after this picture was made."


def test_a_picture_made_at_another_quality_is_not_already_made(tmp_path):
    from bookcreator.core.staleness import made_from_current_inputs

    with make_store(tmp_path) as store:
        choose(store, tmp_path)
        chosen = store.selected("illustration/ill-both")
        assert made_from_current_inputs(store, "ill-both", chosen.metadata)
        set_generation(store, local_quality="best")
        assert not made_from_current_inputs(store, "ill-both", chosen.metadata)


def test_accepting_a_picture_made_at_another_quality(tmp_path):
    from bookcreator.core.staleness import accept_stale

    with make_store(tmp_path) as store:
        choose(store, tmp_path)
        set_generation(store, local_quality="best")
        accept_stale(store, "illustration/ill-both")
        assert illustration_status(store, "ill-both") == "accepted"
        set_generation(store, local_quality="fast")
        assert illustration_status(store, "ill-both") == "stale"


def test_the_queue_records_the_local_settings_with_each_picture(tmp_path):
    from bookcreator.images.base import ImageResult
    from bookcreator.jobs.queue import _result_metadata

    request = request_for(make_spec(tmp_path))
    result = ImageResult(png=b"", width=1, height=1, provider="local", model="m")
    assert _result_metadata(result, request)["local"] == request.options["local"]


BAD_LORAS = [
    ({"revision": "abc123"}, "revision"),
    ({"revision": ""}, "revision"),
    ({"revision": "main"}, "revision"),
    ({"file": "style.bin"}, "safetensors"),
    ({"file": "style.ckpt"}, "safetensors"),
    ({"repo": "/home/someone/loras"}, "repo"),
    ({"repo": "../../etc"}, "repo"),
    ({"repo": "a/b/c"}, "repo"),
    ({"repo": "C:\\loras\\x"}, "repo"),
]


@pytest.mark.parametrize("change,word", BAD_LORAS)
def test_a_style_lora_that_is_not_pinned_safetensors_on_the_hub_is_refused(tmp_path, change, word):
    from bookcreator.core.store import BookError

    lora = {"repo": "someone/storybook-lora", "file": "style.safetensors", "weight": 0.7, "revision": REVISION}
    lora.update(change)
    spec = make_spec(tmp_path, style_local=lora)
    with pytest.raises(GenerationError) as info:
        local_options(spec)
    assert info.value.kind == "invalid" and word in info.value.message
    with make_store(tmp_path, style_local=lora) as store, pytest.raises(BookError, match=word):
        design_request(store.spec, store, "max")  # refused while the request is built
    pipe = FakePipe()
    request = request_for(make_spec(tmp_path)).to_dict()
    request["options"]["local"]["lora"] = lora  # a request that got past the app anyway
    with pytest.raises(GenerationError) as info:
        engine_with(pipe).generate(request, tmp_path / "a.png")
    assert info.value.kind == "invalid" and pipe.lora_calls == [] and pipe.calls == []


def test_quality_does_not_touch_reference_approvals(tmp_path):
    with make_store(tmp_path) as store:
        for quality in ("fast", "best", "custom"):
            set_generation(store, local_quality=quality)
            assert references_status(store, "max") == "fresh"


def test_an_approval_recorded_with_a_quality_input_stays_fresh(tmp_path):
    from bookcreator.core.staleness import fingerprint

    with make_store(tmp_path) as store:
        set_generation(store, local_quality="best")
        approved = store.state.references["max"]
        quality = {"preset": "best"}  # how the first Task 17 build recorded it
        inputs = {**approved.inputs, "quality": fingerprint(quality)}
        store.state.references["max"] = approved.model_copy(
            update={"inputs": inputs, "fingerprint": fingerprint({**_raw_reference_inputs(store, "max"), "quality": quality})}
        )
        store.save_state()
        assert references_status(store, "max") == "fresh"
        edit_description(store, "max", "A tall boy with blue hair")
        assert references_status(store, "max") == "stale"  # a real change still counts
        assert references_stale_reason(store, "max") == "The description changed after these references were approved."


def _raw_reference_inputs(store, character_id):
    from bookcreator.core.staleness import _reference_inputs

    return _reference_inputs(store, character_id)


def edit_description(store, character_id, description):
    spec = store.spec.model_copy(deep=True)
    for character in spec.characters:
        if character.id == character_id:
            character.description = description
    store.save_spec(spec)


def test_stale_references_say_why_when_a_picture_needs_them(tmp_path):
    from bookcreator.core.store import BookError

    with make_store(tmp_path) as store:
        edit_description(store, "max", "A tall boy with blue hair")
        with pytest.raises(BookError) as info:
            scene_request(store.spec, store, "ill-both", capabilities=LOCAL_CAPS)
    assert "The description changed after these references were approved." in str(info.value)
    assert "Max" in str(info.value)


def test_an_older_approval_without_an_input_does_not_gain_a_false_reason(tmp_path):
    with make_store(tmp_path) as store:
        approved = store.state.references["max"]
        older = {k: v for k, v in approved.inputs.items() if k != "photos_used"}  # before it existed
        store.state.references["max"] = approved.model_copy(update={"inputs": older})
        store.save_state()
        edit_description(store, "max", "A tall boy with blue hair")
        assert references_stale_reason(store, "max") == "The description changed after these references were approved."


def test_cancel_after_the_download_finished_keeps_it_done(tmp_path, monkeypatch):
    manifest = small_manifest(monkeypatch)
    models = tmp_path / "models"
    command, hold = fake_downloader(tmp_path, manifest)
    hold.unlink()
    total = sum(manifest.values())
    gate, finished = threading.Event(), threading.Event()

    def publish(event):  # hold the reader on the last progress line, after the child is done
        if event.get("state") == "running" and event.get("done") == total:
            finished.set()
            gate.wait(WAIT)

    download = local_setup.ModelDownload(publish=publish, command=command)
    download.start(models)
    assert finished.wait(WAIT)
    wait_for(lambda: download._proc is not None and download._proc.poll() is not None)
    canceller = threading.Thread(target=download.cancel)
    canceller.start()
    canceller.join(1.0)
    gate.set()
    canceller.join(WAIT)
    wait_for(lambda: download.status()["state"] != "running")
    assert download.status()["state"] == "done" and local.model_status(models) == "ready"
