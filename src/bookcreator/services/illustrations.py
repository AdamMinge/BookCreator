"""The Illustrations step: a grid of every picture, the pilot, batches, and clean-up.

Money comes first. Every request of a batch is built and checked against the image engine before
the first one is queued (a scene the engine cannot draw fails the whole batch, naming the scene,
and nothing starts), and `batch_estimate` counts exactly what `generate` submits. Results are
candidates and are never chosen for the author; a result whose inputs changed while it was being
made is kept and simply reads as stale.

Pilot: a few representative scenes are made first so that the author can check that the
characters look right before the whole book is paid for. The pilot is marked OK by the author; the
mark holds only while the pilot scenes and their characters are as they were.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any, Literal

from pydantic import ValidationError

from bookcreator.core.models import CastMember, Illustration, PagePlan, StoryDraft, Target
from bookcreator.core.staleness import (
    accept_stale as _accept_stale,
    accept_stale_many as _accept_stale_many,
    fingerprint,
    illustration_status,
)
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError
from bookcreator.core.validate import validate_plan
from bookcreator.images import prompts
from bookcreator.images.base import Capabilities, GenerationError, ImageRequest
from bookcreator.images.budget import reference_budget
from bookcreator.images.checker import cast_entries
from bookcreator.images.engine_options import declared_capabilities
from bookcreator.jobs.queue import ImageWork, JobError, JobRunning
from bookcreator.services import Conflict, NotFound, OpenBook, locked
from bookcreator.services import plan as plan_service
from bookcreator.services import story as story_service
from bookcreator.services.precheck import check_requests_async

BATCH_TARGET = "illustrations"  # the target of a batch (pilot, the rest, a hand-picked set)
_KEY = "illustration/"


@dataclass
class Estimated:
    """What the author was shown when they decided: the pictures, and the story and page plan
    revisions the count was worked out from. A start that no longer matches is refused."""

    ids: list[str]
    story: str | None
    plan: str | None


def _check_estimate(book: OpenBook, estimated: Estimated | None, ids: list[str]) -> None:
    """Refuse (before anything is approved or queued) if the book moved on since the estimate."""
    if estimated is None:
        return
    current = book.store.state.current
    if (
        current.get("story") != estimated.story
        or current.get("plan") != estimated.plan
        or list(ids) != list(estimated.ids)
    ):
        raise Conflict(
            "estimate_changed",
            "The story or the pages changed while you were deciding, so the count you saw is out "
            "of date. Nothing was started. Check the new count and try again.",
        )


def illustration_target(illustration_id: str) -> str:
    """The target of the run that makes more versions of one picture."""
    return f"illustration:{illustration_id}"


# ---------------------------------------------------------------- the plan, in order


_NEEDS_PLAN = "Plan the pages first; the pictures come from the page plan."


def reading_order(plan: PagePlan) -> list[Illustration]:
    """The cover first, then the pictures in reading order, the back cover last."""
    by_id = {i.id: i for i in plan.illustrations}
    placed: list[Illustration] = []
    for page in plan.pages:
        for panel in page.panels:
            found = by_id.get(panel.illustration_id)
            if found is not None and found not in placed:
                placed.append(found)
    loose = [i for i in plan.illustrations if i not in placed and i.kind == "scene"]
    return [
        *(i for i in plan.illustrations if i.kind == "cover"),
        *placed,
        *loose,
        *(i for i in plan.illustrations if i.kind == "back_cover"),
    ]


def scene_name(plan: PagePlan, illustration: Illustration) -> str:
    """What the author calls it: "Cover", "Back cover", "Page 3" (or "Page 3, panel 2")."""
    if illustration.kind == "cover":
        return "Cover"
    if illustration.kind == "back_cover":
        return "Back cover"
    for number, page in enumerate(plan.pages, 1):
        for index, panel in enumerate(page.panels, 1):
            if panel.illustration_id == illustration.id:
                return f"Page {number}" if len(page.panels) == 1 else f"Page {number}, panel {index}"
    return illustration.id


def _label(plan: PagePlan, illustration: Illustration) -> str:
    name = scene_name(plan, illustration)
    return f"{name} ({illustration.id})" if illustration.kind == "scene" else name


def _locations(plan: PagePlan, story: StoryDraft | None) -> dict[str, str]:
    """Where each scene happens, from the first beat of its panel that says (empty if unknown)."""
    beats = {b.id: b for b in story.beats} if story else {}
    where: dict[str, str] = {}
    for page in plan.pages:
        for panel in page.panels:
            for beat_id in panel.beat_ids:
                place = beats[beat_id].location.strip().lower() if beat_id in beats else ""
                if place and panel.illustration_id not in where:
                    where[panel.illustration_id] = place
    return where


# ---------------------------------------------------------------------- the pilot


def pilot_ids(plan: PagePlan, count: int, story: StoryDraft | None = None) -> list[str]:
    """The scenes to make first (never a cover): the one with the most characters, then one with
    a single character (a close view); then scenes with a place or thing that no scene picked so
    far shows (the one with the most such items first); then one somewhere else; after that,
    scenes spread through the book. No scene twice, and fewer than `count` when the book has
    fewer scenes."""
    scenes = [i for i in reading_order(plan) if i.kind == "scene"]
    if count < 1 or not scenes:
        return []
    where = _locations(plan, story)
    size = {i.id: len({m.character_id for m in i.cast}) for i in scenes}
    position = {i.id: n for n, i in enumerate(scenes)}
    picked: list[Illustration] = []

    def pick(found: Illustration | None) -> None:
        if found is not None and found not in picked:
            picked.append(found)

    def uncovered(scene: Illustration) -> int:
        shown = {item for p in picked for item in p.places}
        return len(set(scene.places) - shown)

    pick(max(scenes, key=lambda i: (size[i.id], -position[i.id])))
    pick(next((i for i in scenes if i not in picked and size[i.id] == 1), None))
    while len(picked) < min(count, len(scenes)):  # a place or thing nobody shows yet
        rest = [i for i in scenes if i not in picked and uncovered(i)]
        if not rest:
            break
        pick(max(rest, key=lambda i: (uncovered(i), -position[i.id])))
    seen = {where[i.id] for i in picked if i.id in where}
    pick(next((i for i in scenes if i not in picked and i.id in where and where[i.id] not in seen), None))
    while len(picked) < min(count, len(scenes)):
        rest = [i for i in scenes if i not in picked]
        pick(max(rest, key=lambda i: (min(abs(position[i.id] - position[p.id]) for p in picked), -position[i.id])))
    return [i.id for i in picked[:count]]


def _pilot_digest(view: StalenessView, ids: list[str]) -> str:
    return fingerprint({i: view.illustration_fingerprint(i) for i in ids})


def pilot_ok(book: OpenBook, view: StalenessView | None = None) -> bool:
    """True while the pilot is marked OK and nothing it was made from has changed since."""
    state = book.store.state
    if not state.pilot_ok or not state.pilot_ids:
        return False
    try:
        return _pilot_digest(view or StalenessView(book.store), state.pilot_ids) == state.pilot_ok
    except BookError:  # a pilot scene left the plan
        return False


@locked
def mark_pilot_ok(book: OpenBook) -> None:
    """The author looked at the pilot and the characters are right. Needs a chosen, current
    picture for every pilot scene (the one that was looked at)."""
    book.store.require_writable()
    store = book.store
    ids = store.state.pilot_ids
    if not ids:
        raise Conflict("no_pilot", "Make the pilot first, then check the pictures.")
    plan = book.require_plan(_NEEDS_PLAN)
    known = {i.id for i in plan.illustrations}
    if any(i not in known for i in ids):
        raise Conflict("pilot_stale", "A pilot picture is no longer in the plan. Make the pilot again.")
    names = {i.id: _label(plan, i) for i in plan.illustrations}
    unchosen = [names[i] for i in ids if illustration_status(store, i) == "missing"]
    if unchosen:
        raise Conflict(
            "pilot_unchosen",
            f"Choose the version you like for {', '.join(unchosen)} before marking the pilot OK.",
        )
    stale = [names[i] for i in ids if illustration_status(store, i) == "stale"]
    if stale:
        raise Conflict(
            "pilot_stale",
            f"The chosen picture for {', '.join(stale)} is out of date. Make new versions and "
            "choose one, or accept it as it is, then mark the pilot OK.",
        )
    store.state.pilot_ok = _pilot_digest(StalenessView(store), ids)
    store.save_state()


# ------------------------------------------------------------------ counts and checks


def _versions(book: OpenBook, versions: int | None) -> int:
    n = book.store.spec.generation.illustration_versions if versions is None else versions
    if n < 1:
        raise BookError("Make at least 1 version of each picture")
    return n


def _chosen_ids(plan: PagePlan, ids: list[str]) -> list[Illustration]:
    by_id = {i.id: i for i in plan.illustrations}
    unique = list(dict.fromkeys(ids))
    if not unique:
        raise BookError("There is nothing to make.")
    missing = [i for i in unique if i not in by_id]
    if missing:
        raise BookError(f"No picture {missing[0]!r} in the page plan")
    return [by_id[i] for i in unique]


def _capabilities(book: OpenBook) -> Capabilities | None:
    """What the image engine takes, or None when that cannot be read now (no key, an engine that
    is not installed, no picture jobs on this book): then no limit can be said."""
    if book.queue is None:
        return None
    try:
        return book.queue.capabilities()
    except (GenerationError, BookError):
        return None


def _over_budget(capabilities: Capabilities | None, pictures: list[Illustration]) -> list[str]:
    """The ids of the pictures that need more reference images than the engine takes."""
    if capabilities is None:
        return []
    over = []
    for picture in pictures:
        needed, limit = reference_budget(capabilities, picture)
        if needed > limit:
            over.append(picture.id)
    return over


def batch_estimate(book: OpenBook, ids: list[str], versions: int | None) -> dict[str, Any]:
    """What starting a batch of `ids` would do: the number of image requests (pictures × versions),
    whether they are paid, and how they compare with the run's request limit. `generate` submits
    exactly `requests` of them. `over_budget` lists the pictures too big for the engine.
    `checked`: the new pictures will be checked (a failed one is made again, but only by a free
    provider: a paid one never makes more than `requests`)."""
    chosen = _chosen_ids(book.require_plan(_NEEDS_PLAN), ids)
    count = _versions(book, versions)
    generation = book.store.spec.generation
    requests, limit = len(chosen) * count, generation.max_requests_per_run
    return {
        "ids": [i.id for i in chosen],
        "scenes": len(chosen),
        "versions": count,
        "requests": requests,
        "provider": generation.image_provider,
        "paid": generation.image_provider == "openai",
        "checked": book.ctx.checks_pictures(),
        "limit": limit,
        "over_limit": requests > limit,
        "after_limit": max(0, requests - limit),
        # the pictures that carry more reference images than the engine takes (the start refuses
        # them, with words); empty when the engine's limit cannot be read
        "over_budget": _over_budget(_capabilities(book), chosen),
        "story_revision": book.store.state.current.get("story"),
        "plan_revision": book.store.state.current.get("plan"),
    }


def approvals_needed(book: OpenBook) -> dict[str, Any]:
    """Whether the story or the page plan has changes the author has not approved."""
    current = book.store.state.current
    story = story_service.approval(book, "story")["status"]
    plan = story_service.approval(book, "plan")["status"]
    needed = ("story" in current and story != "approved") or ("plan" in current and plan != "approved")
    return {"needed": needed, "story": story, "plan": plan}


def check_approvable(book: OpenBook) -> None:
    """Raise `Conflict("cannot_approve")` unless the current story and page plan can be approved."""
    store = book.store
    needed = approvals_needed(book)
    story, plan = book.store.current_story(), store.current_plan()
    if story is not None and plan is not None and needed["plan"] != "approved":
        errors = validate_plan(store.spec, story, plan)
        if errors:
            raise Conflict(
                "cannot_approve",
                f"The page plan cannot be approved yet: {errors[0]}"
                + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else "")
                + ". Fix it on Pages, or make the pictures without approving.",
            )


@locked
def approve_current(book: OpenBook) -> None:
    """Approve the current story and page plan. Nothing is approved unless both can be."""
    book.store.require_writable()
    store = book.store
    check_approvable(book)
    needed = approvals_needed(book)
    if "story" in store.state.current and needed["story"] != "approved":
        story_service.approve_story(book)
    if "plan" in store.state.current and needed["plan"] != "approved":
        try:
            plan_service.approve_plan(book)
        except plan_service.PlanInvalid as exc:
            raise Conflict("cannot_approve", str(exc)) from exc


def _already_made(view: StalenessView, illustration_id: str, current: str) -> bool:
    return any(
        view.made_from_current_inputs(illustration_id, c.metadata, current)
        for c in view.store.candidates(f"{_KEY}{illustration_id}")
    )


def remaining_ids(book: OpenBook, view: StalenessView | None = None) -> list[str]:
    """The pictures "Generate all" would make: those with no version made from what they are now.
    A picture that has one (even if the author has not chosen it yet), and one accepted as it is,
    is not paid for twice, and neither is one that a run still going (or paused) will make."""
    view = view or StalenessView(book.store)
    plan = view.plan
    if plan is None:
        raise Conflict("no_plan", _NEEDS_PLAN)
    on_the_way = book.queue.pending_targets() if book.queue is not None else set()
    left = []
    for illustration in reading_order(plan):
        if f"{_KEY}{illustration.id}" in on_the_way:
            continue
        current = view.illustration_fingerprint(illustration.id)
        if _already_made(view, illustration.id, current):
            continue
        if view.illustration_status(illustration.id) == "accepted":
            continue
        left.append(illustration.id)
    return left


# ------------------------------------------------------------------- generating


def _build_requests(
    book: OpenBook, chosen: list[Illustration], plan: PagePlan
) -> tuple[list[ImageRequest], Capabilities]:
    """Every picture's request, built before any is queued, with what the image engine takes.
    Each carries its illustration id and, for the picture checker, its cast
    (`options["check_cast"]`: `CastEntry` fields). Blocking (it reads the plan, photos and
    reference images), so callers run it off the event loop."""
    queue = book.require_queue()
    try:
        capabilities = queue.capabilities()
    except GenerationError as exc:  # no key, the local engine is not installed
        raise BookError(exc.message) from None
    store = book.store
    view = StalenessView(store)  # one plan load and one hash per photo for the whole batch
    requests = []
    for illustration in chosen:  # all of them, before any is queued
        try:
            request = prompts.scene_request(
                store.spec, store, illustration.id, capabilities=capabilities, view=view
            )
        except BookError as exc:
            raise BookError(f"{_label(plan, illustration)}: {exc}") from None
        request.options["illustration_id"] = illustration.id
        request.options["check_cast"] = [asdict(e) for e in cast_entries(store.spec, illustration)]
        requests.append(request)
    return requests, capabilities


async def _submit(
    book: OpenBook,
    chosen: list[Illustration],
    versions: int,
    target: str,
    label: str,
    approve: bool,
) -> str:
    queue = book.require_queue()
    plan = book.require_plan(_NEEDS_PLAN)
    if approve:
        check_approvable(book)  # a plan that cannot be approved stops everything before it starts
    requests, capabilities = await asyncio.to_thread(_build_requests, book, chosen, plan)
    await check_requests_async(
        book, [(_label(plan, i), r) for i, r in zip(chosen, requests, strict=True)], capabilities
    )
    items = [
        ImageWork(
            Target(kind="illustration", id=illustration.id),
            request,
            request.options["fingerprint"],
            f"{scene_name(plan, illustration)}: version {n} of {versions}",
        )
        for illustration, request in zip(chosen, requests, strict=True)
        for n in range(1, versions + 1)
    ]
    try:
        run_id = await queue.submit_images(label, items, target=target)
    except JobRunning as exc:
        raise Conflict("job_running", str(exc)) from exc
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc
    if approve:
        approve_current(book)  # only once the run exists: approval and the start go together
    return run_id


async def generate(
    book: OpenBook,
    ids: list[str],
    versions: int | None = None,
    *,
    approve: bool = False,
    estimated: Estimated | None = None,
) -> str:
    """Make `versions` of each picture in `ids`. Returns the run id.

    One picture is its own run (target `illustration:<id>`, so "Generate more" works while a
    batch runs); several are a batch (target `illustrations`, one at a time)."""
    chosen = _chosen_ids(book.require_plan(_NEEDS_PLAN), ids)
    _check_estimate(book, estimated, [i.id for i in chosen])
    count = _versions(book, versions)
    if len(chosen) == 1:
        plan = book.require_plan(_NEEDS_PLAN)
        return await _submit(
            book, chosen, count, illustration_target(chosen[0].id),
            f"Pictures for {scene_name(plan, chosen[0])}", approve,
        )
    return await _submit(
        book, chosen, count, BATCH_TARGET, f"Illustrations: {len(chosen)} pictures", approve
    )


async def generate_pilot(
    book: OpenBook,
    versions: int | None = None,
    *,
    approve: bool = False,
    estimated: Estimated | None = None,
) -> str:
    """Make the pilot scenes first. Starting a pilot undoes an earlier "pilot OK"."""
    plan = book.require_plan(_NEEDS_PLAN)
    ids = pilot_ids(plan, book.store.spec.generation.pilot_count, book.store.current_story())
    if not ids:
        raise Conflict("no_scenes", "The plan has no scenes to make a pilot of. Plan the pages first.")
    _check_estimate(book, estimated, ids)
    run_id = await _submit(
        book, _chosen_ids(plan, ids), _versions(book, versions), BATCH_TARGET,
        f"Pilot illustrations: {len(ids)} pictures", approve,
    )
    with book.write_lock:
        book.store.state.pilot_ids = ids
        book.store.state.pilot_ok = None
        book.store.save_state()
    return run_id


async def generate_remaining(
    book: OpenBook,
    skip_pilot: bool = False,
    versions: int | None = None,
    *,
    approve: bool = False,
    estimated: Estimated | None = None,
) -> str:
    """Make every picture that has no version yet. Needs the pilot marked OK, or `skip_pilot`."""
    if not skip_pilot and not pilot_ok(book):
        raise Conflict(
            "pilot_needed",
            "Make the pilot and mark it OK first, so you know the characters look right before "
            "the whole book is made. You can also skip the pilot.",
        )
    ids = remaining_ids(book)
    _check_estimate(book, estimated, ids)
    if not ids:
        raise Conflict("nothing_left", "Every picture already has versions made from what it is now.")
    plan = book.require_plan(_NEEDS_PLAN)
    return await _submit(
        book, _chosen_ids(plan, ids), _versions(book, versions), BATCH_TARGET,
        f"Illustrations: {len(ids)} pictures", approve,
    )


# ------------------------------------------------------------ what the step shows


def _candidate_info(candidate: Any) -> dict[str, Any]:
    info = {
        "id": candidate.id,
        "path": candidate.path,
        "created_at": candidate.created_at,
        "provider": candidate.metadata.get("provider"),
        "model": candidate.metadata.get("model"),
    }
    if "check" in candidate.metadata:  # the picture check: only for pictures that were checked
        info["check"] = candidate.metadata["check"]
    return info


def _page_text(plan: PagePlan, illustration: Illustration, title: str, names: dict[str, str]) -> str:
    """The words printed with a picture: the cover's title, or the narration and the lines
    ("Max: Look!") of the panels it is in."""
    if illustration.kind == "cover":
        return title
    parts: list[str] = []
    for page in plan.pages:
        for panel in page.panels:
            if panel.illustration_id != illustration.id:
                continue
            if panel.narration.strip():
                parts.append(panel.narration.strip())
            parts += [
                f"{names.get(line.speaker, line.speaker)}: {line.text}"
                for line in panel.lines
                if line.text.strip()
            ]
    return "\n".join(parts)


def list_view(book: OpenBook) -> dict[str, Any]:
    """Every picture, cover first, with its status, its chosen version and the pilot's state."""
    store, spec = book.store, book.store.spec
    view = StalenessView(store)  # the plan and the photo hashes are read once for the whole page
    plan = view.plan
    generation = spec.generation
    shared = {
        "image_provider": generation.image_provider,
        "paid": generation.image_provider == "openai",
        "versions": generation.illustration_versions,
        "limit": generation.max_requests_per_run,
        "approvals": approvals_needed(book),
    }
    if plan is None:
        return {
            "plan_revision": None,
            "illustrations": [],
            "pilot": {"ids": [], "ok": False, "count": generation.pilot_count},
            "remaining": [],
            "stale_by": {},
            **shared,
        }
    pilot = store.state.pilot_ids
    making = book.queue.pending_targets() if book.queue is not None else set()
    names = {c.id: c.name for c in spec.characters}
    # The reference images a picture carries, and how many the engine takes. When the engine
    # cannot be asked (no key, not installed) there is no limit to say, but what a picture needs
    # is still known from the engine's settings.
    capabilities = _capabilities(book)
    counting = capabilities or declared_capabilities(spec)
    items = []
    stale_by: dict[str, list[str]] = {}
    for illustration in reading_order(plan):
        for reason in view.illustration_stale_by(illustration.id):
            stale_by.setdefault(reason, []).append(illustration.id)
        key = f"{_KEY}{illustration.id}"
        current = view.illustration_fingerprint(illustration.id)
        candidates = store.candidates(key)
        chosen = store.selected(key)
        items.append(
            {
                "id": illustration.id,
                "kind": illustration.kind,
                "name": scene_name(plan, illustration),
                "description": illustration.description,
                "cast": [m.model_dump() for m in illustration.cast],
                "places": list(illustration.places),
                "reference_detail": illustration.reference_detail,
                "needed": reference_budget(counting, illustration)[0],
                "limit": capabilities.max_references if capabilities else None,
                "aspect_ratio": illustration.aspect_ratio,
                "status": view.illustration_status(illustration.id),
                "stale_reason": view.illustration_stale_reason(illustration.id),
                "selected": _candidate_info(chosen) if chosen else None,
                "candidate_count": len(candidates),
                "stale_candidates": sum(
                    not view.made_from_current_inputs(illustration.id, c.metadata, current)
                    for c in candidates
                ),
                "pilot": illustration.id in pilot,
                # every version, so that the grid can show them before one is chosen
                "versions": [{"id": c.id, "path": c.path} for c in candidates],
                "making": key in making,  # a run that is still going has it to make
                "text": _page_text(plan, illustration, spec.title, names),
            }
        )
    return {
        "plan_revision": store.state.current.get("plan"),
        "illustrations": items,
        "pilot": {"ids": list(pilot), "ok": pilot_ok(book, view), "count": generation.pilot_count},
        "remaining": remaining_ids(book, view),
        # the stale pictures, by the subject whose new look made them stale ("_other": any other
        # reason); a picture stale for two reasons is under both
        "stale_by": stale_by,
        **shared,
    }


