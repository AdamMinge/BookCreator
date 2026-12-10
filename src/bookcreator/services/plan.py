"""Editing the page plan: validated saves and the page operations (move, template, split, merge).

Every change builds a complete new `PagePlan` and checks it with `validate_plan` before anything
is saved, so a refused change leaves the current revision exactly as it was. A plan that is
already off (the book now needs 14 pages and the plan has 12) can still be worked on: a change is
refused only if it brings a new problem or moves the page count further from what the book needs.
Approving needs a plan with no problem at all.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import ValidationError

from bookcreator.core.models import TEXT_ONLY, Illustration, Page, PagePlan, Panel, StoryDraft, TemplateId
from bookcreator.core.validate import validate_plan
from bookcreator.services import Conflict, NotFound, OpenBook, locked
from bookcreator.services.plan_ids import fresh_id, used_ids
from bookcreator.story.planner import (
    panel_aspect,
    panel_bubble_shape,
    panel_text,
    reconcile_bubbles,
    scene_of_beats,
    within_references,
)

_COUNT = re.compile(r"^the plan has (\d+) content pages but the book needs (\d+)")
_BY_PAGE = re.compile(r"^page (\S+?):")
_BY_PANEL = re.compile(r"^panel (\S+?):")
_BY_ILLUSTRATION = re.compile(r"^illustration (\S+?):")


class PlanInvalid(Exception):
    """The change would leave a plan that breaks a rule. `problems` is what the UI shows,
    each `{"page_id": str | None, "message": str}` (`None`: the plan as a whole)."""

    def __init__(self, problems: list[dict[str, Any]]):
        super().__init__("; ".join(p["message"] for p in problems))
        self.problems = problems


def problem_items(plan: PagePlan, errors: list[str]) -> list[dict[str, Any]]:
    """Plan check messages (`validate_plan`, `speaker_problems`), each tied to the page it is about
    when it names one."""
    page_of_panel = {panel.id: page.id for page in plan.pages for panel in page.panels}
    page_of_illustration = {
        panel.illustration_id: page.id for page in plan.pages for panel in page.panels if panel.illustration_id
    }
    page_ids = {page.id for page in plan.pages}
    items = []
    for message in errors:
        page_id = None
        if match := _BY_PAGE.match(message):
            page_id = match.group(1) if match.group(1) in page_ids else None
        elif match := _BY_PANEL.match(message):
            page_id = page_of_panel.get(match.group(1))
        elif match := _BY_ILLUSTRATION.match(message):
            page_id = page_of_illustration.get(match.group(1))
        items.append({"page_id": page_id, "message": message})
    return items


# --------------------------------------------------------------------- the checks


def _off_by(errors: list[str]) -> int:
    for message in errors:
        if match := _COUNT.match(message):
            return abs(int(match.group(1)) - int(match.group(2)))
    return 0


_LIVE = ("pending", "running", "paused")


RUNNING_MESSAGE = (
    "The text for this step is being generated right now. Wait for it, or cancel it, then try again."
)


def require_no_live_run(book: OpenBook, target: Literal["story", "plan"]) -> None:
    """Text is being generated for this step: changing it now would be overwritten (or overwrite)."""
    if book.queue is None:
        return
    if any(r["target"] == target and r["state"] in _LIVE for r in book.queue.snapshot()["runs"]):
        raise Conflict("job_running", RUNNING_MESSAGE)


_PLAN_NEEDS_STORY = "Write the story first, then plan its pages."


def _refresh_aspects(book: OpenBook, plan: PagePlan) -> None:
    """A picture's shape follows its page's template and its place on the page."""
    by_id = {i.id: i for i in plan.illustrations}
    for page in plan.pages:
        for index, panel in enumerate(page.panels):
            illustration = by_id.get(panel.illustration_id)
            if illustration is not None and illustration.kind == "scene":
                illustration.aspect_ratio = panel_aspect(book.store.spec, page.template, index)


@locked
def save_plan(
    book: OpenBook, plan: PagePlan, current: PagePlan | None = None, *, dry_run: bool = False
) -> PagePlan:
    """Validate `plan` and make it the new working revision (nothing happens if it is unchanged).

    Raises `PlanInvalid` and saves nothing when the plan is worse than the current one. Returns
    the plan as it is (or, with `dry_run`, as it would be: checked the same way, never saved),
    with the pictures' shapes made again."""
    draft = book.require_story(_PLAN_NEEDS_STORY)
    plan = plan.model_copy(deep=True)
    _refresh_aspects(book, plan)
    errors = validate_plan(book.store.spec, draft, plan)
    if errors:
        before = validate_plan(book.store.spec, draft, current) if current is not None else []
        known = {e for e in before if not _COUNT.match(e)}
        new = [e for e in errors if not _COUNT.match(e) and e not in known]
        if new or _off_by(errors) > _off_by(before):
            raise PlanInvalid(problem_items(plan, errors))
    if plan != current and not dry_run:
        book.store.save_revision("plan", plan)
    return plan


