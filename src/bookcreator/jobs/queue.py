"""One generation queue per open book: runs, request limits, pause/cancel/resume and recovery.

Work runs on the queue's own threads, never on the event loop, so the UI stays responsive and the
queue works the same from a route, a test or the quit handler. Runs go one after another; the items
of an image run go up to `concurrency` at a time (one at a time for a `serial` provider such as
the GPU worker).

The request limit and the author's choices come first:
  * every provider call is counted and written down *before* it is made, and the run's limit is
    checked before every call, retries and resumed runs included;
  * a call whose outcome is unknown (an ambiguous timeout, a crash mid-request) is never repeated
    automatically, only by `retry_unknown`;
  * results become candidates and are never selected; a result whose inputs changed while it was
    being made is still kept (it simply reads as stale).

The picture check. When the run starts, `checker_factory` says whether its new scene and cover
pictures are checked (None: not, and the run behaves as before). If they are, a batch goes in
phases, one model on the graphics card at a time:

  1. making: every item is made, as before; each picture is stored at once, marked "not_checked";
  2. checking: the picture provider is released, then each new picture is checked, one at a time;
  3. remaking: the checker is released, and each version that failed is made again (a new seed;
     a remake is a request like any other, under the run's limit); then 2 runs on those. A
     version has at most `MAX_TRIES` tries. It keeps the try with the fewest problems (passed and
     "unsure" before failed; on a tie, the latest) and the others are deleted, except one the
     author chose meanwhile, which stays, marked with its own result.

Pause stops before the next check or remake, and resume goes on from there. Cancel leaves the
versions not checked yet "not_checked", and never keeps two tries of a version: a remake that is
back but not checked is deleted. A check never resumes after the app closed.

Text runs. A text run starts only when nothing else is in flight, and nothing starts while its
request is out, so a story request on the local AI engine never shares the graphics card with a
picture, a check or an older story request (one of a run that was cancelled or paused, which
stops at its next checkpoint). A text run whose work runs on the engine (`TextWork.local_gpu`)
makes the picture worker and the checker let go of the card first, as a check does; its work
unloads the story model when it ends. Its requests can stop the run (`text.base.checkpoint`) and
show their progress (`written`, `waiting`) through `text.base.run_hooks`.

Across books (`gpu`, the app's `engine.gpu.GpuLease`): the queue holds the card while its
picture worker (one that runs on this computer's card) or its checker is loaded, from the first
request of a batch, or its first check, until it lets go of them. A batch that finds the card
taken (by a story, or another book's pictures) waits, says what holds it (`progress: {"waiting":
"story" | "pictures"}`: "Waiting for the story to finish") and can be paused or cancelled while
it waits; nothing of it was asked yet. A text run that waits says so the same way.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from bookcreator.core.models import Target
from bookcreator.core.store import BookError, BookStore, atomic_write
from bookcreator.images.base import GenerationError, ImageProvider, ImageRequest, ImageResult
from bookcreator.images.checker import CastEntry
from bookcreator.jobs.details import LIMIT_STOP, item_view, timeline
from bookcreator.jobs.records import (
    FINAL_STATES,
    JOBS_DIR,
    LIVE_STATES,
    MAX_TRIES,
    CheckPhase,
    Item,
    JobState,
    Run,
    RunLog,
    TextWork,
    new_run_id,
)
from bookcreator.text.base import RunHooks, TextError, run_hooks

__all__ = ["ImageWork", "JobError", "JobNotFound", "JobQueue", "JobRunning", "JobState", "TextWork"]

log = logging.getLogger(__name__)

RETRY_BACKOFF: tuple[float, ...] = (2.0, 8.0)  # seconds before the 2nd and 3rd try
FINISH_TIMEOUT = 600.0  # the longest "finish the current item" waits (a slow picture's own limit)
_RECENT_RUNS = 10  # finished runs listed in a snapshot besides the ones that need attention

INTERRUPTED_ITEM = (
    "BookCreator closed while this picture was being made. It may have been made; "
    "check, then retry it if you want."
)
INTERRUPTED_RUN = "Interrupted when BookCreator closed. Resume to make the rest."
INTERRUPTED_TEXT = "BookCreator closed before this finished. Nothing was saved; start it again."
UNKNOWN_RUN = "Some items may or may not have been made. Check them, then retry them if you want."
UNKNOWN_KEPT = (
    "Not tried again because the run stopped first. It may or may not have been made earlier."
)

CHECK_FAILED = "The picture could not be checked"
NOT_CHECKED: dict[str, Any] = {"status": "not_checked", "problems": []}

IntSetting = int | Callable[[], int]
# What the loop does with a task: a worker makes, checks or remakes an item; "prepare" is the loop
# itself asking for a run's picture checker (outside the lock: it may ask the engine).
Action = Literal["make", "check", "remake", "prepare"]
_KEEP: Any = object()  # "leave the run's error as it is"
_NEXT_RUN: Any = object()  # `_next_of_run_locked`: nothing of this run, look at the next one


class Publisher(Protocol):
    def publish(self, book_id: str | None, event: dict[str, Any]) -> None: ...


class JobError(Exception):
    """A job action that cannot be done now. The message is for the user."""


class _TextStopped(Exception):
    """Raised by a text run's `report` when the run must not go on (cancelled, paused, quitting)."""


class _CardWaitStopped(Exception):
    """A run waiting for the graphics card was paused or cancelled, or the app quits."""


class JobRunning(JobError):
    """A text run for the same step is already waiting or running (or paused)."""


class JobNotFound(JobError):
    pass


@dataclass
class ImageWork:
    target: Target
    request: ImageRequest
    fingerprint: str  # the generation-input fingerprint the result is stored under
    label: str = ""  # what the UI calls this item; the target key if empty


def _value(setting: IntSetting) -> int:
    return max(1, int(setting() if callable(setting) else setting))


def _release(provider: Any) -> None:
    try:
        provider.release()
    except Exception:
        log.warning("Releasing the image provider failed", exc_info=True)


def _release_checker(checker: Any) -> None:
    try:
        checker.release()
    except Exception:
        log.warning("Releasing the picture checker failed", exc_info=True)


def _rank(check: dict[str, Any]) -> tuple[int, int]:
    """Lower is better: a passed or unsure try before a failed one, then fewer problems."""
    return (1 if check["status"] == "failed" else 0, len(check["problems"]))


def _result_metadata(result: ImageResult, request: ImageRequest) -> dict[str, Any]:
    return {
        "provider": result.provider,
        "model": result.model,
        "settings": result.settings,
        "usage": result.usage,
        "request_id": result.request_id,
        "seed": result.seed,
        "width": result.width,
        "height": result.height,
        "operation": request.operation,
        "prompt": request.prompt,
        "avoid": request.avoid,
        "references": [
            {"character_id": r.character_id, "role": r.role, "sha256": r.sha256}
            for r in request.references
        ],
        # one hash per input the picture was made from, to say later what changed (scenes only)
        **(
            {"fingerprint_parts": request.options["fingerprint_parts"]}
            if "fingerprint_parts" in request.options
            else {}
        ),
        # the local engine's settings (its quality counts later, between local pictures only)
        **({"local": request.options["local"]} if "local" in request.options else {}),
    }


