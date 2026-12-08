"""Picture-model spike (picture models, Task 1): measure candidate local picture models with the
app's own prompts and checker. Run it by hand; the app and the tests never import it.

    uv run --extra local python scripts/spike_picture_models.py facts
    uv run --extra local python scripts/spike_picture_models.py download klein-base-4b qwen-edit-2511
    uv run --extra local python scripts/spike_picture_models.py dryrun qwen-edit-2511   # CPU only
    uv run --extra local python scripts/spike_picture_models.py run klein-4b [--seeds 7,101,2026]
    uv run --extra local python scripts/spike_picture_models.py check klein-4b          # the checker
    uv run --extra local python scripts/spike_picture_models.py sheet                   # index.html

(`qwen-edit-2511` also needs the `gguf` package: `uv pip install gguf`, then run with
`uv run --no-sync ...` so the extra package stays; it is not in the lock file.)

Candidates (`CANDIDATES`): FLUX.2 klein 4B is the baseline and runs through the app's own
`images.local.LocalEngine` unchanged, from the app's models folder (read only). Every other
download goes to `~/.cache/bookcreator-t8/models/` at a pinned revision, without any Hugging
Face token (`token=False`); gated repos are listed but never downloaded.

The test set (`BOOKS`): four small fixed books, each made the app's way. For every seed (a "full
run"), a throwaway book is created per test book in a temp folder; the queue makes each
character's design and its three views with the candidate (the app's `services.characters`,
the queue and `images.prompts`, with the candidate behind `ctx.image_factory`), the latest of each
is chosen and approved, and then every scene of the book is made from the app's scene requests
(`services.illustrations._build_requests`) at that seed. Designs and views take a seed derived
from the run's seed, so every candidate gets the same seeds. The first seed also makes every scene
at the Fast and Best presets (the references stay the Balanced ones).

Measured per picture: seconds, peak allocated/reserved GPU memory (torch) and the card's peak
used memory (`nvidia-smi`, sampled 4 times a second), the process's peak RAM (VmHWM), and any
out-of-memory error (recorded, the run goes on). The picture checker (`images.checker`, the app's
engine in `~/.cache/bookcreator-t6`) runs afterwards in its own command, never while a picture
model is loaded. Results: `<out>/<candidate>/results.jsonl`, `checks.jsonl`, the PNGs; `sheet`
writes `<out>/index.html`.

GPU etiquette: `run` and `check` wait while another program holds more than 1 GiB of the card,
checking every 5 minutes, for 2 hours at most; they never stop another program.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import hashlib
import html
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")  # never send a token, even if one exists
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

T8 = Path("~/.cache/bookcreator-t8/models").expanduser()
CHECKER_CACHE = Path("~/.cache/bookcreator-t6").expanduser()
DEFAULT_OUT = Path("/tmp/claude-1000/s/169074202270/scratchpad/picture-spike")
SEEDS = (7, 101, 2026)
PRESETS = ("fast", "balanced", "best")
GPU_BUSY_MIB = 1024
GPU_WAIT_STEP = 300.0
GPU_WAIT_MAX = float(os.environ.get("SPIKE_GPU_WAIT_MAX", "7200"))  # seconds, 2 hours at most

# ------------------------------------------------------------------ the candidates

NF4 = "nf4 (bitsandbytes) transformer + text encoder, model CPU offload"

CANDIDATES: dict[str, dict[str, Any]] = {
    "klein-4b": {
        "name": "FLUX.2 klein 4B (baseline)",
        "repo": "black-forest-labs/FLUX.2-klein-4B",
        "revision": "e7b7dc27f91deacad38e78976d1f2b499d76a294",
        "family": "klein",
        "licence": "Apache-2.0",
        "licence_link": "https://huggingface.co/black-forest-labs/FLUX.2-klein-4B",
        "gated": False,
        "quantization": NF4,
        "lora_base": "flux2-klein-4b",
        "max_refs": 6,
        # the app's QUALITY_PRESETS, unchanged
        "presets": {
            "fast": {"steps": 4, "size": 768, "ref_size": 384, "guidance": 1.0},
            "balanced": {"steps": 4, "size": 1024, "ref_size": 512, "guidance": 1.0},
            "best": {"steps": 4, "size": 1280, "ref_size": 512, "guidance": 1.0},
        },
        "downloads": [],  # the app's own models folder, read only
    },
    "klein-base-4b": {
        "name": "FLUX.2 klein base 4B",
        "repo": "black-forest-labs/FLUX.2-klein-base-4B",
        "revision": "a3b4f4849157f664bdbc776fd7453c2783562f4d",
        "family": "klein-base",
        "licence": "Apache-2.0",
        "licence_link": "https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B",
        "gated": False,
        "quantization": NF4,
        "lora_base": "flux2-klein-base-4b",
        "max_refs": 6,
        # undistilled: real CFG (two passes a step); the card says 50 steps, guidance 4.0
        "presets": {
            "fast": {"steps": 20, "size": 1024, "ref_size": 512, "guidance": 4.0},
            "balanced": {"steps": 28, "size": 1024, "ref_size": 512, "guidance": 4.0},
            "best": {"steps": 50, "size": 1024, "ref_size": 512, "guidance": 4.0},
        },
        "downloads": [
            {
                "repo": "black-forest-labs/FLUX.2-klein-base-4B",
                "revision": "a3b4f4849157f664bdbc776fd7453c2783562f4d",
                # the diffusers folders; not the 7.75 GB single-file checkpoint
                "allow": ["model_index.json", "scheduler/*", "text_encoder/*", "tokenizer/*",
                          "transformer/*", "vae/*"],
            }
        ],
    },
    "qwen-edit-2511": {
        "name": "Qwen-Image-Edit-2511 (GGUF Q4_K_M + Lightning 4-step)",
        "repo": "Qwen/Qwen-Image-Edit-2511",
        "revision": "6f3ccc0b56e431dc6a0c2b2039706d7d26f22cb9",
        "family": "qwen-edit",
        "licence": "Apache-2.0",
        "licence_link": "https://huggingface.co/Qwen/Qwen-Image-Edit-2511",
        "gated": False,
        "quantization": "GGUF Q4_K_M transformer (group offload, block level) + nf4 text encoder",
        "lora_base": "qwen-image-edit-2511",
        "max_refs": 6,  # the app's limit; the model card shows 1-3 input images
        "gguf": {
            "repo": "unsloth/Qwen-Image-Edit-2511-GGUF",
            "revision": "52838251db242ddd8e8d0118de36c71006d7c397",
            "file": "qwen-image-edit-2511-Q4_K_M.gguf",
        },
        "lightning": {
            "repo": "lightx2v/Qwen-Image-Edit-2511-Lightning",
            "revision": "107d238d68b8387e32843d0b4a2e24ceb0d3ad86",
            "file": "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        },
        "presets": {
            "fast": {"steps": 4, "size": 768, "ref_size": 768, "guidance": 1.0},
            "balanced": {"steps": 4, "size": 1024, "ref_size": 1024, "guidance": 1.0},
            "best": {"steps": 4, "size": 1328, "ref_size": 1024, "guidance": 1.0},
        },
        "downloads": [
            {
                "repo": "Qwen/Qwen-Image-Edit-2511",
                "revision": "6f3ccc0b56e431dc6a0c2b2039706d7d26f22cb9",
                # everything but the 41 GB bf16 transformer weights (the GGUF replaces them)
                "allow": ["model_index.json", "processor/*", "scheduler/*", "text_encoder/*",
                          "tokenizer/*", "transformer/config.json", "vae/*"],
            },
            {
                "repo": "unsloth/Qwen-Image-Edit-2511-GGUF",
                "revision": "52838251db242ddd8e8d0118de36c71006d7c397",
                "allow": ["qwen-image-edit-2511-Q4_K_M.gguf"],
            },
            {
                "repo": "lightx2v/Qwen-Image-Edit-2511-Lightning",
                "revision": "107d238d68b8387e32843d0b4a2e24ceb0d3ad86",
                "allow": ["Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"],
            },
        ],
    },
}

# Dropped by the author (2026-12-08): the Qwen Research License allows research or evaluation only.
# Its download was deleted; the entry and its builder (`_build_qwen21`) stay for the record.
DROPPED = {
    "qwen21-turbo": {
        "name": "Qwen-Image 2.1 Turbo",
        "repo": "Qwen/Qwen-Image-2.1-Turbo",
        "revision": "fc13ba1986fcb905854dc8de2f52eee395f49b5b",
        "family": "qwen21",
        "licence": "Qwen Research License (non-commercial: research or evaluation)",
        "licence_link": "https://huggingface.co/Qwen/Qwen-Image-2.1-Turbo/blob/main/LICENSE",
        "gated": False,
        "quantization": NF4,
        "lora_base": "qwen-image-2.1",
        "max_refs": 6,  # the model takes up to 10; the app's cast limit stays
        # 8 steps from the checkpoint's own sigmas, no CFG; references are resized to ref_size²
        "presets": {
            "fast": {"steps": 8, "size": 768, "ref_size": 512, "guidance": 1.0},
            "balanced": {"steps": 8, "size": 1024, "ref_size": 768, "guidance": 1.0},
            "best": {"steps": 8, "size": 1280, "ref_size": 1024, "guidance": 1.0},
        },
        "downloads": [
            {
                "repo": "Qwen/Qwen-Image-2.1-Turbo",
                "revision": "fc13ba1986fcb905854dc8de2f52eee395f49b5b",
                "allow": ["model_index.json", "processor/*", "scheduler/*", "text_encoder/*",
                          "transformer/*", "vae/*", "LICENSE"],
            }
        ],
    },
}

# Checked on Hugging Face and in diffusers, not run (see the notes for why).
NOT_RUN = {
    "black-forest-labs/FLUX.2-klein-9B": "gated (accept the licence and sign in); FLUX Non-Commercial",
    "black-forest-labs/flux-3-image-klein": "gated (accept the licence and sign in); FLUX Kommunity licence; "
    "no FLUX 3 pipeline in diffusers 0.43.0",
    "black-forest-labs/flux-3-image-klein-base": "gated; as above",
    "HiDream-ai/HiDream-O1-Image": "no diffusers pipeline (own transformers code; diffusers PR #13749 open)",
    "Qwen/Qwen-Image-2.1": "the undistilled 40-step model of the same family as qwen21-turbo",
    "Qwen/Qwen-Image-2.1-Turbo": "dropped: licence (author, 2026-12-08); research or evaluation only",
}


# ------------------------------------------------------------------ the test books

BOOKS: dict[str, dict[str, Any]] = {
    "boys": {
        "title": "Two boys",
        "format": "square-picture-book",
        "style": "anime-film",
        "characters": [
            {"name": "Ben", "kind": "human",
             "description": "A small boy with a blond bowl cut and brown eyes, wearing a blue striped shirt.",
             "looks": "a small boy of about six with a blond bowl cut and brown eyes",
             "outfits": {"everyday": "a blue and white striped shirt, grey shorts and red sneakers"}},
            {"name": "Leo", "kind": "human",
             "description": "A smaller boy with dark curly hair, wearing a green sweater.",
             "looks": "a smaller boy of about five with dark curly hair and dark brown eyes",
             "outfits": {"everyday": "a green knitted sweater, khaki trousers and brown boots"}},
        ],
        "scenes": [
            {"id": "boys-closeup", "cast": ["ben", "leo"],
             "description": "A close-up of the two boys sitting at a kitchen table, grinning at each "
                            "other over two mugs of hot chocolate."},
            {"id": "boys-stream", "cast": ["ben", "leo"],
             "description": "The two boys balance on stepping stones across a shallow forest stream, "
                            "arms out, on a sunny afternoon."},
        ],
    },
    "dog": {
        "title": "A woman and her dog",
        "format": "square-picture-book",
        "style": "storybook",
        "characters": [
            {"name": "Anna", "kind": "human",
             "description": "A woman in her thirties with short auburn hair and round glasses, wearing "
                            "a mustard raincoat and blue jeans.",
             "looks": "a woman in her thirties with short auburn hair and round glasses",
             "outfits": {"everyday": "a mustard yellow raincoat, blue jeans and green rubber boots"}},
            {"name": "Ruby", "kind": "animal", "animal_body": "real",
             "description": "A golden retriever dog with a red collar.",
             "looks": "a golden retriever dog with a fluffy golden coat and a red collar"},
        ],
        "scenes": [
            {"id": "dog-park", "cast": ["anna", "ruby"],
             "description": "Anna walks along a park path in autumn with Ruby trotting beside her "
                            "on a lead, leaves falling around them."},
            {"id": "dog-porch", "cast": ["anna", "ruby"],
             "description": "Anna sits on the steps of a wooden porch reading a book while Ruby lies "
                            "at her feet, chin on her paws."},
        ],
    },
    "comic": {
        "title": "Comic kitchen",
        "format": "a4-comic",
        "style": "ink-comic",
        "characters": [
            {"name": "Max", "kind": "human",
             "description": "A tall man with a black beard and a white chef's apron over a grey t-shirt.",
             "looks": "a tall man with short black hair and a full black beard",
             "outfits": {"everyday": "a white chef's apron over a grey t-shirt and dark jeans"}},
            {"name": "Zoe", "kind": "human",
             "description": "A girl of about ten with two puffy black pigtails, wearing purple overalls.",
             "looks": "a girl of about ten with dark brown skin and two puffy black pigtails",
             "outfits": {"everyday": "purple overalls over a yellow t-shirt and white sneakers"}},
            {"name": "Pip", "kind": "animal", "animal_body": "real",
             "description": "A small orange tabby cat.",
             "looks": "a small orange tabby cat with white paws and green eyes"},
        ],
        "scenes": [
            {"id": "comic-kitchen", "cast": ["max", "zoe", "pip"],
             "description": "In a messy kitchen, Max holds a burnt cake up in dismay while Zoe laughs "
                            "and Pip the cat sniffs a spilled bowl of flour on the counter."},
        ],
    },
    "watercolour": {
        "title": "Watercolour garden",
        "format": "square-picture-book",
        "style": "watercolor",
        "characters": [
            {"name": "Mia", "kind": "human",
             "description": "A small girl with two red braids and freckles, wearing a yellow raincoat.",
             "looks": "a small girl of about six with two red braids and freckles",
             "outfits": {"everyday": "a yellow raincoat, a blue dress and red rubber boots"}},
        ],
        "scenes": [
            {"id": "watercolour-garden", "cast": ["mia"],
             "description": "Mia kneels in a vegetable garden after the rain, lifting a big leaf to "
                            "find a snail, with puddles reflecting the sky."},
        ],
    },
}


# ------------------------------------------------------------------ the GPU


def gpu_used_mib() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def gpu_processes() -> list[tuple[int, str, int]]:
    """(pid, process name, MiB) of the compute processes on the card."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        try:
            rows.append((int(parts[0]), parts[1], int(parts[-1])))
        except (ValueError, IndexError):
            pass
    return rows


