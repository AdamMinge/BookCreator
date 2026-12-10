"""The Story and Pages steps: what the author sees, text jobs, revisions and approvals.

Story drafts and page plans are revisions (`story/<rev>.json`, `plan/<rev>.json`). Every edit
or generation makes a new one and the old ones stay; restoring only moves the pointer back, so
nothing newer is lost. Generation runs as a text job, and its result becomes a revision only when
the whole answer is valid: a failed or cancelled job leaves the current draft or plan alone.

An approval is a checkpoint, not a lock: `state.step_approvals[kind]` holds the revision that was
approved. It only labels the step: once the current revision differs, it reads "changes not
approved". It never blocks viewing or editing.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from bookcreator.core.models import BookSpec, Character, PagePlan, StoryDraft, StoryInputs
from bookcreator.core.store import BookError, RevisionKind
from bookcreator.engine import story_model_missing
from bookcreator.core.subjects import all_subjects
from bookcreator.core.validate import speaker_problems, validate_plan
from bookcreator.jobs.queue import JobError, JobRunning, TextWork
from bookcreator.services import Conflict, OpenBook, locked, story_cast
from bookcreator.services.plan import (
    RUNNING_MESSAGE,
    follow_story,
    out_of_date_pages,
    problem_items,
    require_no_live_run,
    sync_text,
)
from bookcreator.services.plan_ids import carry_ids, used_ids
from bookcreator.story import cast, planner
from bookcreator.text.base import TextError

APPROVAL_LABELS = {
    "approved": "Approved",
    "changes_not_approved": "Changes not approved",
    "not_approved": "Not approved",
}


# ------------------------------------------------------------------- what is shown


def approval(book: OpenBook, kind: RevisionKind) -> dict[str, Any]:
    state = book.store.state
    approved, current = state.step_approvals.get(kind), state.current.get(kind)
    if approved is None or current is None:
        status = "not_approved"
    elif approved == current:
        status = "approved"
    else:
        status = "changes_not_approved"
    return {"status": status, "label": APPROVAL_LABELS[status], "revision": approved}


def _summary(book: OpenBook, kind: RevisionKind, rev: str) -> str:
    try:
        found = book.store.load_revision(kind, rev)
    except BookError:
        return "Unreadable"
    if isinstance(found, StoryDraft):
        return f"{len(found.beats)} beats" if found.beats else f"Outline, {len(found.outline.beats)} beats"
    if isinstance(found, PagePlan):
        return f"{len(found.pages)} pages"
    return ""


def revisions(book: OpenBook, kind: RevisionKind) -> list[dict[str, Any]]:
    """Every revision, newest first."""
    state = book.store.state
    return [
        {
            **item,
            "current": item["rev"] == state.current.get(kind),
            "approved": item["rev"] == state.step_approvals.get(kind),
            "summary": _summary(book, kind, item["rev"]),
        }
        for item in reversed(book.store.list_revisions(kind))
    ]


def _shown_suggestions(book: OpenBook, draft: StoryDraft) -> list[Character]:
    """The proposals the author has not acted on yet (nobody by that id or name exists)."""
    spec = book.store.spec
    ids = {c.id for c in spec.characters}
    names = {c.name.strip().lower() for c in spec.characters}
    return [c for c in draft.suggested_characters if c.id not in ids and c.name.strip().lower() not in names]


def story_view(book: OpenBook) -> dict[str, Any]:
    store = book.store
    draft = store.current_story()
    return {
        "revision": store.state.current.get("story"),
        "draft": draft.model_dump(mode="json") if draft else None,
        "revisions": revisions(book, "story"),
        "approval": approval(book, "story"),
        "suggested_characters": [c.model_dump(mode="json") for c in _shown_suggestions(book, draft)] if draft else [],
        # ids the story names that the book does not declare (e.g. after a character was deleted)
        "missing_characters": planner.suggest_missing_characters(store.spec, draft) if draft else [],
        # the book is written locally, and the local AI engine or its story model is not installed
        "story_model_missing": story_model_missing(book.ctx, store.spec.generation),
    }


def plan_view(book: OpenBook) -> dict[str, Any]:
    store = book.store
    plan = store.current_plan()
    draft = store.current_story()
    problems: list[dict[str, Any]] = []
    if plan is not None and draft is not None:
        problems = problem_items(plan, validate_plan(store.spec, draft, plan))
    if plan is not None:
        # shown at their page, but they block nothing: old plans may have them (`speaker_problems`)
        problems += [{**item, "warning": True} for item in problem_items(plan, speaker_problems(plan))]
    return {
        "revision": store.state.current.get("plan"),
        "plan": plan.model_dump(mode="json") if plan else None,
        "revisions": revisions(book, "plan"),
        "approval": approval(book, "plan"),
        "problems": problems,
        "story_revision": store.state.current.get("story"),
        "story_beats": len(draft.beats) if draft is not None else 0,
        # pages that show beats the story no longer has: their text could not follow the story
        "out_of_date_pages": out_of_date_pages(plan, draft) if plan is not None else [],
        # the pages are planned by the story model: the local AI engine or the model is not installed
        "story_model_missing": story_model_missing(book.ctx, store.spec.generation),
    }


# ------------------------------------------------------------------- generation


async def _submit(
    book: OpenBook, label: str, target: Literal["story", "plan"], run, commit, reports: bool = False
) -> str:
    queue = book.require_queue()
    # the story model in the local AI engine needs the graphics card for the run (the queue frees
    # it); a story OpenAI writes does not
    on_card = book.store.spec.generation.story_writer == "local"
    try:  # the queue refuses a second run of the same target under its own lock
        return await queue.submit_text(label, TextWork(target, run, commit, reports, local_gpu=on_card))
    except JobRunning as exc:
        raise Conflict("job_running", RUNNING_MESSAGE) from exc
    except JobError as exc:
        raise Conflict("jobs", str(exc)) from exc


def _asking(fn):
    """Run a planner call; a model that never gave a usable answer is a message for the author."""
    try:
        return fn()
    except planner.PlanningError as exc:
        raise TextError(str(exc)) from exc


@contextmanager
def _llm(book: OpenBook) -> Iterator[Any]:
    """The book's text backend for one run. When the run ends (done, failed or stopped) the
    backend lets go of its model (`release`, the local story model unloads), so the next picture
    batch has the graphics card."""
    llm = book.ctx.text_factory(book.store.spec)
    try:
        yield llm
    finally:
        release = getattr(llm, "release", None)
        if callable(release):
            release()


async def generate_outline(book: OpenBook) -> str:
    """Outline job. The result is a new draft holding the outline and no beats yet; the old
    draft stays in the history."""
    spec = story_cast.authors_spec(book.store)

    def run() -> Any:
        with _llm(book) as llm:
            return _asking(lambda: planner.generate_outline(spec, llm))

    def commit(outline: Any) -> None:
        with book.write_lock:  # lands like every other write of the story
            before = book.store.current_story()
            made = (
                {"found_characters": before.found_characters, "found_places": before.found_places} if before else {}
            )  # which cards are the app's own is remembered until the next story is written
            book.store.save_revision("story", StoryDraft(outline=outline, beats=[], **made))

    return await _submit(book, "Outline", "story", run, commit)


async def write_story(book: OpenBook) -> str:
    """Story job: one beat per beat of the current outline, written in parts; the run reports
    the part it is writing (`{"part": n, "parts": m}`), which the Story step shows. A book not in
    English then has its text checked for language by the same model, in parts too
    (`planner.check_language`), reported with `"phase": "language"`; the parts it could not check
    are counted in the draft (`unchecked_language_parts`). Last, the characters, places and things
    that matter are read out of the story (`cast.find_cast`, `"phase": "cast"`) and added to the
    book as cards without pictures; if that fails the story is saved all the same, and says so
    (`cast_not_found`). The run stops between parts when it is cancelled, paused or the app quits."""
    draft = book.store.current_story()
    if draft is None or not draft.outline.beats:
        raise Conflict("no_outline", "Make an outline first, then write the story from it.")
    spec, outline = story_cast.authors_spec(book.store), draft.outline.model_copy(deep=True)
    fill = _fillable(book)

    def run(report) -> Any:
        with _llm(book) as llm:
            result = _asking(lambda: planner.write_story_with_others(spec, outline, llm, progress=report))
            if planner.checks_language(spec):
                checking = lambda part, parts: report(part, parts, phase="language")  # noqa: E731
                checked = planner.check_language(spec, result.draft.beats, llm, progress=checking)
                result.draft = result.draft.model_copy(update={"beats": checked.beats})
                result.unchecked_language_parts = checked.unchecked  # kept with the draft, shown with the story
            found = cast.find_cast(
                spec, outline, result.draft.beats, llm, result.others, result.speakers, fill,
                progress=lambda part, parts: report(part, parts, phase="cast"),
            )
            return result, found

    def commit(done: Any) -> None:
        result, found = done
        with book.write_lock:
            written = result.draft.model_copy(update={"unchecked_language_parts": result.unchecked_language_parts})
            book.store.save_revision("story", story_cast.add_found(book, written, found))
            sync_text(book)
            story_cast.drop_unused(book)  # cards of the story before this one

    return await _submit(book, "Story", "story", run, commit, reports=True)


def _fillable(book: OpenBook) -> set[str]:
    """The author's characters that may be completed from the story: those without any picture."""
    return {c.id for c in book.store.spec.characters if not story_cast.has_pictures(book.store, c.id)}


