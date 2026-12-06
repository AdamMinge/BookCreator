"""The Layout step's routes: crop and text edits, template changes, and the test-mode providers."""

import io
import logging
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator import context as context_module
from bookcreator.api.server import create_app
from bookcreator.context import AppContext, default_context
from bookcreator.core.models import (
    Beat,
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
from bookcreator.render.export import export_fingerprint
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.testing.fakes import ScriptedLLM

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0
POLISH = "Zażółć gęślą jaźń"


class GatedLLM(ScriptedLLM):
    def __init__(self, replies):
        super().__init__(replies)
        self.started = threading.Event()
        self.proceed = threading.Event()

    def complete(self, system, user):
        self.started.set()
        assert self.proceed.wait(WAIT), "the test never opened the gate"
        return super().complete(system, user)


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic", books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, secrets=None, library=Library(config), presets_dir=config / "presets"
    )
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


def story_draft():
    ids = ["b1", "b2", "b3"]
    return StoryDraft(
        outline=Outline(title_suggestion="T", beats=[OutlineBeat(id=i, summary=i) for i in ids], continuity=[]),
        beats=[
            Beat(
                id=i,
                narration=f"Narration {i}",
                lines=[Line(speaker="max", text=f"Hi {i}")],
                action="a boy walks",
                location="moon",
                cast=[{"character_id": "max", "outfit": "everyday"}],
            )
            for i in ids
        ],
    )


def png(color) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 400), color).save(out, "PNG")
    return out.getvalue()


def pick(store, illustration_id, color="red"):
    staged = store.root / f"staged-{illustration_id}.png"
    staged.write_bytes(png(color))
    target = Target(kind="illustration", id=illustration_id)
    candidate = store.add_candidate(target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)})
    staged.unlink()
    store.select(target.key, candidate.id)


