"""The book as one HTML/CSS document: the page sequence, shared by the preview and the PDF.

The same document is used for both. Only the picture URLs differ: the preview names them by the
files route (`/api/books/<id>/files/...`, which the browser can load) and the print mode by
`file://` URLs. Everything else, fonts included (`/api/fonts/<name>`, mapped back to the
vendored files by the fetcher when rendering to PDF), is identical, so a test can pin
"preview equals print" by normalising the picture URLs.

Every piece of text is escaped. Text that must fit a box sits in a fixed-size container marked
`data-fit="<block id>"` (see `fit.py`); it is never clipped, only measured.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from bookcreator.core.models import TEXT_ONLY, BookSpec, Bubble, Candidate, Crop, Illustration, Line, PagePlan, Panel
from bookcreator.core.store import BookError, BookStore
from bookcreator.render.bubbles import body_of, panel_svg, text_box
from bookcreator.render.fetch import FONT_URL
from bookcreator.render.geometry import (
    COMIC_CAPTION_PAD_MM,
    PageBox,
    Sheet,
    Slot,
    comic_caption,
    full_bleed,
    page_box,
    sheets,
    spread_image_box,
    template_slots,
    text_span,
)
from bookcreator.services.illustrations import scene_name
from bookcreator.story.planner import default_bubbles

Mode = Literal["preview", "print"]

FAMILIES = {
    "serif": ("BookSerif", "NotoSerif", "serif"),
    "sans": ("BookSans", "NotoSans", "sans-serif"),
    "comic": ("BookComic", "ComicNeue", "cursive"),
}
TITLE_FACTOR = 2.5  # a title starts at this many times the body size, and shrinks like the text


def esc(text: str) -> str:
    return _html.escape(text, quote=True)


def mm(value: float) -> str:
    text = f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{'0' if text in ('', '-0') else text}mm"


def pt(value: float) -> str:
    return f"{value:g}pt"


def plan_of(store: BookStore) -> PagePlan:
    plan = store.current_plan()
    if plan is None:
        raise BookError("Plan the pages first: the book has no page plan yet")
    return plan


def illustration_of(plan: PagePlan, kind: str) -> Illustration | None:
    return next((i for i in plan.illustrations if i.kind == kind), None)


def selected_picture(store: BookStore, illustration_id: str) -> tuple[Candidate, Path] | None:
    """The chosen picture of an illustration and its file, or None if there is none (or the
    file is gone)."""
    candidate = store.selected(f"illustration/{illustration_id}")
    if candidate is None:
        return None
    try:
        path = store.path(candidate.path)
    except BookError:
        return None
    return (candidate, path) if path.is_file() else None


@dataclass
class BuiltHtml:
    html: str
    images: dict[str, str] = field(default_factory=dict)  # picture URL -> book-relative path


def font_faces() -> str:
    rules = []
    for _key, (family, file_prefix, _generic) in FAMILIES.items():
        for weight, style in ((400, "Regular"), (700, "Bold")):
            rules.append(
                f'@font-face{{font-family:"{family}";font-weight:{weight};font-style:normal;'
                f'src:url("{FONT_URL}{file_prefix}-{style}.ttf") format("truetype")}}'
            )
    return "\n".join(rules)


def css(spec: BookSpec, box: PageBox) -> str:
    typo = spec.format.typography
    family, _prefix, generic = FAMILIES[typo.font]
    return f"""{font_faces()}
