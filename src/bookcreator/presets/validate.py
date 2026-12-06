"""What a preset must satisfy beyond its shape, as one message per field.

The messages are keyed by the dotted path of the field (`local.revision`, `typography.min_pt`),
which is how the preset editor shows them beside the field. The LoRA rules are the local
engine's own (`images.local._style_lora` calls `lora_problems`), so the editor refuses exactly
what the engine would refuse later.
"""

from __future__ import annotations

import math
import re
from typing import Any

from bookcreator.core.models import FormatPreset, StylePreset

_LORA_REPO = re.compile(r"[\w.-]+/[\w.-]+")
_LORA_REVISION = re.compile(r"[0-9a-f]{40}")
_COLOUR = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
COMIC_TEMPLATES = ("comic_1", "comic_2", "comic_3", "comic_4")

Problems = dict[str, str]


def lora_problems(local: Any) -> Problems:
    """What is wrong with the LoRA a style's `local` dict names; empty when it names none.

    Only a Hugging Face repo ("owner/name"), a .safetensors file (never a pickle) and a full
    commit id (so the weights cannot change under a book) are accepted."""
    if not isinstance(local, dict) or not local.get("repo"):
        return {}
    problems: Problems = {}
    repo = str(local["repo"])
    file = str(local.get("file") or "")
    revision = str(local.get("revision") or "")
    if not _LORA_REPO.fullmatch(repo) or any(part in (".", "..") for part in repo.split("/")):
        problems["local.repo"] = (
            f"The LoRA repo {repo!r} is not a Hugging Face repo like \"owner/name\"."
        )
    if not file.endswith(".safetensors") or file.startswith("/") or ".." in file.split("/"):
        problems["local.file"] = (
            f"The LoRA file {file!r} must be a .safetensors file in its repo "
            "(other formats can run code when loaded)."
        )
    if not _LORA_REVISION.fullmatch(revision):
        problems["local.revision"] = (
            f"The LoRA revision {revision!r} must be a full 40-character commit id, "
            "so the weights cannot change under a book."
        )
    weight = local.get("weight", 1.0)
    try:
        ok = not isinstance(weight, bool) and math.isfinite(float(weight))
    except (TypeError, ValueError):
        ok = False
    if not ok:
        problems["local.weight"] = f"The LoRA weight {weight!r} must be a number, such as 0.7."
    return problems


def style_problems(style: StylePreset) -> Problems:
    problems: Problems = {}
    if not style.name.strip():
        problems["name"] = "Give it a name."
    if not style.prompt.strip():
        problems["prompt"] = "Describe the look in a sentence or two: the pictures are made from it."
    bad = [c for c in style.palette if not _COLOUR.fullmatch(c)]
    if bad:
        problems["palette"] = f"{bad[0]!r} is not a colour. Use colours like #d9a066."
    local = style.local
    if not local.get("repo") and any(local.get(k) for k in ("file", "revision", "trigger")):
        problems["local.repo"] = "A LoRA needs its repository (\"owner/name\"). Fill it in, or clear the other LoRA fields."
    problems.update(lora_problems(local))
    return problems


def format_problems(fmt: FormatPreset) -> Problems:
    problems: Problems = {}
    if not fmt.name.strip():
        problems["name"] = "Give it a name."
    typography = fmt.typography
    if typography.body_pt <= 0:
        problems["typography.body_pt"] = "The text size must be more than 0."
    if typography.min_pt <= 0:
        problems["typography.min_pt"] = "The smallest text size must be more than 0."
    elif typography.min_pt > typography.body_pt > 0:
        problems["typography.min_pt"] = "The smallest text size is larger than the text size."
    if typography.line_height <= 0:
        problems["typography.line_height"] = "The line height must be more than 0."
    if fmt.bleed_mm < 0:
        problems["bleed_mm"] = "The bleed cannot be negative."
    if fmt.safe_margin_mm < 0:
        problems["safe_margin_mm"] = "The safe margin cannot be negative."
    for name, (width, height) in fmt.page_sizes.items():
        if not name.strip():
            problems["page_sizes"] = "Every page size needs a name."
        elif width < 50 or height < 50:
            problems["page_sizes"] = f"The page size {name!r} is too small. Sizes are in millimetres."
    if not fmt.templates:
        problems["templates"] = "Choose at least one page template."
    elif len(set(fmt.templates)) != len(fmt.templates):
        problems["templates"] = "Each page template can be chosen once."
    else:
        is_comic = fmt.kind == "comic"
        wrong = [t for t in fmt.templates if (t in COMIC_TEMPLATES) != is_comic]
        if wrong:
            problems["templates"] = (
                f"The template {wrong[0]!r} does not belong in a "
                f"{'comic' if is_comic else 'picture book'}."
            )
    if fmt.kind == "comic":
        if fmt.comic is None:
            problems["comic"] = "A comic needs its panel settings."
        elif not 1 <= fmt.comic.panels_min <= fmt.comic.panels_max <= 4:
            problems["comic.panels_max"] = "Panels per page go from 1 to 4, and the most cannot be fewer than the least."
    return problems
