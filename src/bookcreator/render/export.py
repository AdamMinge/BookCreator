"""Export: the PDF (trim plus bleed) and a stand-alone HTML copy, written atomically.

An export is built in a hidden temporary folder inside `exports/` and renamed to
`exports/<timestamp>[-draft]/` as the last step, so a failed or cancelled export never leaves a
half-written folder where the author looks, and earlier exports are never touched. Folders left
behind by an export that was cancelled midway are removed by the next export.

`export.json` in each export records what it was made from (`export_fingerprint`), so Export can
tell whether the book changed since.
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from bookcreator.core.staleness import fingerprint
from bookcreator.core.store import BookError, BookStore, atomic_write
from bookcreator.render.checks import check_book
from bookcreator.render.fetch import FONT_DIR, FONT_URL, font_names, write_pdf
from bookcreator.render.fit import fitted
from bookcreator.render.html import build_html, esc, plan_of

EXPORTS_DIR = "exports"
RESULT_FILE = "export.json"
PARTIAL = ".partial-"
FORMATS = ("pdf", "html")
RENDER_VERSION = 1  # bump when the output of the same book would change


class ExportRefused(BookError):
    """Final export is refused because of errors (the issues are in `issues`)."""

    def __init__(self, issues: list[dict]):
        self.issues = issues
        errors = [i for i in issues if i["severity"] == "error"]
        shown = "; ".join(i["message"] for i in errors[:5])
        more = f" (and {len(errors) - 5} more)" if len(errors) > 5 else ""
        super().__init__(
            f"The book cannot be exported yet: {shown}{more}. Fix these, or make a draft export."
        )


@dataclass
class ExportResult:
    dir: Path
    pdf: Path | None
    html: Path | None
    issues: list[dict] = field(default_factory=list)
    fingerprint: str = ""


def export_fingerprint(store: BookStore) -> str:
    """What an export is made from: the content hashes of the chosen pictures, the plan revision,
    the typography and the crops (and the page geometry and front matter, which also change it)."""
    plan = plan_of(store)
    spec = store.spec
    pictures: dict[str, str | None] = {}
    for illustration in plan.illustrations:
        chosen = store.selected(f"illustration/{illustration.id}")
        pictures[illustration.id] = chosen.fingerprint if chosen else None
    return fingerprint(
        {
            "render": RENDER_VERSION,
            "pictures": pictures,
            "plan": store.state.current.get("plan"),
            "typography": spec.format.typography.model_dump(),
            "crops": {
                panel.id: panel.crop.model_dump() for page in plan.pages for panel in page.panels
            },
            # gutters and reading direction move the panels (bubbles are in the plan revision)
            "comic": spec.format.comic.model_dump() if spec.format.comic else None,
            "page": {
                "size": list(spec.format.page_sizes[spec.page_size]),
                "bleed": spec.format.bleed_mm,
                "safe": spec.format.safe_margin_mm,
            },
            # dialogue is labelled with the characters' names
            "characters": {c.id: c.name for c in spec.characters},
            "front": {
                **spec.format.front_matter.model_dump(),
                "title": spec.title,
                "dedication": spec.dedication,
                "end_text": spec.end_text,
                "language": spec.language,
            },
        }
    )


def _standalone_html(store: BookStore, html: str, images: dict[str, str], out: Path) -> str:
    """The print HTML with its pictures and fonts copied beside it and linked relatively."""
    for url, rel in images.items():
        target = out / "assets" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(store.path(rel), target)
        html = html.replace(esc(url), f"assets/{rel}")
    fonts = out / "assets" / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    for name in sorted(font_names()):
        if f"{FONT_URL}{name}" in html:
            shutil.copyfile(FONT_DIR / name, fonts / name)
    return html.replace(FONT_URL, "assets/fonts/")


def _describe(failures: list[dict[str, str]], images: dict[str, str]) -> str:
    """Name what failed: a picture by its place in the book, anything else by its reason."""
    names = []
    for failure in failures:
        name = images.get(failure["url"]) or f"a file the book may not load ({failure['reason']})"
        if name not in names:
            names.append(name)
    shown = ", ".join(names[:5])
    return shown + (f" and {len(names) - 5} more" if len(names) > 5 else "")


@dataclass
class PreparedExport:
    """A finished export still in its temporary folder: `commit` publishes it, `discard` removes it."""

    store: BookStore
    temp: Path | None
    draft: bool
    formats: tuple[str, ...]
    issues: list[dict]
    fingerprint: str

    def discard(self) -> None:
        temp, self.temp = self.temp, None
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)

    def commit(self) -> ExportResult:
        if self.temp is None:
            raise BookError("This export was already published or discarded")
        exports = self.temp.parent
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = "-draft" if self.draft else ""
        count = 1
        while True:
            name = f"{stamp}{'' if count == 1 else f'-{count}'}{suffix}"
            final = exports / name
            if not final.exists():
                try:
                    os.rename(self.temp, final)  # atomic; fails rather than replacing a folder
                    break
                except OSError:
                    if not final.exists():
                        self.discard()
                        raise
            count += 1
        self.temp = None
        return ExportResult(
            final,
            final / "book.pdf" if "pdf" in self.formats else None,
            final / "book.html" if "html" in self.formats else None,
            self.issues,
            self.fingerprint,
        )


def prepare_export(
    store: BookStore, draft: bool = False, formats: set[str] | tuple[str, ...] = frozenset(FORMATS)
) -> PreparedExport:
    if store.read_only:
        raise BookError(
            "This book is open read-only because another BookCreator window has it open, so it "
            "cannot be exported here."
        )
    chosen = tuple(f for f in FORMATS if f in set(formats))
    if not chosen or set(formats) - set(FORMATS):
        raise BookError("Choose at least one format to export: pdf or html")
    issues = check_book(store, draft)
    if not draft and any(i["severity"] == "error" for i in issues):
        raise ExportRefused(issues)
    sizes, _overflow = fitted(store)
    print_html = build_html(store, "print", draft, sizes)
    exports = store.root / EXPORTS_DIR
    exports.mkdir(exist_ok=True)
    for leftover in exports.glob(f"{PARTIAL}*"):  # a cancelled export's folder
        shutil.rmtree(leftover, ignore_errors=True)
    temp = exports / f"{PARTIAL}{uuid.uuid4().hex[:8]}"
    temp.mkdir()
    prepared = PreparedExport(store, temp, draft, chosen, issues, export_fingerprint(store))
    try:
        files: dict[str, str] = {}
        if "pdf" in chosen:
            failures: list[dict[str, str]] = []
            pdf = write_pdf(print_html.html, store, failures)
            if failures:
                lost = _describe(failures, print_html.images)
                message = f"Some pictures could not be put into the PDF: {lost}."
                if not draft:
                    raise BookError(message)
                issues.append(
                    {
                        "code": "picture_not_loaded",
                        "severity": "error",
                        "message": message,
                        "step": "illustrations",
                        "target": None,
                        "page_id": None,
                    }
                )
            atomic_write(temp / "book.pdf", pdf)
            files["pdf"] = "book.pdf"
        if "html" in chosen:
            html = _standalone_html(store, print_html.html, print_html.images, temp)
            atomic_write(temp / "book.html", html)
            files["html"] = "book.html"
        info: dict[str, Any] = {
            "book_id": store.spec.id,
            "title": store.spec.title,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "draft": draft,
            "files": files,
            "export_fingerprint": prepared.fingerprint,
            "plan_revision": store.state.current.get("plan"),
            "issues": issues,
        }
        atomic_write(temp / RESULT_FILE, json.dumps(info, ensure_ascii=False, indent=2))
    except BaseException:
        prepared.discard()
        raise
    return prepared


def export_book(
    store: BookStore, draft: bool = False, formats: set[str] | tuple[str, ...] = frozenset(FORMATS)
) -> ExportResult:
    """Check the book, render it and publish `exports/<timestamp>[-draft]/`. Raises
    `ExportRefused` (a `BookError` listing the issues) when there are errors and `draft` is off."""
    prepared = prepare_export(store, draft, formats)
    try:
        return prepared.commit()
    except BaseException:
        prepared.discard()
        raise


def list_exports(store: BookStore) -> list[dict]:
    """The exports in the book, newest first, with their files (book-relative) and whether the
    book still matches them."""
    exports = store.root / EXPORTS_DIR
    if not exports.is_dir():
        return []
    try:
        current = export_fingerprint(store)
    except BookError:
        current = None
    found = []
    for folder in exports.iterdir():
        if folder.name.startswith(".") or not (folder / RESULT_FILE).is_file():
            continue
        try:
            info = json.loads((folder / RESULT_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        files = {kind: f"{EXPORTS_DIR}/{folder.name}/{name}" for kind, name in info.get("files", {}).items()}
        found.append(
            {
                "name": folder.name,
                "dir": f"{EXPORTS_DIR}/{folder.name}",
                "created_at": info.get("created_at"),
                "draft": bool(info.get("draft")),
                "files": files,
                "export_fingerprint": info.get("export_fingerprint"),
                "up_to_date": current is not None and info.get("export_fingerprint") == current,
                "issues": info.get("issues", []),
            }
        )
    found.sort(key=lambda e: e["name"], reverse=True)
    return found
