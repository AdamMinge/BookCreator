import io
import json
import re
import threading

import pytest
from PIL import Image
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    Character,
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
from bookcreator.core.staleness import illustration_fingerprint
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.testing.fakes import ScriptedLLM

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0
NEW_BOOK = {
    "title": "My Book",
    "format_id": "square-picture-book",
    "style_id": "anime-film",
    "content_pages": 3,
}
COMIC_BOOK = {**NEW_BOOK, "title": "My Comic", "format_id": "a4-comic", "content_pages": 2}


def cast_answer(user):
    """The answer to the last part of a story run, which reads who and what matters out of the
    story: nobody new here (`tests/test_story_cast.py` is about it). None for any other request."""
    if "List who and what the pictures of this story" in user:
        return json.dumps({"characters": [], "places": []})
    if "Describe these for the illustrator" in user:
        ids = re.findall(r"^- `([^`]+)`: ", user, re.M)
        return json.dumps({"cards": {i: {"looks": "A child with short hair"} for i in ids}})
    return None


class WriterLLM(ScriptedLLM):
    """`ScriptedLLM`, but the requests about who is in the story are answered without a script."""

    def complete(self, system, user):
        return cast_answer(user) or super().complete(system, user)


class GatedLLM(WriterLLM):
    """Answers like ScriptedLLM, but only after the test opens the gate."""

    def __init__(self, replies):
        super().__init__(replies)
        self.started = threading.Event()
        self.proceed = threading.Event()

    def complete(self, system, user):
        self.started.set()
        assert self.proceed.wait(WAIT), "the test never opened the gate"
        return super().complete(system, user)


@pytest.fixture
def llm():
    return WriterLLM([])


@pytest.fixture
def ctx(tmp_path, llm):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(tmp_path / "books"),
        cache_dir=str(tmp_path / "cache"),
        default_page_text="short",
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets"
    )
    ctx.text_factory = lambda spec: llm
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


def make_book(client, **body):
    response = client.post("/api/books", json={**NEW_BOOK, **body})
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    for name in ("Max", "Zo"):
        added = client.post(f"/api/books/{book_id}/characters", json={"name": name, "description": "x"})
        assert added.status_code == 200, added.text
    return book_id


@pytest.fixture
def book_id(client):
    return make_book(client)


def url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def store_of(ctx, book_id):
    return ctx.open_books[book_id].store


def wait(ctx, book_id):
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def draft(n=3, narration="Narration"):
    ids = [f"b{i + 1}" for i in range(n)]
    return StoryDraft(
        outline=Outline(
            title_suggestion="Suggested", beats=[OutlineBeat(id=i, summary=f"Summary {i}") for i in ids], continuity=[]
        ),
        beats=[
            Beat(
                id=i,
                narration=f"{narration} {i}",
                lines=[Line(speaker="max", text=f"Hi {i}")],
                action="a boy walks",
                location="the moon",
                cast=[{"character_id": "max", "outfit": "everyday"}],
            )
            for i in ids
        ],
    )


def text_of(story, beat_ids):
    """Panel text as the planner makes it: narrations joined by a space, lines in order."""
    used = [b for b in story.beats if b.id in beat_ids]
    return {"narration": " ".join(b.narration for b in used if b.narration), "lines": [l for b in used for l in b.lines]}


def picture_plan(beats_per_page=(["b1"], ["b2"], ["b3"]), story=None):
    story = story or draft(len({b for beats in beats_per_page for b in beats}))
    pages, illustrations = [], []
    for n, beats in enumerate(beats_per_page, 1):
        pages.append(
            Page(
                id=f"page-{n}",
                template="image_above_text",
                panels=[Panel(id=f"panel-{n}-1", beat_ids=beats, illustration_id=f"ill-{n}-1", **text_of(story, beats))],
            )
        )
        illustrations.append(
            Illustration(
                id=f"ill-{n}-1",
                description=f"Scene {n}",
                cast=[{"character_id": "max", "outfit": "everyday"}],
                aspect_ratio=1.613,
            )
        )
    illustrations.append(Illustration(id="cover", kind="cover", description="The cover", aspect_ratio=1.0))
    return PagePlan(pages=pages, illustrations=illustrations)


def seed(ctx, book_id, story=None, plan=None):
    store = store_of(ctx, book_id)
    if story is not False:
        store.save_revision("story", story or draft())
    if plan is not False:
        store.save_revision("plan", plan or picture_plan())
    return store


def set_pages(client, book_id, n):
    response = client.put(url(book_id, "settings"), json={"content_pages": n})
    assert response.status_code == 200, response.text


OUTLINE_REPLY = json.dumps(
    {
        "title_suggestion": "The Moon Rabbit",
        "beats": [{"id": f"b{i}", "summary": f"Summary b{i}"} for i in (1, 2, 3)],
        "continuity": ["It is always night"],
    }
)


# Enough words that a beat is not sent back for being short (a page of the test book asks for 44-67).
PAD = " " + " ".join(["word"] * 44)


def story_reply(narration="N", extra=None):
    beats = [
        {
            "id": f"b{i}",
            "narration": f"{narration}{i}{PAD}",
            "action": "a boy walks",
            "location": "moon",
            "cast": [{"character_id": "max"}],
        }
        for i in (1, 2, 3)
    ]
    return json.dumps({"beats": beats, **(extra or {})})


def plan_replies():
    """The answers to a page plan of the three-page book: its pages in one part, then the cover."""
    pages = [{"panels": [{"description": f"Scene {i}", "cast": []}]} for i in (1, 2, 3)]
    return [json.dumps({"pages": pages}), json.dumps({"cover": {"description": "The cover", "cast": []}})]


# ------------------------------------------------------------------ story inputs


def test_story_inputs_are_saved_in_the_book(client, ctx, book_id):
    body = {
        "premise": "A rabbit visits the moon",
        "tone": "gentle",
        "themes": ["friendship"],
        "must_include": ["a carrot"],
        "avoid": ["monsters"],
    }
    response = client.put(url(book_id, "story-inputs"), json=body)
    assert response.status_code == 200, response.text
    assert response.json()["spec"]["story"] == {**body, "genre": ""}  # the genre is set in the settings
    assert store_of(ctx, book_id).spec.story.premise == "A rabbit visits the moon"
    assert client.put(url(book_id, "story-inputs"), json={"premise": 3, "colour": "red"}).status_code == 422


# ----------------------------------------------------------- generation as jobs