@pytest.fixture
def book_id(client, ctx):
    response = client.post(
        "/api/books",
        json={"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film", "content_pages": 3},
    )
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    for name in ("Max", "Zo"):
        assert client.post(f"/api/books/{book_id}/characters", json={"name": name, "description": "x"}).status_code == 200
    store = ctx.open_books[book_id].store
    story = story_draft()
    store.save_revision("story", story)
    pages, illustrations = [], []
    for n in (1, 2, 3):
        beat = story.beats[n - 1]
        pages.append(
            Page(
                id=f"page-{n}",
                template="image_above_text",
                panels=[
                    Panel(
                        id=f"panel-{n}-1",
                        beat_ids=[beat.id],
                        illustration_id=f"ill-{n}-1",
                        narration=beat.narration,
                        lines=beat.lines,
                    )
                ],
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
    store.save_revision("plan", PagePlan(pages=pages, illustrations=illustrations))
    for ill in illustrations:
        pick(store, ill.id)
    return book_id


def url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def store_of(ctx, book_id):
    return ctx.open_books[book_id].store


def statuses(client, book_id):
    return client.get(url(book_id)).json()["statuses"]["illustrations"]


# ------------------------------------------------------------------------- crop and bubbles


def test_crop_edit_persists_and_keeps_image_fresh(client, ctx, book_id):
    store = store_of(ctx, book_id)
    before_rev = store.state.current["plan"]
    before_fp = client.get(url(book_id, "checks")).json()["export_fingerprint"]
    assert set(statuses(client, book_id).values()) == {"fresh"}

    crop = {"focus_x": 0.25, "focus_y": 0.75, "zoom": 2}
    response = client.put(url(book_id, "layout/panels/panel-1-1"), json={"crop": crop})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["problems"] == [] and body["revision"] != before_rev
    assert body["plan"]["pages"][0]["panels"][0]["crop"] == crop
    assert client.get(url(book_id, "plan")).json()["plan"]["pages"][0]["panels"][0]["crop"] == crop
    assert store.load_revision("plan").pages[0].panels[0].crop.zoom == 2

    # the picture is still the one that was made for this scene...
    assert set(statuses(client, book_id).values()) == {"fresh"}
    assert body["book"]["statuses"]["illustrations"]["ill-1-1"] == "fresh"
    # ...but an export made before is no longer up to date
    assert client.get(url(book_id, "checks")).json()["export_fingerprint"] != before_fp
    assert client.get(url(book_id, "checks")).json()["export_fingerprint"] == export_fingerprint(store)


def test_every_change_answers_with_the_whole_view(client, book_id):
    """The screen replaces its labels and numbers with the answer, so each one must be complete."""
    fields = set(client.get(url(book_id, "layout")).json())
    assert {"plan", "problems", "pages", "beats", "pictures", "story_approval", "book"} <= fields
    answers = [
        client.put(url(book_id, "layout/panels/panel-1-1"), json={"crop": {"focus_x": 0.1, "focus_y": 0.2, "zoom": 2}}),
        client.put(url(book_id, "layout/panels/panel-1-1/text"), json={"beats": [{"id": "b1", "narration": "x", "lines": []}]}),
        client.put(url(book_id, "layout/pages/page-1/template"), json={"template": "full_page_caption"}),
        client.put(url(book_id, "layout/pages/page-1/template"), json={"template": "image_above_text", "dry_run": True}),
    ]
    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert fields <= set(answer.json())
        assert [p["page_id"] for p in answer.json()["pages"] if p["kind"] == "content"] == ["page-1", "page-2", "page-3"]


def test_an_unchanged_crop_makes_no_new_revision(client, ctx, book_id):
    store = store_of(ctx, book_id)
    same = {"crop": {"focus_x": 0.5, "focus_y": 0.5, "zoom": 1}}
    before = store.state.current["plan"]
    assert client.put(url(book_id, "layout/panels/panel-1-1"), json=same).status_code == 200
    assert store.state.current["plan"] == before


def test_crop_values_are_bounded_and_text_is_not_accepted_here(client, ctx, book_id):
    path = url(book_id, "layout/panels/panel-1-1")
    assert client.put(path, json={"crop": {"focus_x": 1.5, "focus_y": 0.5, "zoom": 1}}).status_code == 422
    assert client.put(path, json={"crop": {"focus_x": 0.5, "focus_y": 0.5, "zoom": 9}}).status_code == 422
    refused = client.put(path, json={"narration": "Sneaky"})
    assert refused.status_code == 422
    assert client.put(path, json={"lines": []}).status_code == 422
    assert client.put(path, json={}).status_code == 422  # nothing to change
    assert client.put(url(book_id, "layout/panels/nope"), json={"crop": {"zoom": 2}}).status_code == 404
    plan = store_of(ctx, book_id).load_revision("plan")
    assert plan.pages[0].panels[0].narration == "Narration b1"


def test_bubbles_are_saved_through_the_plan_and_never_stale_images(client, ctx, book_id):
    bubble = {"id": "bubble-1", "line_index": 0, "x": 0.1, "y": 0.1, "w": 0.4, "h": 0.2, "tail_x": 0.5, "tail_y": 0.5}
    response = client.put(url(book_id, "layout/panels/panel-1-1"), json={"bubbles": [bubble]})
    assert response.status_code == 200, response.text
    assert response.json()["plan"]["pages"][0]["panels"][0]["bubbles"][0]["x"] == 0.1
    assert set(statuses(client, book_id).values()) == {"fresh"}


# ------------------------------------------------------------------------- template


def test_template_change_with_new_aspect_stales_and_warns(client, ctx, book_id):
    store = store_of(ctx, book_id)
    path = url(book_id, "layout/pages/page-1/template")

    asked = client.put(path, json={"template": "full_page_caption", "dry_run": True})
    assert asked.status_code == 200, asked.text
    assert asked.json()["stales"] == ["ill-1-1"] and asked.json()["dry_run"] is True
    assert store.load_revision("plan").pages[0].template == "image_above_text"  # nothing happened
    assert set(statuses(client, book_id).values()) == {"fresh"}

    response = client.put(path, json={"template": "full_page_caption"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stales"] == ["ill-1-1"] and body["dry_run"] is False
    assert body["plan"]["pages"][0]["template"] == "full_page_caption"
    assert body["plan"]["illustrations"][0]["aspect_ratio"] == 1.0
    assert statuses(client, book_id) == {"ill-1-1": "stale", "ill-2-1": "fresh", "ill-3-1": "fresh", "cover": "fresh"}
    assert body["book"]["statuses"]["illustrations"]["ill-1-1"] == "stale"

    # going back makes the shape the picture was made for again: it is fresh again
    back = client.put(path, json={"template": "image_above_text"})
    assert back.status_code == 200 and back.json()["stales"] == []
    assert set(statuses(client, book_id).values()) == {"fresh"}


def test_the_warning_skips_a_page_with_no_chosen_picture_and_one_that_keeps_its_shape(client, ctx, book_id):
    store = store_of(ctx, book_id)
    del store.state.selections["illustration/ill-2-1"]  # nothing there to go out of date
    store.save_state()
    path = url(book_id, "layout/pages/page-2/template")
    assert client.put(path, json={"template": "image_beside_text", "dry_run": True}).json()["stales"] == []
    assert client.put(url(book_id, "layout/pages/page-3/template"), json={"template": "image_above_text", "dry_run": True}).json()["stales"] == []
    assert client.put(url(book_id, "layout/pages/page-3/template"), json={"template": "image_beside_text", "dry_run": True}).json()["stales"] == ["ill-3-1"]


def test_the_warning_matches_what_happens_to_an_accepted_picture(client, ctx, book_id):
    from bookcreator.core.staleness import accept_stale

    store = store_of(ctx, book_id)
    plan = client.get(url(book_id, "plan")).json()["plan"]
    plan["illustrations"][0]["description"] = "A different scene"
    assert client.put(url(book_id, "plan"), json=plan).status_code == 200
    assert statuses(client, book_id)["ill-1-1"] == "stale"
    accept_stale(store, "illustration/ill-1-1")
    assert statuses(client, book_id)["ill-1-1"] == "accepted"
    path = url(book_id, "layout/pages/page-1/template")
    assert client.put(path, json={"template": "full_page_caption", "dry_run": True}).json()["stales"] == ["ill-1-1"]
    assert client.put(path, json={"template": "full_page_caption"}).json()["stales"] == ["ill-1-1"]
    assert statuses(client, book_id)["ill-1-1"] == "stale"  # the acceptance was for the old shape


def test_a_refused_template_leaves_everything_as_it_was(client, ctx, book_id):
    store = store_of(ctx, book_id)
    rev = store.state.current["plan"]
    for dry in (True, False):
        refused = client.put(url(book_id, "layout/pages/page-1/template"), json={"template": "comic_2", "dry_run": dry})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["page_id"] == "page-1"
    assert store.state.current["plan"] == rev
    assert set(statuses(client, book_id).values()) == {"fresh"}
    assert client.put(url(book_id, "layout/pages/nope/template"), json={"template": "spread"}).status_code == 404
    assert client.put(url(book_id, "layout/pages/page-1/template"), json={"template": "not a template!"}).status_code == 422


# ------------------------------------------------------------------------- text


def test_a_text_edit_lands_in_the_story_and_the_page_and_the_picture_stays_fresh(client, ctx, book_id):
    store = store_of(ctx, book_id)
    assert client.post(url(book_id, "story/approve")).status_code == 200
    story_rev, plan_rev = store.state.current["story"], store.state.current["plan"]

    body = {"beats": [{"id": "b1", "narration": f"{POLISH} wróciła do domu.", "lines": [{"speaker": "zo", "text": "Cześć!"}]}]}
    response = client.put(url(book_id, "layout/panels/panel-1-1/text"), json=body)
    assert response.status_code == 200, response.text
    answer = response.json()

    story = store.load_revision("story")
    assert story.beats[0].narration == f"{POLISH} wróciła do domu."
    assert [(l.speaker, l.text) for l in story.beats[0].lines] == [("zo", "Cześć!")]
    assert story.beats[0].action == "a boy walks" and story.beats[1].narration == "Narration b2"
    panel = store.load_revision("plan").pages[0].panels[0]
    assert panel.narration == f"{POLISH} wróciła do domu." and panel.lines[0].text == "Cześć!"
    assert answer["plan"]["pages"][0]["panels"][0]["narration"] == panel.narration
    assert store.state.current["story"] != story_rev and store.state.current["plan"] != plan_rev
    assert answer["story_approval"]["status"] == "changes_not_approved"
    assert client.get(url(book_id, "story")).json()["approval"]["status"] == "changes_not_approved"
    assert set(statuses(client, book_id).values()) == {"fresh"}

    # a later story save does not undo it: the beats are the one source of the page text
    saved = client.put(url(book_id, "story"), json=client.get(url(book_id, "story")).json()["draft"])
    assert saved.status_code == 200
    assert store.load_revision("plan").pages[0].panels[0].narration == f"{POLISH} wróciła do domu."


def test_a_panel_with_several_beats_edits_each_beat(client, ctx, book_id):
    store = store_of(ctx, book_id)
    plan = store.load_revision("plan")
    plan.pages[0].panels[0].beat_ids = ["b1", "b2"]
    store.save_revision("plan", plan)
    from bookcreator.services import plan as plan_service

    plan_service.sync_text(ctx.open_books[book_id])
    view = client.get(url(book_id, "layout")).json()
    assert [b["id"] for b in view["beats"]["panel-1-1"]] == ["b1", "b2"]
    assert view["plan"]["pages"][0]["panels"][0]["narration"] == "Narration b1 Narration b2"

    body = {"beats": [{"id": "b2", "narration": "Second.", "lines": []}]}
    assert client.put(url(book_id, "layout/panels/panel-1-1/text"), json=body).status_code == 200
    panel = store.load_revision("plan").pages[0].panels[0]
    assert panel.narration == "Narration b1 Second." and [l.text for l in panel.lines] == ["Hi b1"]


def test_text_for_a_beat_the_panel_does_not_show_is_refused(client, ctx, book_id):
    store = store_of(ctx, book_id)
    rev = store.state.current["story"]
    path = url(book_id, "layout/panels/panel-1-1/text")
    other = client.put(path, json={"beats": [{"id": "b2", "narration": "No", "lines": []}]})
    assert other.status_code == 422
    assert client.put(path, json={"beats": [{"id": "zzz", "narration": "No", "lines": []}]}).status_code == 422
    assert client.put(path, json={"beats": []}).status_code == 422
    ghost = {"id": "b1", "narration": "A", "lines": [{"speaker": "ghost", "text": "Boo"}]}
    assert client.put(path, json={"beats": [ghost]}).status_code == 422
    twice = [{"id": "b1", "narration": "A", "lines": []}] * 2
    assert client.put(path, json={"beats": twice}).status_code == 422
    assert client.put(path, json={"beats": [{"id": "b1", "narration": "x", "lines": [], "action": "hack"}]}).status_code == 422
    assert client.put(url(book_id, "layout/panels/nope/text"), json={"beats": [{"id": "b1", "narration": "x", "lines": []}]}).status_code == 404
    assert store.state.current["story"] == rev


def test_a_text_edit_while_a_story_job_runs_is_refused(client, ctx, book_id):
    gated = GatedLLM(["{}"])
    ctx.text_factory = lambda spec, secrets: gated
    assert client.post(url(book_id, "story/outline")).status_code == 200
    assert gated.started.wait(WAIT)
    body = {"beats": [{"id": "b1", "narration": "Late", "lines": []}]}
    refused = client.put(url(book_id, "layout/panels/panel-1-1/text"), json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "job_running"
    assert store_of(ctx, book_id).load_revision("story").beats[0].narration == "Narration b1"
    gated.proceed.set()
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def test_an_unchanged_text_makes_no_revision(client, ctx, book_id):
    store = store_of(ctx, book_id)
    before = dict(store.state.current)
    body = {"beats": [{"id": "b1", "narration": "Narration b1", "lines": [{"speaker": "max", "text": "Hi b1"}]}]}
    assert client.put(url(book_id, "layout/panels/panel-1-1/text"), json=body).status_code == 200
    assert store.state.current == before


# ------------------------------------------------------------------------- the view and read-only


def test_the_layout_view_has_pages_beats_and_both_approvals(client, book_id):
    view = client.get(url(book_id, "layout")).json()
    assert [p["page_id"] for p in view["pages"] if p["kind"] == "content"] == ["page-1", "page-2", "page-3"]
    assert view["beats"]["panel-2-1"][0]["narration"] == "Narration b2"
    assert view["story_approval"]["status"] == "not_approved" and view["problems"] == []
    picture = view["pictures"]["ill-1-1"]
    assert picture["status"] == "fresh" and picture["path"].startswith("images/")


def test_the_layout_view_before_there_is_a_plan(client):
    made = client.post(
        "/api/books",
        json={"title": "Empty", "format_id": "square-picture-book", "style_id": "anime-film", "content_pages": 3},
    )
    view = client.get(url(made.json()["book_id"], "layout")).json()
    assert view["plan"] is None and view["pages"] == [] and view["beats"] == {} and view["pictures"] == {}


@pytest.mark.parametrize(
    "tail,body",
    [
        ("layout/panels/panel-1-1", {"crop": {"zoom": 2}}),
        ("layout/panels/panel-1-1/text", {"beats": [{"id": "b1", "narration": "x", "lines": []}]}),
        ("layout/pages/page-1/template", {"template": "full_page_caption"}),
    ],
)
def test_a_read_only_book_refuses_every_layout_change_but_still_shows_the_view(client, ctx, book_id, tail, body):
    store_of(ctx, book_id).read_only = True
    refused = client.put(url(book_id, tail), json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "read_only"
    assert client.get(url(book_id, "layout")).status_code == 200
    assert client.get(url(book_id, "preview")).status_code == 200
    assert client.get(url(book_id, "checks")).status_code == 200


# ------------------------------------------------------------------------- test mode


def test_test_mode_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv(context_module.FAKE_PROVIDERS_ENV, raising=False)
    ctx = default_context(tmp_path / "config")
    assert ctx.fake_providers is False
    assert ctx.text_factory is context_module._text_backend
    assert ctx.image_factory is context_module._image_provider


@pytest.mark.parametrize("value", ["", "0", "no", "true "])
def test_only_exactly_1_switches_test_mode_on(tmp_path, monkeypatch, value):
    monkeypatch.setenv(context_module.FAKE_PROVIDERS_ENV, value)
    assert default_context(tmp_path / "config").fake_providers is False


def test_test_mode_uses_fake_providers_warns_and_is_shown(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv(context_module.FAKE_PROVIDERS_ENV, "1")
    with caplog.at_level(logging.WARNING, logger="bookcreator.context"):
        ctx = default_context(tmp_path / "config")
    assert ctx.fake_providers is True
    assert any("fake providers" in r.getMessage().lower() for r in caplog.records)
    assert ctx.text_factory is not context_module._text_backend
    assert ctx.image_factory is not context_module._image_provider
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as c:
        c.headers.update({"X-BookCreator-Token": TOKEN})
        assert c.get("/api/library").json()["test_mode"] is True
    ctx.shutdown()


def test_the_library_says_test_mode_is_off(client):
    assert client.get("/api/library").json()["test_mode"] is False


def test_the_variable_is_read_in_one_place_only():
    src = Path(context_module.__file__).parent
    hits = [p.name for p in src.rglob("*.py") if "BOOKCREATOR_FAKE_PROVIDERS" in p.read_text(encoding="utf-8")]
    assert hits == ["context.py"]


# ------------------------------------------------------------------------- a whole book, in test mode


def drive_book(http, wait, title="Księga Testowa", pages=4):
    """Make a picture book from nothing through the HTTP API, as the UI does, and return
    `(book_id, chosen, export)`: the candidate chosen for each picture and the export's listing.
    `http` is a TestClient or an httpx client; `wait()` returns when the book's jobs are done."""
    api = "/api"

    def ok(response):
        assert response.status_code == 200, f"{response.request.method} {response.request.url}: {response.text}"
        return response.json()

    book_id = ok(
        http.post(
            f"{api}/books",
            json={"title": title, "format_id": "square-picture-book", "style_id": "anime-film", "content_pages": pages, "language": "pl"},
        )
    )["book_id"]
    base = f"{api}/books/{book_id}"
    for name in ("Max", "Zo"):
        char_id = ok(http.post(f"{base}/characters", json={"name": name, "description": "a child"}))["character_id"]
        ok(http.post(f"{base}/characters/{char_id}/designs"))
        wait()
        design = ok(http.get(f"{base}/candidates", params={"target": f"design/{char_id}"}))["candidates"][0]["id"]
        ok(http.post(f"{base}/select", json={"target": f"design/{char_id}", "candidate_id": design}))
        ok(http.post(f"{base}/characters/{char_id}/views", json={"canonical_candidate_id": design}))
        wait()
        for role in ("face", "body", "three_quarter"):
            target = f"view/{char_id}/{role}"
            view = ok(http.get(f"{base}/candidates", params={"target": target}))["candidates"][0]["id"]
            ok(http.post(f"{base}/select", json={"target": target, "candidate_id": view}))
        ok(http.post(f"{base}/characters/{char_id}/approve"))

    ok(http.put(f"{base}/story-inputs", json={"premise": "Two friends find a kite", "tone": "warm", "themes": [], "must_include": [], "avoid": []}))
    ok(http.post(f"{base}/story/outline"))
    wait()
    ok(http.post(f"{base}/story/write"))
    wait()
    ok(http.post(f"{base}/story/approve"))
    ok(http.post(f"{base}/plan/generate"))
    wait()
    plan = ok(http.post(f"{base}/plan/approve"))
    assert len(plan["plan"]["pages"]) == pages and plan["problems"] == []

    ids = [i["id"] for i in ok(http.get(f"{base}/illustrations"))["illustrations"]]
    estimate = ok(http.post(f"{base}/illustrations/estimate", json={"scope": "ids", "ids": ids, "versions": 2}))
    ok(
        http.post(
            f"{base}/illustrations/generate",
            json={
                "ids": estimate["ids"],
                "story_revision": estimate["story_revision"],
                "plan_revision": estimate["plan_revision"],
                "versions": 2,
                "approve": False,
            },
        )
    )
    wait()
    chosen = {}
    for illustration in ids:
        found = ok(http.get(f"{base}/candidates", params={"target": f"illustration/{illustration}"}))["candidates"]
        assert len(found) == 2, (illustration, found)
        chosen[illustration] = found[1]  # the second one: a deliberate choice, not the first
        ok(http.post(f"{base}/select", json={"target": f"illustration/{illustration}", "candidate_id": found[1]["id"]}))

    # layout: a crop, and a Polish text on page 2
    ok(http.put(f"{base}/layout/panels/panel-1-1", json={"crop": {"focus_x": 0.3, "focus_y": 0.6, "zoom": 1.5}}))
    ok(http.put(f"{base}/layout/panels/panel-2-1/text", json={"beats": [{"id": "b2", "narration": f"{POLISH} wróciła do domu.", "lines": []}]}))
    checks = ok(http.get(f"{base}/checks"))
    assert [i for i in checks["issues"] if i["severity"] == "error"] == [], checks["issues"]

    ok(http.post(f"{base}/export", json={"draft": False, "formats": ["pdf", "html"]}))
    wait()
    exports = ok(http.get(f"{base}/exports"))["exports"]
    assert len(exports) == 1 and exports[0]["up_to_date"] is True and exports[0]["draft"] is False
    return book_id, chosen, exports[0]


def mean_colour(data: bytes):
    return Image.open(io.BytesIO(data)).convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def test_test_mode_makes_a_whole_book_whose_pdf_holds_the_chosen_pictures_and_text(tmp_path, monkeypatch):
    from pypdf import PdfReader

    monkeypatch.setenv(context_module.FAKE_PROVIDERS_ENV, "1")
    ctx = default_context(tmp_path / "config")
    ctx.prefs = ctx.prefs.model_copy(update={"books_dir": str(tmp_path / "books"), "cache_dir": str(tmp_path / "cache")})
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    try:
        with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as http:
            http.headers.update({"X-BookCreator-Token": TOKEN})

            def wait():
                for book in list(ctx.open_books.values()):
                    assert book.queue.wait_idle(60)

            book_id, chosen, export = drive_book(http, wait)
            root = ctx.open_books[book_id].store.root
            pdf = PdfReader(str(root / export["files"]["pdf"]))
            text = " ".join(page.extract_text() for page in pdf.pages)
            assert f"{POLISH} wróciła do domu." in text and "Księga Testowa" in text
            colours = [mean_colour(image.data) for page in pdf.pages for image in page.images]
            near = lambda want: any(all(abs(a - b) < 3 for a, b in zip(want, got)) for got in colours)  # noqa: E731
            for illustration, candidate in chosen.items():
                assert near(mean_colour((root / candidate["path"]).read_bytes())), illustration
                # and not the version that was passed over
                others = http.get(f"/api/books/{book_id}/candidates", params={"target": f"illustration/{illustration}"}).json()["candidates"]
                for other in others:
                    if other["id"] != candidate["id"]:
                        assert not near(mean_colour((root / other["path"]).read_bytes())), (illustration, other["id"])
    finally:
        ctx.shutdown()


# ------------------------------------------------------------------------- fix round 1


def test_a_text_edit_while_a_plan_job_runs_is_refused(client, ctx, book_id):
    gated = GatedLLM(["{}"])
    ctx.text_factory = lambda spec, secrets: gated
    assert client.post(url(book_id, "plan/generate")).status_code == 200
    assert gated.started.wait(WAIT)
    body = {"beats": [{"id": "b1", "narration": "Late", "lines": []}]}
    refused = client.put(url(book_id, "layout/panels/panel-1-1/text"), json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "job_running"
    assert store_of(ctx, book_id).load_revision("story").beats[0].narration == "Narration b1"
    gated.proceed.set()
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def test_a_crop_edit_and_a_text_edit_at_the_same_time_both_survive(client, ctx, book_id):
    """Both read the plan, change it and write it back. Without one lock around that, the second
    writer replaces what the first just saved."""
    store = store_of(ctx, book_id)
    real_load = store.load_revision
    armed = threading.Event()
    taken = threading.Lock()

    def load(kind, *args, **kwargs):
        found = real_load(kind, *args, **kwargs)
        # The first plan read after arming is the crop edit's (it is started first): it is held
        # up after reading, so the text edit would run completely in that time.
        if kind == "plan" and armed.is_set() and taken.acquire(blocking=False):
            time.sleep(0.4)
        return found

    store.load_revision = load
    results = {}

    def crop():
        armed.set()
        results["crop"] = client.put(
            url(book_id, "layout/panels/panel-1-1"), json={"crop": {"focus_x": 0.2, "focus_y": 0.8, "zoom": 2}}
        )

    def text():
        time.sleep(0.1)
        results["text"] = client.put(
            url(book_id, "layout/panels/panel-1-1/text"),
            json={"beats": [{"id": "b1", "narration": "Both survive", "lines": []}]},
        )

    threads = [threading.Thread(target=crop), threading.Thread(target=text)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    store.load_revision = real_load
    assert results["crop"].status_code == 200 and results["text"].status_code == 200
    panel = store.load_revision("plan").pages[0].panels[0]
    assert panel.crop.zoom == 2 and panel.crop.focus_x == 0.2
    assert panel.narration == "Both survive"
    assert store.load_revision("story").beats[0].narration == "Both survive"


def test_a_story_edit_during_a_plan_commit_reaches_the_new_plan(client, ctx, book_id, monkeypatch):
    """The plan is made from the story as it was. If the story is edited while the plan lands, the
    landed plan must still end up with the edited text."""
    from bookcreator.services import story as story_service

    plan_reply = json.dumps(
        {
            "pages": [
                {
                    "template": "image_above_text",
                    "panels": [{"beats": [f"b{i}"], "illustration": {"description": f"Scene {i}", "cast": []}}],
                }
                for i in (1, 2, 3)
            ],
            "cover": {"description": "The cover", "cast": []},
        }
    )
    ctx.text_factory = lambda spec, secrets: ScriptedLLM([plan_reply])
    inside = threading.Event()
    real_follow = story_service.follow_story

    def slow_follow(book, new_plan):
        followed = real_follow(book, new_plan)
        inside.set()
        time.sleep(0.5)  # a story edit arriving now used to be lost
        return followed

    monkeypatch.setattr(story_service, "follow_story", slow_follow)
    assert client.post(url(book_id, "plan/generate")).status_code == 200
    assert inside.wait(WAIT)
    edited = client.get(url(book_id, "story")).json()["draft"]
    edited["beats"][0]["narration"] = "Edited while the plan landed"
    assert client.put(url(book_id, "story"), json=edited).status_code == 200
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)
    store = store_of(ctx, book_id)
    assert store.load_revision("story").beats[0].narration == "Edited while the plan landed"
    assert store.load_revision("plan").pages[0].panels[0].narration == "Edited while the plan landed"
