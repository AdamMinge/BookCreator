"""What every subject of a book goes through, whatever its type: ids, designs, approval, deletion.

- **Ids.** One id space for all subjects. A new subject gets an id that no subject has, that no
  folder under `characters/` has (the shared subject folder, v1), and that has nothing left in the
  book's state, so a new subject never inherits an old one's look or choices (`free_id`).
- **Designs.** `generate_designs` queues design candidates (`design/<id>`) with the design prompt
  of the subject's type, under the run target `"<type>:<id>"` (one live run per subject).
- **Approval.** `approve` copies the chosen picture of each role the subject's type needs
  (`REQUIRED_ROLES`) into a new immutable reference set. Pictures made from older inputs are
  refused: approving them would record a look that is already out of date.
- **Deletion.** A subject that a beat, panel or picture uses cannot be removed (`usages`, refused
  with `InUse`); removing one clears its state (`delete_subject_state`). Its files stay in the book.

The character-only parts (views, outfits, cast, packages) live in `characters` and `packages`; the
place and thing parts ("Use in scenes") live in `places`.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable

from bookcreator.core.models import BookSpec, Target
from bookcreator.core.staleness import made_with
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BookError, BookStore
from bookcreator.core.subjects import (
    AnySubject,
    SubjectType,
    find_subject,
    subject_ids,
    subject_type,
    usages,
    without_subject,
)
from bookcreator.images import prompts
from bookcreator.images.base import ImageRequest
from bookcreator.jobs.queue import ImageWork, JobError
from bookcreator.services import Conflict, OpenBook, locked
from bookcreator.services.precheck import check_requests_async

# The pictures an approved reference set holds, per type of subject. "canonical" is the chosen
# design; every other role is made from it. A place or thing has one look and no views.
REQUIRED_ROLES: dict[SubjectType, tuple[str, ...]] = {
    "character": ("canonical", "face", "body", "three_quarter"),
    "place": ("canonical",),
}

# The design prompt of each type of subject.
_DESIGN_REQUESTS: dict[SubjectType, Callable[[BookSpec, BookStore, str], ImageRequest]] = {
    "character": prompts.design_request,
    "place": prompts.place_design_request,
}

_SUBJECT_FOLDER = "characters"  # v1: every subject's files live under characters/<id>/
# How to go on from pictures made from older inputs: with no look approved yet there is no old
# look to keep, so only making new versions is offered.
_OLD_INPUTS = "make new versions or keep the old look (Accept as is)."
_OLD_INPUTS_NOTHING_APPROVED = "make new versions."


class InUse(Conflict, BookError):
    """The subject is still used by the story or the page plan (`usages`), so it cannot be
    removed. A `Conflict` ("in_use", HTTP 409, with `usages` in the answer), and still a
    `BookError` for code that always treated it as a problem with the book."""

    def __init__(self, message: str, usages: list[str]):
        super().__init__("in_use", message, {"usages": list(usages)})
        self.usages = list(usages)


# ------------------------------------------------------------------------ ids


def role_target(subject_id: str, role: str) -> str:
    """The candidates of one role of a subject: the design for "canonical", else a view."""
    return f"design/{subject_id}" if role == "canonical" else f"view/{subject_id}/{role}"


def _is_target_of(key: str, subject_id: str) -> bool:
    """True for a design or view target of `subject_id` (never a picture with the same id)."""
    try:
        target = Target.parse(key)
    except ValueError:
        return False
    return target.kind in ("design", "view") and target.id == subject_id


def has_leftovers(store: BookStore, subject_id: str) -> bool:
    """True when anything in the book's state still belongs to `subject_id`."""
    state = store.state
    return (
        subject_id in state.references
        or subject_id in state.approvals
        or f"references/{subject_id}" in state.accepted_stale
        or any(_is_target_of(key, subject_id) for key in state.selections)
        or any(_is_target_of(entry.get("target", ""), subject_id) for entry in state.selection_history)
    )


