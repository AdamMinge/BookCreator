"""Story-model spike (local stories, Task 4): run the app's real outline -> story -> page plan on
candidate local models through the app's own engine, and measure them.

Run it by hand; the app and the tests never import it.

    uv run python scripts/spike_story_models.py pull qwen3:8b gemma3:12b ...
    uv run python scripts/spike_story_models.py run --model qwen3:8b --book pl [--num-ctx 8192]
    uv run python scripts/spike_story_models.py run --model ... --book en --from-story DIR/story.json \
        --num-ctx 24576 --suffix=-plan24k   # the page plan only, of a story written before
    (Bielik: add `--format none`; its JSON grammar fails in the engine.)
    uv run python scripts/spike_story_models.py sizes

The engine is the app's `LocalEngine` in a cache folder of its own (default
`~/.cache/bookcreator-t6`, its models in `engine-models/` there), never a system Ollama
(`system_url=None`). Every call to it goes through `engine.local_http.client()` (no proxy).

The planner functions take a `TextBackend` (`complete(system, user) -> str`). `SpikeBackend` is a
thin one that asks the engine's `/api/chat` with `format: "json"` (unless `--format none`), `think`
and the options given
(`num_ctx`, `temperature`, `top_p`), and records every call: its time, `prompt_eval_count`,
`eval_count`, `done_reason` and the reply. `planner.ask_json` is wrapped (the module looks it up
by name), so each JSON request is counted: how many tries it took and why an answer was refused.
`nvidia-smi` is sampled twice a second for the peak GPU memory.

Results go to `<out>/<model>/<book>/`: `result.json` (numbers), `calls.jsonl` (every request and
reply), `outline.json`, `story.json`, `plan.json` and `story.txt` (the text to read through).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from bookcreator.core.models import Character, StoryDraft, StoryInputs
from bookcreator.engine import local_http
from bookcreator.engine.runtime import LocalEngine
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.story import planner

DEFAULT_CACHE = Path("~/.cache/bookcreator-t6").expanduser()
DEFAULT_OUT = Path("/tmp/claude-1000/s/169074202270/scratchpad/story-spike")
GPU_BUSY_MIB = 1024  # another program holding more than this waits the run
GPU_WAIT_STEP = 300.0
GPU_WAIT_MAX = 7200.0


# --------------------------------------------------------------------------- books


def _user_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="spike-user-"))


def polish_picture_book():
    return new_book_spec(
        Preferences(text_provider="ollama"),
        "Ola i Pestka",
        "square-picture-book",
        "storybook",
        _user_dir(),
        id="ola-i-pestka",
        language="pl",
        audience="dzieci",
        age_range=(5, 7),
        content_pages=12,
        story=StoryInputs(
            premise=(
                "Ola i jej pies Pestka wybierają się na wycieczkę w góry, żeby znaleźć jezioro z "
                "mapy dziadka. Po drodze psuje się pogoda i muszą zdecydować, czy iść dalej."
            ),
            genre="adventure",
            tone="ciepły, z humorem i prawdziwym napięciem",
            themes=["odwaga", "przyjaźń", "zaufanie"],
        ),
        characters=[
            Character(
                id="ola",
                name="Ola",
                kind="human",
                role="main character",
                description="kobieta po trzydziestce, ciemny warkocz, zielona kurtka i plecak",
                personality="ciekawa świata, uparta, czasem zbyt pewna siebie; żartuje, gdy się boi",
                outfits={"everyday": "green rain jacket, hiking boots, small backpack"},
            ),
            Character(
                id="pestka",
                name="Pestka",
                kind="animal",
                role="Ola's dog and companion",
                description="mały rudy kundelek z jednym oklapniętym uchem",
                personality="ostrożna, węszy niebezpieczeństwo, szczeka krótko i rzeczowo",
                animal_body="real",
            ),
        ],
    )


def english_comic():
    return new_book_spec(
        Preferences(text_provider="ollama"),
        "The Lighthouse Signal",
        "a4-comic",
        "ink-comic",
        _user_dir(),
        id="the-lighthouse-signal",
        language="en",
        audience="teen",
        age_range=(13, 16),
        content_pages=16,
        story=StoryInputs(
            premise=(
                "In a fishing town, the decommissioned lighthouse starts flashing at night. Two "
                "teenagers find out who sends the signal, and why, before a storm rolls in."
            ),
            genre="mystery",
            tone="tense, witty, atmospheric",
            themes=["trust", "secrets", "small-town loyalty"],
        ),
        characters=[
            Character(
                id="maya",
                name="Maya",
                kind="human",
                role="main character, 15",
                description="a 15-year-old girl with curly black hair and a yellow raincoat",
                personality="sharp, impatient, sarcastic; notices details and blurts out theories",
                outfits={"everyday": "yellow raincoat, jeans, sneakers"},
            ),
            Character(
                id="leo",
                name="Leo",
                kind="human",
                role="Maya's best friend, 16",
                description="a tall 16-year-old boy with glasses and a grey hoodie",
                personality="calm, cautious, dry humour; speaks little and thinks before he talks",
                outfits={"everyday": "grey hoodie, cargo trousers, boots"},
            ),
            Character(
                id="mr-harlow",
                name="Mr Harlow",
                kind="human",
                role="the retired lighthouse keeper",
                description="an old man with a white beard and a navy pea coat",
                personality="gruff, guarded, old-fashioned turns of phrase; hides a soft heart",
                outfits={"everyday": "navy pea coat, wool cap"},
            ),
        ],
    )


BOOKS = {"pl": polish_picture_book, "en": english_comic}


# ------------------------------------------------------------------------- the GPU


def gpu_used_mib() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def gpu_processes() -> list[tuple[str, int]]:
    """(process name, MiB) of the compute processes on the card."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=process_name,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.strip().splitlines():
        name, _, mib = line.rpartition(",")
        try:
            rows.append((name.strip(), int(mib)))
        except ValueError:
            pass
    return rows


