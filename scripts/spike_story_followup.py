"""Story-model spike, follow-up experiments (local stories, Task 4d). Run by hand; nothing imports it.

    fix     A: a language-fix pass over a written Polish story (Bielik, or Qwen for comparison)
    schema  B: Bielik with a JSON schema as `format`: a small request, then a whole page plan
    story   C: the story step again from a saved outline, with a prompt variant (c0 only now: c1, c2
            and c3 are historical, built into the planner since Task 4e, and refuse to run)

It reuses `spike_story_models` (the engine, the backend that records every call, the books).
Planner prompt functions are monkeypatched here for the variants; `src/` is not changed.
Results go to `--out` (default the spike's scratch folder, `followup/`), written as they come.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import spike_story_models as spike  # noqa: E402

from bookcreator.core.models import Beat, Outline, StoryDraft  # noqa: E402
from bookcreator.story import planner  # noqa: E402

DEFAULT_OUT = spike.DEFAULT_OUT / "followup"


class Backend(spike.SpikeBackend):
    """`SpikeBackend` with `format` as a JSON schema (a dict) when `schema_for(user)` gives one."""

    def __init__(self, *args: Any, schema_for=None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.schema_for = schema_for

    def complete(self, system: str, user: str) -> str:
        if self.schema_for is None:
            return super().complete(system, user)
        schema = self.schema_for(user)
        saved = self.json_mode
        self.json_mode = False
        original = spike.local_http.client

        def client(**kwargs: Any):  # adds the schema to the one request the parent makes
            c = original(**kwargs)
            post = c.post

            def with_schema(url: str, json: dict | None = None, **kw: Any):
                if json is not None and schema is not None:
                    json = {**json, "format": schema}
                return post(url, json=json, **kw)

            c.post = with_schema  # type: ignore[method-assign]
            return c

        spike.local_http.client = client
        try:
            return super().complete(system, user)
        finally:
            spike.local_http.client = original
            self.json_mode = saved


def _open(args: argparse.Namespace, label: str, json_mode: bool, schema_for=None) -> tuple[Any, Backend, Path]:
    out = args.out / label
    out.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    spike.wait_for_free_gpu(notes)
    engine, url = spike.start_engine(args.cache)
    options = {"num_ctx": args.num_ctx, "temperature": args.temperature, "top_p": args.top_p}
    backend = Backend(url, args.model, options, False, out / "calls.jsonl", json_mode=json_mode, schema_for=schema_for)
    return engine, backend, out


def _close(engine: Any, backend: Backend) -> None:
    try:
        spike.unload(backend.url, backend.model)
    finally:
        engine.stop()


# ------------------------------------------------------------------ A: language fix

FIX_PROMPT = """\
You are a careful native {language} editor of children's picture books. Below are {n} beats of a \
{language} picture book for ages 5-7, as JSON. Fix the {language} in `narration` and in every \
line's `text`: grammar, spelling, case and gender agreement (Pestka is a female dog: "ona"; Ola is \
a woman), words that do not exist in {language}, calques from English, and unnatural or \
nonsensical phrasing. Remove any mention of beats, beat ids or an outline from the text.

Keep:
- the meaning, what happens, the names and the speakers;
- the same beats, the same number of lines in each beat, in the same order, with the same speakers;
- about the same length (within 15% of the words of each beat);
- the dog's lines as animal sounds only (for example "Hau!", "Wrrr..."), never words;
- the tone: do not add morals, lessons or explanations of feelings.

Answer with this JSON shape and nothing else:
{{"beats": [{{"id": "...", "narration": "...", "lines": [{{"speaker": "...", "text": "..."}}]}}]}}