def test_outline_and_story_are_jobs_that_land_as_new_revisions(client, ctx, llm, book_id):
    assert client.get(url(book_id, "story")).json()["draft"] is None
    assert client.post(url(book_id, "story/write")).status_code == 409  # no outline yet

    llm.replies += [OUTLINE_REPLY, story_reply()]
    started = client.post(url(book_id, "story/outline"))
    assert started.status_code == 200, started.text
    wait(ctx, book_id)
    jobs = client.get(url(book_id, "jobs")).json()
    run = next(r for r in jobs["runs"] if r["run_id"] == started.json()["run_id"])
    assert (run["target"], run["state"]) == ("story", "complete")  # the UI matches on target, not on the label
    outlined = client.get(url(book_id, "story")).json()
    assert [b["id"] for b in outlined["draft"]["outline"]["beats"]] == ["b1", "b2", "b3"]
    assert outlined["draft"]["beats"] == []

    client.post(url(book_id, "story/write"))
    wait(ctx, book_id)
    written = client.get(url(book_id, "story")).json()
    assert [b["narration"] for b in written["draft"]["beats"]] == [f"N{i}{PAD}" for i in (1, 2, 3)]
    assert len(written["revisions"]) == 2  # the outline-only draft is kept
    assert written["book"]["state"]["current"]["story"] == written["revision"]


def test_failed_generation_keeps_current_draft(client, ctx, llm, book_id):
    store = seed(ctx, book_id, plan=False)
    before = store.state.current["story"]
    revisions = len(store.list_revisions("story"))
    llm.replies += ["not json", "still not json", "nope"]
    started = client.post(url(book_id, "story/write")).json()
    wait(ctx, book_id)
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "failed" and "not usable" in run["error"]
    assert store.state.current["story"] == before
    assert len(store.list_revisions("story")) == revisions
    assert client.get(url(book_id, "story")).json()["draft"]["beats"][0]["narration"] == "Narration b1"


def test_a_cancelled_generation_keeps_the_current_plan(client, ctx, book_id):
    store = seed(ctx, book_id)
    before = store.state.current["plan"]
    gated = GatedLLM(plan_replies())
    ctx.text_factory = lambda spec: gated
    started = client.post(url(book_id, "plan/generate")).json()
    assert gated.started.wait(WAIT)
    assert client.post(url(book_id, "jobs/cancel"), json={"run_id": started["run_id"]}).status_code == 200
    gated.proceed.set()
    wait(ctx, book_id)
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert (run["state"], run["target"]) == ("cancelled", "plan")
    assert store.state.current["plan"] == before
    assert len(store.list_revisions("plan")) == 1


def test_generating_needs_the_step_before_it(client, ctx, llm, book_id):
    assert client.post(url(book_id, "plan/generate")).status_code == 409  # no story yet
    store_of(ctx, book_id).save_revision("story", draft().model_copy(update={"beats": []}))
    assert client.post(url(book_id, "plan/generate")).json()["code"] == "no_story"
    assert client.post(url(book_id, "story/approve")).status_code == 409  # nothing written to approve
    assert llm.calls == []


def test_a_plan_is_generated_with_its_cover(client, ctx, llm, book_id):
    seed(ctx, book_id, plan=False)
    llm.replies.extend(plan_replies())
    started = client.post(url(book_id, "plan/generate")).json()
    wait(ctx, book_id)
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert (run["target"], run["state"]) == ("plan", "complete")
    view = client.get(url(book_id, "plan")).json()
    assert [p["id"] for p in view["plan"]["pages"]] == ["page-1", "page-2", "page-3"]
    assert [i["kind"] for i in view["plan"]["illustrations"] if i["kind"] != "scene"] == ["cover"]
    assert view["problems"] == [] and view["story_beats"] == 3 and view["story_revision"]


def test_a_second_generation_of_the_same_kind_waits_for_the_first(client, ctx, book_id):
    seed(ctx, book_id, plan=False)
    gated = GatedLLM(plan_replies())
    ctx.text_factory = lambda spec: gated
    assert client.post(url(book_id, "plan/generate")).status_code == 200
    assert gated.started.wait(WAIT)
    again = client.post(url(book_id, "plan/generate"))
    assert again.status_code == 409 and again.json()["code"] == "job_running"
    gated.proceed.set()
    wait(ctx, book_id)