def wait_for_free_gpu(log: list[str]) -> None:
    """Wait (5 minutes at a time, 2 hours at most) while another program holds over 1 GiB."""
    waited = 0.0
    while True:
        used = gpu_used_mib()
        if used is None or used <= GPU_BUSY_MIB:
            if waited:
                log.append(f"GPU free after waiting {waited / 60:.0f} min")
            return
        note = f"{time.strftime('%H:%M')} GPU holds {used} MiB ({gpu_processes()}); waiting"
        print(note, flush=True)
        log.append(note)
        if waited >= GPU_WAIT_MAX:
            raise SystemExit("The GPU stayed busy for 2 hours; giving up.")
        time.sleep(GPU_WAIT_STEP)
        waited += GPU_WAIT_STEP


class GpuSampler(threading.Thread):
    """The card's peak memory, and the most that programs other than our engine held meanwhile
    (sampled every few seconds: `--query-compute-apps` is slower)."""

    def __init__(self, every: float = 0.5):
        super().__init__(daemon=True)
        self.every, self.peak, self._halt = every, 0, threading.Event()
        self.others_peak, self.others_seen = 0, set()

    def run(self) -> None:
        n = 0
        while not self._halt.is_set():
            used = gpu_used_mib()
            if used is not None:
                self.peak = max(self.peak, used)
            if n % 10 == 0:
                others = [(name, mib) for name, mib in gpu_processes() if "bookcreator" not in name]
                self.others_peak = max(self.others_peak, sum(mib for _, mib in others))
                self.others_seen |= {name for name, _ in others}
            n += 1
            self._halt.wait(self.every)

    def stop(self) -> int:
        self._halt.set()
        self.join(5)
        return self.peak


# ------------------------------------------------------------------------- engine


def start_engine(cache: Path) -> tuple[LocalEngine, str]:
    engine = LocalEngine(cache, system_url=None)
    if not engine.installed():
        raise SystemExit(f"No engine installed in {cache}")
    return engine, engine.ensure_running()


