"""Text fitting: the largest size at which each text block fits its box, measured on the
WeasyPrint layout (the same engine that makes the PDF).

A text block is a fixed-size container marked `data-fit="<block id>"` with
`data-fit-max`/`data-fit-min` (points) and `data-page-id`; it never clips, so text that does not
fit spills out of the box and is measured as taller (or wider) than it. Sizes go down in 0.5 pt
steps from the block's maximum, and stop at its minimum. A block that does not fit even there is
reported, never hidden: `{code: "text_overflow", severity: "error", page_id, block_id}`
(`bubble_overflow`, a warning, for a block marked `data-fit-kind="bubble"`).

Blocks do not affect each other (they are absolutely positioned), so all blocks are searched at
once: one render at the largest sizes, one at the smallest for those that do not fit, then a
bisection in which every unresolved block tries its own midpoint in the same render. Results are
cached by the content of the document at its largest sizes.
"""

from __future__ import annotations

import copy
import hashlib
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from bookcreator.core.store import BookStore
from bookcreator.render.fetch import render_document

STEP_PT = 0.5
TOLERANCE_PX = 0.5  # layout rounding; far less than a line of text
_CACHE_SIZE = 32

HtmlBuilder = Callable[[dict[str, float] | None], str]


@dataclass
class _Block:
    block_id: str
    page_id: str | None
    code: str
    maximum: float
    minimum: float
    sizes: list[float]  # largest first
    fits: bool = False


def _walk(box) -> Iterator:
    yield box
    for child in getattr(box, "children", ()):
        yield from _walk(child)


def _fits(box) -> bool:
    """True if everything laid out inside the box stays inside its content area."""
    bottom = box.content_box_y() + box.height
    right = box.content_box_x() + box.width
    for inner in _walk(box):
        if inner is box:
            continue
        if inner.position_y + inner.margin_height() > bottom + TOLERANCE_PX:
            return False
        if inner.position_x + inner.margin_width() > right + TOLERANCE_PX:
            return False
    return True


def _measure(document) -> dict[str, tuple[bool, dict[str, str]]]:
    """For every `data-fit` block of the laid-out document: does it fit, and its attributes."""
    found: dict[str, tuple[bool, dict[str, str]]] = {}
    for page in document.pages:
        for box in _walk(page._page_box):
            element = getattr(box, "element", None)
            block_id = element.get("data-fit") if element is not None else None
            if block_id is None or block_id in found:
                continue
            found[block_id] = (_fits(box), dict(element.attrib))
    return found


def _sizes(maximum: float, minimum: float) -> list[float]:
    count = int((maximum - minimum) / STEP_PT + 1e-9)
    return [maximum - i * STEP_PT for i in range(count + 1)] if count > 0 else [maximum]


def _issue(block: _Block) -> dict:
    where = f" on {block.page_id}" if block.page_id else ""
    if block.code == "bubble_overflow":
        message = f"The text does not fit its speech bubble{where} even at {block.minimum:g} pt"
        severity = "warning"
    else:
        message = f"The text does not fit its box{where} even at the smallest size, {block.minimum:g} pt"
        severity = "error"
    return {
        "code": block.code,
        "severity": severity,
        "message": message,
        "page_id": block.page_id,
        "block_id": block.block_id,
        "min_pt": block.minimum,
    }


_cache: OrderedDict[str, tuple[dict[str, float], list[dict]]] = OrderedDict()
_cache_lock = threading.Lock()


def fit_text(store: BookStore, html_builder: HtmlBuilder) -> tuple[dict[str, float], list[dict]]:
    """`html_builder(sizes)` makes the document with each block at `sizes[block_id]` points
    (`None`: every block at its maximum). Returns the chosen size of every block and the
    overflow issues."""
    html = html_builder(None)
    key = hashlib.sha256(html.encode("utf-8")).hexdigest()
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            return dict(cached[0]), copy.deepcopy(cached[1])

    def run(sizes: dict[str, float] | None) -> dict[str, tuple[bool, dict[str, str]]]:
        html_now = html if sizes is None else html_builder(sizes)
        return _measure(render_document(html_now, store, stub_images=True))

    first = run(None)
    blocks: dict[str, _Block] = {}
    for block_id, (fits, attrs) in first.items():
        maximum = float(attrs.get("data-fit-max", 0) or 0)
        minimum = float(attrs.get("data-fit-min", maximum) or maximum)
        kind = attrs.get("data-fit-kind", "text")
        blocks[block_id] = _Block(
            block_id,
            attrs.get("data-page-id"),
            "bubble_overflow" if kind == "bubble" else "text_overflow",
            maximum,
            minimum,
            _sizes(maximum, minimum),
            fits,
        )
    index = {b.block_id: 0 for b in blocks.values()}  # position in `sizes` (0 = largest)

    def current() -> dict[str, float]:
        return {b.block_id: b.sizes[index[b.block_id]] for b in blocks.values()}

    # a block that does not fit and has no room to shrink is an overflow right away
    overflow = {b.block_id for b in blocks.values() if not b.fits and len(b.sizes) == 1}
    todo = [b for b in blocks.values() if not b.fits and len(b.sizes) > 1]
    if todo:
        for b in todo:
            index[b.block_id] = len(b.sizes) - 1
        smallest = run(current())
        for b in todo:
            if not smallest[b.block_id][0]:
                overflow.add(b.block_id)
        # bisection between the largest (known not to fit) and the smallest (known to fit)
        low = {b.block_id: 0 for b in todo if b.block_id not in overflow}
        high = {b.block_id: len(b.sizes) - 1 for b in todo if b.block_id not in overflow}
        while any(high[i] - low[i] > 1 for i in high):
            for i in high:
                index[i] = (low[i] + high[i]) // 2 if high[i] - low[i] > 1 else high[i]
            result = run(current())
            for i in high:
                if high[i] - low[i] <= 1:
                    continue
                if result[i][0]:
                    high[i] = index[i]
                else:
                    low[i] = index[i]
        for i in high:
            index[i] = high[i]

    sizes = current()
    issues = [_issue(blocks[i]) for i in blocks if i in overflow]
    with _cache_lock:
        _cache[key] = (dict(sizes), copy.deepcopy(issues))
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return sizes, issues


def fitted(store: BookStore) -> tuple[dict[str, float], list[dict]]:
    """The chosen sizes and overflow issues of the book as it is now (pictures do not matter
    for fitting, so a draft document is used and the result is shared by preview, checks and
    export through the cache)."""
    from bookcreator.render.html import render_html  # html does not import fit; kept lazy for clarity

    return fit_text(store, lambda sizes: render_html(store, "print", draft=True, font_sizes=sizes))
