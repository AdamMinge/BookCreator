"""Spike: measure a local vision-language model as the picture checker (a manual script).

    uv run --extra local python scripts/spike_checker.py --data DIR --model MODEL_DIR [options]

It is not part of the app or the tests (nothing imports it; pytest does not collect it). It needs
the `local` extra, a CUDA GPU with nothing else on it, and a model already downloaded, e.g.:

    uv run --extra local python -c "from huggingface_hub import snapshot_download; \\
        snapshot_download('Qwen/Qwen3-VL-4B-Instruct', revision='<sha>', local_dir='<MODEL_DIR>', \\
        allow_patterns=['*.json', '*.safetensors', 'merges.txt', 'vocab.json'])"

`DIR` holds `labels.json` and the pictures it names (paths relative to `DIR`). Each label is
`{"file", "group", "illustration", "cast": [{"id", "name", "kind": "human"|"animal", "species",
"real"}], "expected": "pass"|"fail"|"ambiguous", "categories": [...], "note"}`, written by hand
by looking at the picture. Copy the pictures out of the book first: never point this at `output/`.

For each picture it asks the model for the JSON list of figures (`PROMPTS`; `--prompt v1|v2`,
v2 is the default and the one the spike chose), parses the answer (`parse_answer`) and judges it
against the picture's cast with the fixed rules of the scene-stability design, section 4 (`judge`). With `--follow-up` it also asks, for each
real-animal character, a yes/no question (`FOLLOW_UP`) and fails the picture on a "no".

It writes `results-<tag>.json` into `DIR` (answers, problems, timings, peak GPU memory) and
prints a summary: misses (a "fail" picture passed), false alarms (a "pass" picture failed), the
load time, seconds per picture and the peak GPU memory. Options: `--tag` names the run,
`--limit N` checks only the first N pictures, `--only GROUPS` (comma list: scene,cover,control),
`--max-pixels` caps the picture size given to the model (default 1024*1024).
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

PROMPT_V1 = """You check an illustration from a children's picture book. List every person and \
every animal you can see in it, including small, partly hidden and background ones. Count each \
figure once.

For each figure give:
- "type": "person" for a human being; "animal" for an animal, also when the animal is drawn \
like a person (an animal head on a human body, or an animal standing upright in clothes); \
"other" for anything else (a robot, a dragon, a ghost).
- "species": for an animal, its kind in one or two words (for example "dog", "squirrel", \
"deer", "robin"); for a person, "human".
- "on_four_legs": true if the animal stands, walks, sits or lies like a real four-legged \
animal; false if it stands, walks or sits upright like a person, or has a human body.
- "wears_clothes": true if it wears clothes such as a hoodie, jacket, vest, trousers, dress or \
shoes. Collars, harnesses and leashes are not clothes.
- "human_face": true if the face is a human face or has human features; false for a normal \
animal face.

Answer with JSON only, in this shape:
{"figures": [{"type": "person", "species": "human", "on_four_legs": false, \
"wears_clothes": true, "human_face": true}]}"""

PROMPT_V2 = """You check an illustration from a children's picture book. Pictures made by a \
computer often have mistakes: an animal drawn with a human body (standing upright in clothes), a \
person drawn with an animal's head or body, or the same character drawn twice. Report what is \
really drawn, not what the story should show.

List every person and every animal you can see, including small, partly hidden and background \
ones, from left to right. Count each figure once; a figure that is half person, half animal is \
one figure.

For each figure give:
- "looks": a few words on what it looks like (for example "dog with a human body in a hoodie \
and jeans", "woman with glasses", "small bird on a branch").
- "where": where it is (for example "left foreground", "middle background").
- "type": "person" for a human being; "animal" for an animal, also when the animal is drawn \
like a person (an animal head on a human body, or an animal standing upright in clothes); \
"other" for anything else (a robot, a dragon, a ghost).
- "species": for an animal, its kind in one or two words (for example "dog", "squirrel", \
"deer", "robin"); for a person, "human".
- "on_four_legs": true if the animal stands, walks, sits or lies like a real four-legged \
animal; false if it stands, walks or sits upright like a person, or has a human body.
- "wears_clothes": true if it wears clothes such as a hoodie, jacket, vest, trousers, dress or \
shoes. Collars, harnesses and leashes are not clothes.
- "human_face": true if the face is a human face or has human features; false for a normal \
animal face.

