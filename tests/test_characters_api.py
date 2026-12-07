import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.testing.fake_providers import fake_text_backend
from bookcreator.testing.fakes import VaryingImageProvider
from bookcreator.text.base import TextError

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"
WAIT = 10.0
NEW_BOOK = {"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film"}
ROLES = ("face", "body", "three_quarter")


def png_bytes(color="red") -> bytes:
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


@pytest.fixture
def book_id(client):
    response = client.post("/api/books", json=NEW_BOOK)
    assert response.status_code == 200, response.text
    return response.json()["book_id"]


def url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def add_max(client, book_id, **fields):
    response = client.post(url(book_id, "characters"), json={"name": "Max", "description": "A boy", **fields})
    assert response.status_code == 200, response.text
    return response.json()["character_id"]


def wait(ctx, book_id):
    assert ctx.open_books[book_id].queue.wait_idle(WAIT)


def full_flow(client, ctx, book_id):
    cid = add_max(client, book_id)
    assert client.post(url(book_id, f"characters/{cid}/designs"), json={"count": 2}).status_code == 200
    wait(ctx, book_id)
    designs = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()
    canonical = designs["candidates"][1]["id"]
    assert client.post(url(book_id, f"characters/{cid}/views"), json={"canonical_candidate_id": canonical}).status_code == 200
    wait(ctx, book_id)
    for role in ROLES:
        views = client.get(url(book_id, "candidates"), params={"target": f"view/{cid}/{role}"}).json()
        select = client.post(url(book_id, "select"), json={"target": f"view/{cid}/{role}", "candidate_id": views["candidates"][0]["id"]})
        assert select.status_code == 200
    return cid, canonical


def test_the_whole_flow_over_http(client, ctx, book_id):
    cid, canonical = full_flow(client, ctx, book_id)
    designs = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()
    assert designs["selected"] == canonical  # recorded when the views were requested
    assert [c["stale"] for c in designs["candidates"]] == [False, False]
    face = client.get(url(book_id, "candidates"), params={"target": f"view/{cid}/face"}).json()
    assert [c["from_design"] for c in face["candidates"]] == [canonical]

    approved = client.post(url(book_id, f"characters/{cid}/approve"))
    assert approved.status_code == 200, approved.text
    payload = approved.json()
    assert payload["statuses"]["references"][cid] == "fresh"
    assert payload["state"]["references"][cid]["revision"] == payload["revision"]
    assert payload["statuses"]["reference_reasons"] == {}

    edited = client.put(url(book_id, f"characters/{cid}"), json={"description": "A girl"})
    assert edited.json()["statuses"]["references"][cid] == "stale"
    assert "description" in edited.json()["statuses"]["reference_reasons"][cid]
    stale = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()
    assert all(c["stale"] for c in stale["candidates"])  # still listed, still choosable


def test_selection_can_be_undone(client, ctx, book_id):
    cid = add_max(client, book_id)
    client.post(url(book_id, f"characters/{cid}/designs"), json={"count": 2})
    wait(ctx, book_id)
    ids = [c["id"] for c in client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()["candidates"]]
    for chosen in ids:
        client.post(url(book_id, "select"), json={"target": f"design/{cid}", "candidate_id": chosen})
    assert ctx.open_books[book_id].store.state.selections[f"design/{cid}"] == ids[1]
    other = add_max(client, book_id)
    client.post(url(book_id, f"characters/{other}/designs"), json={"count": 1})
    wait(ctx, book_id)
    mine = client.get(url(book_id, "candidates"), params={"target": f"design/{other}"}).json()["candidates"][0]["id"]
    client.post(url(book_id, "select"), json={"target": f"design/{other}", "candidate_id": mine})
    # undo what the button names: the other character's later choice stays
    undone = client.post(url(book_id, "undo-selection"), json={"target": f"design/{cid}"}).json()
    assert undone["state"]["selections"][f"design/{cid}"] == ids[0]
    assert undone["state"]["selections"][f"design/{other}"] == mine
    assert client.post(url(book_id, "undo-selection"), json={"target": "bogus"}).status_code == 400
    assert client.post(url(book_id, "undo-selection"), json={"target": f"design/{other}", "x": 1}).status_code == 422
    undone = client.post(url(book_id, "undo-selection")).json()  # no body: the latest, as before
    assert f"design/{other}" not in undone["state"]["selections"]
    assert client.post(url(book_id, "select"), json={"target": f"design/{cid}", "candidate_id": "cnope"}).status_code == 400
    assert client.get(url(book_id, "candidates"), params={"target": "bogus"}).status_code == 400