def others_mib() -> int:
    """GPU memory held by compute processes other than this one."""
    me = os.getpid()
    return sum(mib for pid, _, mib in gpu_processes() if pid != me)


def wait_for_free_gpu(log_file: Path) -> list[str]:
    """Wait (5 minutes at a time, 2 hours at most) while another program holds over 1 GiB."""
    notes: list[str] = []
    waited = 0.0
    while True:
        others = others_mib()
        used = gpu_used_mib() or 0
        if others <= GPU_BUSY_MIB and used <= GPU_BUSY_MIB + 512:
            if waited:
                notes.append(f"{time.strftime('%F %H:%M')} GPU free after waiting {waited / 60:.0f} min")
            _append(log_file, {"event": "gpu free", "waited_min": round(waited / 60), "notes": notes})
            return notes
        note = f"{time.strftime('%F %H:%M')} GPU holds {used} MiB ({gpu_processes()}); waiting"
        print(note, flush=True)
        notes.append(note)
        _append(log_file, {"event": "gpu busy", "note": note})
        if waited >= GPU_WAIT_MAX:
            _append(log_file, {"event": "gave up", "waited_min": round(waited / 60)})
            raise SystemExit("The GPU stayed busy for 2 hours; giving up (nothing was stopped).")
        time.sleep(GPU_WAIT_STEP)
        waited += GPU_WAIT_STEP