def pilot_scope(book: OpenBook) -> list[str]:
    """The scenes a pilot would make now."""
    return pilot_ids(book.require_plan(_NEEDS_PLAN), book.store.spec.generation.pilot_count, book.store.current_story())


# ----------------------------------------------------------------- edits, accepting


@locked
def edit_illustration(
    book: OpenBook,
    illustration_id: str,
    description: str | None = None,
    cast: list[dict[str, Any]] | None = None,
    places: list[str] | None = None,
    reference_detail: Literal["full", "light"] | None = None,
) -> None:
    """Change a picture's scene description, who is in it, which places and things are in it
    (`places`: the ids in order, `[]` for none) and how many reference images it asks for
    (`reference_detail`: "full", or "light" for one image per character). What is not given stays.
    This is a new plan revision through the plan's own validated save (an unknown place or thing
    is refused, `PlanInvalid`), so what it makes stale is the picture alone."""
    book.store.require_writable()
    plan_service.require_no_live_run(book, "plan")
    current = book.require_plan(_NEEDS_PLAN)
    plan = current.model_copy(deep=True)
    found = next((i for i in plan.illustrations if i.id == illustration_id), None)
    if found is None:
        raise NotFound(f"No picture {illustration_id!r} in the page plan")
    if description is not None:
        if not description.strip():
            raise BookError("A picture needs a scene description")
        found.description = description.strip()
    if cast is not None:
        try:
            found.cast = [CastMember.model_validate(member) for member in cast]
        except ValidationError as exc:
            raise BookError("Each character in a picture needs an id and an outfit") from exc
    if places is not None:
        found.places = list(dict.fromkeys(places))
    if reference_detail is not None:
        found.reference_detail = reference_detail
    plan_service.save_plan(book, plan, current)


