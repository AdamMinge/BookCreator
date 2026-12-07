"""Planning the pages again: a picture keeps its id (and so its versions) while its scene is the same."""

import asyncio
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    Bubble,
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
from bookcreator.core.staleness import illustration_fingerprint, illustration_status
from bookcreator.services import illustrations
from bookcreator.services import story as story_service
from bookcreator.services.plan_ids import carry_ids
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.story import planner
from bookcreator.testing.fakes import ScriptedLLM

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0


# ------------------------------------------------------------------ the pure function


def scene_plan(groups, prefix="ill", describe="Scene"):
    """One page per group of beats, a picture each; ids by position like the planner's."""
    pages, scenes = [], []
    for n, beats in enumerate(groups, 1):
        pages.append(Page(id=f"page-{n}", template="image_above_text",
                          panels=[Panel(id=f"panel-{n}-1", beat_ids=beats, illustration_id=f"{prefix}-{n}-1")]))
        scenes.append(Illustration(id=f"{prefix}-{n}-1", description=f"{describe} {'+'.join(beats)}",
                                   cast=[CastMember(character_id="max", outfit="everyday")], aspect_ratio=1.0))
    cover = Illustration(id="cover", kind="cover", description="The cover", aspect_ratio=1.0)
    return PagePlan(pages=pages, illustrations=[*scenes, cover])


def test_carry_ids_is_pure():
    old = scene_plan([["b1"], ["b2"], ["b3"]])
    new = scene_plan([["b2"], ["b3"], ["b4"]], describe="New")
    used = {"ill-1-1", "ill-2-1", "ill-3-1"}
    before = (old.model_dump(), new.model_dump(), set(used))
    out = carry_ids(old, new, used)
    assert (old.model_dump(), new.model_dump(), used) == before
    assert out is not new and out != new


def test_unchanged_scene_takes_the_old_ids_description_and_cast():
    old = scene_plan([["b1"], ["b2"], ["b3"]])
    old.illustrations[1].description = "Edited by the author"
    old.illustrations[1].cast = [CastMember(character_id="zo", outfit="everyday")]
    new = scene_plan([["b2"], ["b3"], ["b4"]], describe="New")
    new.illustrations[0].aspect_ratio = 1.5
    out = carry_ids(old, new, {"ill-1-1", "ill-2-1", "ill-3-1", "panel-1-1", "panel-2-1", "panel-3-1"})
    first = next(i for i in out.illustrations if i.id == "ill-2-1")
    assert first.description == "Edited by the author"
    assert [m.character_id for m in first.cast] == ["zo"]
    assert first.aspect_ratio == 1.5  # only the shape is new
    assert out.pages[0].panels[0].id == "panel-2-1" and out.pages[0].panels[0].illustration_id == "ill-2-1"
    assert out.pages[1].panels[0].illustration_id == "ill-3-1"
    fresh = out.pages[2].panels[0]
    assert fresh.illustration_id not in {"ill-1-1", "ill-2-1", "ill-3-1"}
    assert fresh.id not in {"panel-1-1", "panel-2-1", "panel-3-1"}
    assert {i.id for i in out.illustrations if i.kind == "scene"} == {"ill-2-1", "ill-3-1", fresh.illustration_id}
    assert any(i.id == "cover" for i in out.illustrations)


def test_overlap_lends_its_id_but_the_text_is_new():
    old = scene_plan([["b1", "b2"], ["b3"]])
    new = scene_plan([["b2"], ["b3", "b4"]], describe="New")
    out = carry_ids(old, new, set())
    assert [p.illustration_id for page in out.pages for p in page.panels] == ["ill-1-1", "ill-2-1"]
    by_id = {i.id: i for i in out.illustrations}
    assert by_id["ill-1-1"].description == "New b2"
    assert by_id["ill-2-1"].description == "New b3+b4"


def test_each_old_picture_is_used_once_and_a_tie_goes_to_the_earlier_scene():
    old = scene_plan([["b1", "b2"]])
    new = scene_plan([["b1"], ["b2"]], describe="New")
    out = carry_ids(old, new, {"ill-1-1", "panel-1-1"})
    ids = [p.illustration_id for page in out.pages for p in page.panels]
    assert ids[0] == "ill-1-1" and ids[1] != "ill-1-1"
    assert len(set(ids)) == 2 and ids[1] not in {"ill-1-1"}


def test_a_new_picture_never_gets_an_id_that_was_ever_used():
    old = scene_plan([["b1"]])
    new = scene_plan([["b2"], ["b3"]])  # the planner calls them ill-1-1 and ill-2-1 again
    out = carry_ids(old, new, {"ill-1-1", "ill-2-1", "ill-1", "panel-1", "panel-1-1"})
    ids = [p.illustration_id for page in out.pages for p in page.panels]
    assert not set(ids) & {"ill-1-1", "ill-2-1", "ill-1", "panel-1"}
    assert len(set(ids)) == 2
    panels = [p.id for page in out.pages for p in page.panels]
    assert len(set(panels)) == 2 and not set(panels) & {"panel-1-1", "panel-1"}