@page{{size:{mm(box.trim_w_mm)} {mm(box.trim_h_mm)};margin:0;bleed:{mm(box.bleed_mm)}}}
html,body{{margin:0;padding:0}}
body{{font-family:"{family}",{generic};font-size:{pt(typo.body_pt)};line-height:{typo.line_height:g};color:#1d1b1a}}
.page{{position:relative;width:{mm(box.trim_w_mm)};height:{mm(box.trim_h_mm)};background:#fff;break-after:page;page-break-after:always}}
.page:last-child{{break-after:auto;page-break-after:auto}}
.slot{{position:absolute;box-sizing:border-box;margin:0}}
.art{{overflow:hidden}}
.pic{{display:block;width:100%;height:100%;object-fit:cover}}
.pic.spread{{position:absolute;width:auto;height:auto}}
.placeholder{{box-sizing:border-box;width:100%;height:100%;border:0.6mm dashed #8a8580;background:#ece8e2;color:#5b5650;text-align:center;padding:4mm;font-family:"BookSans",sans-serif;font-size:11pt}}
.text,.caption{{overflow:visible;overflow-wrap:anywhere;word-break:normal;text-align:left}}
.caption{{background:rgba(255,255,255,0.88);padding:3mm;border-radius:3mm}}
.panel{{border:0.5mm solid #1d1b1a}}
.bubbles{{position:absolute;margin:0;overflow:visible}}
.bubble-text{{display:flex;align-items:center;justify-content:center;overflow:visible;overflow-wrap:anywhere;text-align:center}}
.bubble-text .fit-inner{{width:100%}}
.comic-caption{{background:rgba(255,255,255,0.92);border:0.4mm solid #1d1b1a;border-radius:0;padding:{mm(COMIC_CAPTION_PAD_MM - 0.4)}}}
.fit-inner p{{margin:0 0 0.5em 0}}
.fit-inner p:last-child{{margin-bottom:0}}
.fit-inner .who{{font-weight:700}}
.centered{{text-align:center}}
.title{{font-weight:700}}
.text-page{{display:flex;align-items:center}}
.text-page .fit-inner{{width:100%}}
@media screen{{
body{{background:#cfcbc5;display:flex;flex-wrap:wrap;gap:12mm;justify-content:center;padding:8mm}}
.page{{overflow:hidden;box-shadow:0 1mm 4mm rgba(0,0,0,0.3);break-after:auto}}
}}"""


class _Builder:
    def __init__(self, store: BookStore, mode: Mode, draft: bool, sizes: dict[str, float] | None):
        self.store, self.mode, self.draft = store, mode, draft
        self.spec = store.spec
        self.box = page_box(self.spec)
        self.sizes = sizes or {}
        self.plan = plan_of(store)
        self.names = {c.id: c.name for c in self.spec.characters}
        self.images: dict[str, str] = {}
        typo = self.spec.format.typography
        self.body_pt, self.min_pt, self.line_height = typo.body_pt, typo.min_pt, typo.line_height

    # ------------------------------------------------------------------- pictures

    def url(self, path: Path) -> str:
        rel = path.resolve().relative_to(Path(self.store.root).resolve()).as_posix()
        if self.mode == "preview":
            url = f"/api/books/{self.spec.id}/files/{quote(rel)}"
        else:
            url = path.resolve().as_uri()
        self.images[url] = rel
        return url

    @staticmethod
    def frame(slot: Slot) -> str:
        """The class and attributes of a picture's frame: a comic panel also has an outline and its id."""
        if slot.panel_id is None:
            return 'class="slot art"'
        return f'class="slot art panel" data-panel-id="{esc(slot.panel_id)}"'

    def placeholder(self, illustration: Illustration | None, label: str, slot: Slot) -> str:
        note = f"{label}: no picture yet" if illustration is not None else f"{label}: not planned"
        return (
            f'<div {self.frame(slot)} style="{self.place(slot)}">'
            f'<div class="placeholder">{esc(note)}</div></div>'
        )

    @staticmethod
    def place(slot: Slot) -> str:
        return f"left:{mm(slot.x_mm)};top:{mm(slot.y_mm)};width:{mm(slot.w_mm)};height:{mm(slot.h_mm)}"

    @staticmethod
    def crop_style(crop: Crop) -> str:
        at = f"{crop.focus_x * 100:g}% {crop.focus_y * 100:g}%"
        style = f"object-position:{at};transform-origin:{at}"
        if crop.zoom != 1:
            style += f";transform:scale({crop.zoom:g})"
        return style

    def picture(
        self,
        illustration: Illustration | None,
        label: str,
        slot: Slot,
        crop: Crop,
        sheet: Sheet,
    ) -> str:
        found = selected_picture(self.store, illustration.id) if illustration else None
        if found is None:
            if not self.draft:
                raise BookError(f"{label} has no picture chosen")
            return self.placeholder(illustration, label, slot)
        url = self.url(found[1])
        style = self.crop_style(crop)
        if sheet.half is not None:  # one picture over two pages: this page shows its half
            vx, vy, vw, vh = spread_image_box(self.box)
            if sheet.half == "right":
                vx -= self.box.trim_w_mm
            style = (
                f"left:{mm(vx - slot.x_mm)};top:{mm(vy - slot.y_mm)};"
                f"width:{mm(vw)};height:{mm(vh)};{style}"
            )
            img = f'<img class="pic spread" src="{esc(url)}" alt="" style="{style}">'
        else:
            img = f'<img class="pic" src="{esc(url)}" alt="" style="{style}">'
        return f'<div {self.frame(slot)} style="{self.place(slot)}">{img}</div>'

    # ----------------------------------------------------------------------- text

    def block(
        self,
        block_id: str,
        sheet: Sheet,
        slot: Slot,
        inner: str,
        *,
        maximum: float | None = None,
        classes: str = "",
        fit_kind: str | None = None,
    ) -> str:
        top = self.body_pt if maximum is None else maximum
        low = min(self.min_pt, top)
        size = min(max(self.sizes.get(block_id, top), low), top)
        kind = "caption" if slot.kind == "caption" else "text"
        extra = f" {classes}" if classes else ""
        what = f' data-fit-kind="{fit_kind}"' if fit_kind else ""
        return (
            f'<div class="slot {kind}{extra}" data-fit="{esc(block_id)}"{what} '
            f'data-page-id="{esc(sheet.page_id)}" data-fit-max="{top:g}" data-fit-min="{low:g}" '
            f'style="{self.place(slot)};font-size:{pt(size)}"><div class="fit-inner">{inner}</div></div>'
        )

    def paragraphs(self, text: str) -> str:
        return "".join(f"<p>{esc(line)}</p>" for line in text.splitlines() if line.strip())

    def line(self, line: Line) -> str:
        who = esc(self.names.get(line.speaker, line.speaker))
        return f'<p class="line"><span class="who">{who}:</span> {esc(line.text)}</p>'

    # ---------------------------------------------------------------------- sheets

    def sheet(self, sheet: Sheet) -> str:
        if sheet.kind == "content":
            body = self.content(sheet)
        elif sheet.kind in ("cover", "back_cover"):
            body = self.cover(sheet)
        else:
            body = self.front_matter(sheet)
        return (
            f'<section class="page" id="{esc(sheet.page_id)}-{sheet.number}" '
            f'data-page-id="{esc(sheet.page_id)}" data-number="{sheet.number}" '
            f'data-side="{sheet.side}">{body}</section>'
        )

    def comic(self, sheet: Sheet) -> str:
        """A comic page: the panels in reading order, each with its picture, bubbles and caption."""
        page = sheet.page
        assert page is not None
        panels = page.panels
        slots = template_slots(page.template, self.box, sheet.side, self.spec, panel_ids=[p.id for p in panels])
        if len(slots) != len(panels):
            raise BookError(f"Page {page.id}: the template {page.template} has {len(slots)} panels, the plan {len(panels)}")
        return "".join(self.comic_panel(sheet, panel, slot) for panel, slot in zip(panels, slots, strict=True))

    def comic_panel(self, sheet: Sheet, panel: Panel, slot: Slot) -> str:
        illustration = next((i for i in self.plan.illustrations if i.id == panel.illustration_id), None)
        label = scene_name(self.plan, illustration) if illustration else panel.id
        out = [self.picture(illustration, label, slot, panel.crop, sheet)]
        bubbles = self.bubbles_of(panel, slot.w_mm / slot.h_mm)
        if bubbles:
            style = f"{self.place(slot)};width:{mm(slot.w_mm)};height:{mm(slot.h_mm)}"
            out.append(panel_svg([b for _line, b in bubbles], panel.id, slot.w_mm, slot.h_mm, style))
        if panel.narration.strip():
            box = comic_caption(slot, self.box)
            out.append(self.block(f"text:{panel.id}", sheet, box, self.paragraphs(panel.narration), classes="comic-caption"))
        for line, bubble in bubbles:
            area = text_box(body_of(bubble, slot.w_mm, slot.h_mm))
            where = Slot("text", slot.x_mm + area.x, slot.y_mm + area.y, area.w, area.h)
            out.append(
                self.block(
                    f"bubble:{panel.id}:{bubble.id}", sheet, where, f"<p>{esc(line.text)}</p>",
                    classes="bubble-text", fit_kind="bubble",
                )
            )
        return "".join(out)

    def bubbles_of(self, panel: Panel, aspect: float | None = None) -> list[tuple[Line, Bubble]]:
        """Each line with its bubble, in the order the lines are spoken. A line that lost its
        bubble gets the first-guess one (for a panel of shape `aspect`), so that no dialogue is
        dropped from the page."""
        by_line = {b.line_index: b for b in panel.bubbles}
        comic = self.spec.format.comic
        guesses = default_bubbles(
            panel.id, panel.lines, bool(panel.narration.strip()), bool(comic and comic.reading == "rtl"), aspect
        )
        pairs = []
        for index, line in enumerate(panel.lines):
            bubble = by_line.get(index) or guesses[index]
            if bubble.id in {b.id for _l, b in pairs}:  # keep ids unique in the page
                bubble = bubble.model_copy(update={"id": f"{bubble.id}-line-{index + 1}"})
            pairs.append((line, bubble))
        return pairs

    def content(self, sheet: Sheet) -> str:
        page = sheet.page
        assert page is not None
        if page.template.startswith("comic_"):
            return self.comic(sheet)
        if len(page.panels) != 1:
            raise BookError(f"Page {page.id} has {len(page.panels)} panels; the picture-book renderer draws one")
        panel = page.panels[0]
        side = sheet.half or sheet.side
        slots = template_slots(page.template, self.box, side, self.spec)
        illustration = next((i for i in self.plan.illustrations if i.id == panel.illustration_id), None)
        label = scene_name(self.plan, illustration) if illustration else page.id
        out: list[str] = []
        for slot in slots:
            if slot.kind == "image":
                out.append(self.picture(illustration, label, slot, panel.crop, sheet))
                continue
            inner = self.paragraphs(panel.narration) + "".join(self.line(x) for x in panel.lines)
            if inner:
                block_id = f"text:{panel.id}"
                alone = "text-page" if page.template == TEXT_ONLY else ""  # in the middle of its page
                out.append(self.block(block_id, sheet, slot, inner, classes=alone))
        return "".join(out)

    def cover(self, sheet: Sheet) -> str:
        kind = sheet.kind
        illustration = illustration_of(self.plan, kind)
        label = "Cover" if kind == "cover" else "Back cover"
        x, y, w, h = full_bleed(self.box)
        out = [self.picture(illustration, label, Slot("image", x, y, w, h), Crop(), sheet)]
        if kind == "cover" and self.spec.title.strip():
            left, width = text_span(self.box, "right")
            slot = Slot("caption", left, self.box.safe_mm, width, self.box.trim_h_mm * 0.2)
            out.append(
                self.block(
                    "title:cover", sheet, slot, f"<p>{esc(self.spec.title)}</p>",
                    maximum=self.body_pt * TITLE_FACTOR, classes="title centered",
                )
            )
        return "".join(out)

    def front_matter(self, sheet: Sheet) -> str:
        left, width = text_span(self.box, sheet.side)
        height = self.box.trim_h_mm
        if sheet.kind == "title":
            slot = Slot("text", left, height * 0.3, width, height * 0.3)
            return self.block(
                "title:title-page", sheet, slot, f"<p>{esc(self.spec.title)}</p>",
                maximum=self.body_pt * TITLE_FACTOR, classes="title centered",
            )
        text = self.spec.dedication if sheet.kind == "dedication" else self.spec.end_text
        if not text.strip():
            return ""
        slot = Slot("text", left, height * 0.3, width, height * 0.3)
        return self.block(f"text:{sheet.page_id}", sheet, slot, self.paragraphs(text), classes="centered")


def build_html(
    store: BookStore,
    mode: Mode,
    draft: bool = False,
    font_sizes: dict[str, float] | None = None,
    pages: Sequence[int] | None = None,
) -> BuiltHtml:
    builder = _Builder(store, mode, draft, font_sizes)
    chosen = sheets(builder.spec, builder.plan)
    if pages is not None:
        wanted = set(pages)
        chosen = [s for s in chosen if s.number in wanted]
    body = "\n".join(builder.sheet(s) for s in chosen)
    lang = builder.spec.language if re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*", builder.spec.language) else "en"
    document = (
        f'<!DOCTYPE html>\n<html lang="{esc(lang)}"><head><meta charset="utf-8">'
        f"<title>{esc(builder.spec.title)}</title><style>\n{css(builder.spec, builder.box)}\n</style></head>"
        f"<body>\n{body}\n</body></html>\n"
    )
    return BuiltHtml(document, builder.images)


def render_html(
    store: BookStore,
    mode: Mode,
    draft: bool = False,
    font_sizes: dict[str, float] | None = None,
    pages: Sequence[int] | None = None,
) -> str:
    """The book (or, with `pages`, only those PDF pages) as HTML. `font_sizes` maps text block
    ids (`data-fit`) to sizes in points, as `fit.fit_text` chose them. In draft mode a missing
    picture becomes a labelled placeholder; otherwise it is an error."""
    return build_html(store, mode, draft, font_sizes, pages).html
