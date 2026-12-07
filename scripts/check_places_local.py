"""Check places and things on the real local GPU engine (a manual script; not part of the tests).

    uv run --extra local python scripts/check_places_local.py [--out DIR]

It is not collected by pytest (it lives outside `tests/` and is not named `test_*`). It needs the `local` extra, the downloaded klein-4B model and an idle CUDA GPU.
It uses the local engine only: it never calls OpenAI and never reads an API key (the book's
image provider is "local" and the app context holds no secrets).

It makes a throwaway book in a temp folder (Balanced quality), declares 3 characters (descriptions
only; the first two are the spike's two boys, the third makes the three-character cases
possible), one place ("a small red-roofed cottage ...") and one thing ("a yellow toy sailboat"),
makes and approves their looks through the app's own services and job queue, and then makes four
pictures with the app's own prompt builder (`images.prompts.scene_request`, through
`services.illustrations`), seed 7, up to 2 tries each (a try is repeated, with seed 8, only when
the engine raises an error):

  (a) 2 characters + the cottage
  (b) 1 character + the cottage + the sailboat
  (c) 3 characters + the cottage, in light mode
  (d) 3 characters + the cottage, in full mode: must be refused before any GPU work. It goes
      through the real service (`services.illustrations.generate`), with the provider that the
      book's job queue uses wrapped in a call counter; the script asserts that the refusal is
      raised, that no `generate` call was made and that no run was queued.

It writes the PNGs, the prompts and `log.json` (seconds, peak VRAM sampled with nvidia-smi,
needed/limit) to the output folder (default: a new `places-gpu-*` folder under the temp folder;
`--out DIR` to choose one). `--cases abc` makes only some of the cases (the looks are always made).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from bookcreator.context import AppContext
from bookcreator.core.models import CastMember, Illustration, Page, PagePlan, Panel
from bookcreator.core.store import BookError, BookStore
from bookcreator.images.budget import reference_budget
from bookcreator.images.local import default_models_dir, make_provider
from bookcreator.services import OpenBook, characters, illustrations, places, subjects
from bookcreator.services.precheck import check_requests
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec

SEED = 7
TRIES = 2
WAIT = 1800  # seconds a queue run may take, at most

CHARACTERS = {
    "Ben": "A small boy with a blond bowl cut and brown eyes, wearing a blue striped shirt.",
    "Leo": "A smaller boy with dark curly hair, wearing a green sweater.",
    "Mia": "A small girl with two red braids and freckles, wearing a yellow raincoat.",
}
COTTAGE = "a small red-roofed cottage with a round blue door and a crooked chimney"
SAILBOAT = "a yellow toy sailboat"


class VramSampler:
    """Samples the board's used memory with nvidia-smi every 0.25 s; `peak` is since `reset`."""

    def __init__(self) -> None:
        self.peak = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def read() -> int:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        return int(out.strip().splitlines()[0])

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.peak = max(self.peak, self.read())
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            self._stop.wait(0.25)

    def start(self) -> None:
        self._thread.start()

    def reset(self) -> None:
        self.peak = 0

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()


class GenerateCounter:
    """How many pictures every counted provider was asked to make, in all."""

    calls = 0


