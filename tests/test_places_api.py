"""The places and things routes: cards, photos, looks, approval, "Use in scenes", and the book
payload that carries them."""

import io
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import Beat, Illustration, Outline, OutlineBeat, Page, PagePlan, Panel, StoryDraft
from bookcreator.services import plan as plan_service
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.testing.fakes import ScriptedLLM, VaryingImageProvider

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0
NEW_BOOK = {"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film"}


def png_bytes(color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 6), color).save(out, "PNG")
    return out.getvalue()


def gps_jpeg(secret="grandmas-house GPS 51.5074N 0.1278W") -> bytes:
    """A JPEG carrying EXIF with a GPS position and a description (as a phone would)."""
    exif = Image.Exif()
    exif[0x010E] = secret  # ImageDescription
    exif[0x0112] = 6  # Orientation: rotate when shown
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = "N", (51.0, 30.0, 26.0), "W", (0.0, 7.0, 40.0)
    out = io.BytesIO()
    Image.new("RGB", (8, 4), "green").save(out, "JPEG", exif=exif)
    return out.getvalue()


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(tmp_path / "books"),
        cache_dir=str(tmp_path / "cache"),
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets"
    )
    provider = VaryingImageProvider()
    ctx.image_factory = lambda spec: provider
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
def book_id(client):
    response = client.post("/api/books", json=NEW_BOOK)
    assert response.status_code == 200, response.text
    return response.json()["book_id"]


def url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def add_garden(client, book_id, **fields):
    response = client.post(url(book_id, "places"), json={"name": "Garden", "kind": "place", **fields})
    assert response.status_code == 200, response.text
    return response.json()["place_id"]


def wait(ctx, book_id):
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def make_look(client, ctx, book_id, pid, count=2):
    made = client.post(url(book_id, f"places/{pid}/designs"), json={"count": count})
    assert made.status_code == 200, made.text
    wait(ctx, book_id)
    return client.get(url(book_id, "candidates"), params={"target": f"design/{pid}"}).json()


def plan_book(ctx, book_id):
    """A story of three beats and a plan of a picture per page, through the plan's validated save."""
    book = ctx.open_books[book_id]
    store = book.store
    beats = [Beat(id=f"b{n}", action="a", location=loc) for n, loc in enumerate(("the garden", "a shop", "home"), 1)]
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    store.save_revision("story", StoryDraft(outline=outline, beats=beats))
    pages = [Page(id=f"pg{n}", template="image_above_text",
                  panels=[Panel(id=f"pn{n}", beat_ids=[f"b{min(n, 3)}"], illustration_id=f"ill-{n}")])
             for n in range(1, store.spec.content_pages + 1)]  # fmt: skip
    pictures = [Illustration(id=f"ill-{n}", description=f"Scene {n}", aspect_ratio=1.0) for n in range(1, len(pages) + 1)]
    plan_service.save_plan(book, PagePlan(pages=pages, illustrations=pictures))


# ------------------------------------------------------------------ the cards


def test_create_update_delete_and_the_book_payload(client, book_id):
    created = client.post(url(book_id, "places"), json={"name": "Teddy", "kind": "thing"})
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["place_id"] == "teddy"
    assert payload["spec"]["places"] == [
        {"id": "teddy", "name": "Teddy", "kind": "thing", "description": "", "photos": [], "use_photos_with_openai": False}
    ]
    assert payload["statuses"]["references"]["teddy"] == "missing"
    assert payload["statuses"]["used_in"]["teddy"] == []

    edited = client.put(url(book_id, "places/teddy"), json={"description": "A brown bear"})
    assert edited.status_code == 200
    assert edited.json()["spec"]["places"][0]["description"] == "A brown bear"
    # the old consent to send photos to OpenAI is not set by this version
    assert client.put(url(book_id, "places/teddy"), json={"use_photos_with_openai": True}).status_code == 422

    assert client.post(url(book_id, "places"), json={"name": "X", "kind": "person"}).status_code == 422
    assert client.post(url(book_id, "places"), json={"kind": "place"}).status_code == 422
    assert client.post(url(book_id, "places"), json={"name": "X", "description": "y"}).status_code == 422  # name, kind
    assert client.put(url(book_id, "places/teddy"), json={"photos": []}).status_code == 422  # photos: upload/delete
    assert client.put(url(book_id, "places/teddy"), json={"name": " "}).status_code == 422

    deleted = client.delete(url(book_id, "places/teddy"))
    assert deleted.status_code == 200 and deleted.json()["spec"]["places"] == []


