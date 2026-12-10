"""Plan validation: returns user-readable errors, never raises for plan problems."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from bookcreator.core.models import (
    TEXT_ONLY,
    Beat,
    BookSpec,
    CastMember,
    ComicSettings,
    Line,
    PagePlan,
    StoryDraft,
)
from bookcreator.core.subjects import all_subjects, subject_ids, subject_type


def _duplicates(label: str, ids: Iterable[str]) -> list[str]:
    return [f"duplicate {label} id {i}" for i, n in Counter(ids).items() if n > 1]


def subject_problems(
    spec: BookSpec,
    where: str,
    *,
    cast: Iterable[CastMember] = (),
    lines: Iterable[Line] = (),
    places: Iterable[str] = (),
) -> list[str]:
    """The one check of the subjects a beat, panel or picture names: unknown speakers, then
    unknown characters or outfits in the cast, then unknown places or things. Each message starts
    with `where` ("beat b3", "illustration ill-1")."""
    characters = {c.id: c for c in spec.characters}
    known_places = {s.id for s in all_subjects(spec) if subject_type(s) != "character"}
    errors = [f"{where}: unknown speaker {line.speaker}" for line in lines if line.speaker not in characters]
    for member in cast:
        char = characters.get(member.character_id)
        if char is None:
            errors.append(f"{where}: unknown character {member.character_id}")
        elif member.outfit not in char.outfits:
            errors.append(f"{where}: unknown outfit {member.outfit} for {member.character_id}")
    errors += [f"{where}: unknown place or thing {place}" for place in places if place not in known_places]
    return errors


def story_problems(spec: BookSpec, beats: Iterable[Beat]) -> list[str]:
    """`subject_problems` of every story beat, in order (what the story writer and the page plan
    check alike)."""
    return [
        problem
        for beat in beats
        for problem in subject_problems(
            spec, f"beat {beat.id}", lines=beat.lines, cast=beat.cast, places=beat.places
        )
    ]


def validate_plan(spec: BookSpec, draft: StoryDraft, plan: PagePlan) -> list[str]:
    errors: list[str] = []

    # Duplicate ids
    # one id space for every subject (characters, places and things)
    errors += _duplicates("character, place or thing", subject_ids(spec))
    errors += _duplicates("outline beat", (b.id for b in draft.outline.beats))
    errors += _duplicates("beat", (b.id for b in draft.beats))
    errors += _duplicates("page", (p.id for p in plan.pages))
    errors += _duplicates("panel", (pn.id for p in plan.pages for pn in p.panels))
    errors += _duplicates("illustration", (i.id for i in plan.illustrations))
    for page in plan.pages:
        for panel in page.panels:
            errors += _duplicates(f"bubble in panel {panel.id},", (b.id for b in panel.bubbles))

    # Speakers, cast and outfits, places and things
    errors += story_problems(spec, draft.beats)
    for illustration in plan.illustrations:
        errors += subject_problems(
            spec, f"illustration {illustration.id}", cast=illustration.cast, places=illustration.places
        )

    # Pages, templates, panels
    comic = spec.format.comic or ComicSettings()
    illustration_ids = {i.id for i in plan.illustrations}
    total_pages = 0
    for page in plan.pages:
        total_pages += 2 if page.template == "spread" else 1
        if page.template not in spec.templates:
            errors.append(f"page {page.id}: template {page.template} is not available in this format")
        n = len(page.panels)
        if page.template.startswith("comic_"):
            want = int(page.template.removeprefix("comic_"))
            if n != want:
                errors.append(f"page {page.id}: template {page.template} needs {want} panels, has {n}")
            if not comic.panels_min <= want <= comic.panels_max:
                errors.append(
                    f"page {page.id}: template {page.template} is outside the format's "
                    f"{comic.panels_min}-{comic.panels_max} panels per page"
                )
        elif n != 1:
            errors.append(f"page {page.id}: template {page.template} needs exactly 1 panel, has {n}")
        for panel in page.panels:
            if page.template == TEXT_ONLY:
                if panel.illustration_id is not None:
                    errors.append(f"page {page.id}: a text-only page has no picture")
            elif panel.illustration_id is None:
                errors.append(f"page {page.id}: template {page.template} needs a picture")
            elif panel.illustration_id not in illustration_ids:
                errors.append(f"panel {panel.id}: unknown illustration {panel.illustration_id}")
            errors += subject_problems(spec, f"panel {panel.id}", lines=panel.lines)
            for bubble in panel.bubbles:
                if not 0 <= bubble.line_index < len(panel.lines):
                    errors.append(
                        f"panel {panel.id}: bubble {bubble.id} line_index {bubble.line_index} "
                        f"has no matching line"
                    )

    if total_pages != spec.content_pages:
        errors.append(
            f"the plan has {total_pages} content pages but the book needs {spec.content_pages} "
            f"(a spread counts as 2)"
        )

    # Beat coverage and order
    beat_index = {b.id: i for i, b in enumerate(draft.beats)}
    covered: set[str] = set()
    last = -1
    out_of_order = False
    for page in plan.pages:
        for panel in page.panels:
            for beat_id in panel.beat_ids:
                if beat_id not in beat_index:
                    errors.append(f"panel {panel.id}: unknown beat {beat_id}")
                    continue
                covered.add(beat_id)
                idx = beat_index[beat_id]
                if idx < last and not out_of_order:
                    out_of_order = True
                    errors.append(
                        f"panel {panel.id}: beat {beat_id} is out of order; beats must appear "
                        f"in story order"
                    )
                last = max(last, idx)
    for beat in draft.beats:
        if beat.id not in covered:
            errors.append(f"beat {beat.id} does not appear in any panel")

    return errors


def speaker_problems(plan: PagePlan) -> list[str]:
    """Panels with a line spoken by someone who is not in the panel's picture, once per speaker.

    Kept out of `validate_plan` on purpose: a plan made before the planner put every speaker in
    the picture is still valid (it can be edited and approved); the Pages step shows these as
    warnings on their page."""
    casts = {i.id: {m.character_id for m in i.cast} for i in plan.illustrations}
    problems = []
    for page in plan.pages:
        for panel in page.panels:
            cast = casts.get(panel.illustration_id)
            if cast is None:  # a missing picture is `validate_plan`'s business
                continue
            for speaker in dict.fromkeys(line.speaker for line in panel.lines):
                if speaker not in cast:
                    problems.append(f"panel {panel.id}: {speaker} speaks but is not in the picture")
    return problems