def test_editing_while_a_job_runs_is_refused(client, ctx, book_id):
    seed(ctx, book_id, plan=False)
    gated = GatedLLM([story_reply()])
    ctx.text_factory = lambda spec: gated
    client.post(url(book_id, "story/write"))
    assert gated.started.wait(WAIT)
    body = draft().model_dump(mode="json")
    refused = client.put(url(book_id, "story"), json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "job_running"
    gated.proceed.set()
    wait(ctx, book_id)
    assert client.put(url(book_id, "story"), json=body).status_code == 200


# ------------------------------------------------------ revisions and approvals


def test_regenerate_keeps_old_revision_restorable(client, ctx, llm, book_id):
    store = seed(ctx, book_id, plan=False)
    first = store.state.current["story"]
    llm.replies.append(story_reply(narration="Second draft "))
    client.post(url(book_id, "story/write"))
    wait(ctx, book_id)
    view = client.get(url(book_id, "story")).json()
    assert view["draft"]["beats"][0]["narration"] == f"Second draft 1{PAD}"
    assert [r["rev"] for r in view["revisions"]][-1] == first  # newest first; the old one is still listed
    assert [r["current"] for r in view["revisions"]] == [True, False]
    assert client.get(url(book_id, "story/revisions")).json()["revisions"] == view["revisions"]

    restored = client.post(url(book_id, "story/restore"), json={"rev": first})
    assert restored.status_code == 200, restored.text
    assert restored.json()["draft"]["beats"][0]["narration"] == "Narration b1"
    assert len(store.list_revisions("story")) == 2  # nothing was deleted, the newer one stays restorable
    again = client.post(url(book_id, "story/restore"), json={"rev": first})  # the current one: harmless
    assert again.status_code == 200 and len(store.list_revisions("story")) == 2
    assert client.post(url(book_id, "story/restore"), json={"rev": "r-nope"}).status_code == 400


def test_approval_cleared_by_edit_label(client, ctx, book_id):
    store = seed(ctx, book_id, plan=False)
    view = client.get(url(book_id, "story")).json()
    assert view["approval"]["status"] == "not_approved"
    approved = client.post(url(book_id, "story/approve")).json()
    assert approved["approval"] == {"status": "approved", "label": "Approved", "revision": approved["revision"]}
    assert store.state.step_approvals["story"] == approved["revision"]

    body = draft(narration="Edited").model_dump(mode="json")
    edited = client.put(url(book_id, "story"), json=body).json()
    assert edited["revision"] != approved["revision"]
    assert edited["approval"]["status"] == "changes_not_approved"
    assert edited["approval"]["label"] == "Changes not approved"
    assert store.state.step_approvals["story"] == approved["revision"]  # what was approved is remembered
    assert edited["book"]["state"]["step_approvals"]["story"] == approved["revision"]

    restored = client.post(url(book_id, "story/restore"), json={"rev": approved["revision"]}).json()
    assert restored["approval"]["status"] == "approved"  # the approved text is current again
    approved_flags = {r["rev"]: r["approved"] for r in restored["revisions"]}
    assert approved_flags[approved["revision"]] is True and list(approved_flags.values()).count(True) == 1


def test_a_character_called_story_does_not_touch_the_story_approval(client, ctx, book_id):
    store = seed(ctx, book_id, plan=False)
    for name in ("Story", "Plan"):
        added = client.post(url(book_id, "characters"), json={"name": name}).json()
        assert added["character_id"] == name.lower()
    png = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(png, "PNG")
    reference = store.add_reference_set("story", {"canonical": png.getvalue()}, "fp", {})  # approves character "story"
    assert store.state.approvals["story"] == reference.revision
    assert client.get(url(book_id, "story")).json()["approval"]["status"] == "not_approved"  # not the story's

    approved = client.post(url(book_id, "story/approve")).json()
    assert approved["approval"]["status"] == "approved"
    assert store.state.approvals["story"] == reference.revision  # the character's own approval is intact
    edited = client.put(url(book_id, "story"), json=draft(narration="Edited").model_dump(mode="json")).json()
    assert edited["approval"]["status"] == "changes_not_approved"
    assert store.state.approvals["story"] == reference.revision


def test_an_unchanged_edit_makes_no_new_revision_and_polish_text_survives(client, ctx, book_id):
    store = seed(ctx, book_id, plan=False)
    body = draft().model_dump(mode="json")
    assert client.put(url(book_id, "story"), json=body).json()["revision"] == store.state.current["story"]
    body["beats"][0]["narration"] = "Zażółć gęślą jaźń: Żółw łączy źdźbło"
    body["beats"][0]["lines"][0]["text"] = "Cześć, Ślimaku!"
    saved = client.put(url(book_id, "story"), json=body).json()
    assert saved["draft"]["beats"][0]["narration"] == "Zażółć gęślą jaźń: Żółw łączy źdźbło"
    assert len(store.list_revisions("story")) == 2
    on_disk = (store.root / "story" / f"{saved['revision']}.json").read_text(encoding="utf-8")
    assert "Zażółć gęślą jaźń" in on_disk
    assert client.put(url(book_id, "story"), json={"outline": 1}).status_code == 422
    assert len(store.list_revisions("story")) == 2


def test_missing_characters_are_suggested_not_invented(client, ctx, book_id):
    story = draft()
    story.beats[1].lines.append(Line(speaker="pip", text="Squeak"))  # nobody declared Pip
    store = seed(ctx, book_id, story=story, plan=False)
    view = client.get(url(book_id, "story")).json()
    assert view["missing_characters"] == ["pip"]
    assert [c.id for c in store.spec.characters] == ["max", "zo"]  # nothing was added behind the author's back
    added = client.post(url(book_id, "characters"), json={"name": "pip"})
    assert added.status_code == 200
    assert client.get(url(book_id, "story")).json()["missing_characters"] == []


def test_suggestions_disappear_once_the_character_exists(client, ctx, book_id):
    suggestion = Character(id="pip", name="Pip", kind="animal", description="a mouse")
    seed(ctx, book_id, story=draft().model_copy(update={"suggested_characters": [suggestion]}), plan=False)
    assert [c["id"] for c in client.get(url(book_id, "story")).json()["suggested_characters"]] == ["pip"]
    client.post(url(book_id, "characters"), json={"name": "Pip", "kind": "animal"})
    assert client.get(url(book_id, "story")).json()["suggested_characters"] == []


# ------------------------------------------------------------ images stay fresh


def test_narration_edit_does_not_stale_images(client, ctx, book_id, tmp_path):
    store = seed(ctx, book_id)
    from PIL import Image

    staged = tmp_path / "ill.png"
    Image.new("RGB", (8, 8), "red").save(staged)
    fp = illustration_fingerprint(store, "ill-1-1")
    candidate = store.add_candidate(Target(kind="illustration", id="ill-1-1"), staged, {"fingerprint": fp})
    store.select("illustration/ill-1-1", candidate.id)
    assert client.get(url(book_id)).json()["statuses"]["illustrations"]["ill-1-1"] == "fresh"

    body = draft(narration="A new narration for").model_dump(mode="json")
    body["beats"][0]["lines"][0]["text"] = "New dialogue"
    edited = client.put(url(book_id, "story"), json=body)
    assert edited.status_code == 200
    assert edited.json()["book"]["statuses"]["illustrations"]["ill-1-1"] == "fresh"

    plan = client.get(url(book_id, "plan")).json()["plan"]
    plan["illustrations"][0]["description"] = "A different scene"
    changed = client.put(url(book_id, "plan"), json=plan)
    assert changed.status_code == 200, changed.text
    assert changed.json()["book"]["statuses"]["illustrations"]["ill-1-1"] == "stale"  # a scene edit does


# ------------------------------------------------------------------ the page plan


def error_pages(response):
    return {e.get("page_id") for e in response.json()["detail"]}


def test_invalid_reorder_rolls_back(client, ctx, book_id):
    store = seed(ctx, book_id)
    before = store.state.current["plan"]
    moved = client.post(url(book_id, "plan/pages/move"), json={"page_id": "page-3", "to_index": 0})
    assert moved.status_code == 422
    [problem] = [e for e in moved.json()["detail"] if "out of order" in e["msg"]]
    assert problem["loc"] == ["body", "pages", "page-1"] and problem["page_id"] == "page-1"
    assert store.state.current["plan"] == before
    assert len(store.list_revisions("plan")) == 1
    assert client.get(url(book_id, "plan")).json()["revision"] == before
    assert client.post(url(book_id, "plan/pages/move"), json={"page_id": "nope", "to_index": 0}).status_code == 404
    assert client.post(url(book_id, "plan/pages/move"), json={"page_id": "page-1", "to_index": 9}).status_code == 422


def test_a_page_without_beats_can_be_moved(client, ctx, book_id):
    seed(ctx, book_id, story=draft(2), plan=picture_plan(beats_per_page=(["b1"], [], ["b2"])))
    moved = client.post(url(book_id, "plan/pages/move"), json={"page_id": "page-2", "to_index": 0})
    assert moved.status_code == 200, moved.text
    assert [p["id"] for p in moved.json()["plan"]["pages"]] == ["page-2", "page-1", "page-3"]
    assert moved.json()["approval"]["status"] == "not_approved"
    covers = [i["id"] for i in moved.json()["plan"]["illustrations"] if i["kind"] == "cover"]
    assert covers == ["cover"]  # covers are not pages: they cannot be moved among them


def test_plan_edit_validates_the_whole_plan(client, ctx, book_id):
    store = seed(ctx, book_id)
    before = store.state.current["plan"]
    plan = client.get(url(book_id, "plan")).json()["plan"]
    plan["pages"][1]["template"] = "comic_2"  # not a template of a picture book
    plan["illustrations"][2]["cast"] = [{"character_id": "ghost", "outfit": "everyday"}]
    bad = client.put(url(book_id, "plan"), json=plan)
    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert {"page-2", "page-3"} <= error_pages(bad)  # the page and the page whose picture is wrong
    assert any("ghost" in e["msg"] for e in detail)
    assert all(set(e) >= {"loc", "msg", "page_id"} for e in detail)
    assert store.state.current["plan"] == before and len(store.list_revisions("plan")) == 1

    plan = client.get(url(book_id, "plan")).json()["plan"]
    plan["illustrations"][0]["description"] = "Tě Žluťoučký kůň"
    plan["pages"][0]["panels"][0]["narration"] = "Pędzi żółw"
    ok = client.put(url(book_id, "plan"), json=plan)
    assert ok.status_code == 200
    assert ok.json()["plan"]["illustrations"][0]["description"] == "Tě Žluťoučký kůň"
    assert len(store.list_revisions("plan")) == 2
    same = client.put(url(book_id, "plan"), json=ok.json()["plan"])
    assert same.json()["revision"] == ok.json()["revision"] and len(store.list_revisions("plan")) == 2
    assert client.put(url(book_id, "plan"), json={"pages": "x"}).status_code == 422


def test_the_plan_can_be_edited_while_the_page_count_is_off_but_not_made_worse(client, ctx, book_id):
    store = seed(ctx, book_id)
    set_pages(client, book_id, 4)  # the plan has 3 pages now
    view = client.get(url(book_id, "plan")).json()
    assert [p["page_id"] for p in view["problems"]] == [None]
    assert "3 content pages but the book needs 4" in view["problems"][0]["message"]
    plan = view["plan"]
    plan["illustrations"][0]["description"] = "Still editable"
    assert client.put(url(book_id, "plan"), json=plan).status_code == 200
    plan["pages"].pop()  # two pages is further from four
    worse = client.put(url(book_id, "plan"), json=plan)
    assert worse.status_code == 422 and "2 content pages" in str(worse.json())
    assert len(store.list_revisions("plan")) == 2
    assert client.post(url(book_id, "plan/approve")).status_code == 422  # but it cannot be approved


def test_template_change_keeps_the_aspect_ratio_in_step(client, ctx, book_id):
    seed(ctx, book_id)
    changed = client.post(url(book_id, "plan/pages/page-1/template"), json={"template": "full_page_caption"})
    assert changed.status_code == 200, changed.text
    plan = changed.json()["plan"]
    assert plan["pages"][0]["template"] == "full_page_caption"
    assert plan["illustrations"][0]["aspect_ratio"] == 1.0  # a full square page
    bad = client.post(url(book_id, "plan/pages/page-2/template"), json={"template": "comic_2"})
    assert bad.status_code == 422 and error_pages(bad) == {"page-2"}
    assert client.post(url(book_id, "plan/pages/page-2/template"), json={"template": "nonsense"}).status_code == 422
    assert client.post(url(book_id, "plan/pages/nope/template"), json={"template": "spread"}).status_code == 404
    to_spread = client.post(url(book_id, "plan/pages/page-2/template"), json={"template": "spread"})
    assert to_spread.status_code == 422  # a spread counts as 2 pages: 4 instead of 3


def test_pages_split_and_merge_in_a_picture_book(client, ctx, book_id):
    store = seed(ctx, book_id)
    before = store.state.current["plan"]
    merge = {"page_id": "page-1", "with_page_id": "page-2"}
    refused = client.post(url(book_id, "plan/pages/merge"), json=merge)
    assert refused.status_code == 422 and "2 content pages but the book needs 3" in str(refused.json())
    assert store.state.current["plan"] == before

    set_pages(client, book_id, 2)
    merged = client.post(url(book_id, "plan/pages/merge"), json=merge)
    assert merged.status_code == 200, merged.text
    plan = merged.json()["plan"]
    assert [p["id"] for p in plan["pages"]] == ["page-1", "page-3"]
    panel = plan["pages"][0]["panels"][0]
    assert panel["beat_ids"] == ["b1", "b2"]
    assert panel["narration"] == "Narration b1 Narration b2"
    assert [line["text"] for line in panel["lines"]] == ["Hi b1", "Hi b2"]
    assert [i["id"] for i in plan["illustrations"] if i["kind"] == "scene"] == ["ill-1-1", "ill-3-1"]
    assert client.post(url(book_id, "plan/pages/merge"), json={"page_id": "page-3", "with_page_id": "page-1"}).status_code == 422
    assert client.post(url(book_id, "plan/pages/merge"), json={"page_id": "page-1", "with_page_id": "x"}).status_code == 404

    set_pages(client, book_id, 3)
    split = client.post(url(book_id, "plan/pages/page-1/split"), json={"at": 1})
    assert split.status_code == 200, split.text
    pages = split.json()["plan"]["pages"]
    assert [[p["beat_ids"] for p in page["panels"]] for page in pages] == [[["b1"]], [["b2"]], [["b3"]]]
    assert pages[1]["panels"][0]["narration"] == "Narration b2"
    illustrations = split.json()["plan"]["illustrations"]
    new = next(i for i in illustrations if i["id"] == pages[1]["panels"][0]["illustration_id"])
    assert new["description"] == "Scene 1"  # the second page starts from a copy of the first picture
    assert len({i["id"] for i in illustrations}) == len(illustrations)
    one_beat = client.post(url(book_id, "plan/pages/page-3/split"), json={})
    assert one_beat.status_code == 422 and error_pages(one_beat) == {"page-3"}


def test_comic_pages_split_and_merge_by_panel(client, ctx):
    book_id = make_book(client, **COMIC_BOOK)
    plan = PagePlan(
        pages=[
            Page(
                id="page-1",
                template="comic_2",
                panels=[
                    Panel(id=f"panel-1-{n}", beat_ids=[b], illustration_id=f"ill-1-{n}", lines=[Line(speaker="max", text="Hi")])
                    for n, b in ((1, "b1"), (2, "b2"))
                ],
            ),
            Page(id="page-2", template="comic_1", panels=[Panel(id="panel-2-1", beat_ids=["b3"], illustration_id="ill-2-1")]),
        ],
        illustrations=[
            Illustration(id=i, description=f"Scene {i}", aspect_ratio=1.0)
            for i in ("ill-1-1", "ill-1-2", "ill-2-1")
        ]
        + [Illustration(id="cover", kind="cover", description="cover", aspect_ratio=0.7)],
    )
    seed(ctx, book_id, story=draft(3), plan=plan)
    set_pages(client, book_id, 1)
    merged = client.post(url(book_id, "plan/pages/merge"), json={"page_id": "page-1", "with_page_id": "page-2"})
    assert merged.status_code == 200, merged.text
    [page] = merged.json()["plan"]["pages"]
    assert page["template"] == "comic_3" and [p["id"] for p in page["panels"]] == ["panel-1-1", "panel-1-2", "panel-2-1"]
    assert page["panels"][0]["bubbles"] == []  # the panels came over exactly as they were
    ratios = {i["id"]: i["aspect_ratio"] for i in merged.json()["plan"]["illustrations"]}
    assert ratios["ill-1-1"] > ratios["ill-1-2"] == ratios["ill-2-1"]  # one wide panel over two narrower

    set_pages(client, book_id, 2)
    split = client.post(url(book_id, "plan/pages/page-1/split"), json={"at": 1})
    assert split.status_code == 200, split.text
    assert [(p["template"], len(p["panels"])) for p in split.json()["plan"]["pages"]] == [("comic_1", 1), ("comic_2", 2)]
    assert client.post(url(book_id, "plan/pages/page-1/split"), json={"at": 5}).status_code == 422


def test_plan_revisions_are_restorable_and_approval_follows(client, ctx, book_id):
    store = seed(ctx, book_id)
    approved = client.post(url(book_id, "plan/approve")).json()
    assert approved["approval"]["status"] == "approved"
    assert store.state.step_approvals["plan"] == approved["revision"]
    plan = approved["plan"]
    plan["illustrations"][0]["description"] = "Another"
    edited = client.put(url(book_id, "plan"), json=plan).json()
    assert edited["approval"]["label"] == "Changes not approved"
    listed = client.get(url(book_id, "plan/revisions")).json()["revisions"]
    assert [r["current"] for r in listed] == [True, False] and listed[1]["approved"] is True
    restored = client.post(url(book_id, "plan/restore"), json={"rev": approved["revision"]}).json()
    assert restored["plan"]["illustrations"][0]["description"] == "Scene 1"
    assert restored["approval"]["status"] == "approved"
    assert len(store.list_revisions("plan")) == 2


def test_nothing_to_show_before_there_is_a_story_or_plan(client, book_id):
    story = client.get(url(book_id, "story")).json()
    assert (story["draft"], story["revision"], story["revisions"], story["approval"]["status"]) == (
        None, None, [], "not_approved"
    )
    plan = client.get(url(book_id, "plan")).json()
    assert (plan["plan"], plan["problems"], plan["story_beats"]) == (None, [], 0)
    assert client.post(url(book_id, "plan/approve")).status_code == 409
    assert client.put(url(book_id, "plan"), json={"pages": [], "illustrations": []}).status_code == 409
    assert client.get(url(book_id, "story/revisions")).json() == {"revisions": []}


MUTATING = [
    ("put", "story-inputs", {"json": {"premise": "x"}}),
    ("post", "story/outline", {}),
    ("post", "story/write", {}),
    ("put", "story", {"json": draft().model_dump(mode="json")}),
    ("post", "story/restore", {"json": {"rev": "r1"}}),
    ("post", "story/approve", {}),
    ("post", "plan/generate", {}),
    ("put", "plan", {"json": {"pages": [], "illustrations": []}}),
    ("post", "plan/restore", {"json": {"rev": "r1"}}),
    ("post", "plan/approve", {}),
    ("post", "plan/pages/move", {"json": {"page_id": "page-1", "to_index": 0}}),
    ("post", "plan/pages/page-1/template", {"json": {"template": "spread"}}),
    ("post", "plan/pages/page-1/split", {"json": {}}),
    ("post", "plan/pages/merge", {"json": {"page_id": "page-1", "with_page_id": "page-2"}}),
]


@pytest.mark.parametrize("method,tail,kwargs", MUTATING)
def test_a_read_only_book_refuses_every_changing_route(client, ctx, llm, book_id, method, tail, kwargs):
    seed(ctx, book_id)
    store_of(ctx, book_id).read_only = True  # as if another window held the book
    response = getattr(client, method)(url(book_id, tail), **kwargs)
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert llm.calls == []
    assert client.get(url(book_id, "story")).status_code == 200
    assert client.get(url(book_id, "plan")).status_code == 200


# --------------------------------------------- story text follows into the pages


def comic_plan():
    return PagePlan(
        pages=[
            Page(
                id="page-1",
                template="comic_1",
                panels=[
                    Panel(
                        id="panel-1-1",
                        beat_ids=["b1"],
                        illustration_id="ill-1-1",
                        narration="Narration b1",
                        lines=[Line(speaker="max", text="Hi b1")],
                        bubbles=[
                            {"id": "bubble-1", "line_index": 0, "x": 0.3, "y": 0.3, "w": 0.4, "h": 0.2, "tail_x": 0.5, "tail_y": 0.5}
                        ],
                    )
                ],
            )
        ],
        illustrations=[
            Illustration(
                id="ill-1-1",
                description="Scene",
                cast=[{"character_id": "max", "outfit": "everyday"}, {"character_id": "zo", "outfit": "everyday"}],
                aspect_ratio=0.707,
            ),
            Illustration(id="cover", kind="cover", description="cover", aspect_ratio=0.707),
        ],
    )


def panel_texts(client, book_id):
    pages = client.get(url(book_id, "plan")).json()["plan"]["pages"]
    return [(p["panels"][0]["narration"], [l["text"] for l in p["panels"][0]["lines"]]) for p in pages]


def test_a_story_edit_reaches_the_page_text_and_images_stay_fresh(client, ctx, book_id, tmp_path):
    store = seed(ctx, book_id)
    staged = tmp_path / "ill.png"
    Image.new("RGB", (8, 8), "red").save(staged)
    fp = illustration_fingerprint(store, "ill-1-1")
    candidate = store.add_candidate(Target(kind="illustration", id="ill-1-1"), staged, {"fingerprint": fp})
    store.select("illustration/ill-1-1", candidate.id)
    first_plan = store.state.current["plan"]
    story_before = draft()

    body = draft(narration="Zażółć gęślą jaźń").model_dump(mode="json")
    body["beats"][1]["lines"][0]["text"] = "Cześć, Ślimaku!"
    edited = client.put(url(book_id, "story"), json=body)
    assert edited.status_code == 200, edited.text
    assert panel_texts(client, book_id) == [
        ("Zażółć gęślą jaźń b1", ["Hi b1"]),
        ("Zażółć gęślą jaźń b2", ["Cześć, Ślimaku!"]),
        ("Zażółć gęślą jaźń b3", ["Hi b3"]),
    ]
    assert store.state.current["plan"] != first_plan and len(store.list_revisions("plan")) == 2
    assert edited.json()["book"]["statuses"]["illustrations"]["ill-1-1"] == "fresh"
    assert client.get(url(book_id, "plan")).json()["problems"] == []
    on_disk = (store.root / "plan" / f"{store.state.current['plan']}.json").read_text(encoding="utf-8")
    assert "Cześć, Ślimaku!" in on_disk

    again = client.put(url(book_id, "story"), json=body)  # nothing changed: no new plan revision
    assert again.status_code == 200 and len(store.list_revisions("plan")) == 2

    first = [r["rev"] for r in client.get(url(book_id, "story/revisions")).json()["revisions"]][-1]
    client.post(url(book_id, "story/restore"), json={"rev": first})  # going back goes back for the pages too
    assert panel_texts(client, book_id)[0] == ("Narration b1", ["Hi b1"])
    assert story_before.beats[0].narration == "Narration b1" and len(store.list_revisions("plan")) == 3


def test_a_written_story_reaches_the_page_text(client, ctx, llm, book_id):
    store = seed(ctx, book_id)
    llm.replies.append(story_reply(narration="Fresh "))
    client.post(url(book_id, "story/write"))
    wait(ctx, book_id)
    assert [text[0] for text in panel_texts(client, book_id)] == [f"Fresh {i}{PAD}" for i in (1, 2, 3)]
    assert [text[1] for text in panel_texts(client, book_id)] == [[]] * 3  # the old pages' lines went with the old story
    assert len(store.list_revisions("plan")) == 2


def test_a_plan_that_lands_after_a_story_edit_has_the_edited_text(client, ctx, book_id):
    store = seed(ctx, book_id, plan=False)
    gated = GatedLLM(plan_replies())
    ctx.text_factory = lambda spec: gated
    client.post(url(book_id, "plan/generate"))
    assert gated.started.wait(WAIT)
    body = draft(narration="Edited while planning").model_dump(mode="json")
    assert client.put(url(book_id, "story"), json=body).status_code == 200  # a plan run does not lock the story
    gated.proceed.set()
    wait(ctx, book_id)
    assert [text[0] for text in panel_texts(client, book_id)] == [
        "Edited while planning b1",
        "Edited while planning b2",
        "Edited while planning b3",
    ]
    assert len(store.list_revisions("plan")) == 1  # the text was right when it landed: one revision


def test_comic_bubbles_are_made_again_only_when_the_line_count_changes(client, ctx):
    book_id = make_book(client, **{**COMIC_BOOK, "content_pages": 1})
    store = seed(ctx, book_id, story=draft(1), plan=comic_plan())
    body = draft(1).model_dump(mode="json")
    body["beats"][0]["lines"][0]["text"] = "Changed words"
    client.put(url(book_id, "story"), json=body)
    [bubble] = client.get(url(book_id, "plan")).json()["plan"]["pages"][0]["panels"][0]["bubbles"]
    assert (bubble["x"], bubble["y"]) == (0.3, 0.3)  # same number of lines: where the author put it stays

    body["beats"][0]["lines"].append({"speaker": "zo", "text": "Me too"})
    client.put(url(book_id, "story"), json=body)
    view = client.get(url(book_id, "plan")).json()
    panel = view["plan"]["pages"][0]["panels"][0]
    assert [l["text"] for l in panel["lines"]] == ["Changed words", "Me too"]
    assert [b["line_index"] for b in panel["bubbles"]] == [0, 1]
    assert view["problems"] == []
    assert len(store.list_revisions("plan")) == 3


def test_pages_whose_beats_are_gone_are_left_alone_and_reported(client, ctx, book_id):
    store = seed(ctx, book_id)
    body = draft().model_dump(mode="json")
    body["beats"][2]["id"] = "b9"  # the story was rewritten: b3 no longer exists
    body["beats"][0]["narration"] = "Changed one"
    client.put(url(book_id, "story"), json=body)
    view = client.get(url(book_id, "plan")).json()
    texts = [p["panels"][0]["narration"] for p in view["plan"]["pages"]]
    assert texts == ["Changed one", "Narration b2", "Narration b3"]  # page 3 keeps what it had
    assert view["out_of_date_pages"] == ["page-3"]
    assert any("b3" in p["message"] for p in view["problems"])
    assert len(store.list_revisions("plan")) == 2


def test_nothing_is_out_of_date_when_the_story_matches(client, ctx, book_id):
    seed(ctx, book_id)
    assert client.get(url(book_id, "plan")).json()["out_of_date_pages"] == []


def test_an_old_plan_with_a_speaker_outside_the_picture_is_flagged_but_not_blocked(client, ctx, book_id):
    plan = picture_plan()
    plan.illustrations[1].cast = []  # max speaks on page 2, but the picture shows nobody
    store = seed(ctx, book_id, plan=plan)
    view = client.get(url(book_id, "plan")).json()
    assert view["problems"] == [
        {"page_id": "page-2", "message": "panel panel-2-1: max speaks but is not in the picture", "warning": True}
    ]
    edited = view["plan"]
    edited["illustrations"][0]["description"] = "Still editable"
    assert client.put(url(book_id, "plan"), json=edited).status_code == 200
    assert client.post(url(book_id, "plan/approve")).status_code == 200
    assert store.state.current["plan"] == client.get(url(book_id, "plan")).json()["revision"]
    assert client.get(url(book_id, "plan")).json()["approval"]["status"] == "approved"


class PartsLLM(ScriptedLLM):
    """Writes whatever part of the story it is asked for, and notes the story run's progress as
    the job list shows it at each request."""

    def __init__(self, ctx, book_id):
        super().__init__([])
        self.ctx, self.book_id, self.progress = ctx, book_id, []

    def complete(self, system, user):
        if answer := cast_answer(user):
            return answer
        self.calls.append((system, user))
        runs = self.ctx.open_books[self.book_id].queue.snapshot()["runs"]
        self.progress.append(next((r["progress"] for r in runs if r["target"] == "story" and r["state"] == "running"), None))
        wanted = json.loads(user.split("with exactly the beats ")[1].split(" in this order")[0])
        beats = [
            {"id": i, "narration": " ".join(["word"] * 20), "lines": [], "action": "a boy walks",
             "cast": [{"character_id": "max"}]}
            for i in wanted
        ]
        return json.dumps({"beats": beats})


def test_the_story_run_reports_the_part_it_is_writing(client, ctx, book_id):
    seed(ctx, book_id, story=draft(6), plan=False)  # six beats: a part of four, then a part of two
    parts = PartsLLM(ctx, book_id)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "story/write")).json()
    wait(ctx, book_id)
    assert parts.progress == [{"part": 1, "parts": 2}, {"part": 2, "parts": 2}]
    assert len(parts.calls) == 2
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "complete" and run["progress"] == {"part": 2, "parts": 2, "phase": "cast"}
    assert len(client.get(url(book_id, "story")).json()["draft"]["beats"]) == 6
    # an outline run does not report parts
    ctx.text_factory = lambda spec: ScriptedLLM([OUTLINE_REPLY])
    outlined = client.post(url(book_id, "story/outline")).json()
    wait(ctx, book_id)
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == outlined["run_id"])
    assert run["progress"] is None