def new_id(store: BookStore, name: str, fallback: str) -> str:
    """The id of a new subject called `name`: made from the name (never typed by the author),
    then made free with `free_id`. `fallback` when the name has no letters or digits."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].strip("-") or fallback
    return free_id(store, base)


def free_id(store: BookStore, wanted: str) -> str:
    """`wanted`, or `wanted-2`, ...: not a subject of this book, not a name in the subject folder
    (a leftover folder or even a link there must never be reused), and nothing left in the state."""
    taken = set(subject_ids(store.spec))
    folder = store.root / _SUBJECT_FOLDER
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        candidate = wanted[: 64 - len(suffix)].rstrip("-") + suffix
        if (
            candidate not in taken
            and not os.path.lexists(folder / candidate)
            and not has_leftovers(store, candidate)
        ):
            return candidate
        n += 1


# ------------------------------------------------------------------- deleting


def delete_subject_state(store: BookStore, subject_id: str) -> None:
    """Forget everything the state holds for `subject_id`: its approved references and approval,
    the choices of its design and view targets and their undo history, and an "accept as is" of
    its references. Pictures and other subjects are left alone. The caller holds the write lock."""
    state = store.state
    if not has_leftovers(store, subject_id):
        return
    state.references.pop(subject_id, None)
    state.approvals.pop(subject_id, None)
    state.accepted_stale.pop(f"references/{subject_id}", None)
    state.selections = {k: v for k, v in state.selections.items() if not _is_target_of(k, subject_id)}
    state.selection_history = [
        e for e in state.selection_history if not _is_target_of(e.get("target", ""), subject_id)
    ]
    store.save_state()


def require_unused(store: BookStore, subject: AnySubject) -> None:
    """Refuse (`InUse`) while the story or the page plan uses `subject`, naming where."""
    where = usages(store, subject.id)
    if where:
        shown = ", ".join(where[:6]) + (f" and {len(where) - 6} more" if len(where) > 6 else "")
        raise InUse(
            f"{subject.name} is still in {shown}. Take {subject.name} out of "
            f"{'it' if len(where) == 1 else 'them'} before removing {subject.name}.",
            where,
        )


_LIVE_RUN = ("pending", "running", "paused")


def require_no_live_run(book: OpenBook, subject: AnySubject) -> None:
    """Refuse (`Conflict("jobs_running")`) while a design or view run of `subject` is going, waiting
    or paused: it would go on making pictures for a subject that is gone, into its folder."""
    if book.queue is None:
        return
    target = run_target(subject)
    if any(r["target"] == target and r["state"] in _LIVE_RUN for r in book.queue.snapshot()["runs"]):
        raise Conflict(
            "jobs_running",
            f"Pictures of {subject.name} are being made right now. Pause or cancel them, then remove "
            f"{subject.name}.",
        )


@locked
def delete_subject(book: OpenBook, subject_id: str) -> None:
    """Remove a subject from the book and clear its state. Its images stay in the folder; a beat
    or picture that uses it blocks the removal, and so does a live run of its designs or views."""
    store = book.store
    store.require_writable()
    subject = find_subject(store.spec, subject_id)
    require_no_live_run(book, subject)
    require_unused(store, subject)
    store.save_spec(without_subject(store.spec, subject_id))
    delete_subject_state(store, subject_id)


@locked
def delete_everywhere(book: OpenBook, subject_id: str) -> None:
    """Remove a subject and take it out of every beat and picture that shows it: one new story and
    one new plan revision, where they change; no words of the story and no description change. A
    picture made with it goes out of date (it is drawn from one look less). Refused, with nothing
    changed, for a character who speaks a line (a line needs its speaker), and while the story,
    the pages or its own pictures are being made."""
    from bookcreator.services import plan as plan_service  # (it uses the ids of this package)

    store = book.store
    store.require_writable()
    subject = find_subject(store.spec, subject_id)
    plan_service.require_no_live_run(book, "story")
    plan_service.require_no_live_run(book, "plan")
    require_no_live_run(book, subject)
    draft, plan = store.current_story(), store.current_plan()
    lines = [x for b in (draft.beats if draft else []) for x in b.lines]
    lines += [x for page in (plan.pages if plan else []) for panel in page.panels for x in panel.lines]
    if any(line.speaker == subject_id for line in lines):
        raise Conflict(
            "speaks",
            f"{subject.name} speaks in the story, so {subject.name} cannot be removed. Give those lines to someone "
            "else in Story, or take them out, then try again.",
        )
    if draft is not None:
        new = draft.model_copy(deep=True)
        for beat in new.beats:
            beat.cast = [m for m in beat.cast if m.character_id != subject_id]
            beat.places = [p for p in beat.places if p != subject_id]
        if new != draft:
            store.save_revision("story", new)
    if plan is not None:
        new_plan = plan.model_copy(deep=True)
        for picture in new_plan.illustrations:
            picture.cast = [m for m in picture.cast if m.character_id != subject_id]
            picture.places = [p for p in picture.places if p != subject_id]
        if new_plan != plan:
            store.save_revision("plan", new_plan)
    delete_subject(book, subject_id)


# -------------------------------------------------------------------- designs


def run_target(subject: AnySubject) -> str:
    """The target of a subject's picture runs (designs, views): one live run at a time."""
    return f"{subject_type(subject)}:{subject.id}"