def test_place_name_and_description_caps(client, book_id):
    assert client.post(url(book_id, "places"), json={"name": "n" * 81, "kind": "place"}).status_code == 422
    pid = add_garden(client, book_id, name="n" * 80)
    assert client.put(url(book_id, f"places/{pid}"), json={"description": "d" * 601}).status_code == 422
    assert client.put(url(book_id, f"places/{pid}"), json={"name": "m" * 81}).status_code == 422
    assert client.put(url(book_id, f"places/{pid}"), json={"description": "d" * 600}).status_code == 200


def test_ids_are_shared_with_characters_and_each_route_keeps_to_its_own(client, book_id):
    assert client.post(url(book_id, "characters"), json={"name": "Garden"}).json()["character_id"] == "garden"
    pid = add_garden(client, book_id)
    assert pid == "garden-2"
    assert client.put(url(book_id, "places/garden"), json={"description": "x"}).status_code == 404
    assert client.post(url(book_id, "places/garden/designs"), json={}).status_code == 404
    assert client.put(url(book_id, f"characters/{pid}"), json={"role": "x"}).status_code == 404
    for method, tail, kwargs in [
        ("put", "places/nowhere", {"json": {"name": "x"}}),
        ("delete", "places/nowhere", {}),
        ("post", "places/nowhere/photos", {"files": {"file": ("g.png", png_bytes(), "image/png")}}),
        ("delete", "places/nowhere/photos/g.png", {}),
        ("post", "places/nowhere/designs", {"json": {}}),
        ("post", "places/nowhere/approve", {}),
        ("get", "places/nowhere/scenes", {}),
        ("put", "places/nowhere/scenes", {"json": {"illustration_ids": []}}),
    ]:
        response = getattr(client, method)(url(book_id, tail), **kwargs)
        assert response.status_code == 404 and response.json()["code"] == "not_found", (method, tail)


# -------------------------------------------------------------------- photos


def test_place_photo_is_stripped_of_exif(client, book_id):
    pid = add_garden(client, book_id)
    original = gps_jpeg()
    assert b"grandmas-house" in original and b"Exif" in original  # the fixture really carries it
    added = client.post(url(book_id, f"places/{pid}/photos"), files={"file": ("grandmas-house.jpg", original, "image/jpeg")})
    assert added.status_code == 200, added.text
    (rel,) = added.json()["spec"]["places"][0]["photos"]
    assert rel.startswith(f"characters/{pid}/photos/photo-") and "grandma" not in rel
    stored = client.get(url(book_id, f"files/{rel}")).content
    assert b"Exif" not in stored and b"grandmas-house" not in stored
    with Image.open(io.BytesIO(stored)) as img:
        assert not img.getexif() and img.size == (4, 8)  # turned upright, as the orientation said

    name = rel.rsplit("/", 1)[1]
    assert client.delete(url(book_id, f"places/{pid}/photos/%2E%2E%2Fbook.yaml")).status_code == 422
    removed = client.delete(url(book_id, f"places/{pid}/photos/{name}"))
    assert removed.status_code == 200 and removed.json()["spec"]["places"][0]["photos"] == []


# ------------------------------------------------------------- looks and approval


def test_looks_approval_staleness_and_accept_as_is(client, ctx, book_id):
    pid = add_garden(client, book_id)
    assert client.put(url(book_id, f"places/{pid}"), json={"description": "A lawn"}).status_code == 200
    unapproved = client.post(url(book_id, f"places/{pid}/approve"))
    assert unapproved.status_code == 400 and "Choose a design of Garden" in unapproved.json()["message"]

    made = client.post(url(book_id, f"places/{pid}/designs"), json={"count": 2})
    assert made.status_code == 200
    wait(ctx, book_id)
    run = next(r for r in ctx.open_books[book_id].queue.snapshot()["runs"] if r["run_id"] == made.json()["run_id"])
    assert run["target"] == f"place:{pid}"
    designs = client.get(url(book_id, "candidates"), params={"target": f"design/{pid}"}).json()
    assert len(designs["candidates"]) == 2 and not any(c["stale"] for c in designs["candidates"])
    chosen = designs["candidates"][1]["id"]
    assert client.post(url(book_id, "select"), json={"target": f"design/{pid}", "candidate_id": chosen}).status_code == 200

    approved = client.post(url(book_id, f"places/{pid}/approve"))
    assert approved.status_code == 200, approved.text
    payload = approved.json()
    assert payload["statuses"]["references"][pid] == "fresh"
    assert payload["state"]["references"][pid]["revision"] == payload["revision"]
    assert list(payload["state"]["references"][pid]["files"]) == ["canonical"]

    edited = client.put(url(book_id, f"places/{pid}"), json={"description": "A lawn at night"})
    assert edited.json()["statuses"]["references"][pid] == "stale"
    assert "description" in edited.json()["statuses"]["reference_reasons"][pid]
    assert edited.json()["progress"]["stale"] == 1

    refused = client.post(url(book_id, f"places/{pid}/approve"))
    assert refused.status_code == 409 and refused.json()["code"] == "made_from_old_inputs"
    assert refused.json()["message"].endswith("make new versions or keep the old look (Accept as is).")

    kept = client.post(url(book_id, "accept-stale"), json={"target": f"references/{pid}"})
    assert kept.status_code == 200 and kept.json()["statuses"]["references"][pid] == "accepted"

    undone = client.post(url(book_id, "undo-selection"), json={"target": f"design/{pid}"})
    assert undone.status_code == 200 and undone.json()["state"]["selections"].get(f"design/{pid}") is None


