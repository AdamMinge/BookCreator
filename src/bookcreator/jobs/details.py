"""What the activity panel shows of one run: its history in plain words, and its items.

Both are read from what the run already records (see `records.py`), so nothing here changes how a
run works. A log written before events had times gives entries with `at` None.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from bookcreator.jobs.records import FINAL_STATES, MAX_TRIES, Item, Run

TimelineKind = Literal["started", "phase", "paused", "resumed", "cancelled", "finished", "failed", "unknown"]

# The words the queue starts the error of a run that hit its request limit with.
LIMIT_STOP = "Stopped: this run reached its limit"

_VERSION = re.compile(r"^(?P<scene>.+): version (?P<n>\d+) of \d+$")
_DESIGN = re.compile(r"^design (?P<n>\d+) of \d+$")
_VIEWS = {"face": "Face", "body": "Full body", "three_quarter": "Three-quarter view"}


def timeline(
    events: list[dict[str, Any]], kind: str, count: int, created_at: str
) -> list[dict[str, Any]]:
    """The run's history, oldest first: started, paused, resumed, and how it ended; for a run
    whose pictures are checked, its phases too ("Making 12 pictures", "Checking 12 pictures",
    "Remaking 3, try 2 of 3"), as `{"kind": "phase", "phase", "try", "text"}`."""
    started = "Started" if kind == "text" else f"Started ({count} {_pictures(count)})"
    entries: list[dict[str, Any]] = [{"at": created_at, "kind": "started", "text": started}]
    state = "pending"
    for event in events[1:]:
        if event.get("event") == "phase":
            at = event.get("at")
            entries.append({"at": at if isinstance(at, str) else None, **_phase(event, count)})
            continue
        if event.get("event") != "run":
            continue
        new, error, at = event.get("state"), event.get("error"), event.get("at")
        before, state = state, str(new)
        entry = _entry(new, error, before)
        if entry is not None:
            entries.append({"at": at if isinstance(at, str) else None, **entry})
    return entries


def _pictures(n: int) -> str:
    return "picture" if n == 1 else "pictures"


def _phase(event: dict[str, Any], count: int) -> dict[str, Any]:
    phase, tries = str(event.get("phase")), int(event.get("try") or 1)
    n = int(event.get("count") or count)
    if phase == "making":
        text = f"Making {n} {_pictures(n)}"
    elif phase == "remaking":
        text = f"Remaking {n}, try {tries} of {MAX_TRIES}"
    elif tries > 1:
        text = f"Checking {n}, try {tries} of {MAX_TRIES}"
    else:
        text = f"Checking {n} {_pictures(n)}"
    return {"kind": "phase", "phase": phase, "try": tries, "text": text}


def _entry(state: object, error: object, before: str) -> dict[str, str] | None:
    if state == "paused":
        return {"kind": "paused", "text": f"Paused: {error}" if error else "Paused by you"}
    if state == "pending":
        if before == "paused":
            return {"kind": "resumed", "text": "Resumed"}
        if before in FINAL_STATES:  # items of unknown outcome tried again, at the author's request
            return {"kind": "resumed", "text": "Trying again what was unclear"}
        return None
    if state == "cancelled":
        return {"kind": "cancelled", "text": "Cancelled by you"}
    if state == "complete":
        return {"kind": "finished", "text": "Finished"}
    if state == "failed":
        if isinstance(error, str) and error.startswith(LIMIT_STOP):
            return {"kind": "failed", "text": "Stopped at the request limit"}
        return {"kind": "failed", "text": f"Failed: {error}" if error else "Failed"}
    if state == "unknown":
        return {"kind": "unknown", "text": "Finished, but some pictures may or may not have been made"}
    return None  # "running" is not news: the run started, or was resumed


def item_view(run: Run, item: Item) -> dict[str, Any]:
    return {
        "index": item.index,
        "label": _label(run, item),
        "state": item.state,
        "error": item.error,
        "open": _open(run, item),
        "check": _check(run, item),
    }


def _check(run: Run, item: Item) -> dict[str, Any] | None:
    """The picture check of the item's kept try: its result, "not_checked" for a picture of a
    checked run that was made but not (yet) checked, None when there is nothing to check."""
    if item.check is not None:
        return dict(item.check)
    if run.check and item.checkable and item.state == "complete":
        return {"status": "not_checked", "problems": [], "tries": max(item.tries, 1)}
    return None


def _subject_step(run: Run) -> Literal["characters", "places"] | None:
    prefix = (run.target or "").partition(":")[0]
    return {"character": "characters", "place": "places"}.get(prefix)


def _open(run: Run, item: Item) -> dict[str, str] | None:
    """Where the picture of an item is: its illustration, or the card of its character or place.
    Only an item that was made, or may have been, has one: a waiting, failed or cancelled item has
    no picture to go to."""
    if item.state not in ("complete", "unknown"):
        return None
    kind, _, rest = (item.target or "").partition("/")
    id_ = rest.partition("/")[0]
    if not id_:
        return None
    if kind == "illustration":
        return {"step": "illustrations", "id": id_}
    step = _subject_step(run)
    if kind in ("design", "view") and step:
        return {"step": step, "id": id_}
    return None


def _label(run: Run, item: Item) -> str:
    """The item as the author names it: "Page 3, version 2", "Look 2 of Garden", "Face of Max".
    A label this does not recognise is shown as it was written."""
    label = item.label
    kind, _, rest = (item.target or "").partition("/")
    if kind == "illustration":
        found = _VERSION.match(label)
        return f"{found['scene']}, version {found['n']}" if found else label
    name, sep, what = label.rpartition(": ")
    if not sep:
        return label
    if kind == "design":
        found = _DESIGN.match(what)
        if found:
            word = "Look" if _subject_step(run) == "places" else "Design"
            return f"{word} {found['n']} of {name}"
    if kind == "view":
        view = _VIEWS.get(rest.partition("/")[2])
        if view:
            return f"{view} of {name}"
    return label
