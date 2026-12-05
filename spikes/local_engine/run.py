"""Throwaway spike: can a local multi-reference image model keep two characters
consistent on an 8 GB GPU?

Usage (from the repo root, inside spikes/local_engine/.venv):
    python spikes/local_engine/run.py --model black-forest-labs/FLUX.2-klein-4B \
        --quant nf4 --offload model --steps 4 --out spikes/local_engine/out/klein4b-nf4

Produces 5 PNGs: 2 cast designs from text, then 3 scenes that use both cast
images as references. Logs seconds per image and torch.cuda.max_memory_allocated().
Not imported by the package.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import torch
from PIL import Image

STYLE = (
    "hand-painted anime film look, soft painterly backgrounds, gentle natural light, "
    "delicate linework, warm storybook colours"
)

CAST = {
    "boy1": (
        "Character design sheet, full body, plain light background. A small boy with a "
        "blond bowl cut and brown eyes, wearing a blue striped shirt. " + STYLE
    ),
    "boy2": (
        "Character design sheet, full body, plain light background. A smaller boy with "
        "dark curly hair, wearing a green sweater. " + STYLE
    ),
}

# Image 1 = boy1 reference, Image 2 = boy2 reference.
SCENES = {
    "scene1_closeup": (
        "Close-up of the face of the boy from image 1 (blond bowl cut, brown eyes, blue "
        "striped shirt), smiling, soft daylight. Keep his face and clothes identical to "
        "image 1. " + STYLE
    ),
    "scene2_stream": (
        "The smaller boy from image 2 (dark curls, green sweater) running across a "
        "shallow forest stream, splashing water, dappled sunlight. Keep his face, hair "
        "and clothes identical to image 2. " + STYLE
    ),
    "scene3_lantern": (
        "Both boys, the blond bowl-cut boy in the blue striped shirt from image 1 and the "
        "smaller dark-curly-haired boy in the green sweater from image 2, sharing a brass "
        "lantern at dusk in a forest clearing, warm lantern glow. Keep both faces and "
        "clothes identical to their reference images. " + STYLE
    ),
}


def build_pipeline(args):
    from diffusers import (
        BitsAndBytesConfig,
        Flux2KleinPipeline,
        QwenImageEditPlusPipeline,
    )

    is_qwen = "qwen" in args.model.lower()
    cls = QwenImageEditPlusPipeline if is_qwen else Flux2KleinPipeline
    kwargs = {"torch_dtype": torch.bfloat16}

    if args.quant == "nf4":
        bnb = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
        )
        if is_qwen:
            raise SystemExit("use a pre-quantized Qwen repo; --quant nf4 is for FLUX only")
        from diffusers import Flux2Transformer2DModel as T

        kwargs["transformer"] = T.from_pretrained(
            args.model, subfolder="transformer", quantization_config=bnb,
            torch_dtype=torch.bfloat16,
        )
        # The Qwen3-4B text encoder is 8 GB in bf16 and alone overflows an 8 GB card.
        from transformers import AutoModelForCausalLM
        from transformers import BitsAndBytesConfig as TBnb

        kwargs["text_encoder"] = AutoModelForCausalLM.from_pretrained(
            args.model, subfolder="text_encoder",
            quantization_config=TBnb(
                load_in_4bit=True, bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=torch.bfloat16,
            ),
            dtype=torch.bfloat16,
        )
    if is_qwen:
        # Pre-quantized 4-bit repo: the transformer (11.6 GB) cannot be loaded straight
        # onto an 8 GB card, so load every component on the CPU and offload at run time.
        from diffusers import QwenImageTransformer2DModel
        from transformers import Qwen2_5_VLForConditionalGeneration

        kwargs["transformer"] = QwenImageTransformer2DModel.from_pretrained(
            args.model, subfolder="transformer", torch_dtype=torch.bfloat16, device_map="cpu")
        kwargs["text_encoder"] = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            args.model, subfolder="text_encoder", dtype=torch.bfloat16, device_map="cpu")
    pipe = cls.from_pretrained(args.model, **kwargs)

    if args.lora:
        pipe.load_lora_weights(args.lora, weight_name=args.lora_file)

    if args.offload == "model":
        pipe.enable_model_cpu_offload()
    elif args.offload == "sequential":
        pipe.enable_sequential_cpu_offload()
    elif args.offload == "group":
        from diffusers.hooks import apply_group_offloading

        dev, cpu = torch.device("cuda"), torch.device("cpu")
        for name in ("transformer", "text_encoder"):
            apply_group_offloading(
                getattr(pipe, name), onload_device=dev, offload_device=cpu,
                offload_type="leaf_level", use_stream=True,
            )
        pipe.vae.to(dev)
    elif args.offload == "none":
        pipe.to("cuda")
    pipe.vae.enable_tiling()
    return pipe, is_qwen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--quant", choices=["none", "nf4"], default="none")
    ap.add_argument("--offload", choices=["none", "model", "sequential", "group"], default="model")
    ap.add_argument("--steps", type=int, default=4)
    ap.add_argument("--cfg", type=float, default=1.0, help="guidance (FLUX) / true_cfg_scale (Qwen)")
    ap.add_argument("--size", type=int, default=1024)
    ap.add_argument("--ref-size", type=int, default=512, help="reference images are resized to this")
    ap.add_argument("--lora", default=None)
    ap.add_argument("--lora-file", default=None)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = {"args": vars(args), "images": []}

    t0 = time.time()
    pipe, is_qwen = build_pipeline(args)
    meta["load_seconds"] = round(time.time() - t0, 1)
    print(f"[load] {meta['load_seconds']}s")

    def generate(name, prompt, refs):
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        gen = torch.Generator("cpu").manual_seed(args.seed)
        kw = dict(prompt=prompt, height=args.size, width=args.size,
                  num_inference_steps=args.steps, generator=gen)
        if is_qwen:
            kw.update(true_cfg_scale=args.cfg, negative_prompt=" ", guidance_scale=1.0)
            if not refs:  # edit model has no pure text-to-image: edit a blank canvas
                refs = [Image.new("RGB", (args.size, args.size), (235, 235, 235))]
        else:
            kw.update(guidance_scale=args.cfg)
        if refs:
            kw["image"] = refs
        t = time.time()
        try:
            img = pipe(**kw).images[0]
        except torch.cuda.OutOfMemoryError as e:
            sec = time.time() - t
            peak = torch.cuda.max_memory_allocated() / 2**30
            print(f"[{name}] OOM after {sec:.1f}s peak={peak:.2f} GiB")
            meta["images"].append({"name": name, "error": "OOM", "seconds": round(sec, 1),
                                   "peak_vram_gib": round(peak, 2)})
            torch.cuda.empty_cache()
            return None
        sec = time.time() - t
        peak = torch.cuda.max_memory_allocated() / 2**30
        img.save(out / f"{name}.png")
        print(f"[{name}] {sec:.1f}s peak_vram={peak:.2f} GiB (max_memory_allocated)")
        meta["images"].append({"name": name, "seconds": round(sec, 1),
                               "peak_vram_gib": round(peak, 2)})
        return img

    cast = {}
    for name, prompt in CAST.items():
        cast[name] = generate(f"cast_{name}", prompt, None)
    if all(cast.values()):
        refs = [cast["boy1"].resize((args.ref_size,) * 2), cast["boy2"].resize((args.ref_size,) * 2)]
        for name, prompt in SCENES.items():
            generate(name, prompt, refs)

    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta["images"], indent=1))


if __name__ == "__main__":
    main()