def test_designs_count_is_checked(client, book_id):
    pid = add_garden(client, book_id)
    assert client.post(url(book_id, f"places/{pid}/designs"), json={"count": 0}).status_code == 422
    assert client.post(url(book_id, f"places/{pid}/designs"), json={"count": 99}).status_code == 422


# ------------------------------------------------------------------- scenes


def test_use_in_scenes(client, ctx, book_id):
    pid = add_garden(client, book_id)
    assert client.get(url(book_id, f"places/{pid}/scenes")).json() == []  # no plan yet
    plan_book(ctx, book_id)
    scenes = client.get(url(book_id, f"places/{pid}/scenes")).json()
    assert scenes[0] == {"illustration_id": "ill-1", "label": "Page 1", "uses": False, "mentions": True}
    assert all(s["mentions"] is False for s in scenes[1:])

    saved = client.put(url(book_id, f"places/{pid}/scenes"), json={"illustration_ids": ["ill-2", "ill-3"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["statuses"]["used_in"][pid] == ["ill-2", "ill-3"]
    scenes = {s["illustration_id"]: s["uses"] for s in client.get(url(book_id, f"places/{pid}/scenes")).json()}
    assert (scenes["ill-1"], scenes["ill-2"], scenes["ill-3"]) == (False, True, True)

    unknown = client.put(url(book_id, f"places/{pid}/scenes"), json={"illustration_ids": ["ill-99"]})
    assert unknown.status_code == 404
    assert client.put(url(book_id, f"places/{pid}/scenes"), json={"ids": []}).status_code == 422

    refused = client.delete(url(book_id, f"places/{pid}"))
    assert refused.status_code == 409
    assert refused.json()["code"] == "in_use"
    assert refused.json()["usages"] == ["picture ill-2", "picture ill-3"]
    assert refused.json()["message"] == (
        "Garden is still in picture ill-2, picture ill-3. Take Garden out of them before removing Garden."
    )


MUTATING = [
    ("post", "places", {"json": {"name": "Zed", "kind": "place"}}),
    ("put", "places/garden", {"json": {"description": "x"}}),
    ("delete", "places/garden", {}),
    ("post", "places/garden/photos", {"files": {"file": ("g.png", b"x", "image/png")}}),
    ("delete", "places/garden/photos/g.png", {}),
    ("post", "places/garden/designs", {"json": {}}),
    ("post", "places/garden/approve", {}),
    ("put", "places/garden/scenes", {"json": {"illustration_ids": []}}),
]


@pytest.mark.parametrize("method,tail,kwargs", MUTATING)
def test_a_read_only_book_refuses_every_changing_place_route(client, ctx, book_id, method, tail, kwargs):
    add_garden(client, book_id)
    ctx.open_books[book_id].store.read_only = True  # as if another window held the book
    response = getattr(client, method)(url(book_id, tail), **kwargs)
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert client.get(url(book_id, "places/garden/scenes")).status_code == 200


# ------------------------------------------------------------ refusals


@pytest.mark.parametrize("field", ["name", "kind", "description", "use_photos_with_openai"])
def test_an_explicit_null_on_update_is_refused_not_ignored(client, book_id, field):
    pid = add_garden(client, book_id)
    before = client.get(url(book_id)).json()["spec"]["places"]
    refused = client.put(url(book_id, f"places/{pid}"), json={field: None})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", field]
    assert client.get(url(book_id)).json()["spec"]["places"] == before


def test_a_blank_name_is_refused_the_same_way_on_create_and_update(client, book_id):
    pid = add_garden(client, book_id)
    for blank in ("", "   "):
        created = client.post(url(book_id, "places"), json={"name": blank, "kind": "place"})
        updated = client.put(url(book_id, f"places/{pid}"), json={"name": blank})
        assert created.status_code == updated.status_code == 422, (created.text, updated.text)
        assert created.json()["detail"][0]["loc"] == updated.json()["detail"][0]["loc"] == ["body", "name"]
    assert client.get(url(book_id)).json()["spec"]["places"][0]["name"] == "Garden"


def test_use_in_scenes_needs_a_plan(client, book_id):
    pid = add_garden(client, book_id)
    refused = client.put(url(book_id, f"places/{pid}/scenes"), json={"illustration_ids": ["ill-1"]})
    assert refused.status_code == 409 and refused.json()["code"] == "no_plan"


def test_use_in_scenes_is_refused_while_the_plan_is_being_made(client, ctx, book_id):
    pid = add_garden(client, book_id)
    plan_book(ctx, book_id)
    store = ctx.open_books[book_id].store
    beats = [Beat(id=f"b{n}", action="a", location="the garden") for n in range(1, store.spec.content_pages + 1)]
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    store.save_revision("story", StoryDraft(outline=outline, beats=beats))  # a beat for each page, to plan
    started, proceed = threading.Event(), threading.Event()

    class Gated(ScriptedLLM):
        def complete(self, system, user):
            started.set()
            assert proceed.wait(WAIT), "the test never opened the gate"
            return super().complete(system, user)

    ctx.text_factory = lambda spec: Gated(["{}"])
    assert client.post(url(book_id, "plan/generate")).status_code == 200
    assert started.wait(WAIT)
    try:
        refused = client.put(url(book_id, f"places/{pid}/scenes"), json={"illustration_ids": ["ill-1"]})
        assert refused.status_code == 409 and refused.json()["code"] == "job_running"
    finally:
        proceed.set()
        wait(ctx, book_id)
    plan = ctx.open_books[book_id].store.current_plan()
    assert all(i.places == [] for i in plan.illustrations)


def test_delete_everywhere_over_http(client, ctx, book_id):
    pid = add_garden(client, book_id)
    plan_book(ctx, book_id)
    store = ctx.open_books[book_id].store
    draft = store.current_story().model_copy(deep=True)
    draft.beats[0].places = [pid]
    store.save_revision("story", draft)
    revs = revisions(store, "story")

    refused = client.delete(url(book_id, f"places/{pid}"))  # no flag: as before
    assert refused.status_code == 409 and refused.json()["code"] == "in_use"
    assert refused.json()["usages"] == ["beat b1"]
    assert client.delete(url(book_id, f"places/{pid}"), params={"everywhere": "maybe"}).status_code == 422
    assert revisions(store, "story") == revs

    deleted = client.delete(url(book_id, f"places/{pid}"), params={"everywhere": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["spec"]["places"] == []
    assert len(revisions(store, "story")) == len(revs) + 1
    assert store.current_story().beats[0].places == []


def test_deleting_a_place_over_http_while_its_designs_are_made_is_a_409(client, ctx, book_id, monkeypatch):
    pid = add_garden(client, book_id)
    provider = ctx.image_factory(None)
    gate = Gate(provider, monkeypatch)
    assert client.post(url(book_id, f"places/{pid}/designs"), json={"count": 1}).status_code == 200
    assert gate.started.wait(WAIT)
    try:
        refused = client.delete(url(book_id, f"places/{pid}"))
        assert refused.status_code == 409 and refused.json()["code"] == "jobs_running"
    finally:
        gate.proceed.set()
        wait(ctx, book_id)
    assert client.delete(url(book_id, f"places/{pid}")).status_code == 200


# ------------------------------------------------------ m6: accept-stale of an unknown subject


@pytest.mark.parametrize("body", [{"target": "references/nobody"}, {"targets": ["references/nobody"]}])
def test_accept_stale_of_an_unknown_subject_is_a_404(client, book_id, body):
    refused = client.post(url(book_id, "accept-stale"), json=body)
    assert refused.status_code == 404, refused.text
    assert refused.json()["code"] == "not_found"


def revisions(store, kind):
    return [r["rev"] for r in store.list_revisions(kind)]


class Gate:
    """Holds the first picture of a run until the test opens it."""

    def __init__(self, provider, monkeypatch):
        self.started, self.proceed = threading.Event(), threading.Event()
        real = provider.generate

        def generate(request):
            self.started.set()
            assert self.proceed.wait(WAIT), "the test never opened the gate"
            return real(request)

        monkeypatch.setattr(provider, "generate", generate)