Answer with JSON only, in this shape:
{"figures": [{"looks": "...", "where": "...", "type": "person", "species": "human", \
"on_four_legs": false, "wears_clothes": true, "human_face": true}]}"""

PROMPTS = {"v1": PROMPT_V1, "v2": PROMPT_V2}

FOLLOW_UP = """Answer yes or no. Is there a {species} in this picture that is drawn as a real \
{species}: on four legs (standing, walking, sitting or lying like an animal), with no clothes \
(a collar or harness is fine), not standing upright like a person?"""

# Words that name the same kind of animal ("golden retriever" is a dog). The app will match the
# species from the character's `looks` the same way.
SPECIES_WORDS: dict[str, set[str]] = {
    "dog": {"dog", "puppy", "retriever", "hound", "canine", "labrador", "pup"},
}


# ------------------------------------------------------------------ parsing


def _bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no"):
        return False
    return None


def parse_answer(text: str) -> list[dict] | None:
    """The figures of a model answer, or None when the answer is unreadable.

    Takes the text between the first "{" or "[" and the last "}" or "]" (so code fences and
    chatter around the JSON are ignored), loads it, accepts `{"figures": [...]}` or a bare list,
    and keeps figures with a known type. Booleans may be true/false or "yes"/"no".
    """
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    figures = data.get("figures") if isinstance(data, dict) else data
    if not isinstance(figures, list):
        return None
    out = []
    for f in figures:
        if not isinstance(f, dict) or f.get("type") not in ("person", "animal", "other"):
            continue
        out.append(
            {
                "type": f["type"],
                "species": str(f.get("species") or "").strip().lower(),
                "on_four_legs": _bool(f.get("on_four_legs")),
                "wears_clothes": _bool(f.get("wears_clothes")),
                "human_face": _bool(f.get("human_face")),
            }
        )
    return out


def same_species(character_species: str, figure_species: str) -> bool:
    """Whether a figure's species names the character's species ("golden retriever" ~ "dog")."""
    want = character_species.lower().strip()
    words = SPECIES_WORDS.get(want, {want})
    found = set(re.findall(r"[a-z]+", figure_species.lower()))
    return bool(words & found) or want in figure_species.lower()


# ------------------------------------------------------------------ judging (spec section 4)


def judge(figures: list[dict] | None, cast: list[dict]) -> tuple[str, list[str]]:
    """("passed" | "failed" | "unsure", problems) for one picture, by the fixed rules.

    - people: the count equals the number of human characters (animals drawn like people are
      "animal" figures, not people);
    - each animal character: an animal of its species is present; for a real animal, it is on
      four legs, wears no clothes and has no human face;
    - a second animal of the species of an animal character: a duplicate (fail);
    - other animals: allowed; "other" figures: counted only;
    - an unreadable answer: "unsure" (counts as passed, with a note).
    """
    if figures is None:
        return "unsure", ["the checker's answer could not be read"]
    problems: list[str] = []
    humans = [c for c in cast if c["kind"] == "human"]
    people = sum(1 for f in figures if f["type"] == "person")
    if people > len(humans):
        extra = people - len(humans)
        problems.append(f"{extra} extra {'person' if extra == 1 else 'people'}")
    elif people < len(humans):
        if len(humans) == 1:
            problems.append(f"{humans[0]['name']} is missing")
        else:
            problems.append(f"{len(humans) - people} of the people are missing")
    for c in cast:
        if c["kind"] != "animal":
            continue
        matches = [
            f for f in figures if f["type"] == "animal" and same_species(c["species"], f["species"])
        ]
        if not matches:
            problems.append(f"{c['name']} is missing")
            continue
        if len(matches) > 1:
            problems.append(f"{len(matches) - 1} extra {c['species']} (a duplicate of {c['name']})")
        if c.get("real", True):
            for f in matches:
                if f["on_four_legs"] is False or f["human_face"] is True:
                    problems.append(f"{c['name']} looks like a person")
                elif f["wears_clothes"] is True:
                    problems.append(f"{c['name']} wears clothes")
    problems = list(dict.fromkeys(problems))
    return ("failed" if problems else "passed"), problems


# ------------------------------------------------------------------ the model


class Checker:
    """Qwen3-VL in 4-bit NF4 on the GPU (vision tower and lm_head kept in bf16).

    The inputs are built by hand from the PIL image processor and the tokenizer, as
    `Qwen3VLProcessor` would: `AutoProcessor` also loads the video processor, which needs
    torchvision (not in the `local` extra). The steps: the chat template with one image,
    `<|image_pad|>` repeated once per merged patch (grid t*h*w / merge_size**2), and
    `mm_token_type_ids` (1 on image tokens) for the model's multimodal RoPE.
    """

    def __init__(self, model_dir: Path, max_pixels: int) -> None:
        import torch
        from transformers import (
            AutoImageProcessor,
            AutoTokenizer,
            BitsAndBytesConfig,
            Qwen3VLForConditionalGeneration,
        )

        self.torch = torch
        self.max_pixels = max_pixels
        quant = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
            llm_int8_skip_modules=["visual", "lm_head"],
        )
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            model_dir, quantization_config=quant, dtype=torch.bfloat16, device_map="cuda:0"
        ).eval()
        self.images = AutoImageProcessor.from_pretrained(model_dir, use_fast=False)
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir)
        self.template = json.loads((model_dir / "chat_template.json").read_text())["chat_template"]
        self.image_token = "<|image_pad|>"
        self.image_token_id = self.tokenizer.convert_tokens_to_ids(self.image_token)

    def ask(self, image_path: Path, text: str, max_new_tokens: int = 600) -> str:
        from PIL import Image

        torch = self.torch
        image = Image.open(image_path).convert("RGB")
        pix = self.images(
            images=[image],
            size={"shortest_edge": 256 * 256, "longest_edge": self.max_pixels},
            return_tensors="pt",
        )
        messages = [
            {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": text}]}
        ]
        prompt = self.tokenizer.apply_chat_template(
            messages, chat_template=self.template, tokenize=False, add_generation_prompt=True
        )
        n_tokens = int(pix["image_grid_thw"][0].prod()) // self.images.merge_size**2
        prompt = prompt.replace(self.image_token, self.image_token * n_tokens, 1)
        ids = self.tokenizer([prompt], return_tensors="pt")
        device = self.model.device
        inputs = {
            "input_ids": ids["input_ids"].to(device),
            "attention_mask": ids["attention_mask"].to(device),
            "mm_token_type_ids": (ids["input_ids"] == self.image_token_id).int().to(device),
            "pixel_values": pix["pixel_values"].to(device, torch.bfloat16),
            "image_grid_thw": pix["image_grid_thw"].to(device),
        }
        with torch.inference_mode():
            out = self.model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        new = out[:, inputs["input_ids"].shape[1] :]
        return self.tokenizer.batch_decode(new, skip_special_tokens=True)[0].strip()


# ------------------------------------------------------------------ the run


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, required=True, help="folder with labels.json")
    ap.add_argument("--model", type=Path, required=True, help="downloaded model folder")
    ap.add_argument("--tag", default="run", help="names results-<tag>.json")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="", help="groups to check, e.g. scene,cover")
    ap.add_argument("--max-pixels", type=int, default=1024 * 1024)
    ap.add_argument("--prompt", choices=sorted(PROMPTS), default="v2", help="prompt version")
    ap.add_argument("--follow-up", action="store_true", help="ask yes/no per real animal")
    args = ap.parse_args()

    import torch

    labels = json.loads((args.data / "labels.json").read_text())
    if args.only:
        groups = set(args.only.split(","))
        labels = [lb for lb in labels if lb["group"] in groups]
    if args.limit:
        labels = labels[: args.limit]

    torch.cuda.reset_peak_memory_stats()
    t0 = time.perf_counter()
    checker = Checker(args.model, args.max_pixels)
    torch.cuda.synchronize()
    load_s = time.perf_counter() - t0
    after_load_gib = torch.cuda.memory_allocated() / 2**30
    print(f"loaded in {load_s:.1f} s, {after_load_gib:.2f} GiB on the card", flush=True)

    rows = []
    for lb in labels:
        t = time.perf_counter()
        answer = checker.ask(args.data / lb["file"], PROMPTS[args.prompt])
        figures = parse_answer(answer)
        status, problems = judge(figures, lb["cast"])
        follow = {}
        if args.follow_up:
            for c in lb["cast"]:
                if c["kind"] == "animal" and c.get("real", True):
                    reply = checker.ask(
                        args.data / lb["file"], FOLLOW_UP.format(species=c["species"]), 5
                    )
                    follow[c["id"]] = reply
                    if not reply.lower().startswith("yes"):
                        problems.append(f"{c['name']} is not drawn as a real {c['species']}")
            if problems and status != "unsure":
                status = "failed"
        torch.cuda.synchronize()
        seconds = time.perf_counter() - t
        verdict = "pass" if status in ("passed", "unsure") else "fail"
        outcome = (
            "excluded"
            if lb["expected"] == "ambiguous"
            else "ok"
            if verdict == lb["expected"]
            else "MISS"
            if lb["expected"] == "fail"
            else "FALSE ALARM"
        )
        rows.append(
            {
                **lb,
                "answer": answer,
                "figures": figures,
                "status": status,
                "problems": problems,
                "follow_up": follow,
                "seconds": round(seconds, 2),
                "outcome": outcome,
            }
        )
        print(
            f"{lb['file']:<52} {lb['expected']:<9} {status:<7} {seconds:5.1f}s {outcome:<11} "
            f"{'; '.join(problems)}",
            flush=True,
        )

    peak_alloc = torch.cuda.max_memory_allocated() / 2**30
    peak_reserved = torch.cuda.max_memory_reserved() / 2**30
    per = [r["seconds"] for r in rows]
    summary = {
        "tag": args.tag,
        "model": str(args.model),
        "max_pixels": args.max_pixels,
        "prompt": args.prompt,
        "follow_up": args.follow_up,
        "load_seconds": round(load_s, 1),
        "after_load_gib": round(after_load_gib, 2),
        "peak_allocated_gib": round(peak_alloc, 2),
        "peak_reserved_gib": round(peak_reserved, 2),
        "seconds_mean": round(sum(per) / len(per), 2) if per else 0,
        "seconds_max": max(per, default=0),
    }
    for group in ("scene+cover", "control"):
        sel = [
            r
            for r in rows
            if (r["group"] == "control") == (group == "control") and r["outcome"] != "excluded"
        ]
        bad = [r for r in sel if r["expected"] == "fail"]
        good = [r for r in sel if r["expected"] == "pass"]
        must = [
            r
            for r in bad
            if {"human_ruby", "extra_person", "human_as_animal"} & set(r["categories"])
        ]
        summary[group] = {
            "pictures": len(sel),
            "bad": len(bad),
            "good": len(good),
            "misses": [r["file"] for r in bad if r["outcome"] == "MISS"],
            "must_catch": len(must),
            "must_catch_missed": [r["file"] for r in must if r["outcome"] == "MISS"],
            "false_alarms": [r["file"] for r in good if r["outcome"] == "FALSE ALARM"],
            "unsure": [r["file"] for r in sel if r["status"] == "unsure"],
        }
    out = args.data / f"results-{args.tag}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