class JobQueue:
    def __init__(
        self,
        store: BookStore,
        provider_factory: Callable[[], ImageProvider],
        hub: Publisher,
        limit: IntSetting,
        concurrency: IntSetting,
        *,
        backoff: tuple[float, ...] = RETRY_BACKOFF,
        before_local_gpu: Callable[[], None] | None = None,
        checker_factory: Callable[[], Any] | None = None,
        gpu: Any = None,
    ):
        """`before_local_gpu` is called once per batch, before the first request to a provider
        that runs on this computer's graphics card (`local_gpu`), so the local AI engine can let
        go of the card first (and again after the picture checker had it).

        `gpu` is the app's graphics card (`engine.gpu.GpuLease`), held while the picture worker
        or the checker is loaded; None (tests): no card is taken.

        `checker_factory` is asked once when a picture run with scene or cover pictures starts:
        the picture checker for its new pictures (`check(png, cast, illustration_id=)` and
        `release()`, see `images.checker.PictureChecker`), or None when they are not checked."""
        self.store = store
        self._factory = provider_factory
        self._hub = hub
        self._limit = limit
        self._concurrency = concurrency
        self._backoff = tuple(backoff)
        self._log = RunLog(store.root / JOBS_DIR)
        self._cond = threading.Condition()
        self._runs: dict[str, Run] = {}
        self._inflight = 0  # items handed to a worker thread and not yet back
        self._provider: Any = None
        self._before_local_gpu = before_local_gpu
        self._gpu_handed_over = False  # `before_local_gpu` was called for this provider
        self._checker_factory = checker_factory
        self._checker: Any = None  # the picture checker that may hold the graphics card
        self._checking = False  # a check is in flight: nothing else starts (one model on the card)
        self._texting = False  # a text request is in flight: nothing else starts (the same)
        self._gpu = gpu
        self._card: object | None = None  # this queue's hold on `gpu` (a fresh token each time)
        self._releasing = False  # the loop lets go of an idle worker and checker
        # `release_idle_gpu` (another thread) lets go of them: nothing starts until they are gone,
        # so a new picture worker never loads while the old one is still exiting
        self._swapping = False
        self._stopping = False  # quitting: nothing new starts
        self._interrupted = False  # quitting with "cancel" killed the (local) work in flight
        self._closed = False
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------- submitting

    async def submit_images(
        self, label: str, items: list[ImageWork], target: str | None = None
    ) -> str:
        """Queue a picture run. `target` says what it is for ("illustrations", "illustration:<id>",
        "character:<id>") so the UI finds its runs without reading labels; like a text run, a
        target has one live run at a time (a double click must not start it twice)."""
        if not items:
            raise JobError("There is nothing to make.")
        run = Run(
            run_id=new_run_id(),
            label=label,
            kind="images",
            target=target,
            limit=_value(self._limit),
            items=[
                Item(i, w.label or w.target.key, w.target.key, self._snapshot(w.request), w.fingerprint)
                for i, w in enumerate(items)
            ],
        )
        return await asyncio.to_thread(self._add, run)

    def capabilities(self):
        """What the image engine takes, for checking requests before any is queued. Raises
        `GenerationError` if the engine cannot be made (no key, not installed)."""
        with self._cond:
            provider = self._provider
        if provider is not None:
            return provider.capabilities
        provider = self._factory()
        try:
            return provider.capabilities
        finally:
            _release(provider)

    def live_usage(self) -> tuple[set[str], set[str]]:
        """What unfinished runs (waiting, running or paused) still depend on: their ids (the
        candidates they made carry them) and the book files their requests will read."""
        runs: set[str] = set()
        files: set[str] = set()
        with self._cond:
            for run in self._runs.values():
                if run.state not in LIVE_STATES and run.state != "paused":
                    continue
                runs.add(run.run_id)
                for item in run.items:
                    for ref in (item.request or {}).get("references", []):
                        if ref.get("in_book"):
                            files.add(ref["path"])
        return runs, files

    def pending_targets(self) -> set[str]:
        """The target keys of pictures that unfinished runs (waiting, running or paused) have yet
        to make: they are on their way, so nothing else should start them again."""
        found: set[str] = set()
        with self._cond:
            for run in self._runs.values():
                if run.kind != "images" or (run.state not in LIVE_STATES and run.state != "paused"):
                    continue
                found |= {i.target for i in run.items if i.target and i.state in ("pending", "running")}
        return found

    def _snapshot(self, request: ImageRequest) -> dict[str, Any]:
        """The request as stored in the run record: references inside the book are relative,
        so the run still resumes after the book folder moved (the SHA-256 still guards them)."""
        data = request.to_dict()
        root = self.store.root.resolve()
        for ref in data["references"]:
            try:
                ref["path"] = Path(ref["path"]).resolve().relative_to(root).as_posix()
            except ValueError:
                continue  # outside the book: kept as it is
            ref["in_book"] = True
        return data

    def _request(self, data: dict[str, Any]) -> ImageRequest:
        data = copy.deepcopy(data)
        for ref in data.get("references", []):
            if ref.pop("in_book", False):
                ref["path"] = str(self.store.root / ref["path"])
        return ImageRequest.from_dict(data)

    async def submit_text(self, label: str, work: TextWork) -> str:
        run = Run(
            new_run_id(), label, "text", _value(self._limit), [Item(0, label)], text=work,
            target=work.kind,
        )
        return await asyncio.to_thread(self._add, run)

    def _add(self, run: Run) -> str:
        with self._cond:
            self._check_open()
            if run.target is not None and any(
                other.target == run.target and (other.state in LIVE_STATES or other.state == "paused")
                for other in self._runs.values()
            ):
                # checked under the lock that adds the run, so two quick requests cannot both start
                raise JobRunning(
                    f"The {run.target} is already being generated."
                    if run.kind == "text"
                    else "These pictures are already being made. Wait for them, or cancel that "
                    "run, then try again."
                )
            while run.run_id in self._runs or self._log.path(run.run_id).exists():
                run.run_id = new_run_id()
            self._log.append(run.run_id, run.created_event())
            self._runs[run.run_id] = run
            self._changed(run)
            self._start_locked()
            self._cond.notify_all()
        return run.run_id

    def _check_open(self) -> None:
        if self._closed:
            raise JobError("This book is closed.")
        if self._stopping:
            raise JobError("BookCreator is quitting; nothing new can start.")
        if self.store.read_only:
            raise JobError("This book is open read-only, so nothing can be generated here.")

    # --------------------------------------------------------------- controls

    def _chosen_locked(self, run_id: str | None) -> list[Run]:
        if run_id is None:
            return list(self._runs.values())
        run = self._runs.get(run_id)
        if run is None:
            raise JobNotFound(f"No run {run_id!r} in this book.")
        return [run]

    def pause(self, run_id: str | None = None) -> None:
        """Stop after the requests in flight (of one run, or of all); their results still land."""
        with self._cond:
            for run in self._chosen_locked(run_id):
                if run.state in LIVE_STATES:
                    self._set_run_locked(run, "paused")
            self._cond.notify_all()

    def resume(self, run_id: str | None = None) -> None:
        with self._cond:
            self._check_open()
            for run in self._chosen_locked(run_id):
                if run.state == "paused":
                    self._set_run_locked(run, "pending", None)
            self._start_locked()
            self._cond.notify_all()

    def cancel(self, run_id: str | None = None) -> None:
        """Drop the work that has not started (of one run, or of all). Requests in flight
        finish and are kept."""
        with self._cond:
            for run in self._chosen_locked(run_id):
                if run.state in LIVE_STATES or run.state == "paused":
                    for item in run.items:
                        if item.state == "pending":
                            self._drop_locked(run, item)
                    self._set_run_locked(run, "cancelled")
            self._cond.notify_all()

    def retry_unknown(self, run_id: str) -> None:
        """Try the items whose outcome is unknown again. Only ever on the author's request."""
        with self._cond:
            self._check_open()
            run = self._runs.get(run_id)
            if run is None:
                raise JobNotFound(f"No run {run_id!r} in this book.")
            if run.kind == "text":
                raise JobError("Text work cannot be retried from here; start it again.")
            unknown = [item for item in run.items if item.state == "unknown"]
            if not unknown:
                raise JobError("Nothing in this run needs retrying.")
            left = run.limit - run.requests - sum(i.state == "pending" for i in run.items)
            if left < len(unknown):
                raise JobError(
                    f"This run has {max(left, 0)} requests left under its limit of {run.limit}, "
                    f"not enough to try {len(unknown)} again. Make them in a new run instead."
                )
            for item in unknown:
                self._set_item_locked(run, item, "pending", retrying_unknown=True)
            if run.state != "paused" and run.state not in LIVE_STATES:
                self._set_run_locked(run, "pending", None)
            self._start_locked()
            self._cond.notify_all()

    def stop(self, mode: Literal["finish", "cancel"], timeout: float = FINISH_TIMEOUT) -> None:
        """For quitting. "finish": nothing new starts, and this returns once the requests in
        flight are done (they stay resumable), or after `timeout` (0: return at once and call
        `wait_stopped` later). "cancel": drop pending work and interrupt what can be
        interrupted (local work); returns at once."""
        if mode == "finish":
            self.pause()
            with self._cond:
                self._stopping = True
                self._cond.notify_all()
            if timeout > 0:
                self.wait_stopped(timeout)
            return
        with self._cond:
            self._stopping = True
            provider = self._provider
            interrupt = getattr(provider, "interrupt", None)
            # Only work we stopped ourselves counts as cancelled; a request that fails now may
            # still have been made, so it keeps its "unknown".
            self._interrupted = callable(interrupt)
        self.cancel()
        if callable(interrupt):
            try:
                interrupt()
            except Exception:
                log.warning("Interrupting the image provider failed", exc_info=True)

    def wait_stopped(self, timeout: float) -> bool:
        """Wait until no request is in flight. False if `timeout` ran out first."""
        with self._cond:
            if self._cond.wait_for(lambda: self._inflight == 0, max(timeout, 0)):
                return True
        log.warning("Gave up waiting for the current item after %s s", timeout)
        return False

    def release_provider(self) -> bool:
        """Let go of the provider (and GPU memory) if nothing is in flight. False if busy."""
        with self._cond:
            if self._inflight:
                return False
            provider, self._provider = self._provider, None
        if provider is not None:
            _release(provider)
        self._drop_card_if_free()
        return True

    def release_idle_gpu(self) -> bool:
        """For a story model of any book: let go of the picture worker and the checker (and of
        the card) unless pictures are being made or checked here, also while other work runs
        (an export). Returns once they have left the card. False when pictures are going.
        Nothing of this queue starts meanwhile (`_swapping`), so its next batch never loads a new
        picture worker while the old one is still exiting."""
        with self._cond:
            if self._checking or self._making_pictures_locked():
                return False
            if self._swapping or self._releasing:  # being let go already: wait until they are gone
                self._cond.wait_for(lambda: not (self._swapping or self._releasing))
                return True
            provider, self._provider = self._provider, None
            checker, self._checker = self._checker, None
            if provider is not None or checker is not None:
                self._gpu_handed_over = False
            self._swapping = True
        try:
            if checker is not None:
                _release_checker(checker)
            if provider is not None:
                _release(provider)
            self._drop_card_if_free()
        finally:
            with self._cond:
                self._swapping = False
                self._cond.notify_all()  # the loop looks again
        return True

    # ------------------------------------------------------------- the graphics card

    def _hold_card(self, run: Run) -> bool:
        """Take the app's graphics card for this queue (at once if it holds it). While a story
        has it, the run waits and says so; False when the run was paused, cancelled or the app
        quits meanwhile (nothing was asked)."""
        if self._gpu is None:
            return True
        with self._cond:
            if self._card is not None:
                return True
        token = object()

        def check() -> None:
            with self._cond:
                if self._closed or self._stopping or run.state not in LIVE_STATES:
                    raise _CardWaitStopped

        def waiting(holder: str | None) -> None:
            with self._cond:
                if self._closed:
                    return
                run.progress = {"waiting": holder} if holder else None
                self._changed(run)

        try:
            self._gpu.acquire(token, "pictures", check=check, waiting=waiting)
        except _CardWaitStopped:
            return False
        with self._cond:
            if self._card is None and not self._closed:
                self._card = token
                return True
        self._gpu.release(token)  # held already meanwhile (or closed)
        with self._cond:
            return self._card is not None

    def _drop_card_if_free(self) -> None:
        """Give the card back once nothing of this queue holds it: no checker, no picture worker
        of this computer's card, no check in flight."""
        with self._cond:
            if (
                self._card is None
                or self._checking
                or self._checker is not None
                or getattr(self._provider, "local_gpu", False)
            ):
                return
            token, self._card = self._card, None
        if self._gpu is not None:
            self._gpu.release(token)

    def close(self) -> None:
        """Stop for good and release the provider. Results still in flight are not stored; the
        next reconcile sorts them out."""
        with self._cond:
            if self._closed:
                return
            self._closed = self._stopping = True
            provider, self._provider = self._provider, None
            checker, self._checker = self._checker, None
            card, self._card = self._card, None
            thread = self._thread
            self._cond.notify_all()
        if checker is not None:
            _release_checker(checker)
        if provider is not None:
            interrupt = getattr(provider, "interrupt", None)
            if callable(interrupt):
                try:
                    interrupt()
                except Exception:
                    log.warning("Interrupting the image provider failed", exc_info=True)
            _release(provider)
        if card is not None and self._gpu is not None:
            self._gpu.release(card)
        if thread is not None and thread is not threading.current_thread():
            thread.join(5)

    # ------------------------------------------------------------- inspecting

    def making_pictures(self) -> bool:
        """True while a picture run of this book goes (it has started and is not paused or over)
        or a picture request of one is still in flight: the graphics card is the pictures'."""
        with self._cond:
            return self._making_pictures_locked()

    def _making_pictures_locked(self) -> bool:
        return any(
            r.kind == "images"
            and (r.state == "running" or any(i.state == "running" or i.busy for i in r.items))
            for r in self._runs.values()
        )

    def has_active(self) -> bool:
        """True while something is running or waiting to run (paused work is not active)."""
        with self._cond:
            return self._inflight > 0 or self._busy_locked()

    def wait_idle(self, timeout: float | None = None) -> bool:
        """Block until nothing runs or waits and the provider is released. False on timeout."""
        with self._cond:
            return self._cond.wait_for(self._idle_locked, timeout)

    def snapshot(self) -> dict[str, Any]:
        with self._cond:
            runs = list(self._runs.values())
            recent = {r.run_id for r in runs[-_RECENT_RUNS:]}
            shown = [
                r
                for r in runs
                if r.run_id in recent or r.state not in FINAL_STATES or r.state == "unknown"
            ]
            counts: dict[str, int] = {}
            for run in shown:
                for item in run.items:
                    counts[item.state] = counts.get(item.state, 0) + 1
            return {
                "active": self._inflight > 0 or self._busy_locked(),
                "runs": [r.summary() for r in shown],
                "counts": counts,
                "current": [
                    {"run_id": r.run_id, "label": item.label}
                    for r in shown
                    for item in r.items
                    if item.state == "running" or item.busy
                ],
                "errors": [
                    {"run_id": r.run_id, "label": r.label, "error": r.error}
                    for r in shown
                    if r.error
                ],
            }

    def run_items(self, run_id: str) -> list[dict[str, Any]]:
        with self._cond:
            run = self._runs.get(run_id)
            if run is None:
                raise JobNotFound(f"No run {run_id!r} in this book.")
            return [
                {
                    "index": item.index,
                    "label": item.label,
                    "target": item.target,
                    "state": item.state,
                    "error": item.error,
                    "candidate": item.candidate,
                }
                for item in run.items
            ]

    def details(self, run_id: str) -> dict[str, Any]:
        """One run with its history: what happened and when (`timeline`), and each item with its
        outcome and where to open it (`items`). For the activity panel."""
        with self._cond:
            run = self._runs.get(run_id)
            if run is None:
                raise JobNotFound(f"No run {run_id!r} in this book.")
            # read under the lock: every event is written under it, so the history and the
            # summary are of the same moment
            if not self._log.path(run_id).exists():
                raise JobNotFound(f"The record of run {run_id!r} is no longer there.")
            events = self._log.events(run_id)
            return {
                "run": run.summary(),
                "timeline": timeline(events, run.kind, len(run.items), run.created_at),
                "items": [item_view(run, item) for item in run.items],
            }

    def _busy_locked(self) -> bool:
        return not self._stopping and any(r.state in LIVE_STATES for r in self._runs.values())

    def _idle_locked(self) -> bool:
        if self._inflight:
            return False
        if self._closed:
            return True
        return (
            not self._busy_locked()
            and self._provider is None
            and self._checker is None
            and not self._releasing
            and not self._swapping
        )

    # ------------------------------------------------------- state and events

    def _record(self, run: Run, event: dict[str, Any]) -> str:
        return self._log.append(run.run_id, event)

    def _changed(self, run: Run) -> None:
        run.seq += 1
        try:
            self._hub.publish(self.store.spec.id, {"type": "job", **run.summary()})
        except Exception:
            log.warning("Publishing a job event failed", exc_info=True)

    def _set_run_locked(self, run: Run, state: JobState, error: str | None = _KEEP) -> None:
        run.state = state
        if error is not _KEEP:
            run.error = error
        at = self._record(run, {"event": "run", "state": state, "error": run.error})
        run.ended_at = at if state in FINAL_STATES else None
        if state in FINAL_STATES:
            self._end_checks_locked(run)
        self._changed(run)

    def _set_item_locked(
        self,
        run: Run,
        item: Item,
        state: str,
        error: str | None = None,
        candidate: str | None = None,
        retrying_unknown: bool = False,
    ) -> None:
        item.state = state  # type: ignore[assignment]
        item.error = error
        item.candidate = candidate or item.candidate
        item.retrying_unknown = retrying_unknown
        event = {
            "event": "item",
            "item": item.index,
            "state": state,
            "error": error,
            "candidate": item.candidate,
        }
        if retrying_unknown:
            event["retrying_unknown"] = True
        self._record(run, event)
        self._changed(run)

    def _drop_locked(self, run: Run, item: Item) -> None:
        """Take a waiting item out of the run. One queued again after an unknown outcome keeps
        its "unknown": it may still have been made the first time."""
        if item.retrying_unknown:
            self._set_item_locked(run, item, "unknown", UNKNOWN_KEPT)
        else:
            self._set_item_locked(run, item, "cancelled")

    def _stop_run_locked(self, run: Run, message: str) -> None:
        """Fail the run: what has not started is dropped; requests in flight still land."""
        for item in run.items:
            if item.state == "pending":
                self._drop_locked(run, item)
        self._set_run_locked(run, "failed", message)

    def _settle_locked(self, run: Run) -> None:
        """Give a run whose items are all finished its final state."""
        if run.state not in LIVE_STATES and run.state != "paused":
            return
        if any(item.state in ("pending", "running") or item.stage or item.busy for item in run.items):
            return  # still to make, or to check or remake
        failed = [item for item in run.items if item.state == "failed"]
        if run.count("unknown"):
            self._set_run_locked(run, "unknown", UNKNOWN_RUN)
        elif failed:
            if run.kind == "text":
                message = failed[0].error
            else:
                message = f"{len(failed)} of {len(run.items)} could not be made: {failed[0].error}"
            self._set_run_locked(run, "failed", message)
        elif run.count("cancelled"):
            self._set_run_locked(run, "cancelled", None)
        else:
            self._set_run_locked(run, "complete", None)

    # -------------------------------------------------------------- scheduling

    def _start_locked(self) -> None:
        if self._closed or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._loop, name="bookcreator-jobs", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        """Hand out the work. An error here (a run log that cannot be written: a full disk, a
        removed drive) fails the run it came from and the loop goes on, so one bad write never
        leaves the book's queue (or its check gate) stuck until the book is reopened."""
        while True:
            try:
                if self._loop_once():
                    return
            except Exception:  # not one run's: keep serving, without spinning on it
                log.exception("The job queue hit an unexpected error")
                with self._cond:
                    self._releasing = False
                    self._cond.notify_all()  # whoever waits for the release looks again
                    if not self._closed:
                        self._cond.wait(1.0)

    def _loop_once(self) -> bool:
        """One turn of the loop. True when the queue is closed."""
        idle_provider = idle_checker = None
        with self._cond:
            if self._closed:
                return True
            task = self._next_locked()
            if task is None:
                if (
                    self._inflight
                    or (self._provider is None and self._checker is None)
                    or self._busy_locked()
                ):
                    self._cond.wait()
                    return False
                idle_provider, self._provider = self._provider, None
                idle_checker, self._checker = self._checker, None
                if idle_checker is not None:
                    self._gpu_handed_over = False
                self._releasing = True
            elif task[2] != "prepare":
                self._inflight += 1
        if task is None:
            # the batch is over (or paused): free the GPU worker or HTTP client, and the checker
            if idle_checker is not None:
                _release_checker(idle_checker)
            if idle_provider is not None:
                _release(idle_provider)
            self._drop_card_if_free()
            with self._cond:
                self._releasing = False
                self._cond.notify_all()
            return False
        run, item, action = task
        if action == "prepare":
            try:
                self._prepare_checks(run)
            except Exception as exc:
                with self._cond:
                    self._break_run_locked(run, exc)
            return False
        try:
            threading.Thread(
                target=self._work, args=(run, item, action), name="bookcreator-job-item", daemon=True
            ).start()
        except Exception as exc:  # no thread to be had: the work never started
            with self._cond:
                self._inflight -= 1
                self._unstart_locked(item, action)
                self._break_run_locked(run, exc)
        return False

    def _next_locked(self) -> tuple[Run, Item, Action] | None:
        """The next item to start, and what to do with it, if any may start now. Runs go strictly
        one after another; a run's checks and remakes come after all its items are made, one at
        a time.

        One gate for the whole queue, whatever run the work is of (a paused or cancelled run's
        work in flight still finishes): nothing starts while a check is in flight or while
        `release_idle_gpu` lets go of the worker and the checker, and a check or a remake starts
        only when nothing else is in flight. So the checker and the picture model
        never hold the card together, and the provider is never let go under a request."""
        if self._stopping or self._checking or self._texting or self._swapping:
            return None
        for run in list(self._runs.values()):
            if run.state not in LIVE_STATES:
                continue
            try:
                found = self._next_of_run_locked(run)
            except Exception as exc:
                self._break_run_locked(run, exc)
                continue
            if found is not _NEXT_RUN:
                return found
        return None

    def _next_of_run_locked(self, run: Run) -> Any:
        """`_next_locked` for one live run: its task, None (nothing may start now), or
        `_NEXT_RUN` (nothing of this run; look at the next one)."""
        running = run.count("running") + sum(i.busy for i in run.items)
        item = next((i for i in run.items if i.state == "pending"), None)
        action: Action = "make"
        if run.kind == "images" and self._wants_checker_locked(run):
            return run, item, "prepare"  # type: ignore[return-value]
        if item is None:
            if running or (self._inflight and any(i.stage for i in run.items)):
                return None  # its checks and remakes wait for what is in flight
            found = self._next_check_locked(run)
            if found is None:
                self._settle_locked(run)
                return _NEXT_RUN
            item, action = found
        if run.kind == "images":
            if action != "check" and not self._ensure_provider_locked(run):
                return _NEXT_RUN
            serial = getattr(self._provider, "serial", False)
            if action == "make" and running >= (1 if serial else _value(self._concurrency)):
                return None
        elif running or self._inflight:
            return None  # a text run starts when nothing else is in flight (a paused run's picture)
        if action == "make":
            item.state = "running"  # written down as such with the request, right before it
            self._texting = run.kind == "text"
        else:
            item.busy = True
            self._checking = action == "check"
        try:
            if run.state != "running":
                self._set_run_locked(run, "running", None)
            else:
                self._changed(run)
        except Exception:
            self._unstart_locked(item, action)  # it never reaches a worker
            raise
        return run, item, action

    def _unstart_locked(self, item: Item, action: Action) -> None:
        """Undo the marks of a task that was handed out but never started."""
        if action == "make":
            self._texting = False  # nothing else starts while a text item is out: this was it
            if item.state == "running":
                item.state = "pending"
        else:
            item.busy = False
            if action == "check":
                self._checking = False

    def _break_run_locked(self, run: Run, exc: Exception) -> None:
        """The queue could not go on with `run` (`exc`, most likely its log could not be
        written): fail it in plain words. What has not started is dropped; work in flight still
        lands. If even that cannot be written, the run ends in memory (a reopen reads its log)."""
        log.error("The job queue could not go on with run %s", run.run_id, exc_info=exc)
        if isinstance(exc, OSError):
            message = f"Cannot write to the book's jobs folder: {exc.strerror or exc}."
        else:
            message = f"The job queue stopped this run after an unexpected error ({type(exc).__name__})."
        self._cond.notify_all()  # whoever waits for the queue to be idle looks again
        try:
            self._stop_run_locked(run, message)
            return
        except Exception:
            log.exception("Cannot write the job record")
        for item in run.items:
            if item.state == "pending":
                item.state = "unknown" if item.retrying_unknown else "cancelled"
        run.state, run.error = "failed", message
        try:
            self._end_checks_locked(run)
        except Exception:
            log.exception("Cannot end the checks of run %s", run.run_id)
        self._changed(run)

    def _ensure_provider_locked(self, run: Run) -> bool:
        """Make the image provider if there is none. False (and the run failed) if it cannot be."""
        if self._provider is not None:
            return True
        self._gpu_handed_over = False
        try:
            self._provider = self._factory()
        except GenerationError as exc:
            self._stop_run_locked(run, exc.message)
            return False
        except Exception as exc:
            log.exception("The image provider could not be created")
            self._stop_run_locked(run, f"The image engine could not start ({type(exc).__name__}).")
            return False
        return True

    # ------------------------------------------------------------ the picture check

    def _wants_checker_locked(self, run: Run) -> bool:
        """True the first time a picture run with something to check starts in this session: its
        picture checker is to be asked for (`_prepare_checks`; the setting is read once, then)."""
        if run.check_started:
            return False
        run.check_started = True
        if run.check is False or self._checker_factory is None or not any(i.checkable for i in run.items):
            run.check = bool(run.check)
            return False
        return True

    def _prepare_checks(self, run: Run) -> None:
        """Ask for the run's picture checker, on the loop thread and outside the lock (it may ask
        the engine over HTTP), so pause, cancel and the rest answer meanwhile. Nothing of the run
        starts before it is known; a run that starts checked says so in its log ("making")."""
        try:
            checker = self._checker_factory() if self._checker_factory is not None else None
        except Exception:
            log.warning("The picture checker could not be made; pictures are not checked", exc_info=True)
            checker = None
        with self._cond:
            if self._closed:
                return
            run.checker = checker
            if run.check is None:  # a new run (one resumed after a restart keeps what it was)
                run.check = checker is not None
                if run.check and run.state not in FINAL_STATES:
                    self._phase_locked(run, "making", 1, len(run.items))
            self._cond.notify_all()

    def _phase_locked(self, run: Run, phase: CheckPhase, tries: int, count: int) -> None:
        run.phase, run.phase_try = phase, tries
        self._record(run, {"event": "phase", "phase": phase, "try": tries, "count": count})

    def _next_check_locked(self, run: Run) -> tuple[Item, Action] | None:
        """The next check or remake of a run whose items are all made. The remakes of a round
        are all made before their checks start, so the graphics card changes hands once each way."""
        if run.checker is None:
            for item in run.items:
                item.stage = None
            return None
        checks = [i for i in run.items if i.stage == "check"]
        remakes = [i for i in run.items if i.stage == "remake"]
        if remakes and (run.phase == "remaking" or not checks):
            tries = min(i.tries for i in remakes) + 1
            if (run.phase, run.phase_try) != ("remaking", tries):
                self._phase_locked(run, "remaking", tries, len(remakes))
            return remakes[0], "remake"
        if checks:
            tries = max(i.tries for i in checks)
            if (run.phase, run.phase_try) != ("checking", tries):
                self._phase_locked(run, "checking", tries, len(checks))
            return checks[0], "check"
        return None

    def _do_check(self, run: Run, item: Item) -> None:
        """Check the item's newest try (the picture model lets go of the card first)."""
        if not self._hold_card(run):
            return  # stopped while a story had the card: the check waits (or is not done)
        with self._cond:
            if self._closed:
                return
            tried = item.trial or item.candidate or ""
            checker = run.checker
            provider, self._provider = self._provider, None
            self._checker = checker
        if provider is not None:
            _release(provider)
        found = self._candidate(item, tried)
        if found is None:  # deleted meanwhile: nothing to check
            with self._cond:
                item.stage = None
                if item.trial == tried:
                    item.trial = None
            return
        options = (item.request or {}).get("options") or {}
        illustration_id = options.get("illustration_id") or (item.target or "").partition("/")[2]
        try:
            cast = [CastEntry(**entry) for entry in options.get("check_cast") or []]
            result = checker.check(self.store.path(found.path), cast, illustration_id=illustration_id)
            check = {"status": result.status, "problems": [str(p) for p in result.problems]}
            if check["status"] not in ("passed", "failed", "unsure"):
                raise ValueError(f"unknown check status {check['status']!r}")
        except GenerationError as exc:
            check = {"status": "unsure", "problems": [f"{CHECK_FAILED}: {exc.message}"]}
        except Exception as exc:
            log.exception("The picture checker failed unexpectedly")
            check = {"status": "unsure", "problems": [f"{CHECK_FAILED}: {str(exc) or type(exc).__name__}"]}
        with self._cond:
            if self._closed:
                return  # not recorded: it reads "not_checked" on reopen
            self._record_check_locked(run, item, tried, check)

    def _candidate(self, item: Item, candidate_id: str) -> Any:
        try:
            return next((c for c in self.store.candidates(item.target or "") if c.id == candidate_id), None)
        except BookError:
            return None

    def _record_check_locked(self, run: Run, item: Item, tried: str, check: dict[str, Any]) -> None:
        """Keep the better of the kept try and the one just checked; delete the other."""
        tries = item.tries
        own = {**check, "tries": tries}
        loser: tuple[str, dict[str, Any]] | None = None
        if item.trial != tried or item.check is None or not item.candidate:
            kept, kept_check, kept_try = tried, own, tries  # the version's first check
        else:
            before = {**item.check, "tries": item.kept_try}
            if _rank(own) <= _rank(before):  # on a tie the latest stays
                kept, kept_check, kept_try, loser = tried, own, tries, (item.candidate, before)
            else:
                kept, kept_check, kept_try, loser = item.candidate, before, item.kept_try, (tried, own)
        result = {"status": kept_check["status"], "problems": list(kept_check["problems"]), "tries": tries}
        # written down first: what the log says is kept is what a reopen keeps
        self._record(run, {"event": "check", "item": item.index, **result, "candidate": kept})
        item.check, item.candidate, item.kept_try, item.trial = result, kept, kept_try, None
        self._set_check_locked(item, kept, result)
        if loser is not None:
            self._discard_locked(item, loser[0], loser[1])
        live = run.state in LIVE_STATES or run.state == "paused"
        remake = result["status"] == "failed" and tries < MAX_TRIES and live
        item.stage = "remake" if remake else None
        self._changed(run)

    def _set_check_locked(self, item: Item, candidate_id: str, check: dict[str, Any]) -> None:
        try:
            self.store.update_candidate_metadata(item.target or "", candidate_id, {"check": check})
        except BookError as exc:
            log.warning("Cannot save the check of %s: %s", item.label, exc)

    def _discard_locked(self, item: Item, candidate_id: str, own: dict[str, Any] | None = None) -> None:
        """Delete a try that is not kept. One the author chose stays, marked with its own result
        (`own`; an unchecked one stays "not_checked")."""
        try:
            self.store.delete_candidate(item.target or "", candidate_id)
        except BookError as exc:
            log.info("Keeping try %s of %s: %s", candidate_id, item.label, exc)
            if own is not None:
                self._set_check_locked(item, candidate_id, own)

    def _end_checks_locked(self, run: Run) -> None:
        """The run ended (cancelled, failed or done): no more checks or remakes. A remake that is
        back but not checked goes, so a version never keeps two tries. An item whose check or
        remake is in flight is settled when that is back."""
        for item in run.items:
            if item.busy:
                continue
            item.stage = None
            if item.trial is not None and not self._closed:
                self._discard_locked(item, item.trial)
            item.trial = None

    def _recover_checks_locked(self, run: Run) -> None:
        """After a restart: a version of a checked run keeps one try, the one its log names, with
        the check its log says (nothing is checked now: an unchecked one stays "not_checked")."""
        for item in run.items:
            if not item.checkable or not item.candidate:
                continue
            try:
                stored = self.store.candidates(item.target or "")
            except BookError:
                continue
            for candidate in stored:
                meta = candidate.metadata
                if (
                    candidate.id != item.candidate
                    and meta.get("run_id") == run.run_id
                    and meta.get("item") == item.index
                    and isinstance(meta.get("check"), dict)
                ):
                    self._discard_locked(item, candidate.id)
            kept = next((c for c in stored if c.id == item.candidate), None)
            if item.check is not None and kept is not None and kept.metadata.get("check") != item.check:
                self._set_check_locked(item, kept.id, item.check)

    def _work(self, run: Run, item: Item, action: Action = "make") -> None:
        try:
            if run.kind == "text":
                self._do_text(run, item)
            elif action == "check":
                self._do_check(run, item)
            else:
                self._do_image(run, item, remake=action == "remake")
        except Exception:
            log.exception("A job item failed unexpectedly")
            with self._cond:
                if action != "make":
                    item.stage = None  # this version is not checked or remade any further
                elif not self._closed and item.state == "running":
                    try:
                        self._set_item_locked(
                            run,
                            item,
                            "unknown",
                            "Something went wrong while making this item. Check it, then retry "
                            "it if you want.",
                        )
                    except OSError:
                        log.exception("Cannot write the job record")
        finally:
            with self._cond:
                item.busy = False
                if action == "check":
                    self._checking = False
                if run.kind == "text":
                    self._texting = False
                if action != "make" and run.state in FINAL_STATES:
                    item.stage = None
                self._inflight -= 1
                if not self._closed:
                    try:
                        self._settle_locked(run)
                    except OSError:
                        log.exception("Cannot write the job record")
                    self._unstage_locked(run)
                self._cond.notify_all()

    def _may_call_locked(self, run: Run, item: Item, attempt: int, tries: int = 1) -> bool:
        """Count and write down the next call, or settle the item and say no. `tries` > 1: a
        remake of an item that is made (it stays made whatever happens here)."""
        remake = tries > 1
        if self._closed:
            return False
        if run.state not in LIVE_STATES and run.state != "paused":
            if remake:
                item.stage = None
            else:
                self._drop_locked(run, item)  # the run was cancelled or stopped
            return False
        if run.state == "paused" or self._stopping:
            if not remake:  # not called yet (or only failed transiently): it simply waits
                item.state = "pending"
            self._changed(run)
            return False
        if run.requests >= run.limit and remake:
            for other in run.items:  # no remake left: each failed version keeps its best try
                if other.stage == "remake":
                    other.stage = None
            self._changed(run)
            return False
        if run.requests >= run.limit:
            item.state = "pending"
            left = sum(i.state == "pending" and not i.retrying_unknown for i in run.items)
            message = f"{LIMIT_STOP} of {run.limit} requests."
            if left:
                message += f" {left} not made; start them again as a new run if you want them."
            self._stop_run_locked(run, message)
            return False
        event: dict[str, Any] = {"event": "request", "item": item.index, "attempt": attempt}
        if remake:
            event["try"] = tries
        try:  # written down first: a call that cannot be counted is not made
            self._record(run, event)
        except OSError as exc:
            log.exception("Cannot write the job record")
            if remake:
                item.stage = None
            else:
                item.state = "pending"
            self._stop_run_locked(run, f"Cannot write to the book's jobs folder: {exc.strerror}.")
            return False
        run.requests += 1
        self._changed(run)
        return True

    def _do_image(self, run: Run, item: Item, remake: bool = False) -> None:
        """Make the item's picture, or (`remake`) make it again with a new seed."""
        assert item.request is not None and item.target is not None
        request = self._request(item.request)
        tries = item.tries + 1 if remake else 1
        if remake:
            request.seed = None  # the provider picks a new one
        with self._cond:
            on_card = getattr(self._provider, "local_gpu", False)
        if on_card and not self._hold_card(run):
            with self._cond:  # stopped while a story had the card: nothing was asked
                if self._closed:
                    return
                if remake:
                    pass  # its stage stays: a resumed run remakes it (a cancelled one settles it)
                elif run.state == "cancelled":
                    self._set_item_locked(run, item, "cancelled")
                elif item.state == "running":
                    item.state = "pending"
                    self._changed(run)
            return
        attempt = 0
        while True:
            with self._cond:
                if not self._may_call_locked(run, item, attempt + 1, tries):
                    return
                attempt += 1
                checker, self._checker = self._checker, None  # the checker lets go of the card first
                if checker is not None:
                    self._gpu_handed_over = False
                provider = self._provider
                hand_over = (
                    self._before_local_gpu is not None
                    and getattr(provider, "local_gpu", False)
                    and not self._gpu_handed_over
                )
                if hand_over:
                    self._gpu_handed_over = True
            if checker is not None:
                _release_checker(checker)
                self._drop_card_if_free()  # a provider that does not use the card needs none
            if hand_over:
                self._hand_over_gpu()
            try:
                result = provider.generate(request)
            except GenerationError as exc:
                error = exc
            except Exception as exc:
                log.exception("The image provider failed unexpectedly")
                error = GenerationError(
                    f"The image engine failed unexpectedly ({type(exc).__name__}). The picture "
                    "may or may not have been made.",
                    "unknown",
                )
            else:
                self._commit(run, item, request, result, tries)
                return
            with self._cond:
                if self._closed:
                    return
                if remake:
                    if self._remake_failed_locked(run, item, error, attempt):
                        continue
                    return
                if self._interrupted and run.state == "cancelled":
                    self._set_item_locked(run, item, "cancelled")  # we stopped it ourselves
                elif error.kind == "transient" and attempt <= len(self._backoff):
                    item.error = error.message
                    self._record(run, {"event": "retry", "item": item.index, "error": error.message})
                    self._changed(run)
                    self._cond.wait_for(
                        lambda: self._stopping or run.state in ("cancelled", "paused"),
                        self._backoff[attempt - 1],
                    )
                    continue
                elif error.kind == "transient":
                    self._set_item_locked(
                        run, item, "failed", f"{error.message} (gave up after {attempt} tries)"
                    )
                elif error.kind == "unknown":
                    self._set_item_locked(run, item, "unknown", error.message)
                else:  # auth or invalid: nothing else in this run can work either
                    self._set_item_locked(run, item, "failed", error.message)
                    self._stop_run_locked(run, error.message)
                return

    def _remake_failed_locked(self, run: Run, item: Item, error: GenerationError, attempt: int) -> bool:
        """A remake did not come back. True to try it again (a transient error, after the backoff);
        otherwise the version keeps its best try, and an error that no request can get past
        (auth, invalid) stops the run."""
        if self._interrupted and run.state == "cancelled":
            item.stage = None
            return False
        if error.kind == "transient" and attempt <= len(self._backoff):
            self._record(run, {"event": "retry", "item": item.index, "error": error.message, "try": item.tries + 1})
            self._changed(run)
            self._cond.wait_for(
                lambda: self._stopping or run.state in ("cancelled", "paused"), self._backoff[attempt - 1]
            )
            return True
        item.stage = None
        self._set_item_locked(run, item, "complete", f"It could not be made again: {error.message}")
        if error.kind in ("auth", "invalid"):
            self._stop_run_locked(run, error.message)
        return False

    def _hand_over_gpu(self) -> None:
        """Let the local AI engine free the graphics card before the picture worker loads."""
        assert self._before_local_gpu is not None
        try:
            self._before_local_gpu()
        except Exception:  # the pictures matter more than the hand-off
            log.warning("Could not free the graphics card for the picture worker", exc_info=True)

    def _commit(
        self, run: Run, item: Item, request: ImageRequest, result: ImageResult, tries: int = 1
    ) -> None:
        """Stage the result, then store it as a candidate (never selected). In a checked run it
        is stored "not_checked" and waits for its check; `tries` > 1: it is a remake."""
        staging = self._log.staging(run.run_id)
        png, meta = staging / f"{item.index}.png", staging / f"{item.index}.json"
        checked = run.checker is not None and item.checkable
        metadata = {
            **_result_metadata(result, request),
            "fingerprint": item.fingerprint,
            "run_id": run.run_id,
            "item": item.index,
            **({"check": {**NOT_CHECKED, "tries": tries}} if checked else {}),
        }
        try:
            atomic_write(meta, json.dumps(metadata, ensure_ascii=False))
            atomic_write(png, result.png)
        except OSError as exc:
            with self._cond:
                if not self._closed:
                    if tries > 1:
                        self._remake_lost_locked(run, item, f"it could not be saved: {exc}")
                    else:
                        self._set_item_locked(
                            run, item, "failed", f"The picture came back but could not be saved: {exc}"
                        )
            return
        with self._cond:
            if self._closed:
                return  # staged: the next reconcile stores it (a remake: deletes it)
        try:
            candidate = self.store.add_candidate(Target.parse(item.target or ""), png, metadata)
        except (BookError, OSError, ValueError) as exc:
            with self._cond:
                if self._closed:
                    return  # still staged: the next reconcile stores it
                if tries > 1:
                    self._remake_lost_locked(run, item, f"it could not be saved ({exc})")
                    return
                self._set_item_locked(
                    run,
                    item,
                    "failed",
                    f"The picture came back but could not be saved ({exc}). It is kept, and "
                    "BookCreator tries to save it again the next time the book opens.",
                )
            return
        with self._cond:
            if tries == 1:
                self._set_item_locked(run, item, "complete", candidate=candidate.id)
                item.tries = item.kept_try = 1
                if checked:
                    item.stage = "check"
            elif self._closed:
                pass  # a reopen deletes it: it was never checked
            elif run.state not in LIVE_STATES and run.state != "paused":
                item.stage = None  # the run ended while it was made: the checked try stays
                self._discard_locked(item, candidate.id)
            else:
                item.trial, item.tries, item.stage = candidate.id, tries, "check"
                self._changed(run)
        png.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)

    def _remake_lost_locked(self, run: Run, item: Item, why: str) -> None:
        item.stage = None
        self._set_item_locked(run, item, "complete", f"It was made again, but {why}.")

    def _unstage_locked(self, run: Run) -> None:
        """Delete the staged files of stored results; a result not yet stored stays staged (a
        remake's is deleted with the rest: its item is made)."""
        if any(item.state == "running" or item.busy for item in run.items):
            return  # an item may be writing into the folder right now
        staging = self._log.staging(run.run_id)
        if not staging.is_dir():
            return
        for item in run.items:
            if item.state == "complete":
                (staging / f"{item.index}.png").unlink(missing_ok=True)
                (staging / f"{item.index}.json").unlink(missing_ok=True)
        try:
            staging.rmdir()
        except OSError:
            pass  # something is still staged

    def _do_text(self, run: Run, item: Item) -> None:
        work = run.text
        provider = checker = None
        with self._cond:
            if not self._may_call_locked(run, item, 1):
                return
            if work is not None and work.local_gpu:
                # the story model needs the card: the picture worker and the checker let go of
                # it first (nothing of theirs is in flight: a text run starts only then)
                provider, self._provider = self._provider, None
                checker, self._checker = self._checker, None
                self._gpu_handed_over = False
        if checker is not None:
            _release_checker(checker)
        if provider is not None:
            _release(provider)
        self._drop_card_if_free()  # the story model takes the card itself (`engine.gpu.StoryCard`)
        error: str | None = None

        def stop_here() -> None:
            """Raise if the run must not go on (cancelled, paused, quitting). Under the lock."""
            if self._closed or self._stopping or run.state not in LIVE_STATES:
                raise _TextStopped

        def checkpoint() -> None:
            with self._cond:
                stop_here()

        def report(part: int, parts: int, phase: str | None = None) -> None:
            """Where text work written in parts may stop: before each part (and before a part
            is asked again). A run that was cancelled, paused or is quitting stops here, so no
            further request is made for it. A `phase` (the story's "language" check, after it
            is written) is shown with the part."""
            with self._cond:
                stop_here()
                run.progress = {"part": part, "parts": parts} | ({"phase": phase} if phase else {})
                self._changed(run)

        def progress(**change: Any) -> None:
            """Words written so far, or what the run waits for (`waiting`: what holds the
            graphics card): shown with the part, if any."""
            with self._cond:
                if self._closed:
                    return
                shown = {k: v for k, v in (run.progress or {}).items() if k not in ("words", "waiting")}
                shown.update({k: v for k, v in change.items() if v})
                if shown != (run.progress or {}):
                    run.progress = shown or None
                    self._changed(run)

        hooks = RunHooks(
            checkpoint=checkpoint,
            written=lambda words: progress(words=words),
            waiting=lambda holder: progress(waiting=holder),
        )
        try:
            if work is None:
                raise JobError(INTERRUPTED_TEXT)
            try:
                with run_hooks(hooks):
                    result = work.run(report) if work.reports else work.run()
            except _TextStopped:
                with self._cond:
                    if self._closed:
                        return
                    if run.state not in LIVE_STATES and run.state != "paused":
                        self._drop_locked(run, item)  # cancelled: nothing more is asked
                    else:  # paused or quitting: it waits, and starts again from its first part
                        item.state = "pending"
                        self._changed(run)
                return
            with self._cond:
                if self._closed or run.state == "cancelled":
                    if not self._closed:
                        self._set_item_locked(run, item, "cancelled")
                    return
            work.commit(result)
        except (TextError, GenerationError, BookError, JobError) as exc:
            error = getattr(exc, "message", None) or str(exc)
        except Exception as exc:
            log.exception("Text work failed unexpectedly")
            error = f"{run.label} failed unexpectedly ({type(exc).__name__})."
        with self._cond:
            if self._closed:
                return
            if error is None:
                self._set_item_locked(run, item, "complete")
            else:
                self._set_item_locked(run, item, "failed", error)

    # --------------------------------------------------------------- recovery

    async def reconcile(self) -> None:
        """Called on book open: load the runs on disk and settle what a crash left behind."""
        await asyncio.to_thread(self.reconcile_now)

    def reconcile_now(self) -> None:
        loaded = self._log.load_all()
        with self._cond:
            for run in loaded:
                if run.run_id in self._runs:
                    continue
                try:
                    self._recover_locked(run)
                except OSError:
                    log.exception("Cannot reconcile run %s", run.run_id)
                self._runs[run.run_id] = run
            self._runs = dict(
                sorted(self._runs.items(), key=lambda kv: (kv[1].created_at, kv[0]))
            )

    def _recover_locked(self, run: Run) -> None:
        if run.kind == "text":
            if run.state not in FINAL_STATES:
                for item in run.items:
                    if item.state == "running":
                        self._set_item_locked(run, item, "failed", INTERRUPTED_TEXT)
                    elif item.state == "pending":
                        self._set_item_locked(run, item, "cancelled")
                run.state = "running"  # so that settling gives it its final state
                self._settle_locked(run)
            return
        saved = False
        for item in run.items:
            if item.state == "running":
                self._recover_item_locked(run, item)
            elif item.state == "failed":
                saved = self._commit_staged_locked(run, item) or saved  # a save that failed before
        if saved and run.state == "failed" and all(i.state == "complete" for i in run.items):
            self._set_run_locked(run, "complete", None)
        if run.state not in FINAL_STATES:
            if any(item.state == "pending" for item in run.items):
                if run.state != "paused":
                    self._set_run_locked(run, "paused", INTERRUPTED_RUN)
            else:
                self._settle_locked(run)
        if run.check:
            self._recover_checks_locked(run)
        self._unstage_locked(run)

    def _recover_item_locked(self, run: Run, item: Item) -> None:
        """A request was made but its outcome never written down: find out what we can."""
        target = item.target or ""
        try:
            stored = self.store.candidates(target)
        except BookError:
            stored = []
        for candidate in stored:
            if candidate.metadata.get("run_id") == run.run_id and (
                candidate.metadata.get("item") == item.index
            ):
                self._set_item_locked(run, item, "complete", candidate=candidate.id)
                return
        if not self._commit_staged_locked(run, item):
            self._set_item_locked(run, item, "unknown", INTERRUPTED_ITEM)

    def _commit_staged_locked(self, run: Run, item: Item) -> bool:
        """Store a result that came back but was not stored. True if it now is."""
        staging = self._log.staging(run.run_id)
        png, meta = staging / f"{item.index}.png", staging / f"{item.index}.json"
        if not (png.is_file() and meta.is_file()):
            return False
        try:
            metadata = json.loads(meta.read_text(encoding="utf-8"))
            if not isinstance(metadata, dict):
                raise ValueError("staged metadata is not an object")
            metadata.update(fingerprint=item.fingerprint, run_id=run.run_id, item=item.index)
            candidate = self.store.add_candidate(Target.parse(item.target or ""), png, metadata)
        except (OSError, ValueError, BookError) as exc:
            log.warning("Cannot store the staged result of %s: %s", item.label, exc)
            return False
        self._set_item_locked(run, item, "complete", candidate=candidate.id)
        return True