The beats:
{beats}"""


def _fix_check(before: list[Beat], data: object) -> tuple[list[dict] | None, str | None]:
    """The fixed beats if they keep ids, speakers and line counts, else the reason they do not."""
    if not isinstance(data, dict) or not isinstance(data.get("beats"), list):
        return None, "no beats list"
    got = data["beats"]
    if [b.get("id") if isinstance(b, dict) else None for b in got] != [b.id for b in before]:
        return None, f"ids {[b.get('id') if isinstance(b, dict) else None for b in got]}"
    for old, new in zip(before, got):
        lines = new.get("lines") or []
        speakers = [x.get("speaker") if isinstance(x, dict) else None for x in lines]
        if speakers != [x.speaker for x in old.lines]:
            return None, f"{old.id}: speakers {speakers} != {[x.speaker for x in old.lines]}"
        if not isinstance(new.get("narration", ""), str):
            return None, f"{old.id}: narration is not text"
    return got, None


def _words_of(beat: dict) -> int:
    return len(str(beat.get("narration") or "").split()) + sum(len(str(x.get("text") or "").split()) for x in beat.get("lines") or [])


def fix(args: argparse.Namespace) -> None:
    draft = StoryDraft.model_validate_json(args.story.read_text(encoding="utf-8"))
    label = f"fix-{args.model.replace('/', '_').replace(':', '_')}-t{args.temperature}"
    engine, backend, out = _open(args, label, json_mode=args.format == "json")
    size = args.part_beats
    chunks = [draft.beats[i : i + size] for i in range(0, len(draft.beats), size)][: args.parts or None]
    result: dict[str, Any] = {"model": args.model, "temperature": args.temperature, "format": args.format, "parts": []}
    fixed: list[dict] = []
    started = time.monotonic()
    try:
        for n, chunk in enumerate(chunks, start=1):
            backend.step = f"fix {n}/{len(chunks)}"
            payload = json.dumps(
                {"beats": [b.model_dump(mode="json", include={"id", "narration", "lines"}) for b in chunk]},
                ensure_ascii=False, indent=1,
            )
            prompt = FIX_PROMPT.format(language="Polish", n=len(chunk), beats=payload)
            part = {"part": n, "tries": 0, "ok": False, "reasons": []}
            asked = prompt
            for _ in range(3):
                part["tries"] += 1
                reply = backend.complete("You edit text and answer with JSON only.", asked)
                try:
                    data = planner._extract_json(reply)
                except ValueError as exc:
                    data, reason = None, str(exc)
                else:
                    good, reason = _fix_check(chunk, data)
                    if good is not None:
                        part["ok"] = True
                        fixed += good
                        break
                part["reasons"].append(reason)
                asked = f"{prompt}\n\nYour previous answer was rejected: {reason}\nAnswer again with the complete JSON."
            if not part["ok"]:
                fixed += [b.model_dump(mode="json", include={"id", "narration", "lines"}) for b in chunk]
            result["parts"].append(part)
            (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    finally:
        result["total_s"] = round(time.monotonic() - started, 1)
        _close(engine, backend)
    by_id = {b.id: b for b in draft.beats}
    rows, ratios = [], []
    for new in fixed:
        old = by_id[new["id"]]
        before_words = planner._words(old)
        after_words = _words_of(new)
        ratios.append(after_words / before_words if before_words else 1.0)
        rows.append(f"## {old.id} ({before_words} -> {after_words} words)")
        rows.append(f"- {old.narration}\n+ {new.get('narration', '')}")
        for a, b in zip(old.lines, new.get("lines") or []):
            rows.append(f"- {a.speaker}: {a.text}\n+ {b.get('speaker')}: {b.get('text')}")
        rows.append("")
    result["length_ratio_min_max"] = [round(min(ratios), 2), round(max(ratios), 2)] if ratios else None
    result["beats_outside_15pct"] = sum(1 for r in ratios if abs(r - 1) > 0.15)
    result["valid_first"] = sum(1 for p in result["parts"] if p["ok"] and p["tries"] == 1)
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "diff.txt").write_text("\n".join(rows), encoding="utf-8")
    (out / "fixed.json").write_text(json.dumps({"beats": fixed}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "parts"} | {"parts": result["parts"]}, ensure_ascii=False))


# ---------------------------------------------------------------------- B: schema

_CAST = {"type": "array", "items": {"type": "object", "properties": {
    "character_id": {"type": "string"}, "outfit": {"type": "string"}}, "required": ["character_id", "outfit"]}}
_PICTURE = {"type": "object", "properties": {"description": {"type": "string"}, "cast": _CAST},
            "required": ["description", "cast"]}


def _pages_schema(count: int, templates: bool) -> dict:
    page: dict[str, Any] = {"type": "object", "properties": {
        "page": {"type": "integer"},
        "panels": {"type": "array", "minItems": 1, "items": _PICTURE}}, "required": ["page", "panels"]}
    if templates:
        page["properties"]["template"] = {"type": "string"}
    return {"type": "object", "properties": {"pages": {"type": "array", "minItems": count, "maxItems": count, "items": page}},
            "required": ["pages"]}


def _schema_for(user: str) -> dict | None:
    if "Answer with this JSON shape:\n{\"cover\"" in user:
        return {"type": "object", "properties": {"cover": _PICTURE}, "required": ["cover"]}
    m = re.search(r"with exactly (\d+) pages? \(", user)
    if m:
        return _pages_schema(int(m.group(1)), '"template"' in user)
    if '"a"' in user:
        return {"type": "object", "properties": {"a": {"type": "string"}, "n": {"type": "integer"}}, "required": ["a", "n"]}
    return None


def schema(args: argparse.Namespace) -> None:
    spec = spike.BOOKS["pl"]()
    draft = StoryDraft.model_validate_json(args.story.read_text(encoding="utf-8"))
    engine, backend, out = _open(args, "schema-bielik", json_mode=False, schema_for=_schema_for)
    result: dict[str, Any] = {}
    started = time.monotonic()
    try:
        backend.step = "small"
        try:
            reply = backend.complete("Answer with JSON only.", 'Give {"a": a Polish word for "lake", "n": 3}.')
            result["small"] = {"reply": reply[:300], "engine_error": backend.calls[-1].get("engine_error")}
        except RuntimeError as exc:  # the engine refused the request (400)
            result["small"] = {"refused": str(exc)[:300]}
        print("small:", result["small"], flush=True)
        with spike.Counter(backend) as counter:
            def progress(part: int, parts: int) -> None:
                backend.step = f"plan {part}/{parts}"

            try:
                plan = planner.plan_pages(spec, draft, backend, progress=progress)
                result["plan"] = {"ok": True, "pages": [p.template for p in plan.pages]}
                (out / "plan.json").write_text(plan.model_dump_json(indent=1), encoding="utf-8")
            except Exception as exc:  # recorded
                result["plan"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:600]}
            result["requests"] = counter.requests
    finally:
        result["total_s"] = round(time.monotonic() - started, 1)
        result["calls"] = [{k: c[k] for k in ("n", "step", "seconds", "prompt_tokens", "output_tokens", "done_reason",
                                               "engine_error", "rejected_because")} for c in backend.calls]
        (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        _close(engine, backend)
    print(json.dumps({k: result[k] for k in ("plan", "total_s") if k in result}, ensure_ascii=False))


# ---------------------------------------------------------- C: story prompt variants

_ORIG_TARGET = planner._target
_ORIG_CHUNK_PROMPT = planner._chunk_prompt


def _target_at_least(limits, beat_id, budget):
    """C1: "at least N sentences", N the top of the sentence range (lines for a comic panel)."""
    low, high, capacity = limits[beat_id]
    if not capacity:
        return "no text"
    if budget is not None:
        most = max(budget.bubbles, 1)
        return f"at least {most} {'lines' if most > 1 else 'line'} (at least {low} words in total; the most {high})"
    most = max(1, high // planner.SENTENCE_WORDS)
    return f"at least {most} {'sentences' if most > 1 else 'sentence'} (at least {low} words; the most {high})"


_SCENE_LABEL = "what happens (do not copy these words; write the scene: what they see, do, say and feel)"


def _chunk_prompt_c2(spec, outline, chunk, part, parts, written, limits, *, comic_lines: bool = False):
    prompt = _ORIG_CHUNK_PROMPT(spec, outline, chunk, part, parts, written, limits)
    head = "Write these beats now, each with its length (narration and dialogue together):\n"
    start = prompt.index(head) + len(head)
    end = prompt.index("\n\n", start)
    summaries = {b.id: b.summary for b in outline.beats}
    turns = planner.arc_turns(outline)
    budget = planner.comic_budget(spec, len(outline.beats)) if spec.format.kind == "comic" else None
    rows = []
    for beat_id in chunk:
        rows.append(f"- {beat_id}, {planner._target(limits, beat_id, budget)}.")
        rows.append(f"  {_SCENE_LABEL}: {summaries[beat_id]}"
                    + (f" (a turning point: {turns[beat_id]})" if beat_id in turns else ""))
    prompt = prompt[:start] + "\n".join(rows) + prompt[end:]
    rule = "\nNever mention beats, beat ids or the outline in the story text."
    if comic_lines:
        rule += "\nWhen two or more characters who can speak are in the beat, write at least 3 lines."
    anchor = planner._natural_language(spec)
    return prompt.replace(anchor, anchor + rule, 1)


def _apply(variant: str, comic: bool) -> None:
    if variant != "c0":  # historical: these patches were written against the planner before Task 4e
        raise SystemExit(
            f"Variant {variant} is historical: it patched the planner as it was before Task 4e (one "
            "SENTENCE_WORDS for every language, the old beat rows). The planner now has C2 for picture "
            "books and C3 for comics built in, so run c0 to try today's prompt."
        )
    if variant in ("c1", "c2", "c3"):
        planner._target = _target_at_least
    if variant in ("c2", "c3"):
        planner._chunk_prompt = (lambda *a, **k: _chunk_prompt_c2(*a, comic_lines=(variant == "c3" and comic), **k))
    if variant == "c3":
        planner.CHUNK_BEATS = 2
        planner.COMIC_CHUNK_BEATS = 2


class _Enough(Exception):
    pass


def story(args: argparse.Namespace) -> None:
    spec = spike.BOOKS[args.book]()
    outline = Outline.model_validate_json(args.outline.read_text(encoding="utf-8"))
    _apply(args.variant, spec.format.kind == "comic")
    label = f"story-{args.book}-{args.variant}"
    engine, backend, out = _open(args, label, json_mode=True)
    limits = planner._limits(spec, outline)
    targets = planner.word_targets(spec, outline)
    taken: dict[str, Beat] = {}  # the last accepted answer per beat (a length re-ask replaces the first)
    wanted = args.beats or len(outline.beats)
    started = time.monotonic()
    result: dict[str, Any] = {"variant": args.variant, "book": args.book, "beats_wanted": wanted}
    orig_ask = planner.ask_json

    def ask(llm, system, prompt, parse, attempts=3, rescue=None):
        got = orig_ask(llm, system, prompt, parse, attempts, rescue=rescue)
        for beat in got[0]:
            taken[beat.id] = beat
        return got

    last_part = [0]

    def progress(part: int, parts: int) -> None:
        backend.step = f"story {part}/{parts}"
        if part != last_part[0] and len(taken) >= wanted:  # a new part, and enough beats: stop
            raise _Enough
        last_part[0] = part

    planner.ask_json = ask  # the Counter below wraps it, so tries are counted around the capture
    try:
        with spike.Counter(backend) as counter:
            try:
                planner.write_story_with_suggestions(spec, outline, backend, progress=progress)
            except _Enough:
                pass
            except Exception as exc:  # recorded
                result["error"] = f"{type(exc).__name__}: {exc}"[:500]
            result["requests"] = counter.requests
    finally:
        planner.ask_json = orig_ask
        result["total_s"] = round(time.monotonic() - started, 1)
        _close(engine, backend)
    beats = [taken[b.id] for b in outline.beats if b.id in taken][:wanted]
    rows = []
    for beat in beats:
        low, high = targets[beat.id]
        rows.append({"id": beat.id, "words": planner._words(beat), "low": low, "high": high,
                     "capacity": limits[beat.id][2], "lines": len(beat.lines)})
    first = [r for r in result.get("requests", []) if r["kind"] == "request"]
    copied = sum(1 for beat in beats if _copies(beat, outline))
    result.update({
        "beats": len(rows),
        "in_target": sum(1 for r in rows if r["low"] <= r["words"] <= r["high"]),
        "under": sum(1 for r in rows if r["words"] < r["low"]),
        "over": sum(1 for r in rows if r["words"] > r["high"]),
        "over_capacity": sum(1 for r in rows if r["capacity"] and r["words"] > r["capacity"]),
        "avg_words": round(sum(r["words"] for r in rows) / max(len(rows), 1), 1),
        "avg_lines": round(sum(r["lines"] for r in rows) / max(len(rows), 1), 2),
        "json_requests": len(first),
        "valid_first": sum(1 for r in first if r["ok"] and r["tries"] == 1),
        "retries": sum(1 for c in backend.calls if c["retry_of_rejected"]),
        "length_reasks": sum(1 for r in result.get("requests", []) if r["kind"] == "length"),
        "copied_summaries": copied,
        "meta_words": sum(1 for beat in beats if re.search(r"\bbeat|\bb\d+\b|outline|konspekt", _text(beat), re.I)),
        "max_prompt_tokens": max((c["prompt_tokens"] or 0 for c in backend.calls), default=0),
        "story_s": round(sum(c["seconds"] for c in backend.calls), 1),
        "rows": rows,
    })
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    text = []
    summaries = {b.id: b.summary for b in outline.beats}
    for beat, row in zip(beats, rows):
        text.append(f"## {beat.id} ({row['words']} words; target {row['low']}-{row['high']})")
        text.append(f"[outline: {summaries.get(beat.id, '')}]")
        if beat.narration:
            text.append(beat.narration)
        text += [f"  {x.speaker}: {x.text}" for x in beat.lines]
        text.append("")
    (out / "story.txt").write_text("\n".join(text), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "requests")}, ensure_ascii=False))


def _text(beat: Beat) -> str:
    return " ".join([beat.narration] + [x.text for x in beat.lines])


def _copies(beat: Beat, outline: Outline) -> bool:
    """The narration repeats its outline summary: 8 or more words in a row the same."""
    summary = next((b.summary for b in outline.beats if b.id == beat.id), "")
    a, b = summary.lower().split(), beat.narration.lower().split()
    grams = {tuple(a[i : i + 8]) for i in range(len(a) - 7)}
    return any(tuple(b[i : i + 8]) in grams for i in range(len(b) - 7))


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, default=spike.DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--num-ctx", type=int, default=8192)
    parser.add_argument("--top-p", type=float, default=0.9)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fix")
    f.add_argument("--model", required=True)
    f.add_argument("--story", type=Path, required=True)
    f.add_argument("--temperature", type=float, default=0.2)
    f.add_argument("--format", choices=["json", "none"], default="none")
    f.add_argument("--part-beats", type=int, default=4)
    f.add_argument("--parts", type=int, default=0, help="only the first N parts (0: all)")
    s = sub.add_parser("schema")
    s.add_argument("--model", default="SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M")
    s.add_argument("--story", type=Path, required=True)
    s.add_argument("--temperature", type=float, default=0.3)
    c = sub.add_parser("story")
    c.add_argument("--model", default="qwen3.5:9b")
    c.add_argument("--book", choices=sorted(spike.BOOKS), required=True)
    c.add_argument("--outline", type=Path, required=True)
    c.add_argument("--variant", choices=["c0", "c1", "c2", "c3"], required=True)
    c.add_argument("--beats", type=int, default=0, help="stop after this many beats (0: all)")
    c.add_argument("--temperature", type=float, default=0.7)
    args = parser.parse_args(argv)
    {"fix": fix, "schema": schema, "story": story}[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