class GatedPartsLLM(PartsLLM):
    """`PartsLLM` that waits for the test before it answers its first request."""

    def __init__(self, ctx, book_id):
        super().__init__(ctx, book_id)
        self.started, self.proceed = threading.Event(), threading.Event()

    def complete(self, system, user):
        if not self.calls:
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
        return super().complete(system, user)


@pytest.mark.parametrize("how", ["cancel", "quit"])
def test_a_story_run_stopped_during_a_part_asks_for_no_further_part(client, ctx, book_id, how):
    store = seed(ctx, book_id, story=draft(6), plan=False)  # two parts
    before = store.state.current["story"]
    parts = GatedPartsLLM(ctx, book_id)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "story/write")).json()
    assert parts.started.wait(WAIT)
    queue = ctx.open_books[book_id].queue
    if how == "cancel":
        assert client.post(url(book_id, "jobs/cancel"), json={"run_id": started["run_id"]}).status_code == 200
    else:
        queue.stop("finish", timeout=0)
    parts.proceed.set()
    assert queue.wait_stopped(WAIT)
    assert len(parts.calls) == 1  # part 1 was answered, and part 2 never asked for
    assert store.state.current["story"] == before  # nothing was saved
    [item] = queue.run_items(started["run_id"])
    assert item["state"] == ("cancelled" if how == "cancel" else "pending") and item["error"] is None