def test_the_first_plan_keeps_the_planners_ids():
    new = scene_plan([["b1"], ["b2"]])
    assert carry_ids(None, new, set()) == new


def test_a_panel_keeps_its_crop_and_bubbles_when_the_scene_and_its_lines_are_the_same():
    line = Line(speaker="max", text="hi")
    bubble = Bubble(id="bubble-1", line_index=0, x=0.6, y=0.5, w=0.3, h=0.2, tail_x=0.1, tail_y=0.9)
    old = scene_plan([["b1"], ["b2"]])
    old.pages[0].panels[0].lines = [line]
    old.pages[0].panels[0].bubbles = [bubble]
    new = scene_plan([["b1"], ["b2"]])
    new.pages[0].panels[0].lines = [line]
    new.pages[0].panels[0].bubbles = [bubble.model_copy(update={"x": 0.1})]
    new.pages[1].panels[0].lines = [line]
    old.pages[1].panels[0].bubbles = [bubble]
    new.pages[1].panels[0].bubbles = [bubble.model_copy(update={"x": 0.2})]
    out = carry_ids(old, new, set())
    assert out.pages[0].panels[0].bubbles[0].x == 0.6  # same scene, same line: the author's place
    assert out.pages[1].panels[0].bubbles[0].x == 0.2  # the line changed: the planner's


# ------------------------------------------------------------------ through the plan job


@pytest.fixture
def llm():
    return ScriptedLLM([])


@pytest.fixture
def ctx(tmp_path, llm):
    config = tmp_path / "config"
    prefs = Preferences(text_provider="anthropic", books_dir=str(tmp_path / "books"),
                        cache_dir=str(tmp_path / "cache"), openai_concurrency=1)
    ctx = AppContext(config_dir=config, prefs=prefs, secrets=None, library=Library(config),
                     presets_dir=config / "presets")
    ctx.text_factory = lambda spec, secrets: llm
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


@pytest.fixture
def book(ctx, client):
    response = client.post("/api/books", json={"title": "My Book", "format_id": "square-picture-book",
                                               "style_id": "anime-film", "content_pages": 4})
    assert response.status_code == 200, response.text
    book = ctx.open_books[response.json()["book_id"]]
    client.post(f"/api/books/{book.store.spec.id}/characters", json={"name": "Max", "description": "x"})
    return book


def story(n):
    ids = [f"b{i + 1}" for i in range(n)]
    return StoryDraft(
        outline=Outline(title_suggestion="T", beats=[OutlineBeat(id=i, summary=f"S {i}") for i in ids], continuity=[]),
        beats=[Beat(id=i, narration=f"Narration {i}", action="a boy walks", location="the moon",
                    cast=[CastMember(character_id="max", outfit="everyday")]) for i in ids],
    )


def plan_replies(groups, describe="Scene"):
    """The answers to a page plan of one picture per page: a part per four pages, then the cover."""
    pages = [{"panels": [{"description": f"{describe} {'+'.join(beats)}", "cast": []}]} for beats in groups]
    parts = [json.dumps({"pages": pages[i : i + 4]}) for i in range(0, len(pages), 4)]
    return parts + [json.dumps({"cover": {"description": "The cover", "cast": []}})]


def replan(book, llm, groups, describe="Scene"):
    """Set the book to as many pages as `groups` and plan it with these beats on each page (the
    grouping is the test's: these tests are about the ids a new plan keeps, not about grouping)."""
    spec = book.store.spec.model_copy(deep=True)
    spec.content_pages = len(groups)
    book.store.save_spec(spec)
    llm.replies.extend(plan_replies(groups, describe))
    with patch.object(planner, "group_beats", lambda spec, ids: [[beats] for beats in groups]):
        asyncio.run(story_service.generate_plan(book))
        assert book.queue.wait_idle(WAIT)


def plan_of(book):
    return book.store.load_revision("plan")


def choose(book, illustration_id, color="red"):
    store = book.store
    staged = store.root / f"staged-{illustration_id}.png"
    Image.new("RGB", (8, 8), color).save(staged, "PNG")
    target = Target(kind="illustration", id=illustration_id)
    candidate = store.add_candidate(target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)})
    staged.unlink()
    store.select(target.key, candidate.id)
    return candidate.id


def picture_ids(plan):
    return {p.illustration_id: p.beat_ids for page in plan.pages for p in page.panels}


