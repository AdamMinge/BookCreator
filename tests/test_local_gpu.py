"""The real local engine on this machine's GPU (opt-in): `uv run pytest -m gpu tests/test_local_gpu.py`.

Needs the `local` extra (`uv sync --extra local`) and the model downloaded into the app's model
folder (Settings > Download, or `BOOKCREATOR_MODELS_DIR`). Pictures are kept in
`spikes/local_engine/out/task17/gpu-test/` (git-ignored) to look at.

The picture checker test (`test_checker_*`) needs instead the local AI engine and the checker
model installed in a cache folder (`BOOKCREATOR_ENGINE_CACHE`, else the app's default cache
folder) and the Task 1 spike's labelled pictures (`BOOKCREATOR_CHECKER_PICTURES`); it is skipped
without them.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from PIL import Image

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
from bookcreator.core.staleness import reference_input_parts, reference_inputs_fingerprint
from bookcreator.core.store import BookStore, sha256_file
from bookcreator.engine.models import MODELS, manifest_path
from bookcreator.engine.runtime import LocalEngine
from bookcreator.images.checker import CastEntry, PictureChecker
from bookcreator.images.local import (
    MODELS_DIR_ENV,
    LocalImageProvider,
    default_models_dir,
    local_capabilities,
    model_status,
)
from bookcreator.images.local_setup import readiness
from bookcreator.images.prompts import design_request, scene_request, view_request
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.settings.prefs import Preferences

pytestmark = pytest.mark.gpu

OUT = Path(__file__).resolve().parent.parent / "spikes/local_engine/out/task17/gpu-test"


def models_dir() -> Path:
    return Path(os.environ.get(MODELS_DIR_ENV) or default_models_dir())


def gpu_memory_used_mib() -> int:
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return int(out.strip().splitlines()[0])


def gpu_pids() -> set[int]:
    out = subprocess.run(
        ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return {int(line) for line in out.split() if line.strip().isdigit()}


@pytest.fixture(autouse=True)
def ready(request):
    if request.node.name.startswith("test_checker_"):
        return  # the picture checker needs the local AI engine, not the picture model
    if model_status(models_dir()) != "ready":
        pytest.skip(f"the local model is not downloaded into {models_dir()}")
    OUT.mkdir(parents=True, exist_ok=True)


def test_readiness_on_this_machine():
    result = readiness(models_dir())
    assert result["deps"] is True, result["message"]
    assert result["gpu"] and "NVIDIA" in result["gpu"] and result["vram_gb"] >= 7
    assert result["ready"] is True and result["message"].startswith("Ready")


def make_store(root: Path) -> BookStore:
    style = next(s for s in list_styles(root / "user") if s.id == "anime-film")
    fmt = next(f for f in list_formats(root / "user") if f.kind == "picture_book")
    spec = BookSpec(
        id="gpu-test", title="GPU test", page_size=fmt.default_page_size, story=StoryInputs(),
        characters=[
            Character(id="tom", name="Tom", description="A small boy with a blond bowl cut and brown eyes",
                      outfits={"everyday": "a blue striped long-sleeved shirt and grey trousers"}),
            Character(id="kuba", name="Kuba", description="A smaller boy with dark curly hair",
                      outfits={"everyday": "a green knitted sweater and brown trousers"}),
        ],
        style=style, format=fmt,
        generation=GenerationSettings(text_provider="anthropic", image_provider="local",
                                      openai_model="gpt-image-1", local_engine=""),
    )  # fmt: skip
    store = BookStore.create(root / "book", spec)
    cast = [CastMember(character_id="tom", outfit="everyday"), CastMember(character_id="kuba", outfit="everyday")]
    store.save_revision(
        "plan",
        PagePlan(
            pages=[Page(id="pg1", template="image_above_text",
                        panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="lantern")])],
            illustrations=[Illustration(id="lantern", cast=cast, aspect_ratio=1.0,
                                        description="The two boys share a brass lantern at dusk in a forest clearing")],
        ),
    )  # fmt: skip
    return store


def keep(result, name: str) -> Path:
    path = OUT / f"{name}.png"
    path.write_bytes(result.png)
    return path


def test_real_engine_generates_two_character_scene(tmp_path):
    baseline = gpu_memory_used_mib()
    provider = LocalImageProvider("", models_dir())
    store = make_store(tmp_path)
    timings = {}
    try:
        # each character: a canonical design (text only), then a face view made from it
        for character_id in ("tom", "kuba"):
            design = provider.generate(design_request(store.spec, store, character_id))
            staged = keep(design, f"design-{character_id}")
            candidate = store.add_candidate(Target(kind="design", id=character_id), staged, {})
            face = provider.generate(view_request(store.spec, store, character_id, candidate.id, "face"))
            keep(face, f"face-{character_id}")
            files, hashes = {}, {}
            for role, name in (("canonical", f"design-{character_id}"), ("face", f"face-{character_id}")):
                rel = f"characters/{character_id}/references/r1/{role}.png"
                (store.root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(OUT / f"{name}.png", store.root / rel)
                files[role], hashes[role] = rel, sha256_file(store.root / rel)
            store.state.references[character_id] = ReferenceSet(
                revision="r1", files=files, hashes=hashes,
                fingerprint=reference_inputs_fingerprint(store, character_id),
                inputs=reference_input_parts(store, character_id),
            )  # fmt: skip
            store.save_state()

        request = scene_request(store.spec, store, "lantern", capabilities=local_capabilities(""))
        assert [(r.character_id, r.role) for r in request.references] == [
            ("tom", "canonical"), ("tom", "face"), ("kuba", "canonical"), ("kuba", "face"),
        ]  # fmt: skip
        started = time.monotonic()
        scene = provider.generate(request)
        timings["scene"] = time.monotonic() - started
        path = keep(scene, "scene-lantern")
        with Image.open(path) as img:
            assert img.format == "PNG" and img.size == (1024, 1024)
        assert scene.settings["references"] == 4 and scene.settings["steps"] == 4
        print(f"\nscene: {timings['scene']:.1f} s wall, engine {scene.usage}")
        worker = provider.pid
        assert worker in gpu_pids()  # the worker holds the GPU while the batch runs
    finally:
        provider.release()
        store.close()
    # releasing stops the worker, and its GPU memory goes back
    time.sleep(1)
    assert worker not in gpu_pids()
    assert gpu_memory_used_mib() <= baseline + 64


CHECKER_PICTURES = Path(
    os.environ.get("BOOKCREATOR_CHECKER_PICTURES")
    or "/tmp/claude-1000/s/169074202270/scratchpad/checker-spike/pictures"
)


def test_checker_judges_two_spike_pictures():
    """A good picture of Wika and Ruby passes; one where Ruby is a dog-headed person fails."""
    engine = LocalEngine(os.environ.get("BOOKCREATOR_ENGINE_CACHE") or Preferences().cache_dir, system_url=None)
    if not engine.installed():
        pytest.skip(f"the local AI engine is not installed in {engine.cache_dir}")
    if not manifest_path(engine.models_dir, MODELS["checker"].tag).is_file():
        pytest.skip(f"the picture checker is not installed in {engine.models_dir}")
    good, bad = CHECKER_PICTURES / "ill-1-2__cadde63dcd485.png", CHECKER_PICTURES / "ill-5-1__c401003df024c.png"
    if not (good.is_file() and bad.is_file()):
        pytest.skip(f"the spike's pictures are not in {CHECKER_PICTURES}")
    cast = [
        CastEntry(name="Wika", kind="human", animal_body="real", species="girl", four_legged=False),
        CastEntry(name="Ruby", kind="animal", animal_body="real", species="golden retriever dog", four_legged=True),
    ]
    checker = PictureChecker(engine)
    try:
        started = time.monotonic()
        passed = checker.check(good, cast)
        bad_result = checker.check(bad, cast)
        print(f"\nchecker: 2 pictures in {time.monotonic() - started:.1f} s (first load included)")
        assert passed.status == "passed", passed
        assert bad_result.status == "failed" and "Ruby looks like a person" in bad_result.problems, bad_result
    finally:
        checker.release()
        engine.stop()