class LanguagePartsLLM(PartsLLM):
    """`PartsLLM` that also answers the language pass, with the text it is given ("word" made
    "słowo"); with `gated`, it waits for the test before it answers the pass's first request."""

    def __init__(self, ctx, book_id, gated=False, broken=False):
        super().__init__(ctx, book_id)
        self.gated, self.started, self.proceed = gated, threading.Event(), threading.Event()
        self.broken = broken  # answer the pass with no JSON

    def complete(self, system, user):
        if "Check the language" not in user:
            return super().complete(system, user)
        if self.broken:
            self.calls.append((system, user))
            return "no JSON here"
        if self.gated and not self.started.is_set():
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
        self.calls.append((system, user))
        runs = self.ctx.open_books[self.book_id].queue.snapshot()["runs"]
        self.progress.append(next((r["progress"] for r in runs if r["target"] == "story" and r["state"] == "running"), None))
        body = json.loads(user.split("The beats:\n")[1])
        for beat in body["beats"]:
            beat["narration"] = beat["narration"].replace("word", "słowo")
        return json.dumps(body, ensure_ascii=False)


def test_a_non_english_story_is_checked_for_language_after_it_is_written(client, ctx, book_id):
    client.put(url(book_id, "settings"), json={"language": "pl"}).raise_for_status()
    seed(ctx, book_id, story=draft(6), plan=False)  # written in parts of four and two, checked in the same
    parts = LanguagePartsLLM(ctx, book_id)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "story/write")).json()
    wait(ctx, book_id)
    assert parts.progress == [
        {"part": 1, "parts": 2}, {"part": 2, "parts": 2},
        {"part": 1, "parts": 2, "phase": "language"}, {"part": 2, "parts": 2, "phase": "language"},
    ]
    assert "Polish (pl)" in parts.calls[2][1]
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "complete" and run["progress"] == {"part": 2, "parts": 2, "phase": "cast"}
    story = client.get(url(book_id, "story")).json()["draft"]
    assert len(story["beats"]) == 6 and all(b["narration"] == " ".join(["słowo"] * 20) for b in story["beats"])
    assert story["unchecked_language_parts"] == 0


