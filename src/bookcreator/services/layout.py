"""The Layout step: crop and bubble edits, text edits, and template changes.

Layout never changes what a picture is made from, with one exception: a template that gives a
picture another shape changes its aspect ratio, and that makes the chosen picture stale. Crop and
bubbles are not part of a picture's fingerprint, so editing them never does.

Page text belongs to the story: a panel's narration and lines are rebuilt from its beats whenever
the story is saved. So the Layout step edits text through the beats behind a panel (a new story
revision, then the plan follows it), never on the panel itself, or the next story save would undo
the edit.
"""

from __future__ import annotations

from typing import Any

from bookcreator.core.models import Bubble, Crop, Line, PagePlan, Panel, StoryDraft, TemplateId
from bookcreator.core.staleness import illustration_status
from bookcreator.services import Conflict, NotFound, OpenBook, locked
from bookcreator.services import plan as plan_service
from bookcreator.services import story as story_service
from bookcreator.services.export import sheet_list

USABLE = ("fresh", "accepted")


class BeatText:
    """What the author typed for one beat: its narration and its lines."""

    def __init__(self, beat_id: str, narration: str, lines: list[Line]):
        self.beat_id, self.narration, self.lines = beat_id, narration, lines


def _plan(book: OpenBook) -> PagePlan:
    plan = book.store.load_revision("plan")
    if not isinstance(plan, PagePlan):
        raise Conflict("no_plan", "Plan the pages first.")
    return plan


def _find_panel(plan: PagePlan, panel_id: str) -> Panel:
    for page in plan.pages:
        for panel in page.panels:
            if panel.id == panel_id:
                return panel
    raise NotFound(f"No panel {panel_id!r} in the plan")


# ---------------------------------------------------------------------------- crop, bubbles


@locked
def edit_panel(book: OpenBook, panel_id: str, crop: Crop | None, bubbles: list[Bubble] | None) -> None:
    """Set a panel's crop and/or bubbles through the validated plan save."""
    plan_service.require_no_live_run(book, "plan")
    current = _plan(book)
    new = current.model_copy(deep=True)
    panel = _find_panel(new, panel_id)
    if crop is not None:
        panel.crop = crop
    if bubbles is not None:
        panel.bubbles = bubbles
    plan_service.save_plan(book, new, current)


# ---------------------------------------------------------------------------- template


@locked
def change_template(
    book: OpenBook, page_id: str, template: TemplateId, dry_run: bool = False
) -> list[str]:
    """Change a page's template and say which pictures that makes out of date.

    A picture goes out of date when its shape changes and it has a usable chosen version (one
    with no version has nothing to lose, one already out of date already is). The list is worked
    out by comparing the shape of every picture before and after, the same way for a dry run
    (which saves nothing) and for the change itself, so the warning is what then happens."""
    before = _plan(book)
    shapes = {i.id: i.aspect_ratio for i in before.illustrations}
    usable = {i.id for i in before.illustrations if illustration_status(book.store, i.id) in USABLE}
    after = plan_service.set_template(book, page_id, template, dry_run=dry_run)
    return [i.id for i in after.illustrations if i.id in usable and i.aspect_ratio != shapes.get(i.id)]


# ---------------------------------------------------------------------------- text


@locked
def edit_text(book: OpenBook, panel_id: str, beats: list[BeatText]) -> None:
    """Change the narration and lines of some of the beats a panel shows.

    Goes through the story's own save: a new story revision, then the plan follows it. The
    pictures are not touched (narration is not part of what a picture is made from)."""
    plan_service.require_no_live_run(book, "plan")
    plan = _plan(book)
    panel = _find_panel(plan, panel_id)
    ids = [b.beat_id for b in beats]
    if not beats or len(set(ids)) != len(ids) or any(i not in panel.beat_ids for i in ids):
        raise plan_service.PlanInvalid(
            [{"page_id": None, "message": f"Text can only be changed for the beats shown on panel {panel_id}, once each"}]
        )
    declared = {c.id for c in book.store.spec.characters}
    for beat in beats:
        for line in beat.lines:
            if line.speaker not in declared:
                raise plan_service.PlanInvalid(
                    [{"page_id": None, "message": f"Beat {beat.beat_id}: {line.speaker} is not a character of this book"}]
                )
    draft = book.store.load_revision("story")
    if not isinstance(draft, StoryDraft):
        raise Conflict("no_story", "There is no written story.")
    by_id = {b.beat_id: b for b in beats}
    new = draft.model_copy(deep=True)
    unknown = set(ids) - {b.id for b in new.beats}
    if unknown:
        raise plan_service.PlanInvalid(
            [{"page_id": None, "message": f"The story has no beat {sorted(unknown)[0]}; plan the pages again"}]
        )
    for beat in new.beats:
        if beat.id in by_id:
            beat.narration = by_id[beat.id].narration
            beat.lines = [line.model_copy() for line in by_id[beat.id].lines]
    story_service.update_story(book, new)


# ---------------------------------------------------------------------------- the view


def layout_view(book: OpenBook) -> dict[str, Any]:
    """The pages (with their preview numbers), what the story says behind each panel, and where
    the story and plan stand. `pictures` is the chosen picture of each illustration (or None) with
    its status, for the crop view."""
    view = story_service.plan_view(book)
    plan = book.store.load_revision("plan")
    draft = book.store.load_revision("story")
    beats: dict[str, list[dict[str, Any]]] = {}
    if isinstance(plan, PagePlan) and isinstance(draft, StoryDraft):
        known = {b.id: b for b in draft.beats}
        for page in plan.pages:
            for panel in page.panels:
                beats[panel.id] = [
                    {"id": i, "narration": known[i].narration, "lines": [x.model_dump() for x in known[i].lines]}
                    for i in panel.beat_ids
                    if i in known
                ]
    pictures: dict[str, dict[str, Any] | None] = {}
    if isinstance(plan, PagePlan):
        for illustration in plan.illustrations:
            chosen = book.store.selected(f"illustration/{illustration.id}")
            pictures[illustration.id] = (
                {"path": chosen.path, "status": illustration_status(book.store, illustration.id)}
                if chosen is not None
                else None
            )
    return {
        **view,
        "beats": beats,
        "pictures": pictures,
        "pages": sheet_list(book) if isinstance(plan, PagePlan) else [],
        "story_approval": story_service.approval(book, "story"),
    }