def test_card_routes_validate_and_report_unknown_characters(client, book_id):
    bad = client.post(url(book_id, "characters"), json={"name": "Zed", "kind": "robot"})
    assert bad.status_code == 422 and "kind" in str(bad.json())
    assert client.post(url(book_id, "characters"), json={"description": "no name"}).status_code == 422
    assert client.post(url(book_id, "characters"), json={"name": "Zed", "colour": "red"}).status_code == 422
    cid = add_max(client, book_id)
    bad = client.put(url(book_id, f"characters/{cid}"), json={"default_outfit": "missing"})
    assert bad.status_code == 422
    assert client.put(url(book_id, "characters/nobody"), json={"role": "x"}).status_code == 404
    assert client.delete(url(book_id, "characters/nobody")).status_code == 404
    assert client.post(url(book_id, "characters/nobody/designs"), json={}).status_code == 404
    assert client.post(url(book_id, "characters/nobody/approve")).status_code == 404
    unapproved = client.post(url(book_id, f"characters/{cid}/approve"))
    assert unapproved.status_code == 400 and unapproved.json()["code"] == "book_error"
    deleted = client.delete(url(book_id, f"characters/{cid}"))
    assert deleted.status_code == 200 and deleted.json()["spec"]["characters"] == []


def test_photos_upload(client, book_id):
    cid = add_max(client, book_id)
    good = client.post(url(book_id, f"characters/{cid}/photos"), files={"file": ("me.png", png_bytes(), "image/png")})
    assert good.status_code == 200
    photos = good.json()["spec"]["characters"][0]["photos"]
    assert len(photos) == 1 and photos[0].startswith(f"characters/{cid}/photos/")
    shown = client.get(url(book_id, f"files/{photos[0]}"))
    assert shown.status_code == 200 and shown.content == png_bytes()
    bad = client.post(url(book_id, f"characters/{cid}/photos"), files={"file": ("me.png", b"not a picture", "image/png")})
    assert bad.status_code == 400 and "not a readable image" in bad.json()["message"]
    removed = client.put(url(book_id, f"characters/{cid}"), json={"photos": []})
    assert removed.json()["spec"]["characters"][0]["photos"] == []


def test_export_download_and_import_upload(client, ctx, book_id, tmp_path):
    cid, _ = full_flow(client, ctx, book_id)
    assert client.get(url(book_id, f"characters/{cid}/export")).status_code == 400  # not approved yet
    client.post(url(book_id, f"characters/{cid}/approve"))

    download = client.get(url(book_id, f"characters/{cid}/export"))
    assert download.status_code == 200 and download.headers["content-type"] == "application/zip"
    assert "max.bookcreator-character.zip" in download.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(download.content)) as z:
        assert "character.json" in z.namelist()

    folder = tmp_path / "exports"
    folder.mkdir()
    first = client.post(url(book_id, f"characters/{cid}/export"), json={"folder": str(folder)}).json()["path"]
    second = client.post(url(book_id, f"characters/{cid}/export"), json={"folder": str(folder)}).json()["path"]
    assert first != second and Path(first).is_file() and Path(second).is_file()  # never overwritten
    assert client.post(url(book_id, f"characters/{cid}/export"), json={"folder": str(tmp_path / "no")}).status_code == 400

    other = client.post("/api/books", json={**NEW_BOOK, "title": "Other"}).json()["book_id"]
    imported = client.post(url(other, "characters/import"), files={"file": ("p.zip", download.content, "application/zip")})
    assert imported.status_code == 200, imported.text
    assert imported.json()["character_id"] == "max"
    assert imported.json()["statuses"]["references"]["max"] == "fresh"

    broken = client.post(url(other, "characters/import"), files={"file": ("p.zip", b"nope", "application/zip")})
    assert broken.status_code == 400 and "not a BookCreator character package" in broken.json()["message"]
    assert [c.id for c in ctx.open_books[other].store.spec.characters] == ["max"]