def pull(url: str, tag: str) -> None:
    print(f"pulling {tag}", flush=True)
    last = 0.0
    with (
        local_http.client(base_url=url, timeout=httpx.Timeout(30.0, read=900.0)) as client,
        client.stream("POST", "/api/pull", json={"model": tag, "stream": True}) as response,
    ):
        response.raise_for_status()
        layers: dict[str, tuple[int, int]] = {}
        for line in response.iter_lines():
            if not line.strip():
                continue
            message = json.loads(line)
            if message.get("error"):
                raise SystemExit(f"{tag}: {message['error']}")
            if message.get("digest") and message.get("total"):
                layers[message["digest"]] = (int(message.get("completed") or 0), int(message["total"]))
            now = time.monotonic()
            if now - last > 30:
                last = now
                done, total = sum(c for c, _ in layers.values()), sum(t for _, t in layers.values())
                print(f"  {tag}: {done / 1e9:.2f} / {total / 1e9:.2f} GB", flush=True)
            if message.get("status") == "success":
                print(f"  {tag}: done", flush=True)
                return
    raise SystemExit(f"{tag}: the pull ended before it was finished")


def model_sizes(url: str) -> list[dict[str, Any]]:
    with local_http.client(base_url=url, timeout=30.0) as client:
        response = client.get("/api/tags")
        response.raise_for_status()
        return [
            {"name": m.get("name"), "bytes": m.get("size"), "digest": m.get("digest"),
             "quant": (m.get("details") or {}).get("quantization_level"),
             "params": (m.get("details") or {}).get("parameter_size")}
            for m in response.json().get("models") or []
        ]


def loaded(url: str) -> list[dict[str, Any]]:
    with local_http.client(base_url=url, timeout=10.0) as client:
        return client.get("/api/ps").json().get("models") or []


def unload(url: str, tag: str) -> None:
    with local_http.client(base_url=url, timeout=60.0) as client:
        client.post("/api/generate", json={"model": tag, "keep_alive": 0})


# ------------------------------------------------------------------------ backend


class SpikeBackend:
    """A `TextBackend` for the planner: the engine's /api/chat in JSON mode, every call recorded."""

    def __init__(
        self, url: str, model: str, options: dict[str, Any], think: bool | None, calls_file: Path, json_mode: bool = True
    ):
        self.url, self.model, self.options, self.think, self.json_mode = url, model, options, think, json_mode
        self.calls: list[dict[str, Any]] = []
        self.step = "?"
        self.ps: list[dict[str, Any]] = []
        self._file = calls_file.open("w", encoding="utf-8")

    def complete(self, system: str, user: str) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "keep_alive": "10m",
            "options": self.options,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if self.json_mode:
            body["format"] = "json"
        if self.think is not None:
            body["think"] = self.think
        started = time.monotonic()
        with local_http.client(base_url=self.url, timeout=httpx.Timeout(30.0, read=1800.0)) as client:
            response = client.post("/api/chat", json=body)
        seconds = time.monotonic() - started
        if response.status_code == 200:
            data = response.json()
            engine_error = None
        elif response.status_code == 500:
            # the model's answer broke off (e.g. "token repeat limit reached"): counted as an
            # answer that is not usable, so `ask_json` asks again, as it would after bad JSON
            data, engine_error = {}, response.text[:300]
        else:
            # e.g. a prompt longer than num_ctx: the engine refuses it (400) instead of cutting it
            raise RuntimeError(f"engine answered {response.status_code}: {response.text[:500]}")
        message = data.get("message") or {}
        reply = message.get("content") or ""
        if not self.ps:
            try:
                self.ps = loaded(self.url)
            except httpx.HTTPError:
                pass
        call = {
            "n": len(self.calls) + 1,
            "step": self.step,
            "seconds": round(seconds, 2),
            "load_s": round((data.get("load_duration") or 0) / 1e9, 2),
            "prompt_tokens": data.get("prompt_eval_count"),
            "prompt_s": round((data.get("prompt_eval_duration") or 0) / 1e9, 2),
            "output_tokens": data.get("eval_count"),
            "output_s": round((data.get("eval_duration") or 0) / 1e9, 2),
            "done_reason": data.get("done_reason"),
            "retry_of_rejected": "Your previous answer was rejected:" in user,
            "length_reask": "Your previous answer had beats of the wrong length" in user,
            "rejected_because": _rejection(user),
            "thinking_chars": len(message.get("thinking") or ""),
            "engine_error": engine_error,
            "reply": reply,
            "user_chars": len(user) + len(system),
        }
        self.calls.append(call)
        self._file.write(json.dumps(call, ensure_ascii=False) + "\n")
        self._file.flush()
        tag = "retry" if call["retry_of_rejected"] else "length" if call["length_reask"] else "first"
        print(
            f"  [{call['n']:>2}] {self.step:<14} {tag:<6} {seconds:6.1f}s prompt={call['prompt_tokens']} "
            f"out={call['output_tokens']} ({call['done_reason'] or engine_error})",
            flush=True,
        )
        return reply


