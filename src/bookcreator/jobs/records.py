"""Run records: what a run is, and its append-only log in `jobs/<run_id>.jsonl`.

A run is one batch the author started. Its log starts with a `created` event holding every
item's request snapshot, then records what happened, in order:

    {"event": "created", "run_id", "label", "kind", "target", "limit", "created_at", "items": [...]}
    {"event": "request", "item": i, "attempt": n}      before every provider call (the count)
    {"event": "request", "item": i, "attempt": n, "try": k}   the same for a remake (k > 1)
    {"event": "retry", "item": i, "error": "..."}      a transient failure; the item waits again
                                                       (with "try": k for a remake)
    {"event": "item", "item": i, "state": "...", "error": ..., "candidate": ...,
     "retrying_unknown": true}                         (only on an unknown item queued again)
    {"event": "run", "state": "...", "error": ...}

A picture run whose new pictures are checked (see `queue.py`, "the picture check") also writes:

    {"event": "phase", "phase": "making"|"checking"|"remaking", "try": k, "count": n}
    {"event": "check", "item": i, "status", "problems", "tries", "candidate"}
                                                       the version's kept try after a check

The first `phase` ("making") is written before the run's first request: a run that has one is
checked, one without is not. An item of a checked run without a `check` event was not checked.

Every event the app writes carries `"at"`, an ISO time in UTC (a log written before that has none:
it still loads, and its history shows no times). A run is paused by `run` `"paused"` and resumed
by `run` `"pending"` after it, so pause and resume are in the log and replay as before.

Reference paths inside the book are stored relative to it (`"in_book": true`), so a moved book
still resumes. Replaying the log rebuilds the run. An item left `running` (a request without an outcome) is
one the app was interrupted during; the queue's reconcile decides what it became.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger(__name__)

JobState = Literal["pending", "running", "paused", "cancelled", "complete", "failed", "unknown"]
ItemState = Literal["pending", "running", "complete", "failed", "unknown", "cancelled"]
RunKind = Literal["images", "text"]

CheckPhase = Literal["making", "checking", "remaking"]
CheckStage = Literal["check", "remake"]

FINAL_STATES: frozenset[str] = frozenset({"cancelled", "complete", "failed", "unknown"})
MAX_TRIES = 3  # tries of a version whose check fails: the first and two remakes
LIVE_STATES: frozenset[str] = frozenset({"pending", "running"})
JOBS_DIR = "jobs"
RUN_ID_PATTERN = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


@dataclass
class TextWork:
    """Text generation: `run()` makes the result (off the event loop), `commit(result)` stores it.

    With `reports`, `run` takes one argument, `report(part, parts, phase=None)`, to call as it
    moves on (a story written in parts); the run's summary then shows `"progress": {"part",
    "parts"}`, and `"phase"` when one is given (the story's "language" check). Its requests may
    add `"words"` (of the answer being written) and `"waiting"` (for pictures to finish) through
    `text.base`.

    `local_gpu`: the work's requests go to the local AI engine on this computer's graphics card
    (a story model): the queue's picture worker and picture checker let go of the card first."""

    kind: str
    run: Callable[..., object]
    commit: Callable[[object], None]
    reports: bool = False
    local_gpu: bool = False


@dataclass
class Item:
    index: int
    label: str
    target: str | None = None  # a target key; None for text work
    request: dict[str, Any] | None = None  # an ImageRequest snapshot
    fingerprint: str = ""
    state: ItemState = "pending"
    error: str | None = None
    candidate: str | None = None
    # Waiting to be tried again after an unknown outcome: if it is dropped before it gets a new
    # outcome, it goes back to "unknown" (it may still have been made), never to "cancelled".
    retrying_unknown: bool = False
    # The picture check of the version's kept try (`candidate`): {"status", "problems", "tries"}
    # once it was checked, else None. `tries`: how many times this version was made.
    check: dict[str, Any] | None = None
    tries: int = 0
    # In memory only (a check never resumes after a restart): what the check phase does next with
    # this item ("check" its newest try, "remake" it), that newest try while it is not the kept one,
    # which try the kept one is, and whether a check or a remake of it is in flight.
    stage: CheckStage | None = None
    trial: str | None = None
    kept_try: int = 0
    busy: bool = False

    @property
    def checkable(self) -> bool:
        """A scene or cover picture whose request carries its cast for the checker (designs and
        views never are)."""
        options = (self.request or {}).get("options") or {}
        return (self.target or "").startswith("illustration/") and isinstance(options.get("check_cast"), list)

    def record(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "target": self.target,
            "request": self.request,
            "fingerprint": self.fingerprint,
        }


@dataclass
class Run:
    run_id: str
    label: str
    kind: RunKind
    limit: int
    items: list[Item]
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    state: JobState = "pending"
    error: str | None = None
    requests: int = 0
    seq: int = 0  # bumped on every change, so the UI can tell older news from newer
    text: TextWork | None = None  # in memory only: text work cannot outlive the app
    # What the run is for, so the UI can find its runs without reading labels: "story" or "plan"
    # for text work; "illustrations" (a batch), "illustration:<id>" (more versions of one picture)
    # or "character:<id>" for pictures. A target has one live run at a time. Each picture item
    # also carries its own target key (the candidate target it will be stored under).
    target: str | None = None
    # When the run reached a final state (`FINAL_STATES`); None while it goes on, and for a log
    # written before events had times.
    ended_at: str | None = None
    # Whether its new pictures are checked: None until it starts (the setting is read then).
    check: bool | None = None
    phase: CheckPhase | None = None  # the check phase it is in, and its try
    phase_try: int = 0
    # In memory only: how far a text run that reports its parts has got, {"part": n, "parts": m},
    # with "phase" when the run is in a later phase ("language": the story's language check).
    progress: dict[str, Any] | None = None
    checker: Any = None  # in memory only: the picture checker of this run in this session
    check_started: bool = False  # in memory only: the checker was asked for in this session
    # In memory only: its pictures come from a paid provider (`paid`), so a failed check is
    # marked but never remade (the author confirmed a number of paid requests, not more).
    paid: bool = False

    def count(self, state: str) -> int:
        return sum(item.state == state for item in self.items)

    def summary(self) -> dict[str, Any]:
        """What the UI shows (also the body of a `job` event). Honest: counts, never estimates."""
        running = [item.label for item in self.items if item.state == "running" or item.busy]
        return {
            "run_id": self.run_id,
            "label": self.label,
            "kind": self.kind,
            "target": self.target,
            "state": self.state,
            "done": self.count("complete"),
            "total": len(self.items),
            "current": ", ".join(running) if running else None,
            "error": self.error,
            "requests": self.requests,
            "limit": self.limit,
            "failed": self.count("failed"),
            "unknown": self.count("unknown"),
            "created_at": self.created_at,
            "ended_at": self.ended_at,
            "phase": self.phase,  # None for a run whose pictures are not checked
            "try": self.phase_try,
            "progress": self.progress,  # None unless a text run reports its parts
            "seq": self.seq,
        }

    def created_event(self) -> dict[str, Any]:
        return {
            "event": "created",
            "run_id": self.run_id,
            "label": self.label,
            "kind": self.kind,
            "target": self.target,
            "limit": self.limit,
            "created_at": self.created_at,
            "items": [item.record() for item in self.items],
        }


class RunLog:
    """The `jobs/` folder of one book: one append-only JSON-lines file per run."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def path(self, run_id: str) -> Path:
        if not RUN_ID_PATTERN.match(run_id):
            raise ValueError(f"Invalid run id {run_id!r}")
        return self.folder / f"{run_id}.jsonl"

    def staging(self, run_id: str) -> Path:
        """Where results wait between coming back and being stored as candidates."""
        if not RUN_ID_PATTERN.match(run_id):
            raise ValueError(f"Invalid run id {run_id!r}")
        return self.folder / "staging" / run_id

    def append(self, run_id: str, event: dict[str, Any]) -> str:
        """Add one event, stamped with the time (returned). Each line is written whole and
        flushed to disk before returning."""
        at = datetime.now(UTC).isoformat()
        line = json.dumps({**event, "at": at}, ensure_ascii=False, sort_keys=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.path(run_id), "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        return at

    def load_all(self) -> list[Run]:
        """Every readable run, oldest first. Damaged lines are skipped (a crash can cut the last)."""
        runs = []
        for path in sorted(self.folder.glob("*.jsonl")):
            if not RUN_ID_PATTERN.match(path.stem):
                continue
            try:
                run = self._replay(path)
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                log.warning("Ignoring unreadable job record %s: %s", path.name, exc)
                continue
            if run is not None:
                runs.append(run)
        runs.sort(key=lambda r: (r.created_at, r.run_id))
        return runs

    def events(self, run_id: str) -> list[dict[str, Any]]:
        """Every readable event of one run, in order (empty if it has no log)."""
        try:
            return self._events(self.path(run_id))
        except OSError:
            return []

    @staticmethod
    def _events(path: Path) -> list[dict[str, Any]]:
        events = []
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                log.warning("Skipping damaged line %d of %s", number, path.name)
                continue
            if isinstance(event, dict):
                events.append(event)
        return events

    def _replay(self, path: Path) -> Run | None:
        events = self._events(path)
        if not events or events[0].get("event") != "created":
            log.warning("Job record %s has no start; ignoring it", path.name)
            return None
        head = events[0]
        run = Run(
            run_id=path.stem,
            label=str(head["label"]),
            kind=head["kind"],
            target=head.get("target"),
            limit=int(head["limit"]),
            created_at=str(head["created_at"]),
            items=[
                Item(
                    index=i,
                    label=str(item["label"]),
                    target=item.get("target"),
                    request=item.get("request"),
                    fingerprint=str(item.get("fingerprint", "")),
                )
                for i, item in enumerate(head["items"])
            ],
        )
        for event in events[1:]:
            kind = event.get("event")
            if kind == "request":
                run.requests += 1
                if int(event.get("try") or 1) == 1:  # a remake leaves its made item as it is
                    run.items[event["item"]].state = "running"
            elif kind == "phase":
                run.check, run.phase, run.phase_try = True, event["phase"], int(event.get("try") or 1)
            elif kind == "check":
                item = run.items[event["item"]]
                item.check = {
                    "status": event["status"],
                    "problems": list(event.get("problems") or []),
                    "tries": int(event.get("tries") or 1),
                }
                item.tries = item.check["tries"]
                item.candidate = event.get("candidate") or item.candidate
            elif kind == "retry":
                if int(event.get("try") or 1) == 1:  # a remake's leaves its made item as it is
                    item = run.items[event["item"]]
                    item.state, item.error = "pending", event.get("error")
            elif kind == "item":
                item = run.items[event["item"]]
                item.state = event["state"]
                item.error = event.get("error")
                item.candidate = event.get("candidate") or item.candidate
                item.retrying_unknown = bool(event.get("retrying_unknown"))
            elif kind == "run":
                run.state = event["state"]
                run.error = event.get("error")
                at = event.get("at")
                run.ended_at = at if run.state in FINAL_STATES and isinstance(at, str) else None
        if run.check is None and run.requests:
            run.check = False  # it started without the check
        return run