class Sampler(threading.Thread):
    """The card's peak used memory (nvidia-smi) and this process's RSS, 4 times a second."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.vram_peak = 0
        self.rss_peak = 0
        self._halt = threading.Event()

    def reset(self) -> None:
        self.vram_peak = 0
        self.rss_peak = 0

    def run(self) -> None:
        while not self._halt.is_set():
            used = gpu_used_mib()
            if used is not None:
                self.vram_peak = max(self.vram_peak, used)
            self.rss_peak = max(self.rss_peak, rss_mib())
            self._halt.wait(0.25)

    def stop(self) -> None:
        self._halt.set()
        self.join(5)


def rss_mib(field: str = "VmRSS") -> int:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith(field + ":"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 0


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def _rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ------------------------------------------------------------------ facts and downloads


def facts(args: argparse.Namespace) -> None:
    """Repo, revision, gated flag, licence and file sizes of every candidate repo (no token)."""
    from huggingface_hub import HfApi

    api = HfApi(token=False)
    repos: dict[str, str | None] = {}
    for cand in CANDIDATES.values():
        repos[cand["repo"]] = cand["revision"]
        for d in cand["downloads"]:
            repos[d["repo"]] = d["revision"]
    for repo in NOT_RUN:
        repos.setdefault(repo, None)
    out: dict[str, Any] = {}
    for repo, revision in repos.items():
        try:
            info = api.model_info(repo, revision=revision, files_metadata=True)
        except Exception as exc:  # noqa: BLE001 - recorded
            out[repo] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            continue
        card = info.card_data.to_dict() if info.card_data else {}
        files = {s.rfilename: s.size for s in info.siblings or []}
        out[repo] = {
            "sha": info.sha,
            "gated": info.gated,
            "licence": card.get("license_name") or card.get("license"),
            "licence_link": card.get("license_link"),
            "library": info.library_name,
            "pipeline_tag": info.pipeline_tag,
            "total_bytes": sum(v or 0 for v in files.values()),
            "files": files,
        }
        print(f"{repo}: {out[repo]['sha']} gated={out[repo]['gated']} licence={out[repo]['licence']} "
              f"{out[repo]['total_bytes'] / 1e9:.1f} GB", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "facts.json").write_text(json.dumps(out, indent=1), encoding="utf-8")


def download(args: argparse.Namespace) -> None:
    """Download the candidates' files into T8 at their pinned revisions (resumable, no token)."""
    from huggingface_hub import snapshot_download

    for name in args.candidates:
        for d in CANDIDATES[name]["downloads"]:
            started = time.monotonic()
            print(f"{name}: {d['repo']}@{d['revision'][:12]} {d['allow']}", flush=True)
            path = snapshot_download(
                d["repo"], revision=d["revision"], cache_dir=str(T8), allow_patterns=d["allow"],
                token=False, max_workers=4,
            )
            size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
            print(f"  done in {time.monotonic() - started:.0f} s: {size / 1e9:.2f} GB at {path}", flush=True)


def snapshot(repo: str, revision: str) -> Path:
    return T8 / f"models--{repo.replace('/', '--')}" / "snapshots" / revision


def file_list(name: str) -> dict[str, int]:
    """The candidate's downloaded files (repo-relative paths per download) and their sizes."""
    cand = CANDIDATES[name]
    if cand["family"] == "klein":
        from bookcreator.images.local import MODEL_FILES

        return dict(MODEL_FILES)
    files: dict[str, int] = {}
    for d in cand["downloads"]:
        root = snapshot(d["repo"], d["revision"])
        for f in sorted(root.rglob("*")):
            if f.is_file():
                rel = f.relative_to(root).as_posix()
                key = rel if d["repo"] == cand["repo"] else f"{d['repo']}:{rel}"
                files[key] = f.stat().st_size
    return files


# ------------------------------------------------------------------ CPU dry run