def _rejection(user: str) -> str | None:
    m = re.search(r"Your previous answer was rejected: (.*)\nAnswer again", user, re.S)
    return m.group(1)[:400] if m else None


class Counter:
    """Wraps `planner.ask_json`: each JSON request, how many tries it took and whether it passed."""

    def __init__(self, backend: SpikeBackend):
        self.backend = backend
        self.requests: list[dict[str, Any]] = []
        self._orig = planner.ask_json

    def __enter__(self) -> Counter:
        def counted(llm, system, prompt, parse, attempts=3, rescue=None):
            before = len(self.backend.calls)
            kind = "length" if "Your previous answer had beats of the wrong length" in prompt else "request"
            entry = {"step": self.backend.step, "kind": kind, "tries": 0, "ok": False, "rescued": False}
            self.requests.append(entry)
            if rescue is not None:
                inner = rescue

                def rescue(data, inner=inner):  # the last answer kept by the planner's rescue
                    result = inner(data)
                    entry["rescued"] = True
                    return result

            try:
                result = self._orig(llm, system, prompt, parse, attempts, rescue=rescue)
                entry["ok"] = True
                return result
            finally:
                entry["tries"] = len(self.backend.calls) - before

        planner.ask_json = counted
        return self

    def __exit__(self, *exc: object) -> None:
        planner.ask_json = self._orig


# -------------------------------------------------------------------------- a run


def story_text(spec, outline, beats, plan) -> str:
    rows = [f"# {outline.title_suggestion}", "", f"Premise line: {outline.premise_line}", ""]
    rows += ["Arc:"] + [f"- {a}" for a in outline.arc] + [""]
    rows += ["Setups:"] + [f"- {s.setup_beat} -> {s.payoff_beat}: {s.what}" for s in outline.setups] + [""]
    voices = getattr(outline, "voices", {}) or {}
    rows += ["Voices:"] + [f"- {k}: {v}" for k, v in voices.items()] + [""]
    targets = planner.word_targets(spec, outline)
    for beat in beats:
        low, high = targets.get(beat.id, (0, 0))
        rows.append(f"## {beat.id} ({planner._words(beat)} words; target {low}-{high})")
        summary = next((b.summary for b in outline.beats if b.id == beat.id), "")
        rows.append(f"[outline: {summary}]")
        if beat.narration:
            rows.append(beat.narration)
        rows += [f"  {line.speaker}: {line.text}" for line in beat.lines]
        rows.append("")
    if plan is not None:
        rows.append("## Pages")
        for page in plan.pages:
            rows.append(f"- {page.id} {page.template}: " + " | ".join(",".join(p.beat_ids) for p in page.panels))
    return "\n".join(rows)