async def find_cast(book: OpenBook) -> str:
    """Read the characters, places and things that matter out of the current story again (for a story
    the author changed, or one from before the app did this) and add the new ones. Nobody is taken
    out of the story or the pages, and only pictures that were not made yet get the new ones."""
    draft = book.store.current_story()
    if draft is None or not draft.beats:
        raise Conflict("no_story", "Write the story first: the characters and places are read out of it.")
    spec, draft = book.store.spec.model_copy(deep=True), draft.model_copy(deep=True)
    fill = _fillable(book)

    def run(report) -> Any:
        with _llm(book) as llm:
            found = cast.find_cast(
                spec, draft.outline, draft.beats, llm, fill=fill,
                progress=lambda part, parts: report(part, parts, phase="cast"),
            )
            if found.failed:
                raise TextError("The characters and places could not be read out of the story. Try again.")
            return found

    def commit(found: Any) -> None:
        with book.write_lock:
            current = book.store.current_story() or draft
            here = {s.id for s in all_subjects(book.store.spec)}
            new = story_cast.add_found(book, current, found)
            if new != current:
                book.store.save_revision("story", new)
            plan = book.store.current_plan()
            added = {s.id for s in all_subjects(book.store.spec)} - here
            if plan is not None and added:
                shown = story_cast.show_in_unmade_pictures(book, plan, new, added)
                if shown != plan:
                    book.store.save_revision("plan", shown)

    return await _submit(book, "Characters and places", "story", run, commit, reports=True)