def test_replan_keeps_unchanged_scenes(book, llm):
    book.store.save_revision("story", story(4))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"]])
    old = plan_of(book)
    chosen = {i: choose(book, i, c) for i, c in zip(picture_ids(old), ("red", "green", "blue", "gray"), strict=True)}
    assert all(illustration_status(book.store, i) == "fresh" for i in chosen)

    book.store.save_revision("story", story(5))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]], describe="Rewritten")

    new = plan_of(book)
    assert len(new.pages) == 5
    now = picture_ids(new)
    for iid, candidate in chosen.items():
        assert now[iid] == picture_ids(old)[iid]  # the same scene
        assert illustration_status(book.store, iid) == "fresh"
        assert book.store.selected(f"illustration/{iid}").id == candidate
    added = set(now) - set(chosen)
    assert len(added) == 1
    assert illustration_status(book.store, added.pop()) == "missing"
    assert next(i for i in new.illustrations if i.id == "ill-1-1").description == "Scene b1"  # the old words


def test_replan_never_reuses_an_id_for_another_scene(book, llm):
    book.store.save_revision("story", story(5))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]])
    old = plan_of(book)
    before = picture_ids(old)
    for iid in before:
        choose(book, iid)
    used = set(before) | {p.id for page in old.pages for p in page.panels}

    replan(book, llm, [["b1", "b2"], ["b3"], ["b4"], ["b5"]])  # the first two scenes become one

    now = picture_ids(plan_of(book))
    for iid, beats in now.items():
        if iid in before:
            assert set(beats) & set(before[iid]), f"{iid} names a different scene now"
        else:
            assert iid not in used
    assert "ill-2-1" not in now  # b2's picture is gone, not handed to b3
    assert now["ill-3-1"] == ["b3"] and now["ill-1-1"] == ["b1", "b2"]
    assert illustration_status(book.store, "ill-3-1") == "fresh"
    assert illustration_status(book.store, "ill-1-1") == "stale"  # the scene grew: the picture is not what it shows
    # the old scenes' pictures are still on disk, under ids no scene uses
    assert book.store.candidates("illustration/ill-2-1")


def test_a_picture_that_was_dropped_does_not_come_back_as_another_scene(book, llm):
    book.store.save_revision("story", story(5))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]])
    for iid in picture_ids(plan_of(book)):
        choose(book, iid)
    replan(book, llm, [["b1", "b2"], ["b3"], ["b4"], ["b5"]])
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]])  # split again
    now = picture_ids(plan_of(book))
    assert now["ill-1-1"] == ["b1"] and now["ill-3-1"] == ["b3"]
    assert "ill-2-1" not in now  # b2's old picture went with the merge; its id is not given out again
    assert [i for i, beats in now.items() if beats == ["b2"]] and illustration_status(
        book.store, next(i for i, beats in now.items() if beats == ["b2"])) == "missing"


def test_the_pilot_keeps_its_ok_when_its_scenes_are_unchanged(book, llm):
    book.store.save_revision("story", story(4))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"]])
    ids = list(picture_ids(plan_of(book)))
    for iid in ids:
        choose(book, iid)
    book.store.state.pilot_ids = ids[:2]
    illustrations.mark_pilot_ok(book)
    assert illustrations.pilot_ok(book)

    book.store.save_revision("story", story(5))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]])

    assert book.store.state.pilot_ids == ids[:2]
    assert illustrations.pilot_ok(book)


def test_a_pilot_scene_that_is_gone_leaves_the_pilot_and_its_ok(book, llm):
    book.store.save_revision("story", story(5))
    replan(book, llm, [["b1"], ["b2"], ["b3"], ["b4"], ["b5"]])
    ids = list(picture_ids(plan_of(book)))
    for iid in ids:
        choose(book, iid)
    book.store.state.pilot_ids = ["ill-2-1", "ill-4-1"]
    illustrations.mark_pilot_ok(book)

    replan(book, llm, [["b1", "b2"], ["b3"], ["b4"], ["b5"]])

    assert book.store.state.pilot_ids == ["ill-4-1"]
    assert not illustrations.pilot_ok(book)


def test_a_wordless_page_keeps_its_picture_when_it_still_follows_the_same_beat(book, llm):
    book.store.save_revision("story", story(3))
    replan(book, llm, [["b1"], [], ["b2"], ["b3"]])
    old = plan_of(book)
    wordless = old.pages[1].panels[0].illustration_id
    choose(book, wordless)
    replan(book, llm, [["b1"], [], ["b2"], ["b3"]], describe="Again")
    assert plan_of(book).pages[1].panels[0].illustration_id == wordless
    assert illustration_status(book.store, wordless) == "fresh"

    replan(book, llm, [["b1"], ["b2"], [], ["b3"]])  # now the wordless page follows b2: another moment
    now = plan_of(book)
    assert now.pages[2].panels[0].beat_ids == []
    assert now.pages[2].panels[0].illustration_id != wordless
    assert illustration_status(book.store, now.pages[2].panels[0].illustration_id) == "missing"