def test_a_story_saved_before_the_language_count_loads_with_none_unchecked():
    old = {"outline": {"title_suggestion": "", "beats": [], "continuity": []}, "beats": []}
    assert StoryDraft.model_validate(old).unchecked_language_parts == 0


def test_a_language_check_that_never_works_keeps_the_text_as_written_and_logs_it(client, ctx, book_id, caplog):
    import logging

    client.put(url(book_id, "settings"), json={"language": "pl"}).raise_for_status()
    seed(ctx, book_id, story=draft(6), plan=False)
    parts = LanguagePartsLLM(ctx, book_id, broken=True)
    ctx.text_factory = lambda spec: parts
    with caplog.at_level(logging.WARNING, logger="bookcreator.story.planner"):
        started = client.post(url(book_id, "story/write")).json()
        wait(ctx, book_id)
    assert len(parts.calls) == 2 + 2 * 3  # two parts written, then each language part tried three times
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "complete"
    story = client.get(url(book_id, "story")).json()["draft"]
    assert all(b["narration"] == " ".join(["word"] * 20) for b in story["beats"])
    assert caplog.text.count("kept as written") == 2
    assert story["unchecked_language_parts"] == 2  # kept with the draft, for the Story step to say so


def test_an_english_story_skips_the_language_check(client, ctx, book_id):
    seed(ctx, book_id, story=draft(6), plan=False)
    parts = LanguagePartsLLM(ctx, book_id)
    ctx.text_factory = lambda spec: parts
    client.post(url(book_id, "story/write")).raise_for_status()
    wait(ctx, book_id)
    assert len(parts.calls) == 2 and all("Check the language" not in user for _system, user in parts.calls)
    assert client.get(url(book_id, "story")).json()["draft"]["beats"][0]["narration"] == " ".join(["word"] * 20)


