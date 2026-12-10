"""Stable picture ids when the pages are planned again.

The planner numbers its pictures by position (`ill-3-1` is the first picture of page 3), so a
new plan hands the same id to a different scene as soon as the pages shift. A picture's versions,
its chosen one and the pilot all hang on that id. `carry_ids` gives the new plan's panels the ids
of the old panels that tell the same part of the story (same beats, or the most beats in common),
so an unchanged scene keeps its pictures and a scene never inherits another's.
"""

from __future__ import annotations

from bookcreator.core.models import Illustration, PagePlan, Panel
from bookcreator.core.store import BookStore


def used_plan_ids(plans: list[PagePlan], illustration_targets: set[str]) -> set[str]:
    """Every id any plan revision ever used, and every picture id that has candidates."""
    used = set(illustration_targets)
    for plan in plans:
        used.update(i.id for i in plan.illustrations)
        used.update(p.id for page in plan.pages for p in page.panels)
    return used


def used_ids(store: BookStore) -> set[str]:
    """The one rule for a new picture or panel id: every id any plan revision of the book ever
    used, and every picture that has candidates. An id in this set may still hold an older
    scene's versions, choice or pilot place, so it is never handed to a different scene."""
    plans = [store.load_revision("plan", r["rev"]) for r in store.list_revisions("plan")]
    targets = {
        c.target.removeprefix("illustration/")
        for c in store.all_candidates()
        if c.target.startswith("illustration/")
    }
    return used_plan_ids([p for p in plans if isinstance(p, PagePlan)], targets)


def fresh_id(prefix: str, taken: set[str]) -> str:
    """`prefix-1`, `prefix-2`, ...: the first that is not in `taken`."""
    n = 1
    while f"{prefix}-{n}" in taken:
        n += 1
    return f"{prefix}-{n}"


def _scene_panels(plan: PagePlan) -> list[tuple[Panel, Illustration]]:
    by_id = {i.id: i for i in plan.illustrations}
    found = []
    for page in plan.pages:
        for panel in page.panels:
            illustration = by_id.get(panel.illustration_id)
            if illustration is not None and illustration.kind == "scene":
                found.append((panel, illustration))
    return found


def _story_keys(scenes: list[tuple[Panel, Illustration]]) -> list[tuple[str, ...]]:
    """What part of the story each panel tells: its beats, or for a panel of no beat (a wordless
    page) the beat it follows and how many wordless panels came between."""
    keys: list[tuple[str, ...]] = []
    after, quiet = "", 0
    for panel, _ in scenes:
        if panel.beat_ids:
            keys.append(tuple(panel.beat_ids))
            after, quiet = panel.beat_ids[-1], 0
        else:
            quiet += 1
            keys.append(("", after, str(quiet)))
    return keys


def _match(old: list[tuple[Panel, Illustration]], new: list[tuple[Panel, Illustration]]) -> dict[int, tuple[int, bool]]:
    """new index -> (old index, same beats). Same beats first (a wordless panel: after the same
    beat), then the largest overlap; each old panel is used once."""
    old_keys, new_keys = _story_keys(old), _story_keys(new)
    taken_old: set[int] = set()
    taken_ill: set[str] = set()
    matched: dict[int, tuple[int, bool]] = {}

    def take(n: int, o: int, same: bool) -> None:
        matched[n] = (o, same)
        taken_old.add(o)
        taken_ill.add(old[o][1].id)

    for n, (panel, _) in enumerate(new):
        for o, (before, illustration) in enumerate(old):
            if o not in taken_old and illustration.id not in taken_ill and old_keys[o] == new_keys[n]:
                take(n, o, True)
                break
    pairs = []
    for n, (panel, _) in enumerate(new):
        if n in matched:
            continue
        for o, (before, _) in enumerate(old):
            overlap = len(set(panel.beat_ids) & set(before.beat_ids))
            if overlap and o not in taken_old:
                pairs.append((-overlap, n, o))
    for _, n, o in sorted(pairs):
        if n not in matched and o not in taken_old and old[o][1].id not in taken_ill:
            take(n, o, False)
    return matched


def carry_ids(old: PagePlan | None, new: PagePlan, used_ids: set[str]) -> PagePlan:
    """The new plan, its pictures given the ids of the old plan's matching ones.

    A new scene picture whose panel has the same beats as an old panel takes that panel's ids,
    and keeps its description, cast, places and things, and reference detail (the picture stays
    fresh; only the shape is new). Failing
    that, the old panel with the most beats in common (at least one, each old panel once) lends its
    ids, with the new description and cast. Every other picture and panel gets an id that is in
    none of `used_ids`. Covers keep their ids. Returns a copy; neither plan is changed."""
    plan = new.model_copy(deep=True)
    old_scenes = _scene_panels(old) if old is not None else []
    new_scenes = _scene_panels(plan)
    matched = _match(old_scenes, new_scenes)
    taken = set(used_ids)
    for o, _ in matched.values():  # carried ids are decided first: no other picture may be given one
        taken.update((old_scenes[o][0].id, old_scenes[o][1].id))
    for n, (panel, illustration) in enumerate(new_scenes):
        found = matched.get(n)
        if found is not None:
            before, before_ill = old_scenes[found[0]]
            panel_id, ill_id = before.id, before_ill.id
            if found[1]:  # the same scene: what the author sees and may have edited stays
                illustration.description = before_ill.description
                illustration.cast = [m.model_copy() for m in before_ill.cast]
                illustration.places = list(before_ill.places)
                illustration.reference_detail = before_ill.reference_detail
                panel.crop = before.crop.model_copy()
                if before.lines == panel.lines:
                    panel.bubbles = [b.model_copy() for b in before.bubbles]
        else:
            ill_id, panel_id = illustration.id, panel.id
            if ill_id in taken:
                ill_id = fresh_id("ill", taken)
            taken.add(ill_id)
            if panel_id in taken:
                panel_id = fresh_id("panel", taken)
            taken.add(panel_id)
        illustration.id = ill_id
        panel.id, panel.illustration_id = panel_id, ill_id
    _carry_text_panels(old, plan, taken)
    return plan


def _carry_text_panels(old: PagePlan | None, plan: PagePlan, taken: set[str]) -> None:
    """The panels without a picture: the id of the old panel with the same beats (so the picture
    it may have had can come back), else one that is in none of `taken`."""
    in_use = {p.id for page in plan.pages for p in page.panels if p.illustration_id is not None}
    before = {tuple(p.beat_ids): p.id for page in (old.pages if old else []) for p in page.panels if p.beat_ids}
    for page in plan.pages:
        for panel in page.panels:
            if panel.illustration_id is not None:
                continue
            same = before.get(tuple(panel.beat_ids))
            if same is not None and same not in in_use:
                panel.id = same
            elif panel.id in taken or panel.id in in_use:
                panel.id = fresh_id("panel", taken | in_use)
            in_use.add(panel.id)
            taken.add(panel.id)