async def generate_designs(book: OpenBook, subject_id: str, count: int | None = None) -> str:
    """Queue `count` design candidates (the book's setting by default). Returns the run id."""
    queue = book.require_queue()
    store = book.store
    spec = store.spec
    subject = find_subject(spec, subject_id)
    count = spec.generation.design_versions if count is None else count
    if count < 1:
        raise BookError("Make at least 1 design")
    request = _DESIGN_REQUESTS[subject_type(subject)](spec, store, subject_id)
    await check_requests_async(book, [(subject.name, request)])
    items = [
        ImageWork(
            Target(kind="design", id=subject_id),
            request,
            request.options["fingerprint"],
            f"{subject.name}: design {n} of {count}",
        )
        for n in range(1, count + 1)
    ]
    try:
        return await queue.submit_images(f"Designs for {subject.name}", items, target=run_target(subject))
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc


# ------------------------------------------------------------------- approval


def _missing_message(subject: AnySubject, roles: tuple[str, ...], missing: list[str]) -> str:
    if roles == ("canonical",):
        return f"Choose a design of {subject.name} before approving."
    return (
        f"Choose a picture for every view of {subject.name} before approving. "
        f"Still missing: {', '.join(role.replace('_', ' ') for role in missing)}."
    )


@locked
def approve(book: OpenBook, subject_id: str) -> str:
    """Approve the chosen picture of every role the subject's type needs. Returns the revision.

    Raises unless every role has a choice, and unless every role other than the canonical one was
    made from the chosen design. Pictures made from older inputs (the description, photos or art
    style changed since) are refused with `Conflict("made_from_old_inputs")`: the author makes
    new versions, or keeps the look approved before as it is."""
    store = book.store
    store.require_writable()
    subject = find_subject(store.spec, subject_id)
    roles = REQUIRED_ROLES[subject_type(subject)]
    chosen = {role: store.selected(role_target(subject_id, role)) for role in roles}
    missing = [role for role, candidate in chosen.items() if candidate is None]
    if missing:
        raise BookError(_missing_message(subject, roles, missing))
    canonical = chosen["canonical"]
    assert canonical is not None
    images: dict[str, bytes] = {}
    for role, candidate in chosen.items():
        assert candidate is not None
        if role != "canonical":
            made_from = [r.get("sha256") for r in candidate.metadata.get("references", [])]
            if made_from != [canonical.fingerprint]:
                raise BookError(
                    f"The {role.replace('_', ' ')} view was made from a different design than the "
                    "one chosen now. Make the views again from the chosen design."
                )
        try:
            data = store.path(candidate.path).read_bytes()
        except OSError:
            raise BookError(f"The chosen {role} picture is missing from the book") from None
        if hashlib.sha256(data).hexdigest() != candidate.fingerprint:
            raise BookError(f"The chosen {role} picture changed on disk; choose it again")
        images[role] = data

    # The references were made under the provider of the chosen design, which may not be the
    # current one; each chosen picture is judged under the provider it was made with.
    view = StalenessView(store)
    provider = made_with(store.spec, canonical.metadata)
    for candidate in chosen.values():
        assert candidate is not None
        recorded = str(candidate.metadata.get("fingerprint", ""))
        if recorded != view.reference_inputs_fingerprint(subject_id, made_with(store.spec, candidate.metadata)):
            approved_before = view.references_status(subject_id) != "missing"
            raise Conflict(
                "made_from_old_inputs",
                f"The chosen pictures of {subject.name} were made before {subject.name} or the art "
                f"style last changed, so they are already out of date. To go on, "
                f"{_OLD_INPUTS if approved_before else _OLD_INPUTS_NOTHING_APPROVED}",
            )
    approved = store.add_reference_set(
        subject_id,
        images,
        view.reference_inputs_fingerprint(subject_id, provider),
        view.reference_input_parts(subject_id, provider),
        provider=provider,
    )
    return approved.revision