@locked
def replace_plan(book: OpenBook, plan: PagePlan) -> None:
    """The author's edit of the whole plan (descriptions, cast, ...)."""
    require_no_live_run(book, "plan")
    save_plan(book, plan, book.store.current_plan())


@locked
def approve_plan(book: OpenBook) -> None:
    current = book.require_plan("There is no page plan to approve yet.")
    errors = validate_plan(book.store.spec, book.require_story(_PLAN_NEEDS_STORY), current)
    if errors:
        raise PlanInvalid(problem_items(current, errors))
    book.store.state.step_approvals["plan"] = book.store.state.current["plan"]
    book.store.save_state()


# ------------------------------------------------------------------ the operations


def _working_copy(book: OpenBook) -> PagePlan:
    require_no_live_run(book, "plan")
    return book.require_plan().model_copy(deep=True)


def _page_index(plan: PagePlan, page_id: str) -> int:
    for i, page in enumerate(plan.pages):
        if page.id == page_id:
            return i
    raise NotFound(f"No page {page_id!r} in the plan")


def _refuse(page_id: str | None, message: str) -> PlanInvalid:
    return PlanInvalid([{"page_id": page_id, "message": message}])


def _commit(book: OpenBook, plan: PagePlan, dry_run: bool = False) -> PagePlan:
    try:
        plan = PagePlan.model_validate(plan.model_dump())
    except ValidationError as exc:  # e.g. a template that does not exist
        raise _refuse(None, "; ".join(e["msg"] for e in exc.errors())) from exc
    return save_plan(book, plan, book.store.current_plan(), dry_run=dry_run)


@locked
def move_page(book: OpenBook, page_id: str, to_index: int) -> None:
    plan = _working_copy(book)
    start = _page_index(plan, page_id)
    if not 0 <= to_index < len(plan.pages):
        raise _refuse(page_id, f"There is no position {to_index + 1}: the book has {len(plan.pages)} pages")
    plan.pages.insert(to_index, plan.pages.pop(start))
    _commit(book, plan)


@locked
def set_template(book: OpenBook, page_id: str, template: TemplateId, *, dry_run: bool = False) -> PagePlan:
    """Change a page's template. With `dry_run` it is only checked, and the plan that would result
    is returned (the Layout step asks before it changes a picture's shape)."""
    plan = _working_copy(book)
    page = plan.pages[_page_index(plan, page_id)]
    page.template = template
    if template == TEXT_ONLY:
        _take_pictures_off(plan, page)
    elif template in book.store.spec.templates:
        for panel in page.panels:
            if panel.illustration_id is None:
                _put_picture_on(book, plan, panel)
    return _commit(book, plan, dry_run)


def _take_pictures_off(plan: PagePlan, page: Page) -> None:
    """A page that becomes text only: its pictures leave the plan. Their versions stay in the
    book, and come back with the picture (`_put_picture_on`)."""
    gone = {panel.illustration_id for panel in page.panels}
    plan.illustrations = [i for i in plan.illustrations if i.id not in gone]
    for panel in page.panels:
        panel.illustration_id = None