def run(args: argparse.Namespace) -> None:
    spec = BOOKS[args.book]()
    out = args.out / args.model.replace("/", "_").replace(":", "_") / f"{args.book}{args.suffix}"
    out.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    wait_for_free_gpu(notes)
    engine, url = start_engine(args.cache)
    options = {"num_ctx": args.num_ctx, "temperature": args.temperature, "top_p": args.top_p}
    if args.top_k:
        options["top_k"] = args.top_k
    if args.repeat_penalty:
        options["repeat_penalty"] = args.repeat_penalty
    think = None if args.think == "default" else args.think == "on"
    backend = SpikeBackend(url, args.model, options, think, out / "calls.jsonl", json_mode=args.format == "json")
    result: dict[str, Any] = {
        "model": args.model, "book": args.book, "options": options, "think": args.think, "format": args.format,
        "started": time.strftime("%Y-%m-%d %H:%M:%S"), "notes": notes,
    }
    baseline = gpu_used_mib()
    sampler = GpuSampler()
    sampler.start()
    started = time.monotonic()
    outline = draft = plan = None
    error = None
    deadline = started + args.max_minutes * 60

    def progress(part: int, parts: int) -> None:
        backend.step = f"story {part}/{parts}"
        if time.monotonic() > deadline:
            raise TimeoutError(f"stopped: over {args.max_minutes} minutes")

    try:
        with Counter(backend) as counter:
            if args.from_story:  # only the page plan, of a story written before
                draft = StoryDraft.model_validate_json(args.from_story.read_text(encoding="utf-8"))
                outline, story = draft.outline, None
                t_outline = t_story = 0.0
            else:
                backend.step = "outline"
                outline = planner.generate_outline(spec, backend)
                (out / "outline.json").write_text(outline.model_dump_json(indent=1), encoding="utf-8")
                t_outline = time.monotonic() - started
                story = planner.write_story_with_suggestions(spec, outline, backend, progress=progress)
                draft = story.draft
                (out / "story.json").write_text(draft.model_dump_json(indent=1), encoding="utf-8")
                t_story = time.monotonic() - started
            backend.step = "plan"
            if time.monotonic() > deadline:
                raise TimeoutError(f"stopped: over {args.max_minutes} minutes before the plan")
            def plan_progress(part: int, parts: int) -> None:
                backend.step = f"plan {part}/{parts}"

            plan = planner.plan_pages(spec, draft, backend, progress=plan_progress)
            (out / "plan.json").write_text(plan.model_dump_json(indent=1), encoding="utf-8")
            result["times"] = {"outline_s": round(t_outline), "story_s": round(t_story - t_outline),
                               "plan_s": round(time.monotonic() - started - t_story)}
    except Exception as exc:  # recorded: a failed book is a result too
        error = f"{type(exc).__name__}: {exc}"
        print("FAILED:", error, flush=True)
    finally:
        total = time.monotonic() - started
        peak = sampler.stop()
        requests = counter.requests if "counter" in locals() else []
    calls = backend.calls
    first = [r for r in requests if r["kind"] == "request"]
    result.update({
        "error": error,
        "total_s": round(total, 1),
        "gpu_baseline_mib": baseline,
        "gpu_peak_mib": peak,
        "gpu_others_peak_mib": sampler.others_peak,
        "gpu_others_seen": sorted(sampler.others_seen),
        "loaded": [{"name": m.get("name"), "size": m.get("size"), "size_vram": m.get("size_vram"),
                    "context_length": m.get("context_length")} for m in backend.ps],
        "requests": requests,
        "json_requests": len(first),
        "valid_first": sum(1 for r in first if r["ok"] and r["tries"] == 1),
        "rescued": sum(1 for r in requests if r.get("rescued")),
        "plan_requests": len([r for r in first if r["step"].startswith("plan")]),
        "plan_valid_first": sum(1 for r in first if r["step"].startswith("plan") and r["ok"] and r["tries"] == 1),
        "retries": sum(1 for c in calls if c["retry_of_rejected"]),
        "length_reasks": sum(1 for r in requests if r["kind"] == "length"),
        "rejections": [c["rejected_because"] for c in calls if c["rejected_because"]],
        "engine_errors": [c["engine_error"] for c in calls if c["engine_error"]],
        "calls": len(calls),
        "max_prompt_tokens": max((c["prompt_tokens"] or 0 for c in calls), default=0),
        "max_prompt_plus_output": max(((c["prompt_tokens"] or 0) + (c["output_tokens"] or 0) for c in calls), default=0),
        "max_prompt_by_step": _max_by_step(calls),
        "hit_ctx_limit": [c["n"] for c in calls
                          if (c["prompt_tokens"] or 0) + (c["output_tokens"] or 0) >= args.num_ctx - 16
                          or c["done_reason"] == "length"],
        "output_tokens": sum(c["output_tokens"] or 0 for c in calls),
        "output_s": round(sum(c["output_s"] for c in calls), 1),
        "load_s": round(sum(c["load_s"] for c in calls), 1),
    })
    result["tokens_per_s"] = round(result["output_tokens"] / result["output_s"], 1) if result["output_s"] else 0
    if draft is not None:
        targets = planner.word_targets(spec, draft.outline)
        limits = planner._limits(spec, draft.outline)
        rows = []
        for beat in draft.beats:
            low, high = targets[beat.id]
            words = planner._words(beat)
            rows.append({"id": beat.id, "words": words, "low": low, "high": high, "capacity": limits[beat.id][2],
                         "lines": len(beat.lines), "speakers": sorted({x.speaker for x in beat.lines})})
        story_words = sum(r["words"] for r in rows)
        result.update({
            "beats": len(rows),
            "story_words": story_words,
            "in_target": sum(1 for r in rows if r["low"] <= r["words"] <= r["high"]),
            "under_target": sum(1 for r in rows if r["words"] < r["low"]),
            "over_target": sum(1 for r in rows if r["words"] > r["high"]),
            "over_capacity": sum(1 for r in rows if r["capacity"] and r["words"] > r["capacity"]),
            "story_words_per_s": round(story_words / total, 2),
            "lines": sum(r["lines"] for r in rows),
            "beats_with_2plus_lines": sum(1 for r in rows if r["lines"] >= 2),
            "beat_rows": rows,
            "suggested_characters": [c.id for c in story.suggested_characters] if story else [],
        })
    if plan is not None:
        result["pages"] = [p.template for p in plan.pages]
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if outline is not None and draft is not None:
        (out / "story.txt").write_text(story_text(spec, outline, draft.beats, plan), encoding="utf-8")
    elif outline is not None:
        (out / "story.txt").write_text(story_text(spec, outline, [], None), encoding="utf-8")
    summary = {k: result.get(k) for k in (
        "error", "total_s", "gpu_others_peak_mib", "engine_errors", "json_requests", "valid_first",
        "rescued", "plan_requests", "plan_valid_first", "suggested_characters", "times", "retries", "length_reasks", "beats",
        "in_target", "story_words", "story_words_per_s", "tokens_per_s", "gpu_peak_mib",
        "max_prompt_tokens", "max_prompt_plus_output", "hit_ctx_limit")}
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if not args.keep_loaded:
        unload(url, args.model)
    engine.stop()


