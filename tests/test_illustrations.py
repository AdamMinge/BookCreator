"""The Illustrations step: pilot, batches, selection, continuity, cleanup (services and routes)."""

import asyncio
import io
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    CastMember,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    StoryDraft,
    Target,
)
from bookcreator.core.staleness import (
    illustration_fingerprint,
    illustration_status,
    reference_input_parts,
    reference_inputs_fingerprint,
)
from bookcreator.core.store import BookError
from bookcreator.images.base import Capabilities, GenerationError
from bookcreator.images.fake import FakeImageProvider
from bookcreator.services import Conflict, NotFound, characters, illustrations
from bookcreator.settings.library import Library
from bookcreator.story.planner import panel_aspect
from bookcreator.settings.prefs import Preferences
from bookcreator.testing.fakes import VaryingImageProvider

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0
ROLES = ("canonical", "face", "body", "three_quarter")
# One page per entry: who is in its picture, and where the scene happens.
CASTS = [["max"], ["max", "zoe", "rosa"], ["zoe"], ["max", "zoe"]]
LOCATIONS = ["home", "home", "park", "park"]
NEW_BOOK = {
    "title": "My Book",
    "format_id": "square-picture-book",
    "style_id": "anime-film",
    "content_pages": len(CASTS),
}


class GatedProvider(VaryingImageProvider):
    """Draws like the fake, but the calls numbered in `gate` wait until the test opens the gate."""

    def __init__(self, gate=(), **kwargs):
        super().__init__(**kwargs)
        self.gate = set(gate)
        self.started = threading.Event()
        self.proceed = threading.Event()

    def generate(self, request):
        number = self.calls + 1
        if number in self.gate:
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
        return super().generate(request)


def png_bytes(color="red") -> bytes:  # a colour name, or an (r, g, b) triple
    out = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def provider():
    return VaryingImageProvider()


@pytest.fixture
def ctx(tmp_path, provider):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(tmp_path / "books"),
        cache_dir=str(tmp_path / "cache"),
        openai_concurrency=1,
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets"
    )
    ctx.image_factory = lambda spec, secrets: provider
    yield ctx
    ctx.shutdown()