MUTATING = [
    ("post", "characters", {"json": {"name": "Zed"}}),
    ("put", "characters/max", {"json": {"role": "x"}}),
    ("delete", "characters/max", {}),
    ("post", "characters/max/photos", {"files": {"file": ("me.png", b"x", "image/png")}}),
    ("delete", "characters/max/photos/me.png", {}),
    ("post", "characters/max/designs", {"json": {}}),
    ("post", "characters/max/views", {"json": {"canonical_candidate_id": "c1"}}),
    ("post", "characters/max/approve", {}),
    ("post", "select", {"json": {"target": "design/max", "candidate_id": "c1"}}),
    ("post", "undo-selection", {}),
    ("post", "characters/import", {"files": {"file": ("p.zip", b"x", "application/zip")}}),
]


@pytest.mark.parametrize("method,tail,kwargs", MUTATING)
def test_a_read_only_book_refuses_every_changing_route(client, ctx, book_id, method, tail, kwargs):
    add_max(client, book_id)
    ctx.open_books[book_id].store.read_only = True  # as if another window held the book
    response = getattr(client, method)(url(book_id, tail), **kwargs)
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert client.get(url(book_id, "candidates"), params={"target": "design/max"}).status_code == 200


def test_the_routes_need_the_token(client, book_id):
    bare = TestClient(client.app, base_url=BASE)
    assert bare.post(url(book_id, "characters"), json={"name": "Zed"}).status_code == 403
    assert bare.get(url(book_id, "candidates"), params={"target": "design/max"}).status_code == 403
    assert bare.get(url(book_id, "files/characters/max/designs/x.png")).status_code == 403
    assert bare.get("/api/library/cover", params={"path": "/x"}).status_code == 403


def test_designs_report_a_full_queue_and_unknown_runs(client, ctx, book_id):
    add_max(client, book_id)
    assert client.post(url(book_id, "characters/max/designs"), json={"count": 0}).status_code == 422
    assert client.post(url(book_id, "characters/max/designs"), json={"count": 99}).status_code == 422
    assert client.post(url(book_id, "characters/max/views"), json={"canonical_candidate_id": "cnope"}).status_code == 400


# ------------------------------------------------------------ photos by intent


def upload(client, book_id, cid, color):
    response = client.post(url(book_id, f"characters/{cid}/photos"), files={"file": (f"{color}.png", png_bytes(color), "image/png")})
    assert response.status_code == 200, response.text
    return response.json()["spec"]["characters"][-1]["photos"]


def test_deleting_a_photo_removes_only_that_one(client, ctx, book_id):
    cid = add_max(client, book_id)
    upload(client, book_id, cid, "red")
    photos = upload(client, book_id, cid, "blue")
    assert len(photos) == 2
    name = photos[0].rsplit("/", 1)[1]
    response = client.delete(url(book_id, f"characters/{cid}/photos/{name}"))
    assert response.status_code == 200, response.text
    assert response.json()["spec"]["characters"][0]["photos"] == [photos[1]]
    assert ctx.open_books[book_id].store.spec.characters[0].photos == [photos[1]]
    again = client.delete(url(book_id, f"characters/{cid}/photos/{name}"))  # already gone
    assert again.status_code == 200 and again.json()["spec"]["characters"][0]["photos"] == [photos[1]]


@pytest.mark.parametrize("name", ["%2E%2E", "a%2Fb", "..%2Fx.png", "x%5Cy.png", "%2E%2E%2F%2E%2E%2Fbook.yaml"])
def test_deleting_a_photo_refuses_a_name_that_is_not_a_file_name(client, ctx, book_id, name):
    cid = add_max(client, book_id)
    photos = upload(client, book_id, cid, "red")
    response = client.delete(url(book_id, f"characters/{cid}/photos/{name}"))
    assert response.status_code == 422, response.text
    assert ctx.open_books[book_id].store.spec.characters[0].photos == photos