def _max_by_step(calls: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in calls:
        step = c["step"].split(" ")[0]
        out[step] = max(out.get(step, 0), c["prompt_tokens"] or 0)
    return out


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pull")
    p.add_argument("tags", nargs="+")
    sub.add_parser("sizes")
    r = sub.add_parser("run")
    r.add_argument("--model", required=True)
    r.add_argument("--book", choices=sorted(BOOKS), required=True)
    r.add_argument("--num-ctx", type=int, default=8192)
    r.add_argument("--temperature", type=float, default=0.7)
    r.add_argument("--top-p", type=float, default=0.9)
    r.add_argument("--top-k", type=int, default=0)
    r.add_argument("--repeat-penalty", type=float, default=0.0)
    r.add_argument("--think", choices=["on", "off", "default"], default="off")
    r.add_argument("--format", choices=["json", "none"], default="json",
                   help='"none": no format: "json" (Bielik: its JSON grammar fails in the engine)')
    r.add_argument("--max-minutes", type=float, default=30.0)
    r.add_argument("--out", type=Path, default=DEFAULT_OUT)
    r.add_argument("--suffix", default="", help="added to the book folder name (e.g. -ctx16k)")
    r.add_argument("--keep-loaded", action="store_true")
    r.add_argument("--from-story", type=Path, help="a story.json written before: plan its pages only")
    args = parser.parse_args(argv)
    if args.command == "run":
        run(args)
        return 0
    engine, url = start_engine(args.cache)
    try:
        if args.command == "pull":
            for tag in args.tags:
                pull(url, tag)
        print(json.dumps(model_sizes(url), indent=1))
    finally:
        engine.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