@pytest.mark.parametrize("how", ["cancel", "quit"])
def test_a_story_run_stopped_during_the_language_check_asks_for_no_further_part(client, ctx, book_id, how):
    client.put(url(book_id, "settings"), json={"language": "pl"}).raise_for_status()
    store = seed(ctx, book_id, story=draft(6), plan=False)
    before = store.state.current["story"]
    parts = LanguagePartsLLM(ctx, book_id, gated=True)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "story/write")).json()
    assert parts.started.wait(WAIT)
    queue = ctx.open_books[book_id].queue
    if how == "cancel":
        assert client.post(url(book_id, "jobs/cancel"), json={"run_id": started["run_id"]}).status_code == 200
    else:
        queue.stop("finish", timeout=0)
    parts.proceed.set()
    assert queue.wait_stopped(WAIT)
    assert len(parts.calls) == 3  # two parts written, the first language part answered, the second never asked
    assert store.state.current["story"] == before  # nothing was saved
    [item] = queue.run_items(started["run_id"])
    assert item["state"] == ("cancelled" if how == "cancel" else "pending") and item["error"] is None


class PlanPartsLLM(ScriptedLLM):
    """Answers every part of a page plan as the fake providers do, and notes the plan run's
    progress as the job list shows it at each request; with `gated`, it waits for the test before
    it answers the first."""

    def __init__(self, ctx, book_id, gated=False):
        from bookcreator.testing.fake_providers import FakeStoryLLM

        super().__init__([])
        self.ctx, self.book_id, self.progress, self.fake = ctx, book_id, [], FakeStoryLLM()
        self.gated, self.started, self.proceed = gated, threading.Event(), threading.Event()

    def complete(self, system, user):
        if self.gated and not self.calls:
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
        self.calls.append((system, user))
        runs = self.ctx.open_books[self.book_id].queue.snapshot()["runs"]
        self.progress.append(next((r["progress"] for r in runs if r["target"] == "plan" and r["state"] == "running"), None))
        return self.fake.complete(system, user)


def test_the_plan_run_reports_its_parts_and_the_covers(client, ctx, book_id):
    set_pages(client, book_id, 6)
    seed(ctx, book_id, story=draft(6), plan=False)  # a part of four pages, a part of two, the covers
    parts = PlanPartsLLM(ctx, book_id)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "plan/generate")).json()
    wait(ctx, book_id)
    assert parts.progress == [{"part": 1, "parts": 3}, {"part": 2, "parts": 3}, {"part": 3, "parts": 3}]
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "complete"
    view = client.get(url(book_id, "plan")).json()
    assert len(view["plan"]["pages"]) == 6 and view["problems"] == []


