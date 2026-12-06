"""Export as a job, the list of exports, and opening them with the operating system.

An export is a job of the book's queue (target `export`), the same queue that runs text work:
the queue's text runs are "local work with a result to store", which is what an export is. The
work builds the export in a hidden folder; storing the result publishes the folder, so a
cancelled run publishes nothing.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from bookcreator.core.models import PagePlan
from bookcreator.core.staleness import illustration_status
from bookcreator.core.store import BookError
from bookcreator.jobs.queue import JobError, JobRunning, TextWork
from bookcreator.render.checks import check_book
from bookcreator.render.export import (
    EXPORTS_DIR,
    PreparedExport,
    export_fingerprint,
    list_exports,
    prepare_export,
)
from bookcreator.render.fit import fitted
from bookcreator.render.geometry import sheets, spread_partner
from bookcreator.render.html import plan_of, render_html
from bookcreator.services import Conflict, NotFound, OpenBook

EXPORT_TARGET = "export"
OPENABLE_FILES = {".pdf", ".html"}
EXPORT_NAME = re.compile(r"^\d{8}-\d{6}(-\d+)?(-draft)?$")


class PathRefused(Exception):
    """The path is not one the book may open (400)."""


class CannotOpen(Exception):
    """The system has no program to open it with (409)."""


# ------------------------------------------------------------------------- preview


def sheet_list(book: OpenBook) -> list[dict[str, Any]]:
    store = book.store
    return [
        {"number": s.number, "kind": s.kind, "page_id": s.page_id, "side": s.side, "half": s.half}
        for s in sheets(store.spec, plan_of(store))
    ]


def preview_html(book: OpenBook, page: int | None) -> str:
    """The book (or the page `page`, with the other half of a spread) as the preview HTML, with
    the fitted sizes. Missing pictures show as placeholders: a preview never fails for them."""
    store = book.store
    chosen = None
    if page is not None:
        try:
            chosen = [s.number for s in spread_partner(sheets(store.spec, plan_of(store)), page)]
        except BookError:
            if store.load_revision("plan") is None:
                raise
            raise NotFound(f"There is no page {page}") from None
    sizes, _issues = fitted(store)
    return render_html(store, "preview", draft=True, font_sizes=sizes, pages=chosen)


def checks_view(book: OpenBook, draft: bool) -> dict[str, Any]:
    store = book.store
    issues = check_book(store, draft)
    try:
        fingerprint: str | None = export_fingerprint(store)
    except BookError:
        fingerprint = None
    count = lambda severity: sum(i["severity"] == severity for i in issues)  # noqa: E731
    return {
        "issues": issues,
        "draft": draft,
        "errors": count("error"),
        "warnings": count("warning"),
        "export_fingerprint": fingerprint,
    }


# ------------------------------------------------------------------------- exporting


async def start_export(book: OpenBook, draft: bool, formats: list[str]) -> str:
    if book.queue is None:
        raise Conflict("no_queue", "This book cannot run jobs.")
    store = book.store

    def run() -> PreparedExport:
        return prepare_export(store, draft, tuple(formats))

    def commit(prepared: object) -> None:
        assert isinstance(prepared, PreparedExport)
        try:
            prepared.commit()
        except BaseException:
            prepared.discard()
            raise

    label = "Draft export" if draft else "Export"
    try:  # the queue refuses a second live run of the same target, under its own lock
        return await book.queue.submit_text(label, TextWork(EXPORT_TARGET, run, commit))
    except JobRunning as exc:
        raise Conflict("job_running", "An export is already running. Wait for it to finish.") from exc
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc


def exports_view(book: OpenBook) -> dict[str, Any]:
    return {"exports": list_exports(book.store)}


def step_status(book: OpenBook) -> dict[str, Any]:
    """What the sidebar shows for Layout and Export, which the book's own files do not say.

    Layout: "attention" when the checks report layout errors (text that does not fit, a page
    that cannot be laid out), "done" when the pages are planned, every picture is chosen and
    there are none, "todo" before that. Export: "done" when an up-to-date final export exists,
    "attention" when exports exist and none of them is, "todo" with none. A draft is not the book."""
    store = book.store
    plan = store.load_revision("plan")
    layout: dict[str, Any] = {"status": "todo", "errors": 0}
    if isinstance(plan, PagePlan):
        errors = sum(
            1 for i in check_book(store, False) if i["step"] == "layout" and i["severity"] == "error"
        )
        chosen = all(illustration_status(store, i.id) != "missing" for i in plan.illustrations)
        layout = {"status": "attention" if errors else ("done" if chosen else "todo"), "errors": errors}
    exports = list_exports(store) if plan is not None else []
    stale = sum(not e["up_to_date"] for e in exports)
    if any(e["up_to_date"] and not e["draft"] for e in exports):
        export = {"status": "done", "out_of_date": 0}
    elif stale:
        export = {"status": "attention", "out_of_date": stale}
    else:
        export = {"status": "todo", "out_of_date": 0}
    return {"layout": layout, "export": export}


# --------------------------------------------------------------------------- opening


def _is_export_folder(path: Path, exports: Path) -> bool:
    return (
        path.parent == exports
        and EXPORT_NAME.match(path.name) is not None
        and path.is_dir()
        and (path / "export.json").is_file()
    )


def resolve_openable(book: OpenBook, raw: str) -> Path:
    """The real path for `raw` (book-relative or absolute), if it is one of exactly these, after
    resolving links: the book folder, its `exports/` folder, an export folder directly in it
    (named like one and holding `export.json`), or a .pdf/.html file directly in such a folder.
    Anything else (nested folders, bundles, special files, other files) raises `PathRefused`."""
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
        raise PathRefused("That path cannot be opened.")
    root = Path(book.store.root).resolve()
    given = Path(raw)
    real = (given if given.is_absolute() else root / given).resolve()
    exports = (root / EXPORTS_DIR).resolve()
    in_book = exports.parent == root  # a link that makes `exports` lead out of the book is no export
    if real == root or (in_book and real == exports) or (in_book and _is_export_folder(real, exports)):
        want_dir = True
    elif (
        in_book
        and real.suffix.lower() in OPENABLE_FILES
        and _is_export_folder(real.parent, exports)
    ):
        want_dir = False
    else:
        raise PathRefused("Only the book folder and its exports can be opened.")
    if not real.exists():
        raise NotFound("That file or folder does not exist.")
    if (real.is_dir() if want_dir else real.is_file()) is False:  # a pipe, a device ...
        raise PathRefused("That cannot be opened from here.")
    return real


def open_command(path: Path) -> list[str] | None:
    """The command that opens `path` on this system (None on Windows, which uses startfile)."""
    if sys.platform.startswith("win"):
        return None
    return ["open" if sys.platform == "darwin" else "xdg-open", str(path)]


def open_path(book: OpenBook, raw: str) -> str:
    """Open a file or folder of the book with the system's own program. Never a shell: the
    program and the path are separate arguments."""
    real = resolve_openable(book, raw)
    command = open_command(real)
    try:
        if command is None:
            os.startfile(str(real))  # type: ignore[attr-defined]  # Windows only
        else:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except OSError as exc:
        raise CannotOpen("This computer has no program to open that with.") from exc
    root = Path(book.store.root).resolve()
    return "." if real == root else real.relative_to(root).as_posix()