def test_deleting_a_photo_of_an_unknown_character_is_a_404(client, book_id):
    assert client.delete(url(book_id, "characters/nobody/photos/x.png")).status_code == 404


def test_the_old_photo_list_put_still_works(client, ctx, book_id):
    cid = add_max(client, book_id)
    upload(client, book_id, cid, "red")
    photos = upload(client, book_id, cid, "blue")
    response = client.put(url(book_id, f"characters/{cid}"), json={"photos": photos[:1]})
    assert response.status_code == 200
    assert response.json()["spec"]["characters"][0]["photos"] == photos[:1]


def test_a_job_in_the_way_is_a_409_with_the_jobs_code(client, ctx, book_id, monkeypatch):
    from bookcreator.jobs.queue import JobError

    cid = add_max(client, book_id)
    assert client.post(url(book_id, f"characters/{cid}/designs"), json={"count": 1}).status_code == 200
    wait(ctx, book_id)
    design = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()["candidates"][0]

    async def refuse(*args, **kwargs):
        raise JobError("A run for this character is already going.")

    monkeypatch.setattr(ctx.open_books[book_id].queue, "submit_images", refuse)
    designs = client.post(url(book_id, f"characters/{cid}/designs"), json={"count": 1})
    assert designs.status_code == 409 and designs.json()["code"] == "jobs"
    views = client.post(url(book_id, f"characters/{cid}/views"), json={"canonical_candidate_id": design["id"]})
    assert views.status_code == 409 and views.json()["code"] == "jobs"
    assert "already going" in views.json()["message"]
    chosen = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()["selected"]
    assert chosen is None  # a refused views run records no canonical choice


def test_approving_pictures_made_from_old_inputs_is_a_409(client, ctx, book_id):
    cid = add_max(client, book_id)
    assert client.post(url(book_id, f"characters/{cid}/designs"), json={"count": 1}).status_code == 200
    wait(ctx, book_id)
    design = client.get(url(book_id, "candidates"), params={"target": f"design/{cid}"}).json()["candidates"][0]
    assert client.put(url(book_id, f"characters/{cid}"), json={"description": "A girl"}).status_code == 200
    assert client.post(url(book_id, f"characters/{cid}/views"), json={"canonical_candidate_id": design["id"]}).status_code == 200
    wait(ctx, book_id)
    for role in ROLES:
        views = client.get(url(book_id, "candidates"), params={"target": f"view/{cid}/{role}"}).json()
        client.post(url(book_id, "select"), json={"target": f"view/{cid}/{role}", "candidate_id": views["candidates"][0]["id"]})
    refused = client.post(url(book_id, f"characters/{cid}/approve"))
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "made_from_old_inputs"
    assert refused.json()["message"].endswith("To go on, make new versions.")  # nothing approved to keep


def test_an_unknown_character_is_a_404_on_every_character_route(client, book_id):
    for method, tail, kwargs in [
        ("put", "characters/nobody", {"json": {"role": "x"}}),
        ("delete", "characters/nobody", {}),
        ("post", "characters/nobody/designs", {"json": {}}),
        ("post", "characters/nobody/views", {"json": {"canonical_candidate_id": "c1"}}),
        ("post", "characters/nobody/approve", {}),
        ("get", "characters/nobody/export", {}),
    ]:
        response = getattr(client, method)(url(book_id, tail), **kwargs)
        assert response.status_code == 404 and response.json()["code"] == "not_found", (method, tail)


def test_deleting_a_character_in_use_is_a_409_that_lists_where(client, ctx, book_id):
    from bookcreator.core.models import Beat, Line, Outline, OutlineBeat, StoryDraft

    cid = add_max(client, book_id)
    store = ctx.open_books[book_id].store
    beats = [Beat(id="b1", action="a", lines=[Line(speaker=cid, text="Hi")])]
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id="b1", summary="s")], continuity=[])
    store.save_revision("story", StoryDraft(outline=outline, beats=beats))
    refused = client.delete(url(book_id, f"characters/{cid}"))
    assert refused.status_code == 409, refused.text
    assert refused.json() == {
        "code": "in_use",
        "message": "Max is still in beat b1. Take Max out of it before removing Max.",
        "usages": ["beat b1"],
    }