@locked
def accept_stale(book: OpenBook, target_key: str) -> None:
    """"Accept as is" for a picture (or a character's references)."""
    book.store.require_writable()
    _accept_stale(book.store, target_key)


@locked
def accept_stale_many(book: OpenBook, target_keys: list[str]) -> None:
    """"Keep all as they are": every target is accepted as is, or none is (one that cannot be
    accepted refuses the lot, before anything is recorded)."""
    book.store.require_writable()
    _accept_stale_many(book.store, target_keys)


# ----------------------------------------------------------------------- clean up


def cleanup_unused(book: OpenBook, dry_run: bool, only: set[str] | None = None) -> list[str]:
    """The image files of the unchosen versions nobody needs, as book paths; deleted unless
    `dry_run`. Never touched: a chosen version, one that was ever chosen (undo must keep
    working), one an approved reference set was copied from or a kept version was made from, and
    anything a run that is still going made or will read. Approved reference sets themselves are
    not candidates and are never touched.

    With `only` (the paths the author confirmed), nothing else is considered: a picture that
    appeared after the count was shown stays. The answer lists what really went."""
    store = book.store
    if not dry_run:
        book.store.require_writable()
    live_runs, live_files = book.queue.live_usage() if book.queue is not None else (set(), set())
    state = store.state
    kept = {(target, cid) for target, cid in state.selections.items()}
    kept |= {(e["target"], e[side]) for e in state.selection_history for side in ("from", "to") if e[side]}
    approved = {h for reference in state.references.values() for h in reference.hashes.values()}
    everything = store.all_candidates()
    for candidate in everything:  # what a kept picture was made from stays, as proof of where it came from
        if (candidate.target, candidate.id) in kept:
            approved |= {r.get("sha256") for r in candidate.metadata.get("references", [])}
    unused = [
        c
        for c in everything
        if (c.target, c.id) not in kept
        and c.fingerprint not in approved
        and c.metadata.get("run_id") not in live_runs
        and c.path not in live_files
        and (only is None or c.path in only)
    ]
    if dry_run:
        return sorted(c.path for c in unused)
    deleted = []
    for candidate in unused:
        try:
            gone = store.delete_candidate(candidate.target, candidate.id)
        except BookError:  # chosen since we looked, or could not be removed: it stays
            continue
        if gone:  # a file that could not be removed is not counted as deleted
            deleted.append(candidate.path)
    return sorted(deleted)
