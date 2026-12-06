"""Checks before export: everything the author should see, each with the step that fixes it.

Every issue is `{code, severity, message, step, target, page_id}` (some carry more, such as the
DPI of a picture). `step` is the workspace step to open; `target` says what to focus there
(`illustration/<id>`, `page/<id>`, ...). Severities are `error` (blocks a final export),
`warning` and `info`. In draft mode the problems with pictures (missing, not chosen, out of
date) are warnings, because a draft shows placeholders; text overflow stays an error but a draft
export is allowed to go ahead.

Codes: no_plan, missing_image, unchosen_image, stale_image, accepted_image (info: "accept as is"
is in force, the flag is visible in Export), text_overflow, bubble_overflow, low_resolution,
spread_alignment, empty_front_matter, missing_glyph, bubble_outside_safe, layout_failed.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image

from bookcreator.core.models import BookSpec, Illustration, PagePlan
from bookcreator.core.staleness import illustration_status
from bookcreator.core.store import BookError, BookStore
from bookcreator.render.bubbles import body_of, text_box
from bookcreator.render.fetch import FONT_DIR
from bookcreator.render.fit import fitted
from bookcreator.render.geometry import (
    Sheet,
    full_bleed,
    page_box,
    sheets,
    spread_image_box,
    template_slots,
)
from bookcreator.render.html import FAMILIES, illustration_of, selected_picture
from bookcreator.services.illustrations import scene_name

PRINT_DPI = 300
SAFE_TOLERANCE_MM = 0.01
MIN_DPI_FRACTION = 0.75  # below this share of the print DPI, a picture is flagged


def issue(
    code: str,
    severity: str,
    message: str,
    step: str,
    target: str | None = None,
    page_id: str | None = None,
    **extra,
) -> dict:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "step": step,
        "target": target,
        "page_id": page_id,
        **extra,
    }


@lru_cache(maxsize=8)
def _glyphs(font_file: str) -> frozenset[int]:
    return frozenset(TTFont(FONT_DIR / font_file, lazy=True).getBestCmap())


def _texts(spec: BookSpec, plan: PagePlan, all_sheets: list[Sheet]) -> list[tuple[str, str]]:
    """(page id, text) for everything typeset in the book."""
    found: list[tuple[str, str]] = []
    for sheet in all_sheets:
        if sheet.kind == "cover" or sheet.kind == "title":
            found.append((sheet.page_id, spec.title))
        elif sheet.kind == "dedication":
            found.append((sheet.page_id, spec.dedication))
        elif sheet.kind == "end":
            found.append((sheet.page_id, spec.end_text))
        elif sheet.kind == "content" and sheet.page is not None and sheet.half != "right":
            for panel in sheet.page.panels:
                found.append((sheet.page_id, panel.narration))
                found += [(sheet.page_id, line.text) for line in panel.lines]
    return found


def _check_glyphs(spec: BookSpec, plan: PagePlan, all_sheets: list[Sheet]) -> list[dict]:
    prefix = FAMILIES[spec.format.typography.font][1]
    have = _glyphs(f"{prefix}-Regular.ttf")
    issues = []
    missing: dict[str, list[str]] = {}
    for page_id, text in _texts(spec, plan, all_sheets):
        for ch in text:
            if ord(ch) in have or unicodedata.category(ch)[0] in "ZC":
                continue
            found = missing.setdefault(page_id, [])
            if ch not in found:
                found.append(ch)
    for page_id, chars in missing.items():
        shown = " ".join(chars[:6]) + (" ..." if len(chars) > 6 else "")
        issues.append(
            issue(
                "missing_glyph",
                "warning",
                f"The book font has no glyph for {shown} on {page_id}; another font will be used "
                "or the character may not appear",
                "layout",
                f"page/{page_id}",
                page_id,
                characters=chars,
            )
        )
    return issues


def _picture_area(spec: BookSpec, sheet: Sheet, panel: int = 0) -> tuple[float, float] | None:
    """Width and height in mm of the area a picture is fitted to (bleed included); `panel` is the
    index of the picture on a comic page."""
    box = page_box(spec)
    if sheet.kind in ("cover", "back_cover"):
        _x, _y, w, h = full_bleed(box)
        return w, h
    if sheet.page is None:
        return None
    if sheet.half is not None:
        _x, _y, w, h = spread_image_box(box)
        return w, h
    try:
        slots = template_slots(sheet.page.template, box, sheet.side, spec)
    except BookError:  # a template this renderer cannot draw is reported as layout_failed
        return None
    images = [s for s in slots if s.kind == "image"]
    image = images[panel] if panel < len(images) else None
    return (image.w_mm, image.h_mm) if image else None


def _dpi(path: Path, area: tuple[float, float], zoom: float):
    try:
        with Image.open(path) as img:
            width, height = img.size
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    scale = max(area[0] / width, area[1] / height) * zoom  # mm of paper per pixel (cover fit)
    return (width, height), 25.4 / scale


def _check_picture(
    store: BookStore,
    spec: BookSpec,
    plan: PagePlan,
    sheet: Sheet,
    illustration: Illustration | None,
    crop_zoom: float,
    panel_index: int,
    picture_severity: str,
    seen: set[str],
) -> list[dict]:
    """The problems with one picture on a sheet: missing, not chosen, out of date, too small."""
    if illustration is None or illustration.id in seen:
        return []
    seen.add(illustration.id)
    issues: list[dict] = []
    key = f"illustration/{illustration.id}"
    name = scene_name(plan, illustration)
    found = selected_picture(store, illustration.id)
    if found is None:
        if store.selected(key) is not None:
            message = f"{name}: the chosen picture file is missing from the book"
            code = "missing_image"
        elif store.candidates(key):
            message = f"{name}: no version is chosen yet"
            code = "unchosen_image"
        else:
            message = f"{name} has no picture yet"
            code = "missing_image"
        return [issue(code, picture_severity, message, "illustrations", key, sheet.page_id)]
    status = illustration_status(store, illustration.id)
    if status == "stale":
        issues.append(
            issue(
                "stale_image",
                picture_severity,
                f"{name}: the chosen picture is out of date (the scene or its characters "
                "changed after it was made)",
                "illustrations",
                key,
                sheet.page_id,
            )
        )
    elif status == "accepted":
        issues.append(
            issue(
                "accepted_image",
                "info",
                f"{name}: the chosen picture is out of date but accepted as it is",
                "illustrations",
                key,
                sheet.page_id,
            )
        )
    area = _picture_area(spec, sheet, panel_index)
    measured = _dpi(found[1], area, crop_zoom) if area else None
    if measured is not None and measured[1] < PRINT_DPI * MIN_DPI_FRACTION:
        (width, height), dpi = measured
        issues.append(
            issue(
                "low_resolution",
                "warning",
                f"{name}: the picture is {width}x{height} px, about {dpi:.0f} dpi at print "
                f"size ({PRINT_DPI} dpi is recommended). It will print softer.",
                "illustrations",
                key,
                sheet.page_id,
                source_px=[width, height],
                effective_dpi=round(dpi, 1),
                target_dpi=PRINT_DPI,
            )
        )
    return issues


def _check_bubbles(spec: BookSpec, all_sheets: list[Sheet]) -> list[dict]:
    """A bubble whose words (its text area, inside the body) reach outside the page's safe margin
    may be trimmed in print: a warning for each such bubble. Pictures may reach the edge; words
    may not."""
    box = page_box(spec)
    issues = []
    for sheet in all_sheets:
        page = sheet.page
        if sheet.kind != "content" or page is None or not page.template.startswith("comic_"):
            continue
        try:
            slots = template_slots(page.template, box, sheet.side, spec, panel_ids=[p.id for p in page.panels])
        except BookError:  # reported as layout_failed
            continue
        for panel, slot in zip(page.panels, slots, strict=False):
            for bubble in panel.bubbles:
                text = text_box(body_of(bubble, slot.w_mm, slot.h_mm))
                x, y = slot.x_mm + text.x, slot.y_mm + text.y
                if (
                    x < box.safe_mm - SAFE_TOLERANCE_MM
                    or y < box.safe_mm - SAFE_TOLERANCE_MM
                    or x + text.w > box.trim_w_mm - box.safe_mm + SAFE_TOLERANCE_MM
                    or y + text.h > box.trim_h_mm - box.safe_mm + SAFE_TOLERANCE_MM
                ):
                    issues.append(
                        issue(
                            "bubble_outside_safe",
                            "warning",
                            f"The words of a speech bubble on {page.id} are outside the safe margin "
                            f"({box.safe_mm:g} mm from the edge of the page) and may be trimmed. "
                            "Drag it further in.",
                            "layout",
                            f"page/{page.id}",
                            page.id,
                            panel_id=panel.id,
                            bubble_id=bubble.id,
                        )
                    )
    return issues


def check_book(store: BookStore, draft: bool = False) -> list[dict]:
    spec = store.spec
    plan = store.load_revision("plan")
    if not isinstance(plan, PagePlan):
        return [issue("no_plan", "error", "The book has no page plan yet. Plan the pages first.", "pages")]
    picture_severity = "warning" if draft else "error"
    all_sheets = sheets(spec, plan)
    issues: list[dict] = []
    seen: set[str] = set()

    for sheet in all_sheets:
        # the pictures of this sheet: (illustration, crop zoom, index of the panel)
        pictures: list[tuple[Illustration | None, float, int]] = []
        if sheet.kind in ("cover", "back_cover"):
            illustration = illustration_of(plan, sheet.kind)
            if illustration is None:
                name = "Cover" if sheet.kind == "cover" else "Back cover"
                target = "illustration/cover" if sheet.kind == "cover" else "illustration/back-cover"
                issues.append(
                    issue(
                        "missing_image",
                        picture_severity,
                        f"{name} has no picture in the page plan. Plan the pages again to add one.",
                        "pages",
                        target,
                        sheet.page_id,
                    )
                )
                continue
            pictures.append((illustration, 1.0, 0))
        elif sheet.kind == "content" and sheet.page is not None:
            comic = sheet.page.template.startswith("comic_")
            for index, panel in enumerate(sheet.page.panels if comic else sheet.page.panels[:1]):
                found_ill = next((i for i in plan.illustrations if i.id == panel.illustration_id), None)
                pictures.append((found_ill, panel.crop.zoom, index))
        for illustration, crop_zoom, panel_index in pictures:
            issues += _check_picture(
                store, spec, plan, sheet, illustration, crop_zoom, panel_index, picture_severity, seen
            )

    # spreads need facing pages
    for sheet in all_sheets:
        if sheet.half == "left" and sheet.side == "right":
            issues.append(
                issue(
                    "spread_alignment",
                    "warning",
                    f"The two-page spread {sheet.page_id} starts on a right-hand page, so its two "
                    "halves will not face each other. Move a page before it, or change a template.",
                    "layout",
                    f"page/{sheet.page_id}",
                    sheet.page_id,
                )
            )

    front = spec.format.front_matter
    for enabled, text, label, target in (
        (front.dedication, spec.dedication, "The dedication page", "dedication"),
        (front.end_page, spec.end_text, "The end page", "end_text"),
    ):
        if enabled and not text.strip():
            issues.append(
                issue(
                    "empty_front_matter",
                    "warning",
                    f"{label} is switched on but has no text",
                    "settings",
                    target,
                )
            )

    issues += _check_glyphs(spec, plan, all_sheets)
    issues += _check_bubbles(spec, all_sheets)

    try:
        _sizes, overflow = fitted(store)
    except BookError as exc:  # the plan cannot be laid out (for example, a comic page)
        issues.append(issue("layout_failed", "error", str(exc), "layout"))
        overflow = []
    for item in overflow:
        page_id = item.get("page_id")
        issues.append(
            issue(
                item["code"],
                item["severity"],
                item["message"],
                "layout",
                f"page/{page_id}" if page_id else None,
                page_id,
                block_id=item["block_id"],
            )
        )
    return issues