@pytest.fixture
def client(ctx, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as c:
        c.headers.update({"X-BookCreator-Token": TOKEN})
        yield c


def story_for(casts, locations) -> StoryDraft:
    ids = [f"b{n}" for n in range(1, len(casts) + 1)]
    return StoryDraft(
        outline=Outline(
            title_suggestion="T", beats=[OutlineBeat(id=i, summary=f"Summary {i}") for i in ids], continuity=[]
        ),
        beats=[
            Beat(id=i, action="acts", location=where, cast=[CastMember(character_id=c, outfit="everyday") for c in cast])
            for i, cast, where in zip(ids, casts, locations, strict=True)
        ],
    )


def plan_for(casts, covers=True, aspect=1.0) -> PagePlan:
    pages, scenes = [], []
    for n, cast in enumerate(casts, 1):
        pages.append(
            Page(
                id=f"page-{n}",
                template="image_above_text",
                panels=[Panel(id=f"panel-{n}-1", beat_ids=[f"b{n}"], illustration_id=f"ill-{n}-1")],
            )
        )
        scenes.append(
            Illustration(
                id=f"ill-{n}-1",
                description=f"Scene {n}",
                cast=[CastMember(character_id=c, outfit="everyday") for c in cast],
                aspect_ratio=aspect,
            )
        )
    extra = []
    if covers:
        extra = [
            Illustration(
                id="cover", kind="cover", description="The cover",
                cast=[CastMember(character_id="max", outfit="everyday")], aspect_ratio=1.0,
            ),
            Illustration(id="back-cover", kind="back_cover", description="The back", aspect_ratio=1.0),
        ]
    return PagePlan(pages=pages, illustrations=[*scenes, *extra])


def approve_refs(store, cid):
    images = {role: png_bytes("blue" if role == "canonical" else "green") for role in ROLES}
    store.add_reference_set(cid, images, reference_inputs_fingerprint(store, cid), reference_input_parts(store, cid))


def seed(book, casts=CASTS, locations=LOCATIONS, covers=True, people=("max", "zoe", "rosa")):
    for cid in people:
        characters.create_character(book, {"name": cid.title(), "description": f"{cid} looks like this"})
        approve_refs(book.store, cid)
    book.store.save_revision("story", story_for(casts, locations))
    # a scene's shape follows its page's template; saving a plan sets it, so start from the true one
    aspect = panel_aspect(book.store.spec, "image_above_text", 0)
    book.store.save_revision("plan", plan_for(casts, covers, aspect))


def make_book(ctx, client, **seeding):
    response = client.post("/api/books", json={**NEW_BOOK, "content_pages": max(1, len(seeding.get("casts", CASTS)))})
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    book = ctx.open_books[book_id]
    seed(book, **seeding)
    return book_id, book


@pytest.fixture
def book_id(ctx, client):
    return make_book(ctx, client)[0]


@pytest.fixture
def book(ctx, book_id):
    return ctx.open_books[book_id]


def url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def run(coro):
    return asyncio.run(coro)


def wait(book):
    assert book.queue.wait_idle(WAIT)


def based_on(client, book_id, scope="ids", ids=None, versions=None):
    """What the UI sends back with a start: the ids and revisions of the estimate it showed."""
    body = {"scope": scope, **({"ids": ids} if ids else {}), **({"versions": versions} if versions else {})}
    shown = client.post(url(book_id, "illustrations/estimate"), json=body)
    assert shown.status_code == 200, shown.text
    data = shown.json()
    return {"ids": data["ids"], "story_revision": data["story_revision"], "plan_revision": data["plan_revision"]}


def set_generation(book, **changes):
    spec = book.store.spec.model_copy(deep=True)
    for key, value in changes.items():
        setattr(spec.generation, key, value)
    book.store.save_spec(spec)


def edit_description(book, iid, text):
    illustrations.edit_illustration(book, iid, description=text)


def choose_all(book, ids):
    for iid in ids:
        found = book.store.candidates(f"illustration/{iid}")
        book.store.select(f"illustration/{iid}", found[-1].id)


# ----------------------------------------------------------------------- the pilot


def test_pilot_picks_shared_single_and_varied_without_duplicates():
    plan, story = plan_for(CASTS), story_for(CASTS, LOCATIONS)
    picked = illustrations.pilot_ids(plan, 3, story)
    # most characters first, then a single character, then a scene somewhere else
    assert picked == ["ill-2-1", "ill-1-1", "ill-3-1"]
    assert len(set(picked)) == 3
    assert "cover" not in picked and "back-cover" not in picked
    assert illustrations.pilot_ids(plan, 1, story) == ["ill-2-1"]
    # no story to read places from: still three different scenes
    assert len(set(illustrations.pilot_ids(plan, 3))) == 3
    more = illustrations.pilot_ids(plan, 4, story)
    assert sorted(more) == ["ill-1-1", "ill-2-1", "ill-3-1", "ill-4-1"]


def test_pilot_small_plan_returns_available():
    assert illustrations.pilot_ids(plan_for([["max"], ["max", "zoe"]]), 3) == ["ill-2-1", "ill-1-1"]
    assert illustrations.pilot_ids(plan_for([["max"]]), 3) == ["ill-1-1"]
    assert illustrations.pilot_ids(plan_for([]), 3) == []  # only a cover and a back cover
    assert illustrations.pilot_ids(PagePlan(pages=[], illustrations=[]), 3) == []


def test_generate_pilot_makes_versions_for_the_picked_scenes(book, provider):
    run_id = run(illustrations.generate_pilot(book))
    wait(book)
    assert book.queue.snapshot()["runs"][0]["run_id"] == run_id
    made = sorted({r.options["illustration_id"] for r in provider.requests})
    assert made == ["ill-1-1", "ill-2-1", "ill-3-1"]
    assert provider.calls == 9  # three scenes, three versions each
    assert all(book.store.selected(f"illustration/{i}") is None for i in made)  # never chosen for the author
    assert book.store.state.pilot_ids == ["ill-2-1", "ill-1-1", "ill-3-1"]


def test_remaining_blocked_until_pilot_ok_or_skip(book, provider):
    with pytest.raises(Conflict) as blocked:
        run(illustrations.generate_remaining(book))
    assert blocked.value.code == "pilot_needed"
    assert book.queue.snapshot()["runs"] == [] and provider.calls == 0

    run(illustrations.generate_pilot(book))
    wait(book)
    with pytest.raises(Conflict):  # made, but the author has not looked
        run(illustrations.generate_remaining(book))
    with pytest.raises(Conflict) as unchosen:
        illustrations.mark_pilot_ok(book)
    assert unchosen.value.code == "pilot_unchosen"

    choose_all(book, book.store.state.pilot_ids)
    illustrations.mark_pilot_ok(book)
    assert illustrations.pilot_ok(book)
    before = provider.calls
    run(illustrations.generate_remaining(book))
    wait(book)
    # the pilot's scenes are not paid for twice: three scenes and both covers are left
    assert provider.calls - before == 3 * 3
    assert sorted({r.options["illustration_id"] for r in provider.requests[before:]}) == ["back-cover", "cover", "ill-4-1"]


def test_remaining_can_skip_the_pilot(book, provider):
    run(illustrations.generate_remaining(book, skip_pilot=True))
    wait(book)
    assert provider.calls == 6 * 3  # four scenes and two covers
    assert not illustrations.pilot_ok(book)


def test_pilot_ok_cleared_when_pilot_scene_changes(book):
    run(illustrations.generate_pilot(book))
    wait(book)
    choose_all(book, book.store.state.pilot_ids)
    illustrations.mark_pilot_ok(book)
    edit_description(book, "ill-4-1", "A scene that is not in the pilot")
    assert illustrations.pilot_ok(book)
    edit_description(book, "ill-1-1", "A different scene for a pilot picture")
    assert not illustrations.pilot_ok(book)
    with pytest.raises(Conflict):
        run(illustrations.generate_remaining(book))
    with pytest.raises(Conflict) as stale:  # its picture is out of date, so it cannot be marked OK
        illustrations.mark_pilot_ok(book)
    assert stale.value.code == "pilot_stale"


def test_pilot_ok_cleared_when_a_character_changes(book):
    run(illustrations.generate_pilot(book))
    wait(book)
    choose_all(book, book.store.state.pilot_ids)
    illustrations.mark_pilot_ok(book)
    characters.update_character(book, "max", {"description": "Max, now with a hat"})
    approve_refs(book.store, "max")  # and Max's references are approved again
    assert not illustrations.pilot_ok(book)


def test_a_plan_without_scenes_has_no_pilot(ctx, client):
    book_id, book = make_book(ctx, client, casts=[], locations=[])
    with pytest.raises(Conflict) as none:
        run(illustrations.generate_pilot(book))
    assert none.value.code == "no_scenes"
    assert book.queue.snapshot()["runs"] == []


# ------------------------------------------------------------------ checks and counts


def test_an_engine_that_cannot_be_made_refuses_the_batch_with_its_own_message(ctx, book):
    def no_key(spec, secrets):
        raise GenerationError("No OpenAI API key. Add one in Settings.", "auth")

    ctx.image_factory = no_key
    with pytest.raises(BookError) as failed:
        run(illustrations.generate(book, ["ill-1-1"], 1))
    assert str(failed.value) == "No OpenAI API key. Add one in Settings."
    assert book.queue.snapshot()["runs"] == []


def test_capability_failure_queues_nothing(ctx, client, provider):
    casts = [["max"], ["max", "zoe", "rosa", "omar"], ["zoe"]]
    book_id, book = make_book(ctx, client, casts=casts, locations=["a", "b", "c"], people=("max", "zoe", "rosa", "omar"))
    provider.capabilities = Capabilities(3, {"human", "animal", "other"}, None, True)
    ids = [i.id for i in book.store.load_revision("plan").illustrations]
    with pytest.raises(BookError) as failed:
        run(illustrations.generate(book, ids, 2))
    message = str(failed.value)
    assert "Page 2" in message and "ill-2-1" in message and "at most 3" in message
    assert book.queue.snapshot()["runs"] == []  # not one job, although other scenes were fine
    assert provider.calls == 0
    response = client.post(
        url(book_id, "illustrations/generate"), json={**based_on(client, book_id, "ids", ids), "versions": 2}
    )
    assert response.status_code == 400 and "Page 2" in response.json()["message"]
    assert client.get(url(book_id, "jobs")).json()["runs"] == []


def test_missing_references_fail_before_anything_is_queued(ctx, client, provider):
    book_id, book = make_book(ctx, client)
    characters.create_character(book, {"name": "Newcomer", "description": "no references yet"})
    plan = book.store.load_revision("plan")
    plan.illustrations[0].cast.append(CastMember(character_id="newcomer", outfit="everyday"))
    book.store.save_revision("plan", plan)
    with pytest.raises(BookError) as failed:
        run(illustrations.generate(book, ["ill-4-1", "ill-1-1"], 1))
    assert "Page 1" in str(failed.value) and "Newcomer" in str(failed.value)
    assert book.queue.snapshot()["runs"] == [] and provider.calls == 0


def test_local_engine_that_is_missing_fails_early(ctx, book, provider):
    from bookcreator.images.base import GenerationError

    def no_engine(spec, secrets):
        raise GenerationError("Local image engine is not installed yet.", "invalid")

    ctx.image_factory = no_engine
    with pytest.raises(BookError) as failed:
        run(illustrations.generate(book, ["ill-1-1"], 1))
    assert "not installed" in str(failed.value)
    assert book.queue.snapshot()["runs"] == []


def test_estimate_counts_versions(book, provider):
    ids = ["ill-1-1", "ill-2-1", "cover"]
    estimate = illustrations.batch_estimate(book, ids, 2)
    assert estimate["requests"] == 6 and estimate["versions"] == 2 and estimate["scenes"] == 3
    assert estimate["paid"] is True and estimate["provider"] == "openai"
    assert estimate["limit"] == 100 and estimate["over_limit"] is False
    assert illustrations.batch_estimate(book, ids, None)["requests"] == 9  # the book's 3 versions
    assert illustrations.batch_estimate(book, ["ill-1-1", "ill-1-1"], 2)["requests"] == 2  # a scene counts once

    set_generation(book, image_provider="local")
    local = illustrations.batch_estimate(book, ids, 2)
    assert local["paid"] is False and local["provider"] == "local"
    set_generation(book, image_provider="openai", max_requests_per_run=5)
    over = illustrations.batch_estimate(book, ids, 2)
    assert over["over_limit"] is True and over["limit"] == 5 and over["after_limit"] == 1


@pytest.mark.parametrize("versions", [1, 2, None])
def test_the_estimate_is_what_generate_submits(book, provider, versions):
    ids = ["ill-1-1", "ill-2-1", "ill-3-1", "cover"]
    estimate = illustrations.batch_estimate(book, ids, versions)
    run_id = run(illustrations.generate(book, ids, versions))
    wait(book)
    summary = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert summary["total"] == estimate["requests"] == provider.calls
    assert summary["done"] == estimate["requests"]


def test_the_estimate_for_the_rest_is_what_generate_remaining_submits(book, provider):
    run(illustrations.generate_pilot(book))
    wait(book)
    ids = illustrations.remaining_ids(book)
    assert ids == ["cover", "ill-4-1", "back-cover"]  # in the order of the grid
    estimate = illustrations.batch_estimate(book, ids, None)
    before = provider.calls
    run(illustrations.generate_remaining(book, skip_pilot=True))
    wait(book)
    assert provider.calls - before == estimate["requests"] == 9


def test_over_the_limit_the_run_stops_and_says_so(book, provider):
    set_generation(book, max_requests_per_run=4)
    ids = ["ill-1-1", "ill-2-1", "ill-3-1"]
    assert illustrations.batch_estimate(book, ids, 2)["over_limit"] is True
    run_id = run(illustrations.generate(book, ids, 2))
    wait(book)
    summary = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert provider.calls == 4 and summary["state"] == "failed" and "limit of 4" in summary["error"]


# ------------------------------------------------------------- picture runs have targets


def test_picture_runs_carry_a_target_the_ui_can_match(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    first = run(illustrations.generate(book, ["ill-1-1", "ill-2-1"], 1))
    assert gated.started.wait(WAIT)
    runs = {r["run_id"]: r for r in book.queue.snapshot()["runs"]}
    assert runs[first]["target"] == "illustrations"

    # a second batch while one is live would double the spend: refused
    with pytest.raises(Conflict) as again:
        run(illustrations.generate(book, ["ill-3-1", "ill-4-1"], 1))
    assert again.value.code == "job_running"
    # but "Generate more" for one picture is its own run, with its own target
    single = run(illustrations.generate(book, ["ill-3-1"], 1))
    runs = {r["run_id"]: r for r in book.queue.snapshot()["runs"]}
    assert runs[single]["target"] == "illustration:ill-3-1"
    with pytest.raises(Conflict):  # the same picture twice at once is a double click
        run(illustrations.generate(book, ["ill-3-1"], 1))
    gated.proceed.set()
    wait(book)


def test_character_runs_carry_the_character_as_target(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run_id = run(characters.generate_designs(book, "max", 2))
    assert gated.started.wait(WAIT)
    summary = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert summary["target"] == "character:max"
    with pytest.raises(Conflict) as busy:  # the card's buttons are off while it works
        run(characters.generate_designs(book, "max", 1))
    assert busy.value.code == "jobs"
    other = run(characters.generate_designs(book, "zoe", 1))  # another character is independent
    assert next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == other)["target"] == "character:zoe"
    gated.proceed.set()
    wait(book)


# ---------------------------------------------------- results made while things change


def test_a_result_whose_inputs_changed_is_kept_stale_and_never_selected(book):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-1-1"], 1))
    assert gated.started.wait(WAIT)
    edit_description(book, "ill-1-1", "Max now climbs a tree instead")  # while the picture is being made
    gated.proceed.set()
    wait(book)
    found = book.store.candidates("illustration/ill-1-1")
    assert len(found) == 1
    assert book.store.selected("illustration/ill-1-1") is None
    assert found[0].metadata["fingerprint"] != illustration_fingerprint(book.store, "ill-1-1")
    listed = {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}
    assert listed["ill-1-1"]["status"] == "missing" and listed["ill-1-1"]["candidate_count"] == 1
    assert listed["ill-1-1"]["stale_candidates"] == 1


def test_a_stale_result_is_not_counted_as_made_for_the_rest(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-1-1"], 1))
    assert gated.started.wait(WAIT)
    edit_description(book, "ill-1-1", "Max now climbs a tree instead")
    gated.proceed.set()
    wait(book)
    assert "ill-1-1" in illustrations.remaining_ids(book)  # the stale picture does not count as done


# ------------------------------------------------------------- editing a scene


def test_editing_a_scene_goes_through_the_validated_plan_save(book):
    before = book.store.state.current["plan"]
    illustrations.edit_illustration(
        book, "ill-1-1", description="Max waves", cast=[{"character_id": "zoe", "outfit": "everyday"}]
    )
    assert book.store.state.current["plan"] != before  # a new revision, the old one is kept
    ill = next(i for i in book.store.load_revision("plan").illustrations if i.id == "ill-1-1")
    assert ill.description == "Max waves" and [m.character_id for m in ill.cast] == ["zoe"]
    with pytest.raises(Exception) as refused:
        illustrations.edit_illustration(book, "ill-1-1", cast=[{"character_id": "nobody", "outfit": "x"}])
    assert "unknown character" in str(refused.value)
    assert [m.character_id for m in next(i for i in book.store.load_revision("plan").illustrations if i.id == "ill-1-1").cast] == ["zoe"]
    with pytest.raises(NotFound):
        illustrations.edit_illustration(book, "ill-nope", description="x")


# ----------------------------------------------------------- accept as is, per picture


def test_accepting_applies_only_to_that_picture_and_choosing_a_new_one_ends_it(book, provider):
    run(illustrations.generate(book, ["ill-1-1"], 2))
    wait(book)
    old_a, old_b = book.store.candidates("illustration/ill-1-1")
    book.store.select("illustration/ill-1-1", old_a.id)
    edit_description(book, "ill-1-1", "Max waves from the hill")
    assert illustration_status(book.store, "ill-1-1") == "stale"

    illustrations.accept_stale(book, "illustration/ill-1-1")
    assert illustration_status(book.store, "ill-1-1") == "accepted"
    book.store.select("illustration/ill-1-1", old_b.id)  # another picture made from the same old inputs
    assert illustration_status(book.store, "ill-1-1") == "stale"
    book.store.select("illustration/ill-1-1", old_a.id)
    assert illustration_status(book.store, "ill-1-1") == "accepted"  # the one that was accepted still is

    run(illustrations.generate(book, ["ill-1-1"], 1))  # generating more keeps it: it is the chosen picture's
    wait(book)
    assert illustration_status(book.store, "ill-1-1") == "accepted"
    newest = book.store.candidates("illustration/ill-1-1")[-1]
    book.store.select("illustration/ill-1-1", newest.id)  # only choosing a new version ends it
    assert illustration_status(book.store, "ill-1-1") == "fresh"


def test_generate_more_keeps_accept_as_is_until_a_new_version_is_chosen(book, provider):
    run(illustrations.generate(book, ["ill-1-1"], 1))
    wait(book)
    chosen = book.store.candidates("illustration/ill-1-1")[0]
    book.store.select("illustration/ill-1-1", chosen.id)
    edit_description(book, "ill-1-1", "Max waves from the hill")
    assert illustration_status(book.store, "ill-1-1") == "stale"
    illustrations.accept_stale(book, "illustration/ill-1-1")
    assert illustration_status(book.store, "ill-1-1") == "accepted"

    failing = FakeImageProvider(fail={1: GenerationError("The picture was refused", "invalid")})
    book.ctx.image_factory = lambda spec, secrets: failing
    run_id = run(illustrations.generate(book, ["ill-1-1"], 1))  # "generate more", and it fails
    wait(book)
    summary = next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == run_id)
    assert summary["state"] == "failed"
    assert illustration_status(book.store, "ill-1-1") == "accepted"  # nothing new was chosen


# --------------------------------------------------------- approving, then generating


def test_unapproved_changes_are_reported_and_approved_on_request(book, provider):
    approvals = illustrations.approvals_needed(book)
    assert approvals["needed"] is True and approvals["story"] == "not_approved" and approvals["plan"] == "not_approved"
    run(illustrations.generate(book, ["ill-1-1"], 1))  # approval is never required
    wait(book)
    assert book.store.state.step_approvals == {}

    run(illustrations.generate(book, ["ill-2-1"], 1, approve=True))
    wait(book)
    state = book.store.state
    assert state.step_approvals == {"story": state.current["story"], "plan": state.current["plan"]}
    assert illustrations.approvals_needed(book)["needed"] is False


def test_approving_refuses_and_starts_nothing_when_the_plan_does_not_validate(book, provider):
    plan = book.store.load_revision("plan")
    plan.pages[0].panels[0].beat_ids = ["b-missing"]  # a plan that breaks a rule (saved raw, as a repair would)
    book.store.save_revision("plan", plan)
    with pytest.raises(Conflict) as refused:
        run(illustrations.generate(book, ["ill-1-1"], 1, approve=True))
    assert refused.value.code == "cannot_approve"
    assert book.queue.snapshot()["runs"] == [] and book.store.state.step_approvals == {}
    run(illustrations.generate(book, ["ill-1-1"], 1))  # without approving it still works
    wait(book)


# ---------------------------------------------------------------- clean up unused


def make_candidates(book, iid, n):
    ids = []
    for k in range(n):
        staged = book.store.root / f"staged-{iid}-{k}.png"
        staged.write_bytes(png_bytes((k * 37 + 1, 5, 9)))  # never a reference's colour
        candidate = book.store.add_candidate(
            Target(kind="illustration", id=iid), staged, {"fingerprint": f"fp-{k}", "n": k}
        )
        staged.unlink()
        ids.append(candidate.id)
    return ids


def test_cleanup_keeps_selected_references_and_history(book):
    store = book.store
    a, b, c, d = make_candidates(book, "ill-1-1", 4)
    store.select("illustration/ill-1-1", a)
    store.select("illustration/ill-1-1", b)  # a is in the history now (from), b is chosen
    e, f = make_candidates(book, "ill-2-1", 2)
    store.select("illustration/ill-2-1", e)
    store.undo_selection("illustration/ill-2-1")  # history entry removed: e is only a candidate now

    # a design that the approved references were copied from (same bytes) and one nobody used
    staged = store.root / "staged-design.png"
    staged.write_bytes(png_bytes("blue"))  # the canonical reference of every test character
    kept_design = store.add_candidate(Target(kind="design", id="max"), staged, {"fingerprint": "x"})
    staged.write_bytes(png_bytes("purple"))
    unused_design = store.add_candidate(Target(kind="design", id="max"), staged, {"fingerprint": "y"})
    staged.unlink()

    assert kept_design.fingerprint in store.state.references["max"].hashes.values()
    reference_files = [store.path(rel) for rel in store.state.references["max"].files.values()]
    everything = {
        cand.id: cand
        for key in ("illustration/ill-1-1", "illustration/ill-2-1", "design/max")
        for cand in store.candidates(key)
    }
    expected = sorted(everything[i].path for i in (c, d, e, f, unused_design.id))

    listed = illustrations.cleanup_unused(book, dry_run=True)
    assert sorted(listed) == expected
    assert all(store.path(p).is_file() for p in listed)  # a dry run deletes nothing

    deleted = illustrations.cleanup_unused(book, dry_run=False)
    assert sorted(deleted) == expected
    assert not any(store.path(p).exists() for p in deleted)
    assert not any(store.path(p).with_suffix(".json").exists() for p in deleted)
    assert all(f.is_file() for f in reference_files)  # reference sets are never touched
    remaining = {cand.id for cand in store.candidates("illustration/ill-1-1")}
    assert remaining == {a, b}
    assert {cand.id for cand in store.candidates("illustration/ill-2-1")} == set()
    assert kept_design.id in {cand.id for cand in store.candidates("design/max")}
    assert store.selected("illustration/ill-1-1").id == b
    store.undo_selection("illustration/ill-1-1")  # the history still works: back to a
    assert store.selected("illustration/ill-1-1").id == a
    store.reload()  # and it is the same after reading the folder again
    assert {cand.id for cand in store.candidates("illustration/ill-1-1")} == {a, b}
    # b was chosen only until the undo: now nothing remembers it, so it is the one thing left to clean
    assert illustrations.cleanup_unused(book, dry_run=True) == [store.candidates("illustration/ill-1-1")[1].path]


def test_cleanup_keeps_what_a_live_run_made_or_uses(book):
    gated = GatedProvider(gate={2})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-1-1"], 2))
    assert gated.started.wait(WAIT)
    for _ in range(200):  # the first picture is stored a moment after the second request starts
        if book.store.candidates("illustration/ill-1-1"):
            break
        threading.Event().wait(0.01)
    live = book.store.candidates("illustration/ill-1-1")
    assert len(live) == 1
    assert illustrations.cleanup_unused(book, dry_run=True) == []
    assert illustrations.cleanup_unused(book, dry_run=False) == []
    assert book.store.path(live[0].path).is_file()
    gated.proceed.set()
    wait(book)
    assert len(illustrations.cleanup_unused(book, dry_run=True)) == 2  # when the run is over they are unused


def test_cleanup_refuses_a_read_only_book(book):
    make_candidates(book, "ill-1-1", 2)
    book.store.read_only = True
    with pytest.raises(BookError):
        illustrations.cleanup_unused(book, dry_run=False)
    assert len(illustrations.cleanup_unused(book, dry_run=True)) == 2  # looking is fine


def test_the_store_will_not_delete_a_chosen_or_remembered_candidate(book):
    store = book.store
    a, b = make_candidates(book, "ill-1-1", 2)
    store.select("illustration/ill-1-1", a)
    store.select("illustration/ill-1-1", b)
    for protected in (a, b):
        with pytest.raises(BookError):
            store.delete_candidate("illustration/ill-1-1", protected)


# ------------------------------------------------------------------------- routes


def test_the_list_shows_every_picture_cover_first_with_its_status(client, ctx, book_id, book):
    run(illustrations.generate(book, ["ill-1-1"], 2))
    wait(book)
    first = book.store.candidates("illustration/ill-1-1")[0]
    book.store.select("illustration/ill-1-1", first.id)
    edit_description(book, "ill-1-1", "Max waves from the hill")

    response = client.get(url(book_id, "illustrations"))
    assert response.status_code == 200, response.text
    data = response.json()
    assert [i["id"] for i in data["illustrations"]] == [
        "cover", "ill-1-1", "ill-2-1", "ill-3-1", "ill-4-1", "back-cover",
    ]
    by_id = {i["id"]: i for i in data["illustrations"]}
    assert by_id["cover"]["name"] == "Cover" and by_id["ill-2-1"]["name"] == "Page 2"
    shown = by_id["ill-1-1"]
    assert shown["status"] == "stale" and shown["candidate_count"] == 2
    assert shown["selected"]["id"] == first.id and shown["selected"]["path"] == first.path
    assert "description" in shown["stale_reason"]
    assert by_id["ill-2-1"]["status"] == "missing" and by_id["ill-2-1"]["selected"] is None
    assert by_id["ill-2-1"]["cast"] == [{"character_id": c, "outfit": "everyday"} for c in ("max", "zoe", "rosa")]
    assert data["pilot"] == {"ids": [], "ok": False, "count": 3}
    assert data["image_provider"] == "openai" and data["paid"] is True and data["versions"] == 3
    assert data["approvals"]["needed"] is True


def test_the_list_and_the_versions_of_a_picture_carry_its_check(client, ctx, book_id, book):
    first, second = make_candidates(book, "ill-1-1", 2)
    check = {"status": "failed", "problems": ["Ruby looks like a person"], "tries": 2}
    book.store.update_candidate_metadata("illustration/ill-1-1", first, {"check": check})
    book.store.select("illustration/ill-1-1", first)

    shown = {i["id"]: i for i in client.get(url(book_id, "illustrations")).json()["illustrations"]}["ill-1-1"]
    assert shown["selected"]["check"] == check

    versions = client.get(url(book_id, "candidates"), params={"target": "illustration/ill-1-1"}).json()["candidates"]
    by_id = {c["id"]: c for c in versions}
    assert by_id[first]["check"] == check
    assert "check" not in by_id[second]  # a version nobody checked has none


def test_estimate_route(client, book_id):
    one = client.post(url(book_id, "illustrations/estimate"), json={"ids": ["ill-1-1", "cover"], "versions": 2})
    assert one.status_code == 200, one.text
    assert one.json()["requests"] == 4 and one.json()["paid"] is True and one.json()["ids"] == ["ill-1-1", "cover"]
    pilot = client.post(url(book_id, "illustrations/estimate"), json={"scope": "pilot"}).json()
    assert pilot["ids"] == ["ill-2-1", "ill-1-1", "ill-3-1"] and pilot["requests"] == 9
    rest = client.post(url(book_id, "illustrations/estimate"), json={"scope": "remaining"}).json()
    assert rest["requests"] == 6 * 3 and len(rest["ids"]) == 6
    assert client.post(url(book_id, "illustrations/estimate"), json={"ids": ["ill-nope"]}).status_code == 400
    assert client.post(url(book_id, "illustrations/estimate"), json={"ids": []}).status_code == 422


def test_the_picture_edit_takes_places_and_the_reference_detail_over_http(client, book_id, book):
    from bookcreator.services import places

    places.create_place(book, {"name": "Garden", "description": "A lawn"})
    path = url(book_id, "illustrations/ill-2-1")  # Max, Zoe and Rosa
    edited = client.put(path, json={"places": ["garden"], "reference_detail": "light"})
    assert edited.status_code == 200, edited.text
    shown = {i["id"]: i for i in edited.json()["illustrations"]}["ill-2-1"]
    assert (shown["places"], shown["reference_detail"]) == (["garden"], "light")
    assert shown["needed"] == 4 and shown["limit"] == 16  # 3 x one image + the garden; OpenAI takes 16
    assert {i["id"]: i for i in edited.json()["illustrations"]}["ill-1-1"]["needed"] == 3

    over = client.post(url(book_id, "illustrations/estimate"), json={"ids": ["ill-2-1"]}).json()
    assert over["over_budget"] == []

    kept = client.put(path, json={"description": "Max, Zoe and Rosa wave"})
    assert kept.status_code == 200
    again = {i["id"]: i for i in kept.json()["illustrations"]}["ill-2-1"]
    assert (again["places"], again["reference_detail"]) == (["garden"], "light")  # not named: kept
    assert client.put(path, json={"places": []}).json()["illustrations"][2]["places"] == []

    unknown = client.put(path, json={"places": ["shed"]})
    assert unknown.status_code == 422 and "unknown place or thing shed" in unknown.text
    assert client.put(path, json={"reference_detail": "heavy"}).status_code == 422
    assert client.put(path, json={"places": "garden"}).status_code == 422


def test_the_whole_flow_over_http(client, ctx, book_id, book, provider):
    pilot = client.post(
        url(book_id, "illustrations/pilot"), json={**based_on(client, book_id, "pilot"), "versions": 2}
    )
    assert pilot.status_code == 200, pilot.text
    assert pilot.json()["requests"] == 6 and pilot.json()["ids"] == ["ill-2-1", "ill-1-1", "ill-3-1"]
    wait(book)
    blocked = client.post(url(book_id, "illustrations/remaining"), json=based_on(client, book_id, "remaining"))
    assert blocked.status_code == 409 and blocked.json()["code"] == "pilot_needed"
    early = client.post(url(book_id, "illustrations/pilot-ok"))
    assert early.status_code == 409 and early.json()["code"] == "pilot_unchosen"

    for iid in pilot.json()["ids"]:
        first = client.get(url(book_id, "candidates"), params={"target": f"illustration/{iid}"}).json()["candidates"][0]
        assert client.post(url(book_id, "select"), json={"target": f"illustration/{iid}", "candidate_id": first["id"]}).status_code == 200
    ok = client.post(url(book_id, "illustrations/pilot-ok"))
    assert ok.status_code == 200 and ok.json()["pilot"]["ok"] is True

    rest = client.post(
        url(book_id, "illustrations/remaining"), json={**based_on(client, book_id, "remaining"), "versions": 1}
    )
    assert rest.status_code == 200, rest.text
    assert rest.json()["requests"] == 3
    wait(book)
    listed = client.get(url(book_id, "illustrations")).json()
    assert [i["candidate_count"] for i in listed["illustrations"]] == [1, 2, 2, 2, 1, 1]

    edited = client.put(url(book_id, "illustrations/ill-1-1"), json={"description": "Max waves from the hill"})
    assert edited.status_code == 200, edited.text
    assert {i["id"]: i for i in edited.json()["illustrations"]}["ill-1-1"]["status"] == "stale"
    assert edited.json()["pilot"]["ok"] is False

    accepted = client.post(url(book_id, "accept-stale"), json={"target": "illustration/ill-1-1"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["statuses"]["illustrations"]["ill-1-1"] == "accepted"
    assert client.post(url(book_id, "accept-stale"), json={"target": "illustration/ill-2-1/x"}).status_code == 400
    assert client.post(url(book_id, "accept-stale"), json={"target": "story"}).status_code == 400


def test_cleanup_over_http_is_a_dry_run_first(client, book_id, book):
    ids = make_candidates(book, "ill-1-1", 3)
    book.store.select("illustration/ill-1-1", ids[0])
    dry = client.post(url(book_id, "images/cleanup"), json={"dry_run": True})
    assert dry.status_code == 200, dry.text
    assert dry.json()["count"] == 2 and dry.json()["bytes"] > 0 and dry.json()["deleted"] is False
    assert len(dry.json()["paths"]) == 2
    assert len(book.store.candidates("illustration/ill-1-1")) == 3
    real = client.post(url(book_id, "images/cleanup"), json={"dry_run": False, "paths": dry.json()["paths"]})
    assert real.json()["count"] == 2 and real.json()["deleted"] is True
    assert real.json()["bytes"] == dry.json()["bytes"]
    assert [c.id for c in book.store.candidates("illustration/ill-1-1")] == [ids[0]]
    assert client.post(url(book_id, "images/cleanup"), json={}).status_code == 422  # dry_run must be said
    # deleting needs the list that was confirmed
    assert client.post(url(book_id, "images/cleanup"), json={"dry_run": False}).status_code == 422


def test_cleanup_deletes_only_what_the_author_was_shown(client, book_id, book):
    first = make_candidates(book, "ill-1-1", 3)
    book.store.select("illustration/ill-1-1", first[0])
    dry = client.post(url(book_id, "images/cleanup"), json={"dry_run": True}).json()
    assert dry["count"] == 2
    later = make_candidates(book, "ill-2-1", 2)  # a run that finished while the confirmation was open
    real = client.post(url(book_id, "images/cleanup"), json={"dry_run": False, "paths": dry["paths"]})
    assert real.status_code == 200, real.text
    assert real.json()["count"] == 2
    assert {c.id for c in book.store.candidates("illustration/ill-1-1")} == {first[0]}
    assert {c.id for c in book.store.candidates("illustration/ill-2-1")} == set(later)  # never counted, never deleted
    # a path that is chosen (or not a candidate at all) is not deleted even if it is sent
    chosen = book.store.candidates("illustration/ill-1-1")[0].path
    again = client.post(url(book_id, "images/cleanup"), json={"dry_run": False, "paths": [chosen, "book.yaml"]})
    assert again.json()["count"] == 0
    assert (book.store.root / "book.yaml").is_file() and book.store.path(chosen).is_file()


def test_a_picture_that_could_not_be_deleted_is_not_counted(book, monkeypatch):
    from pathlib import Path

    make_candidates(book, "ill-1-1", 2)
    real_unlink = Path.unlink

    def stubborn(self, *args, **kwargs):
        if self.suffix == ".png" and "images" in self.parts:
            raise PermissionError(13, "Permission denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stubborn)
    assert illustrations.cleanup_unused(book, dry_run=False) == []  # nothing was really deleted


BASED = {"story_revision": "r1", "plan_revision": "r2"}
MUTATING = [
    ("post", "illustrations/generate", {"json": {"ids": ["ill-1-1"], **BASED}}),
    ("post", "illustrations/pilot", {"json": {"ids": ["ill-1-1"], **BASED}}),
    ("post", "illustrations/pilot-ok", {}),
    ("post", "illustrations/remaining", {"json": {"ids": ["ill-1-1"], "skip_pilot": True, **BASED}}),
    ("post", "accept-stale", {"json": {"target": "illustration/ill-1-1"}}),
    ("put", "illustrations/ill-1-1", {"json": {"description": "x"}}),
    ("post", "images/cleanup", {"json": {"dry_run": False, "paths": []}}),
]


@pytest.mark.parametrize("method,tail,kwargs", MUTATING)
def test_a_read_only_book_refuses_every_changing_route(client, ctx, book_id, provider, method, tail, kwargs):
    ctx.open_books[book_id].store.read_only = True  # as if another window held the book
    response = getattr(client, method)(url(book_id, tail), **kwargs)
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert provider.calls == 0
    assert client.get(url(book_id, "illustrations")).status_code == 200
    assert client.post(url(book_id, "illustrations/estimate"), json={"scope": "pilot"}).status_code == 200


def test_the_routes_need_the_token(client, book_id):
    bare = TestClient(client.app, base_url=BASE)
    assert bare.get(url(book_id, "illustrations")).status_code == 403
    assert bare.post(url(book_id, "illustrations/pilot"), json={"ids": ["x"], **BASED}).status_code == 403


# ------------------------------------------------ cancelling, and why a picture is stale


def test_cancelling_a_batch_keeps_what_was_made_and_the_rest_can_be_made_later(book, provider):
    gated = GatedProvider(gate={2})
    book.ctx.image_factory = lambda spec, secrets: gated
    run_id = run(illustrations.generate(book, ["ill-1-1", "ill-2-1", "ill-3-1"], 1))
    assert gated.started.wait(WAIT)
    for _ in range(200):  # the first picture is stored a moment after the second request starts
        if book.store.candidates("illustration/ill-1-1"):
            break
        threading.Event().wait(0.01)
    book.queue.cancel(run_id)
    gated.proceed.set()
    wait(book)
    made = [i for i in ("ill-1-1", "ill-2-1", "ill-3-1") if book.store.candidates(f"illustration/{i}")]
    assert made == ["ill-1-1", "ill-2-1"]  # the one in flight finished and was kept; the third was dropped
    assert all(book.store.selected(f"illustration/{i}") is None for i in made)
    assert illustrations.remaining_ids(book) == ["cover", "ill-3-1", "ill-4-1", "back-cover"]
    again = run(illustrations.generate_remaining(book, skip_pilot=True))  # a cancelled run does not block a new one
    wait(book)
    assert next(r for r in book.queue.snapshot()["runs"] if r["run_id"] == again)["state"] == "complete"


def test_the_list_says_what_changed_since_a_picture_was_made(book):
    run(illustrations.generate(book, ["ill-2-1"], 1))
    wait(book)
    book.store.select("illustration/ill-2-1", book.store.candidates("illustration/ill-2-1")[0].id)
    assert illustrations.list_view(book)["illustrations"][2]["stale_reason"] is None
    characters.update_character(book, "zoe", {"description": "Zoe, now with a red hat"})
    reason = {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}["ill-2-1"]["stale_reason"]
    assert reason == "The look of Zoe changed after this picture was made."
    edit_description(book, "ill-2-1", "Everyone sits down for tea")
    reason = {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}["ill-2-1"]["stale_reason"]
    assert reason == "The scene description and look of Zoe changed after this picture was made."
    illustrations.edit_illustration(book, "ill-2-1", cast=[{"character_id": "max", "outfit": "everyday"}])
    reason = {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}["ill-2-1"]["stale_reason"]
    assert "characters in the scene" in reason


# ------------------------------------- what is started is what the author was shown


def test_a_plan_that_changes_after_the_estimate_refuses_the_start(client, ctx, book_id, book, provider):
    shown = based_on(client, book_id, "remaining")
    assert len(shown["ids"]) == 6
    edit_description(book, "ill-1-1", "A plan that landed while the dialog was open")
    refused = client.post(
        url(book_id, "illustrations/remaining"), json={**shown, "skip_pilot": True, "approve": True}
    )
    assert refused.status_code == 409 and refused.json()["code"] == "estimate_changed"
    assert book.store.state.step_approvals == {}  # the plan the author never saw is not approved
    assert client.get(url(book_id, "jobs")).json()["runs"] == [] and provider.calls == 0

    fresh = based_on(client, book_id, "remaining")  # the new estimate can be started
    assert fresh["plan_revision"] != shown["plan_revision"]
    ok = client.post(url(book_id, "illustrations/remaining"), json={**fresh, "skip_pilot": True})
    assert ok.status_code == 200, ok.text
    wait(book)


def test_the_pilot_and_hand_picked_starts_are_bound_to_the_estimate_too(client, ctx, book_id, book, provider):
    shown = based_on(client, book_id, "pilot")
    characters.update_character(book, "max", {"description": "Max, now with a hat"})  # fingerprints change
    approve_refs(book.store, "max")
    book.store.save_revision("plan", book.store.load_revision("plan"))  # a new plan revision
    for tail, extra in (("pilot", {}), ("generate", {"versions": 1})):
        refused = client.post(url(book_id, f"illustrations/{tail}"), json={**shown, "approve": True, **extra})
        assert refused.status_code == 409 and refused.json()["code"] == "estimate_changed", tail
    assert book.store.state.step_approvals == {} and book.queue.snapshot()["runs"] == []


def test_the_pilot_scenes_changing_after_the_estimate_refuses_the_start(book, client, book_id):
    shown = based_on(client, book_id, "pilot")
    plan = book.store.load_revision("plan")
    plan.illustrations[0].cast = []  # ill-1-1 is no longer a single-character scene: other scenes would be made
    book.store.save_revision("plan", plan)
    now = {"story_revision": book.store.state.current["story"], "plan_revision": book.store.state.current["plan"]}
    refused = client.post(url(book_id, "illustrations/pilot"), json={**shown, **now})
    assert refused.status_code == 409 and refused.json()["code"] == "estimate_changed"
    assert book.queue.snapshot()["runs"] == []


def test_a_picture_with_more_versions_on_the_way_is_not_made_again_by_generate_all(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-3-1"], 1))  # "Generate more" on a picture never made
    assert gated.started.wait(WAIT)
    assert "ill-3-1" not in illustrations.remaining_ids(book)
    assert illustrations.batch_estimate(book, illustrations.remaining_ids(book), 1)["requests"] == 5
    assert "ill-3-1" not in illustrations.list_view(book)["remaining"]
    gated.proceed.set()
    wait(book)
    assert "ill-3-1" not in illustrations.remaining_ids(book)  # and once made, it is made
    run(illustrations.generate_remaining(book, skip_pilot=True, versions=1))
    wait(book)
    assert len(book.store.candidates("illustration/ill-3-1")) == 1  # paid for once


def test_a_paused_run_still_counts_as_on_the_way(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run_id = run(illustrations.generate(book, ["ill-2-1", "ill-3-1"], 1))
    assert gated.started.wait(WAIT)
    book.queue.pause(run_id)
    gated.proceed.set()
    for _ in range(200):
        if book.queue.snapshot()["runs"][0]["state"] == "paused" and book.queue.snapshot()["current"] == []:
            break
        threading.Event().wait(0.01)
    assert "ill-3-1" not in illustrations.remaining_ids(book)  # waiting in a paused run
    book.queue.cancel(run_id)
    wait(book)
    assert "ill-3-1" in illustrations.remaining_ids(book)


def test_a_refused_start_approves_nothing(book, provider):
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-1-1", "ill-2-1"], 1))
    assert gated.started.wait(WAIT)
    with pytest.raises(Conflict) as refused:
        run(illustrations.generate(book, ["ill-3-1", "ill-4-1"], 1, approve=True))  # a batch is already live
    assert refused.value.code == "job_running"
    assert book.store.state.step_approvals == {}  # no run, so no approval
    gated.proceed.set()
    wait(book)
    run(illustrations.generate(book, ["ill-3-1", "ill-4-1"], 1, approve=True))
    wait(book)
    assert set(book.store.state.step_approvals) == {"story", "plan"}  # approved once the run was queued


# ------------------------------------------------------- going back, many at once


def _chosen_pictures(book, ids):
    run(illustrations.generate(book, ids, 1))
    wait(book)
    choose_all(book, ids)


def _new_look(book, cid, description):
    characters.update_character(book, cid, {"description": description})
    approve_refs(book.store, cid)  # approved again: the pictures drawn with the old look go stale


def test_list_view_reports_stale_by_subject(book):
    _chosen_pictures(book, ["ill-1-1", "ill-3-1", "ill-4-1"])
    assert illustrations.list_view(book)["stale_by"] == {}
    _new_look(book, "max", "max now wears a red scarf")
    edit_description(book, "ill-3-1", "Zoe waves from the park bench")  # stale for another reason

    stale_by = illustrations.list_view(book)["stale_by"]
    # max is in 1-1 and 4-1 (with zoe, who did not change); 3-1 is stale only by its description
    assert stale_by == {"max": ["ill-1-1", "ill-4-1"], "_other": ["ill-3-1"]}

    illustrations.accept_stale(book, "illustration/ill-1-1")  # accepted is not stale any more
    assert illustrations.list_view(book)["stale_by"] == {"max": ["ill-4-1"], "_other": ["ill-3-1"]}


def test_list_view_names_every_subject_a_picture_is_stale_by(book):
    _chosen_pictures(book, ["ill-4-1"])
    _new_look(book, "max", "max now wears a red scarf")
    _new_look(book, "zoe", "zoe now has short hair")
    edit_description(book, "ill-4-1", "Both run to the swings")
    assert illustrations.list_view(book)["stale_by"] == {
        "max": ["ill-4-1"], "zoe": ["ill-4-1"], "_other": ["ill-4-1"],
    }


def test_accept_stale_many(client, book_id, book):
    _chosen_pictures(book, ["ill-1-1", "ill-3-1", "ill-4-1"])
    _new_look(book, "max", "max now wears a red scarf")
    stale = ["illustration/ill-1-1", "illustration/ill-4-1"]
    assert {illustration_status(book.store, t.split("/")[1]) for t in stale} == {"stale"}

    # all or nothing: one target that cannot be accepted (no chosen picture) refuses the lot
    refused = client.post(url(book_id, "accept-stale"), json={"targets": [*stale, "illustration/ill-2-1"]})
    assert refused.status_code == 400, refused.text
    assert {illustration_status(book.store, t.split("/")[1]) for t in stale} == {"stale"}
    assert client.post(url(book_id, "accept-stale"), json={"targets": [*stale, "story"]}).status_code == 400
    assert {illustration_status(book.store, t.split("/")[1]) for t in stale} == {"stale"}

    accepted = client.post(url(book_id, "accept-stale"), json={"targets": stale})
    assert accepted.status_code == 200, accepted.text
    statuses = accepted.json()["statuses"]["illustrations"]
    assert statuses["ill-1-1"] == statuses["ill-4-1"] == "accepted"
    assert statuses["ill-3-1"] == "fresh"

    # one target or a list, not both and not neither
    assert client.post(url(book_id, "accept-stale"), json={}).status_code == 422
    assert client.post(url(book_id, "accept-stale"), json={"targets": []}).status_code == 422
    assert (
        client.post(url(book_id, "accept-stale"), json={"target": stale[0], "targets": stale}).status_code == 422
    )


def test_the_book_says_which_pictures_use_each_character(client, book_id):
    used_in = client.get(url(book_id)).json()["statuses"]["used_in"]
    assert used_in == {
        "max": ["ill-1-1", "ill-2-1", "ill-4-1", "cover"],
        "zoe": ["ill-2-1", "ill-3-1", "ill-4-1"],
        "rosa": ["ill-2-1"],
    }


def test_the_list_carries_versions_page_text_and_what_is_being_made(book):
    plan = book.store.load_revision("plan")
    plan.pages[0].panels[0].narration = "Max finds a kite."
    plan.pages[0].panels[0].lines = [Line(speaker="max", text="Look!")]
    book.store.save_revision("plan", plan)
    run(illustrations.generate(book, ["ill-1-1"], 2))
    wait(book)
    gated = GatedProvider(gate={1})
    book.ctx.image_factory = lambda spec, secrets: gated
    run(illustrations.generate(book, ["ill-3-1"], 1))
    assert gated.started.wait(WAIT)
    try:
        listed = {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}
        made = book.store.candidates("illustration/ill-1-1")
        assert listed["ill-1-1"]["versions"] == [{"id": c.id, "path": c.path} for c in made]
        assert listed["ill-1-1"]["text"] == "Max finds a kite.\nMax: Look!"
        assert listed["cover"]["text"] == book.store.spec.title
        assert listed["ill-3-1"]["making"] is True  # its run is on its way
        assert listed["ill-1-1"]["making"] is False and listed["ill-2-1"]["versions"] == []
    finally:
        gated.proceed.set()
        wait(book)
    assert {i["id"]: i for i in illustrations.list_view(book)["illustrations"]}["ill-3-1"]["making"] is False


# ------------------------------------------------------------------ the picture check


def test_batch_requests_carry_the_illustration_and_its_cast_for_the_checker(book, provider):
    from bookcreator.images.checker import CastEntry, cast_entries

    run(illustrations.generate(book, ["ill-2-1", "back-cover"], 1))
    wait(book)
    by_id = {r.options["illustration_id"]: r for r in provider.requests}
    plan = book.store.current_plan()
    scene = next(i for i in plan.illustrations if i.id == "ill-2-1")
    expected = [e.__dict__ for e in cast_entries(book.store.spec, scene)]
    assert by_id["ill-2-1"].options["check_cast"] == expected
    assert [CastEntry(**e).name for e in expected] == ["Max", "Zoe", "Rosa"]
    assert all(CastEntry(**e).kind == "human" for e in expected)
    assert by_id["back-cover"].options["check_cast"] == []  # the back cover is checked too (nobody in it)


def test_a_batch_is_checked_by_the_fake_checker_when_the_engine_is_ready(book, provider):
    from bookcreator.testing.fake_providers import FakeLocalEngine, fake_checker

    checker = fake_checker({"ill-1-1": [{"status": "failed", "problems": ["1 extra person"]},
                                        {"status": "passed", "problems": []}]})  # fmt: skip
    book.ctx.engine = FakeLocalEngine(installed=True)
    book.ctx.checker_factory = lambda: checker
    run_id = run(illustrations.generate(book, ["ill-1-1", "ill-2-1"], 1))
    wait(book)
    assert provider.calls == 3  # one remake
    for iid, tries in (("ill-1-1", 2), ("ill-2-1", 1)):
        [kept] = book.store.candidates(f"illustration/{iid}")
        assert kept.metadata["check"] == {"status": "passed", "problems": [], "tries": tries}
    assert book.queue.details(run_id)["run"]["state"] == "complete"

    book.ctx.prefs.check_pictures = False  # turned off: the next batch behaves as before
    run(illustrations.generate(book, ["ill-3-1"], 1))
    wait(book)
    [made] = book.store.candidates("illustration/ill-3-1")
    assert "check" not in made.metadata


def test_the_estimate_says_whether_the_pictures_are_checked(book, provider):
    from bookcreator.testing.fake_providers import FakeLocalEngine

    ids = ["ill-1-1", "cover"]
    assert illustrations.batch_estimate(book, ids, 1)["checked"] is False  # no engine
    book.ctx.engine = FakeLocalEngine(installed=True)
    assert illustrations.batch_estimate(book, ids, 1)["checked"] is True
    book.ctx.prefs.check_pictures = False
    assert illustrations.batch_estimate(book, ids, 1)["checked"] is False


def test_a_picture_that_fails_every_check_keeps_one_try_per_version(book, provider):
    # The fail-three-times case at the service level: 2 pictures × 2 versions; every try of
    # ill-1-1 fails its check, ill-2-1 passes at once.
    from bookcreator.testing.fake_providers import FakeLocalEngine, fake_checker

    checker = fake_checker({"ill-1-1": {"status": "failed", "problems": ["1 extra person"]}})
    book.ctx.engine = FakeLocalEngine(installed=True)
    book.ctx.checker_factory = lambda: checker
    run_id = run(illustrations.generate(book, ["ill-1-1", "ill-2-1"], 2))
    wait(book)
    assert provider.calls == 2 * 3 + 2  # each failing version: the first try and two remakes
    summary = book.queue.details(run_id)["run"]
    assert (summary["state"], summary["requests"]) == ("complete", 8)
    failing = book.store.candidates("illustration/ill-1-1")
    assert [c.metadata["check"] for c in failing] == [
        {"status": "failed", "problems": ["1 extra person"], "tries": 3}
    ] * 2  # one kept try per version
    passing = book.store.candidates("illustration/ill-2-1")
    assert [c.metadata["check"] for c in passing] == [{"status": "passed", "problems": [], "tries": 1}] * 2
    for iid, kept in (("ill-1-1", failing), ("ill-2-1", passing)):
        stored = sorted(p.name for p in (book.store.root / "images" / iid).iterdir())
        assert stored == sorted(f"{c.id}{ext}" for c in kept for ext in (".png", ".json"))  # no extra tries
    staging = book.store.root / "jobs" / "staging"
    assert not staging.exists() or not any(staging.iterdir())