@pytest.mark.parametrize("how", ["cancel", "quit"])
def test_a_plan_run_stopped_during_a_part_asks_for_no_further_part(client, ctx, book_id, how):
    set_pages(client, book_id, 6)
    store = seed(ctx, book_id, story=draft(6), plan=False)
    parts = PlanPartsLLM(ctx, book_id, gated=True)
    ctx.text_factory = lambda spec: parts
    started = client.post(url(book_id, "plan/generate")).json()
    assert parts.started.wait(WAIT)
    queue = ctx.open_books[book_id].queue
    if how == "cancel":
        assert client.post(url(book_id, "jobs/cancel"), json={"run_id": started["run_id"]}).status_code == 200
    else:
        queue.stop("finish", timeout=0)
    parts.proceed.set()
    assert queue.wait_stopped(WAIT)
    assert len(parts.calls) == 1  # part 1 was answered, and part 2 never asked for
    assert store.state.current.get("plan") is None  # nothing was saved
    [item] = queue.run_items(started["run_id"])
    assert item["state"] == ("cancelled" if how == "cancel" else "pending") and item["error"] is None


def test_raising_the_page_count_past_the_beats_plans_wordless_pages_that_sync_and_render(client, ctx, book_id):
    from bookcreator.render.checks import check_book
    from bookcreator.render.html import render_html

    set_pages(client, book_id, 5)
    store = seed(ctx, book_id, story=draft(3), plan=False)  # three beats for five pages
    ctx.text_factory = lambda spec: PlanPartsLLM(ctx, book_id)
    started = client.post(url(book_id, "plan/generate")).json()
    wait(ctx, book_id)
    run = next(r for r in client.get(url(book_id, "jobs")).json()["runs"] if r["run_id"] == started["run_id"])
    assert run["state"] == "complete", run["error"]
    view = client.get(url(book_id, "plan")).json()
    assert view["problems"] == [] and view["out_of_date_pages"] == []
    beats = [p["panels"][0]["beat_ids"] for p in view["plan"]["pages"]]
    assert beats == [["b1"], [], ["b2"], [], ["b3"]]  # the wordless pages between the beats
    assert [text for text, _lines in panel_texts(client, book_id)] == ["Narration b1", "", "Narration b2", "", "Narration b3"]
    # a story edit reaches the beats' pages, and the wordless pages stay without words
    body = draft(3, narration="Edited").model_dump(mode="json")
    assert client.put(url(book_id, "story"), json=body).status_code == 200
    assert panel_texts(client, book_id) == [("Edited b1", ["Hi b1"]), ("", []), ("Edited b2", ["Hi b2"]), ("", []),
                                            ("Edited b3", ["Hi b3"])]
    assert client.get(url(book_id, "plan")).json()["problems"] == []
    # it renders, and the empty text slots are no problem
    html = render_html(store, "print", draft=True)  # a draft: no pictures are made yet
    assert html.count("Edited b") == 3
    issues = check_book(store, draft=True)
    assert {i["code"] for i in issues} == {"missing_image"}, issues  # only the pictures not made yet


# ----------------------------------------------------------- the local story model


class ReleasingLLM(ScriptedLLM):
    """A story model that records when it is let go (as the local backend unloads it)."""

    def __init__(self, replies):
        super().__init__(replies)
        self.released = 0

    def release(self):
        self.released += 1


def test_every_story_run_lets_the_story_model_go_when_it_ends(client, ctx, book_id):
    seed(ctx, book_id, plan=False)
    made: list[ReleasingLLM] = []

    def factory(spec):
        made.append(ReleasingLLM([OUTLINE_REPLY]))
        return made[-1]

    ctx.text_factory = factory
    client.post(url(book_id, "story/outline"))
    wait(ctx, book_id)
    assert len(made) == 1 and made[0].released == 1 and len(made[0].calls) == 1
    failing = ReleasingLLM([])  # every request fails: it is let go all the same
    ctx.text_factory = lambda spec: failing
    client.post(url(book_id, "story/outline"))
    wait(ctx, book_id)
    assert failing.released == 1


def test_every_book_runs_its_story_on_the_graphics_card(client, ctx, book_id):
    from bookcreator.jobs.queue import JobQueue

    seen: list[bool] = []
    real = JobQueue.submit_text

    async def spy(self, label, work):
        seen.append(work.local_gpu)
        return await real(self, label, work)

    ctx.text_factory = lambda spec: ScriptedLLM([OUTLINE_REPLY, OUTLINE_REPLY])
    try:
        JobQueue.submit_text = spy
        client.post(url(book_id, "story/outline"))  # its prefs named "anthropic": it is local
        wait(ctx, book_id)
    finally:
        JobQueue.submit_text = real
    assert seen == [True]


def test_the_story_view_says_when_the_story_model_is_missing(client, ctx, book_id):
    from bookcreator.testing.fake_providers import FakeLocalEngine

    ctx.engine = FakeLocalEngine()  # not installed
    assert client.get(url(book_id, "story")).json()["story_model_missing"] is True
    ctx.engine.install()  # the engine, and with it (in the fake) its models
    assert client.get(url(book_id, "story")).json()["story_model_missing"] is False
    ctx.engine.models.remove("qwen3.5:9b")
    assert client.get(url(book_id, "story")).json()["story_model_missing"] is True
    ctx.local_text_needs_engine = False  # the e2e server's fake writer
    assert client.get(url(book_id, "story")).json()["story_model_missing"] is False


@pytest.mark.parametrize("path", ["plan", "story-model"])
def test_the_pages_and_the_characters_say_when_the_story_model_is_missing(client, ctx, book_id, path):
    from bookcreator.testing.fake_providers import FakeLocalEngine

    ctx.engine = FakeLocalEngine()  # not installed
    assert client.get(url(book_id, path)).json()["story_model_missing"] is True
    ctx.engine.install()
    assert client.get(url(book_id, path)).json()["story_model_missing"] is False
    ctx.engine.models.remove("qwen3.5:9b")
    assert client.get(url(book_id, path)).json()["story_model_missing"] is True


def test_the_apps_own_text_factory_builds_the_local_backend_from_the_preferences(tmp_path):
    from bookcreator.settings.prefs import new_book_spec
    from bookcreator.testing.fake_providers import FakeLocalEngine
    from bookcreator.text.base import TextError
    from bookcreator.text.local import LocalTextBackend

    config = tmp_path / "config"
    ctx = AppContext(
        config_dir=config, prefs=Preferences(cache_dir=str(tmp_path / "cache")),
        library=Library(config), presets_dir=config / "presets",
    )  # fmt: skip
    try:
        spec = new_book_spec(ctx.prefs, "T", "square-picture-book", "anime-film", ctx.presets_dir)
        assert spec.generation.text_provider == "local"
        with pytest.raises(TextError, match="Install the local AI engine"):
            ctx.text_factory(spec)
        ctx.engine = FakeLocalEngine(installed=True)
        backend = ctx.text_factory(spec)
        assert isinstance(backend, LocalTextBackend) and backend.model.id == ctx.prefs.story_model
    finally:
        ctx.shutdown()