class CountingProvider:
    """A provider that counts the pictures it is asked to make (into `GenerateCounter`) and
    otherwise is the provider it wraps."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner

    def __getattr__(self, name: str) -> Any:  # capabilities, serial, release, ...
        return getattr(self.inner, name)

    def generate(self, request: Any) -> Any:
        GenerateCounter.calls += 1
        return self.inner.generate(request)


def make_book(root: Path) -> OpenBook:
    """A throwaway book on the local engine. No secrets: nothing here can reach OpenAI."""
    config = root / "config"
    prefs = Preferences(books_dir=str(root / "books"), cache_dir=str(Preferences().cache_dir))
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None,  # type: ignore[arg-type]
        library=Library(config), presets_dir=config / "presets",
    )  # fmt: skip
    spec = new_book_spec(
        prefs, "Places check", "square-picture-book", "anime-film", ctx.presets_dir,
        generation={
            "image_provider": "local", "local_engine": "", "local_quality": "balanced",
            "text_provider": "anthropic",
        },
    )  # fmt: skip
    assert spec.generation.image_provider == "local"
    # The queue reads this when it needs a provider: the real local one, wrapped in the counter.
    ctx.image_factory = lambda spec, secrets: CountingProvider(ctx.default_image_provider(spec, secrets))
    return OpenBook.open(BookStore.create(root / "book", spec), ctx)


def wait_run(book: OpenBook, what: str) -> None:
    queue = book.require_queue()
    if not queue.wait_idle(WAIT):
        raise SystemExit(f"{what}: the queue did not finish in {WAIT} s")
    failed = [
        (run["label"], run["error"])
        for run in queue.snapshot()["runs"]
        if run["state"] in ("failed", "unknown") or run["failed"] or run["unknown"]
    ]
    if failed:
        raise SystemExit(f"{what}: failed: {failed}")


def pick(book: OpenBook, target: str) -> str:
    """The latest candidate of `target`, chosen (the app's own choice step)."""
    found = book.store.candidates(target)
    if not found:
        raise SystemExit(f"nothing was made for {target}")
    characters.select_candidate(book, target, found[-1].id)
    return found[-1].id


async def make_looks(book: OpenBook, sampler: VramSampler, log: dict, out: Path) -> None:
    """Make and approve the look of every subject, one at a time, as the app's buttons do."""
    looks = log["looks"] = []
    subjects_ids = [(s.id, "character") for s in book.store.spec.characters] + [
        (p.id, "place") for p in book.store.spec.places
    ]
    for subject_id, kind in subjects_ids:
        sampler.reset()
        started = time.monotonic()
        if kind == "character":
            await characters.generate_designs(book, subject_id, 1)
        else:
            await places.generate_designs(book, subject_id, 1)
        wait_run(book, f"design of {subject_id}")
        canonical = pick(book, f"design/{subject_id}")
        if kind == "character":
            await characters.generate_views(book, subject_id, canonical)
            wait_run(book, f"views of {subject_id}")
            for role in characters.VIEW_ROLES:
                pick(book, subjects.role_target(subject_id, role))
            characters.approve_references(book, subject_id)
        else:
            places.approve(book, subject_id)
        seconds = round(time.monotonic() - started, 1)
        looks.append({"id": subject_id, "seconds": seconds, "vram_peak_mib": sampler.peak})
        print(f"look {subject_id}: {seconds} s, peak {sampler.peak} MiB", flush=True)
        roles = ("canonical", *characters.VIEW_ROLES) if kind == "character" else ("canonical",)
        for role in roles:
            chosen = book.store.selected(subjects.role_target(subject_id, role))
            if chosen is not None:
                shutil.copyfile(book.store.path(chosen.path), out / f"look-{subject_id}-{role}.png")
        # the looks are approved; keep the GPU free for the next one
    book.require_queue().wait_idle(60)


def cast(*ids: str) -> list[CastMember]:
    return [CastMember(character_id=c, outfit="everyday") for c in ids]


CASES = {
    "a": {
        "title": "2 characters + the cottage",
        "who": ["ben", "leo"], "places": ["cottage"], "detail": "full",
        "description": (
            "The two boys stand side by side on the garden path in front of the cottage, "
            "waving at the viewer on a sunny afternoon."
        ),
    },
    "b": {
        "title": "1 character + the cottage + the sailboat",
        "who": ["ben"], "places": ["cottage", "yellow-toy-sailboat"], "detail": "full",
        "description": (
            "The boy kneels beside a small pond in the garden, holding the toy sailboat out to "
            "the water, with the cottage in the background."
        ),
    },
    "c": {
        "title": "3 characters + the cottage (light mode)",
        "who": ["ben", "leo", "mia"], "places": ["cottage"], "detail": "light",
        "description": (
            "The three children sit together on the grass in the garden, laughing, with the "
            "cottage behind them."
        ),
    },
    "d": {
        "title": "3 characters + the cottage (full mode: refused)",
        "who": ["ben", "leo", "mia"], "places": ["cottage"], "detail": "full",
        "description": (
            "The three children sit together on the grass in the garden, laughing, with the "
            "cottage behind them."
        ),
    },
}


def save_plan(book: OpenBook) -> None:
    pictures = []
    pages = []
    for key, case in CASES.items():
        picture = Illustration(
            id=f"ill-{key}", description=case["description"], cast=cast(*case["who"]),
            places=list(case["places"]), reference_detail=case["detail"], aspect_ratio=1.0,
        )  # fmt: skip
        pictures.append(picture)
        pages.append(
            Page(
                id=f"pg-{key}", template="image_above_text",
                panels=[Panel(id=f"pn-{key}", beat_ids=[f"b-{key}"], illustration_id=picture.id)],
            )
        )  # fmt: skip
    book.store.save_revision("plan", PagePlan(pages=pages, illustrations=pictures))


def refuse_through_the_service(book: OpenBook, picture: Illustration, entry: dict[str, Any]) -> None:
    """Ask the service that the "Generate" button calls to make the over-budget picture, and show
    that it refuses with words before any GPU work: the refusal is raised, the counted provider
    of the book's queue made no picture, and no run was queued."""
    queue = book.require_queue()
    queue.wait_idle(120)  # the looks are done; nothing else may be counted from here
    calls_before = GenerateCounter.calls
    runs_before = len(queue.snapshot()["runs"])
    started = time.monotonic()
    refused: str | None = None
    try:
        asyncio.run(illustrations.generate(book, [picture.id], 1))
    except BookError as exc:
        refused = str(exc)
    entry["refused_after_seconds"] = round(time.monotonic() - started, 3)
    queue.wait_idle(5)
    entry["refused"] = refused
    entry["generate_calls"] = GenerateCounter.calls - calls_before
    entry["runs_queued"] = len(queue.snapshot()["runs"]) - runs_before
    assert refused is not None, "the over-budget picture was not refused"
    assert entry["generate_calls"] == 0, "the engine was asked to make a picture"
    assert entry["runs_queued"] == 0, "a run was queued"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="folder for the PNGs and log.json (default: a new temp folder)")
    ap.add_argument("--cases", default="abcd", help="which cases to make (default: abcd)")
    args = ap.parse_args()
    out = Path(args.out or tempfile.mkdtemp(prefix="places-gpu-"))
    print(f"output folder: {out}", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="places-check-"))
    sampler = VramSampler()
    sampler.start()
    log: dict[str, Any] = {"seed": SEED, "idle_vram_mib": VramSampler.read(), "cases": {}}
    book = make_book(work)
    try:
        for name, description in CHARACTERS.items():
            characters.create_character(book, {"name": name, "description": description})
        places.create_place(book, {"name": "Cottage", "kind": "place", "description": COTTAGE})
        places.create_place(book, {"name": "Yellow toy sailboat", "kind": "thing", "description": SAILBOAT})
        assert [p.id for p in book.store.spec.places] == ["cottage", "yellow-toy-sailboat"]
        asyncio.run(make_looks(book, sampler, log, out))
        save_plan(book)
        plan = book.require_plan("")
        spec = book.store.spec
        log["ref_size"] = book.queue.capabilities().max_references  # type: ignore[union-attr]
        # The looks were made by the queue's provider; make ours only after it released the GPU.
        book.require_queue().wait_idle(120)
        provider = CountingProvider(make_provider(spec, default_models_dir()))
        for key, case in CASES.items():
            if key not in args.cases:
                continue
            picture = next(i for i in plan.illustrations if i.id == f"ill-{key}")
            entry: dict[str, Any] = {"title": case["title"], "detail": case["detail"]}
            log["cases"][key] = entry
            requests, capabilities = illustrations._build_requests(book, [picture], plan)
            needed, limit = reference_budget(capabilities, picture)
            entry.update(needed=needed, limit=limit, references=len(requests[0].references))
            (out / f"prompt-{key}.txt").write_text(requests[0].prompt, encoding="utf-8")
            if key == "d":
                refuse_through_the_service(book, picture, entry)
                print(f"({key}) {entry['title']}: needed {needed} / limit {limit}")
                print(f"    refused: {entry['refused']}")
                print(
                    f"    generate calls: {entry['generate_calls']}; runs queued: {entry['runs_queued']}; "
                    f"refused after {entry['refused_after_seconds']} s"
                )
                continue
            check_requests(book, [(f"Picture {key}", requests[0])], capabilities)
            request = requests[0]
            request.seed = SEED
            for attempt in range(1, TRIES + 1):
                sampler.reset()
                started = time.monotonic()
                try:
                    result = provider.generate(request)
                except Exception as exc:  # noqa: BLE001 - the engine's own errors, retried once
                    entry.setdefault("errors", []).append(f"try {attempt}: {exc}")
                    request.seed = SEED + 1
                    continue
                entry.update(
                    seconds=round(time.monotonic() - started, 1), vram_peak_mib=sampler.peak,
                    attempt=attempt, seed=request.seed, settings=result.settings,
                )  # fmt: skip
                (out / f"scene-{key}.png").write_bytes(result.png)
                break
            print(f"({key}) {entry['title']}: {json.dumps(entry, default=str)}", flush=True)
        log["generate_calls_total"] = GenerateCounter.calls
        provider.release()
    finally:
        sampler.stop()
        book.close()
        shutil.rmtree(work, ignore_errors=True)
        (out / "log.json").write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    print(f"log: {out / 'log.json'}")


if __name__ == "__main__":
    main()