def _earlier_picture(book: OpenBook, panel: Panel, taken: set[str]) -> Illustration | None:
    """The picture this panel last had, in the newest plan where it had one, while it still shows
    the same beats."""
    for item in reversed(book.store.list_revisions("plan")):
        plan = book.store.load_revision("plan", item["rev"])
        if not isinstance(plan, PagePlan):
            continue
        for page in plan.pages:
            for old in page.panels:
                if old.id == panel.id and old.illustration_id is not None:
                    found = next((i for i in plan.illustrations if i.id == old.illustration_id), None)
                    same = old.beat_ids == panel.beat_ids and found is not None and found.id not in taken
                    return found.model_copy(deep=True) if found is not None and same else None
    return None


def _put_picture_on(book: OpenBook, plan: PagePlan, panel: Panel) -> None:
    """A text-only page that gets a picture: the one it had before, with its versions, if it had
    one; else a new one, described by what its beats say happens (the author may rewrite it). A
    subject that has left the book since is left out of it."""
    spec = book.store.spec
    picture = _earlier_picture(book, panel, {i.id for i in plan.illustrations})
    new = picture is None
    if picture is None:
        draft = book.require_story(_PLAN_NEEDS_STORY)
        picture = scene_of_beats(fresh_id("ill", used_ids(book.store)), [b for b in draft.beats if b.id in panel.beat_ids])
    outfits = {c.id: c.outfits for c in spec.characters}
    known = {p.id for p in spec.places}
    picture.cast = [m for m in picture.cast if m.outfit in outfits.get(m.character_id, {})]
    picture.places = [p for p in picture.places if p in known]
    if new:
        picture = within_references(spec, picture)
    panel.illustration_id = picture.id
    covers = next((n for n, i in enumerate(plan.illustrations) if i.kind != "scene"), len(plan.illustrations))
    plan.illustrations.insert(covers, picture)


def _panel_text(draft: StoryDraft, beat_ids: list[str]) -> dict[str, Any]:
    narration, lines = panel_text({b.id: b for b in draft.beats}, beat_ids)
    return {"narration": narration, "lines": lines}


@locked
def split_page(book: OpenBook, page_id: str, at: int | None = None) -> None:
    """Split a page in two. A comic page splits between panels (`at` panels stay on the first
    page); a picture-book page splits its beats, and the second page starts from a copy of the
    picture (the author then rewrites its description), or has none when the first has none."""
    draft = book.require_story(_PLAN_NEEDS_STORY)
    plan = _working_copy(book)
    index = _page_index(plan, page_id)
    page = plan.pages[index]
    comic = book.store.spec.format.kind == "comic"
    parts = len(page.panels) if comic else len(page.panels[0].beat_ids) if page.panels else 0
    if parts < 2:
        what = "panel" if comic else "beat"
        raise _refuse(page_id, f"Page {page_id} shows only one {what}, so it cannot be split")
    at = parts // 2 if at is None else at
    if not 1 <= at < parts:
        raise _refuse(page_id, f"Split after 1 to {parts - 1}, not {at}")

    taken_pages = {p.id for p in plan.pages}
    second_id = fresh_id("page", taken_pages)
    if comic:
        first = page.model_copy(update={"panels": page.panels[:at], "template": f"comic_{at}"})
        second = Page(id=second_id, template=f"comic_{parts - at}", panels=page.panels[at:])
    else:
        panel = page.panels[0]
        illustration = next((i for i in plan.illustrations if i.id == panel.illustration_id), None)
        taken = used_ids(book.store)  # an id that still holds an older picture's versions is not free
        copy_id = fresh_id("ill", taken) if illustration is not None else None
        panel_id = fresh_id("panel", taken)
        if illustration is not None:
            plan.illustrations.append(illustration.model_copy(update={"id": copy_id}, deep=True))
        keep, rest = panel.beat_ids[:at], panel.beat_ids[at:]
        first = page.model_copy(
            update={"panels": [panel.model_copy(update={"beat_ids": keep, **_panel_text(draft, keep)})]}
        )
        second = Page(
            id=second_id,
            template=page.template,
            panels=[
                Panel(id=panel_id, beat_ids=rest, illustration_id=copy_id, crop=panel.crop, **_panel_text(draft, rest))
            ],
        )
    plan.pages[index : index + 1] = [first, second]
    _commit(book, plan)