def test_write_looks_route(client, ctx, book_id):
    ctx.text_factory = fake_text_backend
    cid = client.post(url(book_id, "characters"), json={"name": "Rex", "kind": "animal", "description": "a dog"}).json()[
        "character_id"
    ]
    book_yaml = Path(ctx.open_books[book_id].store.root) / "book.yaml"
    before = book_yaml.read_bytes()
    response = client.post(url(book_id, f"characters/{cid}/looks"))
    assert response.status_code == 200, response.text
    looks = response.json()["looks"]
    assert looks.strip() and looks.isascii()
    assert book_yaml.read_bytes() == before  # nothing is saved
    assert client.post(url(book_id, "characters/nobody/looks")).status_code == 404


def test_write_looks_failures_are_reported(client, ctx, book_id):
    class Empty:
        def complete(self, system, user):
            return "   "

    ctx.text_factory = lambda spec, secrets: Empty()
    cid = client.post(url(book_id, "characters"), json={"name": "Rex"}).json()["character_id"]
    response = client.post(url(book_id, f"characters/{cid}/looks"))
    assert response.status_code == 502 and response.json()["code"] == "text_failed"
    # a provider that cannot be set up (no key, say): a message, not a crash
    def no_key(spec, secrets):
        raise TextError("No Anthropic API key. Add one in Settings, or pick another provider.")

    ctx.text_factory = no_key
    response = client.post(url(book_id, f"characters/{cid}/looks"))
    assert response.status_code == 502 and response.json()["message"]


def test_looks_are_asked_as_plain_text_and_the_model_is_let_go(client, ctx, book_id):
    calls: list[str] = []

    class Story:
        def __init__(self, plain=False):
            self.plain = plain

        def plain_text(self):
            calls.append("plain_text")
            return Story(plain=True)

        def complete(self, system, user):
            calls.append(f"complete(plain={self.plain})")
            return "A small brown dog."

        def release(self):
            calls.append(f"release(plain={self.plain})")

    ctx.text_factory = lambda spec, secrets: Story()
    cid = client.post(url(book_id, "characters"), json={"name": "Rex"}).json()["character_id"]
    response = client.post(url(book_id, f"characters/{cid}/looks"))
    assert response.status_code == 200 and response.json()["looks"] == "A small brown dog."
    assert calls == ["plain_text", "complete(plain=True)", "release(plain=True)"]


def test_looks_are_cut_to_400_characters(client, ctx, book_id):
    class Long:
        def complete(self, system, user):
            return "  " + "a" * 900 + "  "

    ctx.text_factory = lambda spec, secrets: Long()
    cid = client.post(url(book_id, "characters"), json={"name": "Rex"}).json()["character_id"]
    assert client.post(url(book_id, f"characters/{cid}/looks")).json()["looks"] == "a" * 400


def test_the_card_saves_looks_and_animal_body(client, ctx, book_id):
    cid = client.post(url(book_id, "characters"), json={"name": "Rex", "kind": "animal"}).json()["character_id"]
    response = client.put(
        url(book_id, f"characters/{cid}"), json={"looks": "A golden retriever dog", "animal_body": "storybook"}
    )
    assert response.status_code == 200, response.text
    saved = ctx.open_books[book_id].store.spec.characters[0]
    assert (saved.looks, saved.animal_body) == ("A golden retriever dog", "storybook")
    assert client.put(url(book_id, f"characters/{cid}"), json={"animal_body": "cartoon"}).status_code == 422


def test_the_card_refuses_looks_over_400_characters(client, ctx, book_id):
    cid = client.post(url(book_id, "characters"), json={"name": "Rex"}).json()["character_id"]
    assert client.put(url(book_id, f"characters/{cid}"), json={"looks": "a" * 400}).status_code == 200
    assert client.put(url(book_id, f"characters/{cid}"), json={"looks": "a" * 401}).status_code == 422
    assert client.post(url(book_id, "characters"), json={"name": "Zed", "looks": "a" * 401}).status_code == 422
    assert ctx.open_books[book_id].store.spec.characters[0].looks == "a" * 400