def dryrun(args: argparse.Namespace) -> None:
    """Without the GPU: every component's config builds its diffusers/transformers class on the
    meta device and the downloaded weights have exactly the keys that class expects (for the GGUF,
    the file is read and its tensor count and types reported)."""
    import torch
    from accelerate import init_empty_weights
    from safetensors import safe_open

    name = args.candidate
    cand = CANDIDATES[name]
    root = (Path(_app_models_dir()) / f"models--{cand['repo'].replace('/', '--')}" / "snapshots"
            / cand["revision"]) if cand["family"] == "klein" else snapshot(cand["repo"], cand["revision"])
    report: dict[str, Any] = {"candidate": name, "root": str(root), "components": {}}
    index = json.loads((root / "model_index.json").read_text())
    report["pipeline"] = index["_class_name"]
    import diffusers
    import transformers

    report["pipeline_in_diffusers"] = hasattr(diffusers, index["_class_name"])
    for comp, spec in index.items():
        if (not isinstance(spec, list) or len(spec) != 2 or not all(isinstance(x, str) for x in spec)
                or comp in ("scheduler", "tokenizer", "processor")):
            continue
        lib, cls_name = spec
        cls = getattr(diffusers if lib == "diffusers" else transformers, cls_name, None)
        entry: dict[str, Any] = {"class": f"{lib}.{cls_name}", "class_found": cls is not None}
        report["components"][comp] = entry
        if cls is None:
            continue
        folder = root / comp
        weights = sorted(folder.glob("*.safetensors"))
        if not weights:
            entry["weights"] = "none downloaded (replaced by a GGUF file)" if comp == "transformer" else "missing"
            continue
        keys: set[str] = set()
        dtypes: set[str] = set()
        for w in weights:
            with safe_open(str(w), "pt") as f:
                for k in f.keys():  # noqa: SIM118 - safe_open is not a dict
                    keys.add(k)
                    dtypes.add(str(f.get_slice(k).get_dtype()))
        with init_empty_weights():
            if lib == "diffusers":
                model = cls.from_config(cls.load_config(str(folder)))
            else:
                config = transformers.AutoConfig.from_pretrained(str(folder))
                model = cls._from_config(config, dtype=torch.bfloat16)
        expected = set(model.state_dict().keys())
        if lib == "transformers":  # checkpoint key names may be the older layout
            mapped = set(keys)
            missing = expected - mapped
            entry["note"] = "transformers renames old checkpoint keys on load; counts only"
        else:
            missing = expected - keys
        entry.update(
            params_b=round(sum(p.numel() for p in model.parameters()) / 1e9, 2),
            weight_files=len(weights),
            weight_bytes=sum(w.stat().st_size for w in weights),
            weight_keys=len(keys),
            model_keys=len(expected),
            missing_keys=len(missing),
            unexpected_keys=len(keys - expected) if lib == "diffusers" else None,
            dtypes=sorted(dtypes),
        )
        del model
    if cand.get("gguf"):
        g = cand["gguf"]
        path = snapshot(g["repo"], g["revision"]) / g["file"]
        entry = {"file": str(path), "bytes": path.stat().st_size if path.exists() else None}
        try:
            import gguf  # noqa: F401
            from gguf import GGUFReader

            reader = GGUFReader(str(path))
            types: dict[str, int] = {}
            for t in reader.tensors:
                types[t.tensor_type.name] = types.get(t.tensor_type.name, 0) + 1
            entry.update(tensors=len(reader.tensors), types=types)
        except ImportError:
            entry["error"] = "the gguf package is not installed"
        if args.load_gguf and "error" not in entry:
            # load it the way the GPU run does, on the CPU, and put the Lightning LoRA on it
            from diffusers import (
                GGUFQuantizationConfig,
                QwenImageEditPlusPipeline,
                QwenImageTransformer2DModel,
            )

            started = time.monotonic()
            transformer = QwenImageTransformer2DModel.from_single_file(
                str(path), quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
                torch_dtype=torch.bfloat16, config=str(root), subfolder="transformer",
            )
            entry["load_seconds"] = round(time.monotonic() - started, 1)
            entry["rss_after_load_mib"] = rss_mib()
            entry["param_types"] = sorted({type(p).__name__ for p in transformer.parameters()})
            lightning = cand["lightning"]
            try:
                state = QwenImageEditPlusPipeline.lora_state_dict(
                    str(snapshot(lightning["repo"], lightning["revision"])), weight_name=lightning["file"]
                )
                state = state[0] if isinstance(state, tuple) else state
                transformer.load_lora_adapter(state, adapter_name="lightning", prefix="transformer")
                entry["lora"] = f"loaded ({len(state)} tensors)"
            except Exception as exc:  # noqa: BLE001 - recorded
                entry["lora"] = f"failed: {type(exc).__name__}: {exc}"[:500]
            entry["rss_hwm_mib"] = rss_mib("VmHWM")
            del transformer
        report["components"]["transformer (gguf)"] = entry
    print(json.dumps(report, indent=1))
    out = args.out / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "dryrun.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ the engines


def _app_models_dir() -> Path:
    from bookcreator.images.local import default_models_dir

    return default_models_dir()