@locked
def merge_pages(book: OpenBook, page_id: str, with_page_id: str) -> None:
    """Merge two neighbouring pages into the first one. Comic panels are put together on one
    page; a picture-book page keeps its first picture (the second page's, when the first is text
    only) and shows both pages' beats."""
    draft = book.require_story(_PLAN_NEEDS_STORY)
    plan = _working_copy(book)
    a, b = _page_index(plan, page_id), _page_index(plan, with_page_id)
    if b != a + 1:
        raise _refuse(page_id, f"Pages {page_id} and {with_page_id} are not neighbours, in that order")
    first, second = plan.pages[a], plan.pages[b]
    if book.store.spec.format.kind == "comic":
        panels = first.panels + second.panels
        if len(panels) > 4:
            raise _refuse(page_id, f"A comic page has at most 4 panels, and these would make {len(panels)}")
        merged = first.model_copy(update={"panels": panels, "template": f"comic_{len(panels)}"})
    else:
        if not first.panels or not second.panels:
            raise _refuse(page_id, "A page without pictures cannot be merged")
        keep, gone = first.panels[0], second.panels[0]
        beat_ids = keep.beat_ids + gone.beat_ids
        if keep.illustration_id is None and gone.illustration_id is not None:
            first = first.model_copy(update={"template": second.template})
            keep, gone = gone, keep
        merged = first.model_copy(
            update={"panels": [keep.model_copy(update={"beat_ids": beat_ids, "bubbles": [], **_panel_text(draft, beat_ids)})]}
        )
        plan.illustrations = [i for i in plan.illustrations if i.id != gone.illustration_id]
    plan.pages[a : b + 1] = [merged]
    _commit(book, plan)


# ------------------------------------------------------------ the story's text, in the pages


def out_of_date_pages(plan: PagePlan, draft: StoryDraft | None) -> list[str]:
    """Pages that show a beat the story no longer has (it was rewritten): their text cannot follow."""
    known = {b.id for b in (draft.beats if draft else [])}
    return [p.id for p in plan.pages if any(i not in known for panel in p.panels for i in panel.beat_ids)]


def follow_story(book: OpenBook, plan: PagePlan) -> PagePlan:
    """`plan` with each panel's narration and lines taken again from its beats in the current story.

    A story text edit only affects layout, so only text moves. In a comic a beat's words appear on
    the first panel that shows it, and the bubbles follow the lines: those of lines that are still
    there stay where the author put them, new lines get first-guess bubbles. A panel with a beat
    the story no longer has, or with no beat, is left alone. Nothing is checked or refused:
    problems show on Pages."""
    draft = book.store.current_story()
    if draft is None:
        return plan
    beats = {b.id: b for b in draft.beats}
    comic = book.store.spec.format.kind == "comic"
    settings = book.store.spec.format.comic
    rtl = bool(settings and settings.reading == "rtl")
    shown: set[str] | None = set() if comic else None  # a comic beat's words appear on its first panel only
    new = plan.model_copy(deep=True)
    for page in new.pages:
        for index, panel in enumerate(page.panels):
            if not panel.beat_ids or any(i not in beats for i in panel.beat_ids):
                if shown is not None:
                    shown.update(panel.beat_ids)  # left alone: its words stay where they are
                continue
            narration, lines = panel_text(beats, panel.beat_ids, shown)
            panel.narration, panel.lines = narration, lines
            if comic:
                shape = panel_bubble_shape(book.store.spec, page.template, index)
                panel.bubbles = reconcile_bubbles(panel.id, panel.bubbles, lines, bool(narration), rtl, shape)
    return new


@locked
def sync_text(book: OpenBook) -> bool:
    """Make the current plan say what the current story says. True if a new plan revision was made.

    No revision is made for nothing, and illustrations are not touched, so they stay fresh."""
    plan = book.store.current_plan()
    if plan is None:
        return False
    new = follow_story(book, plan)
    if new == plan:
        return False
    book.store.save_revision("plan", new)
    return True