def _commit_generated_plan(book: OpenBook, plan: PagePlan) -> None:
    """A planned plan replaces the current one: pictures that tell the same part of the story
    keep their ids (so their versions and choices stay), and the pilot keeps the scenes still there."""
    state = book.store.state
    plan = carry_ids(book.store.current_plan(), plan, used_ids(book.store))
    book.store.save_revision("plan", follow_story(book, plan))
    still = {i.id for i in plan.illustrations}
    if any(i not in still for i in state.pilot_ids):
        state.pilot_ids = [i for i in state.pilot_ids if i in still]
        state.pilot_ok = None  # the pilot is not what was checked any more
        book.store.save_state()


async def generate_plan(book: OpenBook) -> str:
    """Plan job: the pages are planned a few at a time, then the covers; the run reports the
    part it is on (`{"part": n, "parts": m}`), which the Pages step shows, and stops between parts
    when it is cancelled, paused or the app quits."""
    draft = book.store.current_story()
    if draft is None or not draft.beats:
        raise Conflict("no_story", "Write the story first, then plan its pages.")
    spec, story = book.store.spec.model_copy(deep=True), draft.model_copy(deep=True)

    def run(report) -> Any:
        with _llm(book) as llm:
            return _asking(lambda: planner.plan_pages(spec, story, llm, progress=report))

    def commit(plan: Any) -> None:
        # The story may have been edited while this ran: the plan lands with its current text.
        with book.write_lock:  # the story may change between following it and saving
            _commit_generated_plan(book, plan)
            story_cast.drop_unused(book)  # cards only the old pages still used

    return await _submit(book, "Pages", "plan", run, commit, reports=True)


# ------------------------------------------------------------- edits and history


@locked
def update_story_inputs(book: OpenBook, inputs: StoryInputs) -> BookSpec:
    """Save the premise, tone and the other inputs of the story, leaving the rest of the book as it is now.
    The genre is set in the book settings: inputs sent without it keep the book's genre."""
    book.store.require_writable()
    spec = book.store.spec.model_copy(deep=True)
    if "genre" not in inputs.model_fields_set:
        inputs = inputs.model_copy(update={"genre": spec.story.genre})
    spec.story = inputs
    book.store.save_spec(spec)
    return book.store.spec


@locked
def update_story(book: OpenBook, draft: StoryDraft) -> None:
    """Inline edits: a new working revision (nothing when nothing changed)."""
    require_no_live_run(book, "story")
    if draft != book.store.current_story():
        book.store.save_revision("story", draft)
    sync_text(book)


@locked
def restore(book: OpenBook, kind: RevisionKind, rev: str) -> None:
    """Make an earlier revision current again. The ones after it stay in the history."""
    require_no_live_run(book, kind)
    book.store.restore_revision(kind, rev)
    if kind == "story":
        draft = book.store.current_story()
        if draft is not None:
            story_cast.bring_back(book, draft)
        sync_text(book)


@locked
def approve_story(book: OpenBook) -> None:
    draft = book.store.current_story()
    if draft is None or not draft.beats:
        raise Conflict("no_story", "There is no written story to approve yet.")
    book.store.state.step_approvals["story"] = book.store.state.current["story"]
    book.store.save_state()