def _nf4(torch: Any) -> dict[str, Any]:
    return {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": torch.bfloat16}


def _qwen_edit_embeds(pipe: Any, prompt: str, conditions: list) -> tuple[Any, Any]:
    """diffusers' `QwenImageEditPlusPipeline._get_qwen_prompt_embeds`, but through the text
    encoder's base model: the full model also computes the vocabulary logits for every token
    (1 GiB more for a prompt with six pictures), which ran out of memory on 8 GB. The last hidden
    state is the same either way."""
    import torch

    picture = "Picture {}: <|vision_start|><|image_pad|><|vision_end|>"
    text = pipe.prompt_template_encode.format(
        "".join(picture.format(i + 1) for i in range(len(conditions))) + prompt
    )
    inputs = pipe.processor(text=[text], images=conditions, padding=True, return_tensors="pt").to("cuda")
    with torch.no_grad():
        out = pipe.text_encoder.model(
            input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
            pixel_values=inputs.get("pixel_values"), image_grid_thw=inputs.get("image_grid_thw"),
            output_hidden_states=True,
        )
    hidden = out.hidden_states[-1][0][inputs["attention_mask"][0].bool()][pipe.prompt_template_encode_start_idx:]
    embeds = hidden.unsqueeze(0).to(dtype=pipe.text_encoder.dtype, device="cuda")
    return embeds, torch.ones(embeds.shape[:2], dtype=torch.long, device="cuda")


def _image_only_processor(base: Any, path: Path) -> Any:
    """The Qwen-VL processor without its video processor, which needs torchvision (not in the
    `local` extra, and no build of it exists for torch 2.15). Pictures only, so it is not used."""

    class ImageOnly(base):  # type: ignore[misc, valid-type]
        def __init__(self, image_processor: Any = None, tokenizer: Any = None, chat_template: Any = None,
                     **kwargs: Any) -> None:
            super().__init__(image_processor, tokenizer, None, chat_template=chat_template, **kwargs)

    return ImageOnly.from_pretrained(str(path))


def _is_oom(exc: BaseException) -> bool:
    return type(exc).__name__ == "OutOfMemoryError" or "out of memory" in str(exc).lower()


class Engine:
    """One candidate in this process. `generate(request) -> (png bytes, metadata)`; the quality
    preset is the request's `options["local"]["quality"]` (the book's setting)."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.cand = CANDIDATES.get(name) or DROPPED[name]
        self.pipe: Any = None
        self.load_seconds: float | None = None
        self._klein: Any = None
        self.fake = False

    # -- loading

    def load(self) -> None:
        started = time.monotonic()
        if self.fake:
            self.load_seconds = 0.0
            return
        family = self.cand["family"]
        if family == "klein":
            from bookcreator.images.local import LocalEngine

            self._klein = LocalEngine(models_dir=_app_models_dir())
            self._klein._pipeline()
        elif family == "klein-base":
            self.pipe = self._build_klein_base()
        elif family == "qwen21":
            self.pipe = self._build_qwen21()
        elif family == "qwen-edit":
            self.pipe = self._build_qwen_edit()
        self.load_seconds = round(time.monotonic() - started, 1)

    def _files(self, repo: str, revision: str) -> dict[str, Any]:
        return {"cache_dir": str(T8), "revision": revision, "local_files_only": True}

    def _build_klein_base(self) -> Any:
        import torch
        from diffusers import (
            BitsAndBytesConfig,
            Flux2KleinPipeline,
            Flux2Transformer2DModel,
        )
        from transformers import AutoModelForCausalLM
        from transformers import BitsAndBytesConfig as TBnb

        repo, rev = self.cand["repo"], self.cand["revision"]
        files = self._files(repo, rev)
        transformer = Flux2Transformer2DModel.from_pretrained(
            repo, subfolder="transformer", quantization_config=BitsAndBytesConfig(**_nf4(torch)),
            torch_dtype=torch.bfloat16, **files,
        )
        text_encoder = AutoModelForCausalLM.from_pretrained(
            repo, subfolder="text_encoder", quantization_config=TBnb(**_nf4(torch)),
            dtype=torch.bfloat16, **files,
        )
        pipe = Flux2KleinPipeline.from_pretrained(
            repo, transformer=transformer, text_encoder=text_encoder, torch_dtype=torch.bfloat16, **files
        )
        pipe.enable_model_cpu_offload()
        pipe.vae.enable_tiling()
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def _build_qwen21(self) -> Any:
        import torch
        from diffusers import (
            BitsAndBytesConfig,
            QwenImage21Pipeline,
            QwenImage21Transformer2DModel,
        )
        from transformers import BitsAndBytesConfig as TBnb
        from transformers import Qwen3VLForConditionalGeneration

        repo, rev = self.cand["repo"], self.cand["revision"]
        files = self._files(repo, rev)
        transformer = QwenImage21Transformer2DModel.from_pretrained(
            repo, subfolder="transformer", quantization_config=BitsAndBytesConfig(**_nf4(torch)),
            torch_dtype=torch.bfloat16, **files,
        )
        text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
            repo, subfolder="text_encoder",
            quantization_config=TBnb(**_nf4(torch), llm_int8_skip_modules=["visual"]),
            dtype=torch.bfloat16, **files,
        )
        from transformers import Qwen3VLProcessor

        processor = _image_only_processor(Qwen3VLProcessor, snapshot(repo, rev) / "processor")
        pipe = QwenImage21Pipeline.from_pretrained(
            repo, transformer=transformer, text_encoder=text_encoder, processor=processor,
            torch_dtype=torch.bfloat16, **files,
        )
        pipe.enable_model_cpu_offload()
        if hasattr(pipe.vae, "enable_tiling"):
            pipe.vae.enable_tiling()
        pipe.set_progress_bar_config(disable=True)
        return pipe

    def _build_qwen_edit(self) -> Any:
        """The 20B transformer does not fit on 8 GB even in 4 bits, so it is streamed block by
        block (diffusers group offload); the nf4 text encoder visits the card only to encode the
        prompt; the VAE stays on the card."""
        import torch
        from diffusers import (
            GGUFQuantizationConfig,
            QwenImageEditPlusPipeline,
            QwenImageTransformer2DModel,
        )
        from transformers import BitsAndBytesConfig as TBnb
        from transformers import Qwen2_5_VLForConditionalGeneration

        repo, rev = self.cand["repo"], self.cand["revision"]
        files = self._files(repo, rev)
        g, lightning = self.cand["gguf"], self.cand["lightning"]
        gguf_path = snapshot(g["repo"], g["revision"]) / g["file"]
        transformer = QwenImageTransformer2DModel.from_single_file(
            str(gguf_path),
            quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
            torch_dtype=torch.bfloat16,
            config=str(snapshot(repo, rev)),
            subfolder="transformer",
        )
        text_encoder = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            repo, subfolder="text_encoder",
            quantization_config=TBnb(**_nf4(torch), llm_int8_skip_modules=["visual"]),
            dtype=torch.bfloat16, **files,
        )
        text_encoder.to("cpu")  # quantized on the card while loading; it comes back only to encode
        torch.cuda.empty_cache()
        from transformers import Qwen2VLProcessor

        processor = _image_only_processor(Qwen2VLProcessor, snapshot(repo, rev) / "processor")
        pipe = QwenImageEditPlusPipeline.from_pretrained(
            repo, transformer=transformer, text_encoder=text_encoder, processor=processor,
            torch_dtype=torch.bfloat16, **files,
        )
        pipe.load_lora_weights(
            str(snapshot(lightning["repo"], lightning["revision"])), weight_name=lightning["file"],
            adapter_name="lightning",
        )
        pipe.transformer.enable_group_offload(
            onload_device=torch.device("cuda"), offload_device=torch.device("cpu"),
            offload_type="block_level", num_blocks_per_group=1, use_stream=True,
            low_cpu_mem_usage=True,
        )
        pipe.vae.to("cuda")  # small (0.25 GB); the pipeline finds its device from the group offload
        pipe.set_progress_bar_config(disable=True)
        return pipe

    # -- one picture

    def preset(self, quality: str) -> dict[str, Any]:
        return self.cand["presets"].get(quality, self.cand["presets"]["balanced"])

    def generate(self, request: Any) -> tuple[bytes, dict[str, Any]]:
        if self.fake:  # `run --fake`: the flow without a model (a grey picture at the preset's size)
            from PIL import Image

            from bookcreator.images.prompts import aspect_size

            quality = str((request.options.get("local") or {}).get("quality") or "balanced")
            p = self.preset(quality)
            width, height = aspect_size(request.width / request.height, p["size"])
            buffer = io.BytesIO()
            Image.new("RGB", (width, height), (128, 128, 128)).save(buffer, "PNG")
            return buffer.getvalue(), {"model": "fake", "settings": {"quality": quality, **p},
                                       "usage": {"seconds": 0.0}}
        import torch

        quality = str((request.options.get("local") or {}).get("quality") or "balanced")
        torch.cuda.reset_peak_memory_stats()
        if self.cand["family"] == "klein":
            with tempfile.TemporaryDirectory() as tmp:
                staging = Path(tmp) / "out.png"
                meta = self._klein.generate(request.to_dict(), staging)
                png = staging.read_bytes()
            meta["usage"]["peak_vram_gib"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
            return png, meta

        from bookcreator.images.local import LocalEngine, load_reference
        from bookcreator.images.prompts import aspect_size

        p = self.preset(quality)
        width, height = aspect_size(request.width / request.height, p["size"])
        prompt = LocalEngine._prompt(request, {})  # the style's "avoid" goes into the prompt
        refs = [load_reference(r.path, p["ref_size"]) for r in request.references]
        generator = torch.Generator("cpu").manual_seed(int(request.seed))
        started = time.monotonic()
        family = self.cand["family"]
        if family == "klein-base":
            kwargs = {
                "prompt": prompt, "width": width, "height": height,
                "num_inference_steps": p["steps"], "guidance_scale": p["guidance"], "generator": generator,
                "max_sequence_length": LocalEngine._sequence_length(self.pipe, prompt),
            }
            if refs:
                kwargs["image"] = refs
            image = self.pipe(**kwargs).images[0]
        elif family == "qwen21":
            kwargs = {
                "prompt": prompt, "width": width, "height": height, "generator": generator,
                "output_resolution": p["ref_size"], "use_kv_cache": True,
            }
            if refs:
                kwargs["image"] = refs
            image = self.pipe(**kwargs).images[0]
        elif family == "qwen-edit":
            image = self._qwen_edit(prompt, refs, width, height, p, generator)
        else:
            raise ValueError(family)
        seconds = time.monotonic() - started
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        meta = {
            "model": f"{self.cand['repo']}@{self.cand['revision'][:12]}",
            "seed": request.seed,
            "settings": {"engine": self.name, "quality": quality, **p, "width": width, "height": height,
                         "references": len(refs)},
            "usage": {
                "seconds": round(seconds, 1),
                "peak_vram_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
            },
        }
        return buffer.getvalue(), meta

    def _qwen_edit(self, prompt: str, refs: list, width: int, height: int, p: dict, generator: Any) -> Any:
        """Encode the prompt with the text encoder on the card, send it back, then denoise.
        An edit model needs an input image: a design (no references) edits a plain grey canvas,
        as the first engine spike did."""
        import torch
        from diffusers.pipelines.qwenimage import pipeline_qwenimage_edit_plus as module
        from diffusers.pipelines.qwenimage.pipeline_qwenimage_edit_plus import (
            CONDITION_IMAGE_SIZE,
            calculate_dimensions,
        )
        from PIL import Image

        pipe = self.pipe
        module.VAE_IMAGE_SIZE = p["ref_size"] * p["ref_size"]  # the references' latent size (1024² by default)
        images = refs or [Image.new("RGB", (width, height), (200, 200, 200))]
        conditions = []
        for img in images:
            w, h = calculate_dimensions(CONDITION_IMAGE_SIZE, img.width / img.height)
            conditions.append(pipe.image_processor.resize(img, h, w))
        pipe.text_encoder.to("cuda")
        try:
            embeds, mask = _qwen_edit_embeds(pipe, prompt, conditions)
        finally:
            pipe.text_encoder.to("cpu")
            torch.cuda.empty_cache()
        return pipe(
            image=images, prompt_embeds=embeds, prompt_embeds_mask=mask, true_cfg_scale=p["guidance"],
            width=width, height=height, num_inference_steps=p["steps"], generator=generator,
        ).images[0]

    def release(self) -> None:
        self.pipe = None
        if self.fake:
            return
        if self._klein is not None:
            self._klein.release()
        self._klein = None
        gc.collect()
        try:
            import torch

            torch.cuda.empty_cache()
        except ImportError:
            pass


class Provider:
    """The candidate as the app's queue sees it: an image provider with the local engine's
    capabilities. Designs and views (seed None) get a seed derived from the run's seed and what
    they are, so every candidate draws the same seeds. Every picture is logged."""

    serial = True
    local_gpu = False  # the spike holds the card itself; the queue must not hand it to the engine

    def __init__(self, engine: Engine, sampler: Sampler, log: Path, out: Path) -> None:
        from bookcreator.images.local import local_capabilities

        self.engine = engine
        self.sampler = sampler
        self.log = log
        self.out = out
        self.run_seed = 0
        self.context: dict[str, Any] = {}
        ref_size = engine.preset("balanced")["ref_size"] if engine.cand["family"] == "klein" else 512
        self.capabilities = local_capabilities("", ref_size)
        self.capabilities.max_references = max(self.capabilities.max_references, engine.cand["max_refs"])

    def derived_seed(self, request: Any) -> int:
        what = f"{request.operation}/{request.options.get('character_id')}/{request.options.get('role')}"
        return (self.run_seed * 1000 + int(hashlib.sha256(what.encode()).hexdigest()[:6], 16)) % 2**31

    def generate(self, request: Any) -> Any:
        from bookcreator.images.base import GenerationError, ImageResult

        if request.seed is None:
            request.seed = self.derived_seed(request)
        self.sampler.reset()
        row: dict[str, Any] = {
            **self.context,
            "operation": request.operation,
            "target": request.options.get("illustration_id")
            or f"{request.options.get('character_id')}/{request.options.get('role') or 'design'}",
            "quality": (request.options.get("local") or {}).get("quality"),
            "seed": request.seed,
            "references": len(request.references),
        }
        started = time.monotonic()
        try:
            png, meta = self.engine.generate(request)
        except Exception as exc:  # noqa: BLE001 - recorded, OOM or not
            row.update(ok=False, oom=_is_oom(exc), error=f"{type(exc).__name__}: {exc}"[:500],
                       seconds=round(time.monotonic() - started, 1), vram_peak_mib=self.sampler.vram_peak,
                       rss_peak_mib=self.sampler.rss_peak)
            _append(self.log, row)
            print(f"  FAILED {row['target']}: {row['error'][:200]}", flush=True)
            gc.collect()
            try:
                import torch

                torch.cuda.empty_cache()
            except ImportError:
                pass
            raise GenerationError(row["error"], "invalid") from None
        name = f"{row.get('book')}-s{row.get('run_seed')}-{row['target'].replace('/', '-')}-{row['quality']}.png"
        (self.out / name).write_bytes(png)
        row.update(ok=True, oom=False, file=name, wall_seconds=round(time.monotonic() - started, 1),
                   seconds=meta["usage"].get("seconds"), peak_vram_gib=meta["usage"].get("peak_vram_gib"),
                   vram_peak_mib=self.sampler.vram_peak, rss_peak_mib=self.sampler.rss_peak,
                   settings=meta.get("settings"), check_cast=request.options.get("check_cast"),
                   prompt=request.prompt)
        _append(self.log, row)
        print(f"  {row['target']} {row['quality']}: {row['seconds']} s, vram {row['vram_peak_mib']} MiB, "
              f"rss {row['rss_peak_mib']} MiB", flush=True)
        from PIL import Image

        with Image.open(io.BytesIO(png)) as img:
            width, height = img.size
        return ImageResult(png=png, width=width, height=height, provider="local", model=meta["model"],
                           settings=meta.get("settings") or {}, usage=meta.get("usage") or {},
                           seed=request.seed)

    def release(self) -> None:  # the pipeline stays loaded for the whole run
        pass


# ------------------------------------------------------------------ the run


def _make_book(root: Path, key: str, provider: Provider) -> Any:
    from bookcreator.context import AppContext
    from bookcreator.core.store import BookStore
    from bookcreator.services import OpenBook
    from bookcreator.settings.library import Library
    from bookcreator.settings.prefs import Preferences, new_book_spec

    book_def = BOOKS[key]
    config = root / "config"
    prefs = Preferences(books_dir=str(root / "books"), cache_dir=str(root / "cache"), check_pictures=False)
    ctx = AppContext(config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets")
    ctx.image_factory = lambda spec: provider
    spec = new_book_spec(
        prefs, book_def["title"], book_def["format"], book_def["style"], ctx.presets_dir,
        generation={"image_provider": "local", "local_engine": "", "local_quality": "balanced",
                    "design_versions": 1},
    )
    return OpenBook.open(BookStore.create(root / "book", spec), ctx)


def _wait(book: Any, what: str) -> None:
    queue = book.require_queue()
    if not queue.wait_idle(3 * 3600):
        raise RuntimeError(f"{what}: the queue did not finish")
    failed = [(r["label"], r["error"]) for r in queue.snapshot()["runs"]
              if r["state"] in ("failed", "unknown") or r["failed"] or r["unknown"]]
    if failed:
        raise RuntimeError(f"{what}: failed: {failed}")


def _make_references(book: Any, out: Path, tag: str) -> None:
    from bookcreator.services import characters, subjects

    for character in book.store.spec.characters:
        asyncio.run(characters.generate_designs(book, character.id, 1))
        _wait(book, f"design of {character.id}")
        found = book.store.candidates(f"design/{character.id}")
        characters.select_candidate(book, f"design/{character.id}", found[-1].id)
        asyncio.run(characters.generate_views(book, character.id, found[-1].id))
        _wait(book, f"views of {character.id}")
        for role in characters.VIEW_ROLES:
            target = subjects.role_target(character.id, role)
            characters.select_candidate(book, target, book.store.candidates(target)[-1].id)
        characters.approve_references(book, character.id)


def _save_plan(book: Any, key: str) -> None:
    from bookcreator.core.models import CastMember, Illustration, Page, PagePlan, Panel

    pictures, pages = [], []
    template = "comic_1" if BOOKS[key]["format"] == "a4-comic" else "image_above_text"
    for n, scene in enumerate(BOOKS[key]["scenes"]):
        picture = Illustration(
            id=scene["id"], description=scene["description"],
            cast=[CastMember(character_id=c, outfit="everyday") for c in scene["cast"]],
            aspect_ratio=1.0,
        )
        pictures.append(picture)
        pages.append(Page(id=f"pg-{n}", template=template,
                          panels=[Panel(id=f"pn-{n}", beat_ids=[f"b-{n}"], illustration_id=picture.id)]))
    book.store.save_revision("plan", PagePlan(pages=pages, illustrations=pictures))


def _set_quality(book: Any, quality: str) -> None:
    spec = book.store.spec
    generation = spec.generation.model_copy(update={"local_quality": quality})
    book.store.save_spec(spec.model_copy(update={"generation": generation}))


def run(args: argparse.Namespace) -> None:
    from bookcreator.services import characters, illustrations

    name = args.candidate
    out = args.out / name
    out.mkdir(parents=True, exist_ok=True)
    log = out / "results.jsonl"
    events = out / "events.jsonl"
    wait_notes = [] if args.fake else wait_for_free_gpu(events)
    sampler = Sampler()
    sampler.start()
    engine = Engine(name)
    engine.fake = args.fake
    provider = Provider(engine, sampler, log, out)
    seeds = [int(s) for s in args.seeds.split(",")]
    books = args.books.split(",") if args.books else list(BOOKS)
    try:
        try:
            engine.load()
        except Exception as exc:
            _append(events, {"event": "load failed", "oom": _is_oom(exc),
                             "error": f"{type(exc).__name__}: {exc}"[:2000], "rss_peak_mib": rss_mib("VmHWM")})
            raise
        _append(events, {"event": "loaded", "seconds": engine.load_seconds, "rss_mib": rss_mib(),
                         "vram_used_mib": gpu_used_mib(), "waits": wait_notes})
        print(f"{name}: loaded in {engine.load_seconds} s", flush=True)
        for seed in seeds:
            provider.run_seed = seed
            for key in books:
                work = Path(tempfile.mkdtemp(prefix=f"picture-spike-{name}-"))
                provider.context = {"candidate": name, "run_seed": seed, "book": key}
                book = _make_book(work, key, provider)
                try:
                    for character in BOOKS[key]["characters"]:
                        characters.create_character(book, {k: v for k, v in character.items()})
                    try:
                        _make_references(book, out, f"{key}-s{seed}")
                    except Exception as exc:  # noqa: BLE001 - recorded; the scenes of this book cannot be made
                        _append(events, {"event": "references failed", "run_seed": seed, "book": key,
                                         "error": f"{type(exc).__name__}: {exc}"[:1000]})
                        print(f"  references of {key} failed: {exc}", flush=True)
                        continue
                    _save_plan(book, key)
                    presets = PRESETS if seed == seeds[0] and not args.balanced_only else ("balanced",)
                    for quality in presets:
                        _set_quality(book, quality)
                        plan = book.require_plan("")
                        requests, _ = illustrations._build_requests(book, list(plan.illustrations), plan)
                        for request in requests:
                            request.seed = seed
                            try:
                                provider.generate(request)
                            except Exception:  # noqa: BLE001, S110 - logged by the provider
                                pass
                finally:
                    book.close()
                    shutil.rmtree(work, ignore_errors=True)
    finally:
        _append(events, {"event": "end", "rss_hwm_mib": rss_mib("VmHWM")})
        engine.release()
        sampler.stop()


# ------------------------------------------------------------------ the checker


def check(args: argparse.Namespace) -> None:
    """The app's picture checker on every scene a candidate made (no picture model is loaded:
    this is its own process, run after `run` ended)."""
    from bookcreator.engine.runtime import LocalEngine as AiEngine
    from bookcreator.images.checker import CastEntry, PictureChecker

    name = args.candidate
    out = args.out / name
    rows = [r for r in _rows(out / "results.jsonl") if r.get("ok") and r["operation"] == "scene"]
    done = {r["file"] for r in _rows(out / "checks.jsonl")}
    wait_for_free_gpu(out / "events.jsonl")
    engine = AiEngine(CHECKER_CACHE, system_url=None)
    if not engine.installed():
        raise SystemExit(f"No engine in {CHECKER_CACHE}")
    engine.ensure_running()
    checker = PictureChecker(engine)
    try:
        for r in rows:
            if r["file"] in done:
                continue
            cast = [CastEntry(**c) for c in r["check_cast"] or []]
            started = time.monotonic()
            try:
                result = checker.check(out / r["file"], cast)
                row = {"file": r["file"], **result.to_dict()}
            except Exception as exc:  # noqa: BLE001 - recorded as an error row
                row = {"file": r["file"], "status": "error", "problems": [f"{type(exc).__name__}: {exc}"]}
            row["seconds"] = round(time.monotonic() - started, 1)
            _append(out / "checks.jsonl", row)
            print(f"  {r['file']}: {row['status']} {row['problems']}", flush=True)
    finally:
        checker.release()
        engine.stop()


# ------------------------------------------------------------------ summary and sheet


def summary(out_root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in CANDIDATES:
        rows = _rows(out_root / name / "results.jsonl")
        if not rows:
            continue
        checks = {c["file"]: c for c in _rows(out_root / name / "checks.jsonl")}
        per: dict[str, Any] = {"pictures": len(rows), "failed": sum(not r["ok"] for r in rows),
                               "oom": sum(bool(r.get("oom")) for r in rows)}
        for quality in PRESETS:
            secs = [r["seconds"] for r in rows if r["ok"] and r["operation"] == "scene" and r["quality"] == quality]
            if secs:
                per[f"scene_seconds_{quality}"] = {"mean": round(sum(secs) / len(secs), 1), "max": max(secs),
                                                   "n": len(secs)}
        refs = [r["seconds"] for r in rows if r["ok"] and r["operation"] in ("design", "view")]
        if refs:
            per["reference_seconds_mean"] = round(sum(refs) / len(refs), 1)
        per["vram_peak_mib"] = max((r.get("vram_peak_mib") or 0) for r in rows)
        per["torch_peak_gib"] = max((r.get("peak_vram_gib") or 0) for r in rows)
        per["rss_peak_mib"] = max((r.get("rss_peak_mib") or 0) for r in rows)
        scenes = [r for r in rows if r["ok"] and r["operation"] == "scene"]
        checked = [checks[r["file"]] for r in scenes if r["file"] in checks]
        if checked:
            passed = sum(c["status"] in ("passed", "unsure") for c in checked)
            per["checker"] = {"checked": len(checked), "passed": passed,
                              "rate": round(passed / len(checked), 2),
                              "balanced_rate": _rate([checks[r["file"]] for r in scenes
                                                      if r["file"] in checks and r["quality"] == "balanced"])}
        result[name] = per
    return result


def _rate(checked: list[dict]) -> float | None:
    if not checked:
        return None
    return round(sum(c["status"] in ("passed", "unsure") for c in checked) / len(checked), 2)


def sheet(args: argparse.Namespace) -> None:
    """One HTML page: every scene (rows: scene, seed, preset) side by side per candidate, with
    its seconds and checker verdict; then each candidate's references."""
    root = args.out
    names = [n for n in CANDIDATES if (root / n / "results.jsonl").exists()]
    data = {n: _rows(root / n / "results.jsonl") for n in names}
    checks = {n: {c["file"]: c for c in _rows(root / n / "checks.jsonl")} for n in names}
    keys: list[tuple[str, int, str]] = []
    for n in names:
        for r in data[n]:
            if r["operation"] == "scene":
                k = (r["target"], r["run_seed"], r["quality"])
                if k not in keys:
                    keys.append(k)
    order = {s["id"]: i for i, s in enumerate(s for b in BOOKS.values() for s in b["scenes"])}
    keys.sort(key=lambda k: (order.get(k[0], 99), PRESETS.index(k[2]) if k[2] in PRESETS else 9, k[1]))
    esc = html.escape
    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Picture model spike</title><style>",
        ("body{font:14px system-ui;margin:16px;background:#f6f6f3}table{border-collapse:collapse}"
         "td,th{border:1px solid #ccc;padding:4px;vertical-align:top;background:#fff}"
         "img{width:300px;display:block}.p{color:#176d2c}.f{color:#b00020}.s{color:#7a5b00}"
         "small{display:block;max-width:300px}"),
        "</style></head><body><h1>Picture model spike, 2026-12-08</h1>",
        "<pre>" + esc(json.dumps(summary(root), indent=1)) + "</pre><table><tr><th>scene / seed / preset</th>",
    ]
    if not names:
        parts.append("<th>No candidate has made a picture yet (no results.jsonl).</th>")
    parts += [f"<th>{esc(CANDIDATES[n]['name'])}</th>" for n in names]
    parts.append("</tr>")
    for target, seed, quality in keys:
        parts.append(f"<tr><th>{esc(target)}<br>seed {seed}<br>{esc(quality)}</th>")
        for n in names:
            row = next((r for r in data[n] if r["operation"] == "scene" and r["target"] == target
                        and r["run_seed"] == seed and r["quality"] == quality), None)
            if row is None:
                parts.append("<td>-</td>")
            elif not row["ok"]:
                parts.append(f"<td class='f'>FAILED{' (OOM)' if row.get('oom') else ''}<small>"
                             f"{esc(row.get('error', ''))}</small></td>")
            else:
                c = checks[n].get(row["file"])
                verdict = (f"<span class='{c['status'][0]}'>{esc(c['status'])}</span> "
                           f"{esc('; '.join(c['problems']))}") if c else "not checked"
                parts.append(f"<td><a href='{esc(n)}/{esc(row['file'])}'><img src='{esc(n)}/{esc(row['file'])}'"
                             f" loading='lazy'></a><small>{row['seconds']} s, {row.get('vram_peak_mib')} MiB"
                             f" card; {verdict}</small></td>")
        parts.append("</tr>")
    parts.append("</table><h2>References (design and views)</h2>")
    for n in names:
        parts.append(f"<h3>{esc(CANDIDATES[n]['name'])}</h3><div>")
        for r in data[n]:
            if r["operation"] in ("design", "view") and r["ok"]:
                parts.append(f"<a href='{esc(n)}/{esc(r['file'])}' title='{esc(r['file'])}'>"
                             f"<img src='{esc(n)}/{esc(r['file'])}' loading='lazy' "
                             f"style='width:120px;display:inline-block'></a>")
        parts.append("</div>")
    parts.append("</body></html>")
    (root / "index.html").write_text("\n".join(parts), encoding="utf-8")
    (root / "summary.json").write_text(json.dumps(summary(root), indent=1), encoding="utf-8")
    print(f"wrote {root / 'index.html'}")


# ------------------------------------------------------------------ main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("facts")
    d = sub.add_parser("download")
    d.add_argument("candidates", nargs="+", choices=list(CANDIDATES))
    dr = sub.add_parser("dryrun")
    dr.add_argument("candidate", choices=list(CANDIDATES))
    dr.add_argument("--load-gguf", action="store_true", help="also load the GGUF transformer and LoRA on the CPU")
    r = sub.add_parser("run")
    r.add_argument("candidate", choices=list(CANDIDATES))
    r.add_argument("--seeds", default=",".join(str(s) for s in SEEDS))
    r.add_argument("--books", default="", help="comma list of BOOKS keys (default: all)")
    r.add_argument("--balanced-only", action="store_true", help="no Fast/Best sweep on the first seed")
    r.add_argument("--fake", action="store_true", help="no model, no GPU: test the flow (grey pictures)")
    c = sub.add_parser("check")
    c.add_argument("candidate", choices=list(CANDIDATES))
    sub.add_parser("sheet")
    args = ap.parse_args(argv)
    {"facts": facts, "download": download, "dryrun": dryrun, "run": run, "check": check,
     "sheet": sheet}[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
