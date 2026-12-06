"""Task 17 measurements: which knobs of the real local engine trade time for quality, and how
many references fit in 8 GB. Not imported by the package.

    uv run --extra local python spikes/local_engine/task17_measure.py [--out DIR] [--models DIR]

Builds a throwaway book with five characters (four humans, one dog) using the app's own prompt
builders, makes each character's canonical design and face view with `LocalEngine`, approves
them, then makes scenes with 2, 3 and 4 characters (2 references each) and one with the dog,
under several quality settings. Writes PNGs and `measurements.json` to the output folder
(git-ignored). Peak VRAM: torch max_memory_allocated / max_memory_reserved in this process, and
the highest `nvidia-smi` memory.used seen while each picture was made.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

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
)
from bookcreator.core.staleness import reference_input_parts, reference_inputs_fingerprint
from bookcreator.core.store import BookStore, sha256_file
from bookcreator.images.local import LocalEngine, default_models_dir
from bookcreator.images.prompts import design_request, scene_request, view_request
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.core.models import Target

SEED = 7
CHARACTERS = [
    Character(id="tom", name="Tom", description="A small boy with a blond bowl cut and brown eyes",
              outfits={"everyday": "a blue striped long-sleeved shirt and grey trousers"}),
    Character(id="kuba", name="Kuba", description="A smaller boy with dark curly hair and freckles",
              outfits={"everyday": "a green knitted sweater and brown corduroy trousers"}),
    Character(id="ola", name="Ola", description="A girl with two long red braids and round glasses",
              outfits={"everyday": "a yellow raincoat and red rubber boots"}),
    Character(id="dziadek", name="Grandpa", description="A tall old man with a white beard and a kind face",
              outfits={"everyday": "a brown tweed jacket and a flat cap"}),
    Character(id="burek", name="Burek", kind="animal",
              description="A shaggy black-and-white sheepdog with one floppy ear",
              outfits={"everyday": "a red collar"}),
]  # fmt: skip
SCENES = {
    "two": (["tom", "kuba"], "The two boys share a brass lantern at dusk in a forest clearing, warm glow"),
    "three": (["tom", "kuba", "ola"], "Three children cross a shallow forest stream on stepping stones"),
    "four": (["tom", "kuba", "ola", "dziadek"], "Grandpa reads a big book to the three children on a porch"),
    "dog": (["tom", "burek"], "The boy throws a stick for his dog in a sunny meadow"),
}
QUALITY_GRID = [  # (name, steps, size, ref_size) on the two-character scene
    ("steps2", 2, 1024, 512),
    ("balanced", 4, 1024, 512),
    ("steps6", 6, 1024, 512),
    ("steps8", 8, 1024, 512),
    ("size768", 4, 768, 512),
    ("size768-ref384", 4, 768, 384),
    ("size1280", 4, 1280, 512),
    ("ref768", 4, 1024, 768),
    ("size1280-ref768", 4, 1280, 768),
]
REFS_GRID = [("three", 512), ("three", 768), ("four", 512), ("four", 768), ("dog", 512)]
# --extra: the limits of the larger settings (scene, steps, size, ref_size)
EXTRA_GRID = [
    ("four", 4, 1280, 512),
    ("four", 4, 1536, 512),
    ("two", 4, 1536, 512),
    ("two", 4, 1536, 768),
    ("three", 4, 1280, 768),
]


class SmiPeak:
    """The highest GPU memory.used (MiB) nvidia-smi reports while active."""

    def __init__(self) -> None:
        self.peak = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                capture_output=True, text=True,
            ).stdout.strip()
            if out:
                self.peak = max(self.peak, int(out.splitlines()[0]))
            time.sleep(0.2)

    def __enter__(self) -> SmiPeak:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()


def make_store(root: Path) -> BookStore:
    style = next(s for s in list_styles(root / "user") if s.id == "anime-film")
    fmt = next(f for f in list_formats(root / "user") if f.kind == "picture_book")
    spec = BookSpec(
        id="task17", title="Task 17", page_size=fmt.default_page_size, story=StoryInputs(),
        characters=CHARACTERS, style=style, format=fmt,
        generation=GenerationSettings(text_provider="anthropic", image_provider="local",
                                      openai_model="gpt-image-1", local_engine=""),
    )  # fmt: skip
    store = BookStore.create(root / "book", spec)
    illustrations = [
        Illustration(id=f"scene-{key}", description=text, aspect_ratio=1.0,
                     cast=[CastMember(character_id=c, outfit="everyday") for c in cast])
        for key, (cast, text) in SCENES.items()
    ]  # fmt: skip
    pages = [
        Page(id=f"pg-{i.id}", template="image_above_text",
             panels=[Panel(id=f"pn-{i.id}", beat_ids=["b1"], illustration_id=i.id)])
        for i in illustrations
    ]  # fmt: skip
    store.save_revision("plan", PagePlan(pages=pages, illustrations=illustrations))
    return store


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="spikes/local_engine/out/task17")
    ap.add_argument("--models", default=None)
    ap.add_argument("--extra", action="store_true", help="reuse the references; run EXTRA_GRID only")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    shutil.rmtree(work, ignore_errors=True)

    import torch

    engine = LocalEngine(models_dir=Path(args.models) if args.models else default_models_dir())
    results: dict = {"load_seconds": None, "references": {}, "quality": [], "refs": []}
    store = make_store(work)

    def make(name: str, request, steps: int | None = None, size: int | None = None,
             ref_size: int | None = None) -> dict:  # fmt: skip
        request.seed = SEED
        local = dict(request.options.get("local") or {})
        if steps is not None:
            local["steps"] = steps
        if ref_size is not None:
            local["ref_size"] = ref_size
        if size is not None:
            scale = size / 1024
            request.width = round(request.width * scale / 64) * 64
            request.height = round(request.height * scale / 64) * 64
        local["quality"] = name
        request.options["local"] = local
        torch.cuda.empty_cache()
        with SmiPeak() as smi:
            try:
                meta = engine.generate(request.to_dict(), out / f"{name}.png")
                error = None
            except Exception as exc:  # GenerationError on OOM: recorded, not fatal
                meta, error = {"usage": {}, "settings": {}}, getattr(exc, "message", str(exc))
        row = {
            "name": name, "error": error, "references": len(request.references),
            "width": request.width, "height": request.height, "steps": local.get("steps"),
            "ref_size": local.get("ref_size"), **meta.get("usage", {}), "smi_peak_mib": smi.peak,
        }  # fmt: skip
        print(json.dumps(row), flush=True)
        return row

    # Load (timed separately from the first picture).
    started = time.monotonic()
    engine._pipeline()
    results["load_seconds"] = round(time.monotonic() - started, 1)
    print("load", results["load_seconds"], flush=True)

    # Characters: canonical design, then the face view made from it; approve both.
    for character in CHARACTERS:
        if not args.extra:
            row = make(f"design-{character.id}", design_request(store.spec, store, character.id))
            results["references"][character.id] = [row]
            candidate = store.add_candidate(
                Target(kind="design", id=character.id), out / f"design-{character.id}.png", {}
            )
            face = make(f"face-{character.id}", view_request(store.spec, store, character.id, candidate.id, "face"))
            results["references"][character.id].append(face)
        files, hashes = {}, {}
        for role, src in (("canonical", f"design-{character.id}.png"), ("face", f"face-{character.id}.png")):
            rel = f"characters/{character.id}/references/r1/{role}.png"
            (store.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(out / src, store.root / rel)
            files[role], hashes[role] = rel, sha256_file(store.root / rel)
        store.state.references[character.id] = ReferenceSet(
            revision="r1", files=files, hashes=hashes,
            fingerprint=reference_inputs_fingerprint(store, character.id),
            inputs=reference_input_parts(store, character.id),
        )  # fmt: skip
        store.save_state()

    if args.extra:
        rows = []
        for key, steps, size, ref_size in EXTRA_GRID:
            request = scene_request(store.spec, store, f"scene-{key}")
            rows.append(make(f"extra-{key}-{size}-{ref_size}", request, steps, size, ref_size))
        engine.release()
        (out / "measurements-extra.json").write_text(json.dumps(rows, indent=2))
        store.close()
        return

    for name, steps, size, ref_size in QUALITY_GRID:
        request = scene_request(store.spec, store, "scene-two")
        results["quality"].append(make(f"q-{name}", request, steps, size, ref_size))

    for key, ref_size in REFS_GRID:
        request = scene_request(store.spec, store, f"scene-{key}")
        results["refs"].append(make(f"refs-{key}-{ref_size}", request, 4, 1024, ref_size))

    (out / "scene-prompts.txt").write_text(
        "\n\n".join(f"## {k}\n{scene_request(store.spec, store, f'scene-{k}').prompt}" for k in SCENES)
    )
    engine.release()
    (out / "measurements.json").write_text(json.dumps(results, indent=2))
    store.close()


if __name__ == "__main__":
    main()
