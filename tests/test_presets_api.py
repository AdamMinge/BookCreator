"""The preset editor's routes: duplicate, edit, delete, "Update from preset", and what never changes.

A preset is copied into a book when the book is made. Editing or deleting the preset afterwards
changes nothing in that book; only the author's click on "Update from preset" does, and it first
says which items that would make out of date.
"""

import io

import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    Beat,
    Illustration,
    Line,
    Outline,
    OutlineBeat,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryDraft,
    Target,
)
from bookcreator.core.staleness import illustration_fingerprint, reference_inputs_fingerprint
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

TOKEN = "t0ken-for-tests"
PORT = 5556
BASE = f"http://127.0.0.1:{PORT}"
REVISION = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic", books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets"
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


def listed(client, kind, preset_id):
    found = client.get("/api/presets").json()[f"{kind}s"]
    return next((p for p in found if p["id"] == preset_id), None)


def body_of(preset):
    return {k: v for k, v in preset.items() if k not in ("builtin", "user", "sample_url")}


def duplicate(client, kind, preset_id):
    response = client.post(f"/api/presets/{kind}/{preset_id}/duplicate")
    assert response.status_code == 200, response.text
    return response.json()


def png(color) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (400, 400), color).save(out, "PNG")
    return out.getvalue()


# --------------------------------------------------------------------- the editor's routes


def test_duplicate_edit_user_preset(client, ctx):
    copy = duplicate(client, "style", "watercolor")
    assert copy["id"] == "watercolor-copy" and copy["name"].startswith("Watercolor")
    assert copy["user"] is True and copy["builtin"] is False
    assert (ctx.presets_dir / "styles" / "watercolor-copy.yaml").is_file()
    again = duplicate(client, "style", "watercolor")
    assert again["id"] == "watercolor-copy-2"  # a free id, never over the first copy

    edited = {**body_of(copy), "name": "My watercolor", "prompt": "Loose washes", "palette": ["#112233"]}
    response = client.put("/api/presets/style/watercolor-copy", json=edited)
    assert response.status_code == 200, response.text
    mine = listed(client, "style", "watercolor-copy")
    assert mine["name"] == "My watercolor" and mine["prompt"] == "Loose washes" and mine["palette"] == ["#112233"]
    assert listed(client, "style", "watercolor")["prompt"] != "Loose washes"  # the original is as it was

    fmt = duplicate(client, "format", "a4-comic")
    assert fmt["id"] == "a4-comic-copy" and fmt["kind"] == "comic"
    wider = {**body_of(fmt), "bleed_mm": 5, "typography": {**fmt["typography"], "body_pt": 14}}
    assert client.put("/api/presets/format/a4-comic-copy", json=wider).status_code == 200
    assert listed(client, "format", "a4-comic-copy")["typography"]["body_pt"] == 14
    assert listed(client, "format", "a4-comic")["typography"]["body_pt"] == 12

    assert client.delete("/api/presets/style/watercolor-copy").status_code == 200
    assert listed(client, "style", "watercolor-copy") is None
    assert not (ctx.presets_dir / "styles" / "watercolor-copy.yaml").exists()


def test_built_in_presets_are_read_only(client, ctx):
    style = listed(client, "style", "watercolor")
    refused = client.put("/api/presets/style/watercolor", json={**body_of(style), "name": "Changed"})
    assert refused.status_code == 409 and refused.json()["code"] == "builtin_preset"
    assert "duplicated, not edited" in refused.json()["message"]
    assert listed(client, "style", "watercolor")["name"] == style["name"]
    assert not (ctx.presets_dir / "styles").exists()
    assert client.delete("/api/presets/style/watercolor").status_code == 409
    assert client.post("/api/presets/style/nothing/duplicate").status_code == 404
    assert client.post("/api/presets/nonsense/watercolor/duplicate").status_code == 404


def test_a_preset_file_dropped_in_the_folder_may_still_override_a_built_in(client, ctx):
    style = listed(client, "style", "watercolor")
    (ctx.presets_dir / "styles").mkdir(parents=True)
    import yaml

    (ctx.presets_dir / "styles" / "watercolor.yaml").write_text(
        yaml.safe_dump({**body_of(style), "name": "Dropped in"}), encoding="utf-8"
    )
    mine = listed(client, "style", "watercolor")
    assert mine["name"] == "Dropped in" and mine["builtin"] and mine["user"]
    # it is the author's file now, so it can be edited and restored
    assert client.put("/api/presets/style/watercolor", json={**body_of(mine), "name": "Edited"}).status_code == 200
    assert client.delete("/api/presets/style/watercolor").status_code == 200
    assert listed(client, "style", "watercolor")["name"] == style["name"]


LORA = {"repo": "someone/storybook-lora", "file": "style.safetensors", "weight": 0.7, "revision": REVISION}


@pytest.mark.parametrize(
    "change,field",
    [
        ({"revision": "main"}, "revision"),
        ({"revision": ""}, "revision"),
        ({"revision": "abc123"}, "revision"),
        ({"file": "style.bin"}, "file"),
        ({"file": "../style.safetensors"}, "file"),
        ({"file": ""}, "file"),
        ({"repo": "/home/me/loras"}, "repo"),
        ({"repo": "a/b/c"}, "repo"),
        ({"repo": "../../etc"}, "repo"),
        ({"repo": "C:\\loras\\x"}, "repo"),
        ({"weight": "heavy"}, "weight"),
    ],
)
def test_lora_rules_come_back_as_field_errors(client, change, field):
    copy = duplicate(client, "style", "storybook")
    bad = {**body_of(copy), "local": {**LORA, **change}}
    response = client.put(f"/api/presets/style/{copy['id']}", json=bad)
    assert response.status_code == 422, response.text
    locs = [item["loc"] for item in response.json()["detail"]]
    assert ["body", "local", field] in locs
    assert listed(client, "style", copy["id"])["local"] == {}  # nothing was saved


def test_a_valid_lora_and_an_empty_one_are_saved(client):
    copy = duplicate(client, "style", "storybook")
    assert client.put(f"/api/presets/style/{copy['id']}", json={**body_of(copy), "local": LORA}).status_code == 200
    assert listed(client, "style", copy["id"])["local"] == LORA
    assert client.put(f"/api/presets/style/{copy['id']}", json={**body_of(copy), "local": {}}).status_code == 200


def test_the_editor_and_the_engine_share_one_rule(client):
    """What the editor refuses is what the local engine refuses, with the same field word."""
    from bookcreator.images.base import GenerationError
    from bookcreator.images.local import _style_lora

    for change in ({"revision": "main"}, {"file": "style.bin"}, {"repo": "a/b/c"}):
        with pytest.raises(GenerationError):
            _style_lora({**LORA, **change})
    assert _style_lora(LORA)["revision"] == REVISION


def test_a_sample_is_served_only_when_the_file_exists(client, ctx):
    copy = duplicate(client, "style", "storybook")
    assert copy["sample_url"] == "/api/presets/samples/storybook.png"  # the built-in's own picture
    client.put(f"/api/presets/style/{copy['id']}", json={**body_of(copy), "sample": None})
    assert listed(client, "style", copy["id"])["sample_url"] is None
    samples = ctx.presets_dir / "samples"
    samples.mkdir(parents=True)
    (samples / "mine.png").write_bytes(png("red"))
    with_sample = {**body_of(copy), "sample": "samples/mine.png"}
    assert client.put(f"/api/presets/style/{copy['id']}", json=with_sample).status_code == 200
    mine = listed(client, "style", copy["id"])
    assert mine["sample_url"] == "/api/presets/samples/mine.png"
    served = client.get(mine["sample_url"])
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"
    # a sample that names a missing file, or one outside the samples folders, shows nothing
    gone = {**body_of(copy), "sample": "samples/absent.png"}
    client.put(f"/api/presets/style/{copy['id']}", json=gone)
    assert listed(client, "style", copy["id"])["sample_url"] is None
    assert client.get("/api/presets/samples/absent.png").status_code == 404
    assert client.get("/api/presets/samples/..%2Fprefs.yaml").status_code in (400, 404)
    (samples / "notes.txt").write_text("x")
    assert client.get("/api/presets/samples/notes.txt").status_code in (400, 404)


# ------------------------------------------------------------------------ books keep a copy


def story_draft():
    ids = ["b1", "b2"]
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


def pick(store, illustration_id):
    staged = store.root / f"staged-{illustration_id}.png"
    staged.write_bytes(png("red"))
    target = Target(kind="illustration", id=illustration_id)
    candidate = store.add_candidate(target, staged, {"fingerprint": illustration_fingerprint(store, illustration_id)})
    staged.unlink()
    store.select(target.key, candidate.id)


@pytest.fixture
def made(client, ctx):
    """A book made from the user's own style "my-look", with a picture for every scene and the
    cover, and approved references for Max."""
    copy = duplicate(client, "style", "anime-film")
    mine = {**body_of(copy), "id": "my-look", "name": "My look", "prompt": "Original prompt"}
    assert client.put("/api/presets/style/my-look", json=mine).status_code == 200
    response = client.post(
        "/api/books",
        json={"title": "My Book", "format_id": "square-picture-book", "style_id": "my-look", "content_pages": 2},
    )
    assert response.status_code == 200, response.text
    book_id = response.json()["book_id"]
    for name in ("Max", "Zo"):
        client.post(f"/api/books/{book_id}/characters", json={"name": name, "description": "x"})
    store = ctx.open_books[book_id].store
    story = story_draft()
    store.save_revision("story", story)
    pages = [
        Page(
            id=f"page-{n}",
            template="image_above_text",
            panels=[
                Panel(id=f"panel-{n}-1", beat_ids=[story.beats[n - 1].id], illustration_id=f"ill-{n}-1",
                      narration="x", lines=[])
            ],
        )
        for n in (1, 2)
    ]
    illustrations = [
        Illustration(id=f"ill-{n}-1", description=f"Scene {n}", cast=[{"character_id": "max", "outfit": "everyday"}],
                     aspect_ratio=1.613)
        for n in (1, 2)
    ]
    illustrations.append(Illustration(id="cover", kind="cover", description="The cover", aspect_ratio=1.0))
    store.save_revision("plan", PagePlan(pages=pages, illustrations=illustrations))
    store.state.references["max"] = ReferenceSet(
        revision="r1", files={}, hashes={}, fingerprint=reference_inputs_fingerprint(store, "max")
    )
    store.save_state()
    for ill in illustrations:
        pick(store, ill.id)
    return book_id


def book_url(book_id, tail=""):
    return f"/api/books/{book_id}/{tail}".rstrip("/")


def update(client, book_id, kind, dry_run, **extra):
    """A dry run, or the real update with the token of a dry run made just before (as the UI does)."""
    if not dry_run and "token" not in extra:
        extra["token"] = update(client, book_id, kind, True).json().get("token")
    return client.post(book_url(book_id, "preset-update"), json={"kind": kind, "dry_run": dry_run, **extra})


def test_editing_a_preset_never_changes_a_book_that_uses_it(client, ctx, made):
    store = ctx.open_books[made].store
    assert store.spec.style.prompt == "Original prompt"
    mine = listed(client, "style", "my-look")
    assert client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"}).status_code == 200
    payload = client.get(book_url(made)).json()
    assert payload["spec"]["style"]["prompt"] == "Original prompt"
    assert set(payload["statuses"]["illustrations"].values()) == {"fresh"}
    assert payload["statuses"]["references"]["max"] == "fresh"
    # the book said what it was made from, and that the preset has moved on
    info = update(client, made, "style", True).json()
    assert info["preset_id"] == "my-look" and info["exists"] is True and info["differs"] is True


def test_update_from_preset_reports_stale(client, ctx, made):
    store = ctx.open_books[made].store
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt", "name": "My look 2"})

    before = client.get(book_url(made)).json()
    dry = update(client, made, "style", True)
    assert dry.status_code == 200, dry.text
    answer = dry.json()
    assert answer["applied"] is False and answer["differs"] is True
    assert "prompt" in answer["changes"] and "name" in answer["changes"]
    # the pictures of the scenes and the cover go out of date, and Max's references do too
    assert {i["id"] for i in answer["stale"]["illustrations"]} == {"ill-1-1", "ill-2-1", "cover"}
    assert [c["id"] for c in answer["stale"]["characters"]] == ["max"]
    assert answer["stale"]["characters"][0]["name"] == "Max"
    # a dry run changes nothing at all
    assert client.get(book_url(made)).json()["spec"] == before["spec"]
    assert ctx.open_books[made].store.spec.style.prompt == "Original prompt"

    applied = update(client, made, "style", False).json()
    assert applied["applied"] is True
    after = client.get(book_url(made)).json()
    assert after["spec"]["style"]["prompt"] == "Changed prompt" and after["spec"]["style"]["name"] == "My look 2"
    assert set(after["statuses"]["illustrations"].values()) == {"stale"}
    assert after["statuses"]["references"]["max"] == "stale"
    assert store.spec.style.prompt == "Changed prompt"  # saved in book.yaml too
    assert "Changed prompt" in (store.root / "book.yaml").read_text(encoding="utf-8")
    # now the book matches its preset
    again = update(client, made, "style", True).json()
    assert again["differs"] is False and again["stale"] == {"characters": [], "places": [], "illustrations": []}


def test_update_from_preset_lists_the_places_and_things_whose_looks_go_stale(client, ctx, made):
    store = ctx.open_books[made].store
    for name, kind in (("Garden", "place"), ("Teddy", "thing"), ("Shed", "place")):
        assert client.post(book_url(made, "places"), json={"name": name, "kind": kind}).status_code == 200
    for pid in ("garden", "teddy"):  # Shed has no approved look: nothing to go out of date
        store.state.references[pid] = ReferenceSet(
            revision="r1", files={}, hashes={}, fingerprint=reference_inputs_fingerprint(store, pid)
        )
    store.save_state()
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"})

    dry = update(client, made, "style", True).json()
    assert dry["stale"]["places"] == [{"id": "garden", "name": "Garden"}, {"id": "teddy", "name": "Teddy"}]
    assert [c["id"] for c in dry["stale"]["characters"]] == ["max"]
    assert client.get(book_url(made)).json()["statuses"]["references"]["garden"] == "fresh"  # a dry run changes nothing

    assert update(client, made, "style", False).json()["applied"] is True
    after = client.get(book_url(made)).json()["statuses"]["references"]
    assert (after["garden"], after["teddy"], after["shed"]) == ("stale", "stale", "missing")
    assert update(client, made, "style", True).json()["stale"] == {"characters": [], "places": [], "illustrations": []}
    # a format change makes no look stale
    other = update(client, made, "format", True).json()
    assert other["stale"]["places"] == []


def test_updating_only_the_name_makes_nothing_stale(client, ctx, made):
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "name": "Renamed", "description": "New words"})
    answer = update(client, made, "style", True).json()
    assert answer["differs"] is True and answer["stale"] == {"characters": [], "places": [], "illustrations": []}
    assert update(client, made, "style", False).status_code == 200
    assert set(client.get(book_url(made)).json()["statuses"]["illustrations"].values()) == {"fresh"}


def test_the_retired_openai_wording_of_a_style_is_kept_as_stored(client, ctx, made):
    """It is part of every picture's fingerprint: a PUT never changes it, so updating a book from
    the preset cannot make its pictures out of date for nothing."""
    from bookcreator.core.staleness import illustration_fingerprint

    store = ctx.open_books[made].store
    before = (reference_inputs_fingerprint(store, "max"), illustration_fingerprint(store, "ill-1-1"))
    mine = listed(client, "style", "my-look")
    assert mine["openai_prompt"] == ""
    edited = client.put("/api/presets/style/my-look", json={**body_of(mine), "openai_prompt": "watercolour"})
    assert edited.status_code == 200 and edited.json()["openai_prompt"] == ""
    assert listed(client, "style", "my-look")["openai_prompt"] == ""
    answer = update(client, made, "style", True).json()
    assert answer["stale"] == {"characters": [], "places": [], "illustrations": []}
    assert update(client, made, "style", False).status_code == 200
    assert (reference_inputs_fingerprint(store, "max"), illustration_fingerprint(store, "ill-1-1")) == before
    assert set(client.get(book_url(made)).json()["statuses"]["illustrations"].values()) == {"fresh"}

    # a style an older version saved with the wording keeps it, whatever a PUT says
    old = {**body_of(mine), "id": "old-look", "openai_prompt": "soft pastel"}
    (ctx.presets_dir / "styles").mkdir(parents=True, exist_ok=True)
    (ctx.presets_dir / "styles" / "old-look.yaml").write_text(yaml.safe_dump(old), encoding="utf-8")
    kept = client.put("/api/presets/style/old-look", json={**old, "openai_prompt": "", "name": "Renamed"})
    assert kept.status_code == 200 and kept.json()["openai_prompt"] == "soft pastel"
    assert kept.json()["name"] == "Renamed"


def test_a_book_setting_cannot_carry_a_retired_field_into_the_book(client, made):
    changed = client.put(book_url(made, "settings"), json={"generation": {
        "image_provider": "openai", "openai_model": "m", "openai_quality": "high", "text_provider": "anthropic",
    }})  # fmt: skip
    assert changed.status_code == 200, changed.text
    generation = client.get(book_url(made)).json()["spec"]["generation"]
    assert (generation["image_provider"], generation["text_provider"]) == ("local", "local")
    assert "openai_model" not in generation
    assert set(client.get(book_url(made)).json()["statuses"]["illustrations"].values()) == {"fresh"}
    for field in ("style", "characters", "places"):  # the style and the subjects have their own routes
        assert client.put(book_url(made, "settings"), json={field: {}}).status_code in (400, 422)


def test_book_unchanged_when_preset_deleted(client, ctx, made):
    before = client.get(book_url(made)).json()
    assert client.delete("/api/presets/style/my-look").status_code == 200
    assert listed(client, "style", "my-look") is None
    after = client.get(book_url(made)).json()
    assert after["spec"] == before["spec"] and after["statuses"] == before["statuses"]
    assert after["spec"]["style"]["prompt"] == "Original prompt"
    # the book still works from its own copy, and says its preset is gone
    info = update(client, made, "style", True).json()
    assert info["exists"] is False and info["differs"] is False and info["preset_id"] == "my-look"
    refused = update(client, made, "style", False, token="none-was-given-the-preset-is-gone")
    assert refused.status_code == 409 and refused.json()["code"] == "preset_missing"
    assert client.get(book_url(made)).json()["spec"] == before["spec"]
    # and it is closed and reopened the same
    ctx.open_books.pop(made).close()
    reopened = client.post("/api/library/open", json={"path": str(ctx.library.paths()[0])}).json()["book_id"]
    assert client.get(book_url(reopened)).json()["spec"]["style"]["prompt"] == "Original prompt"


def test_a_book_that_is_read_only_is_not_updated(client, ctx, made):
    ctx.open_books[made].store.read_only = True
    response = update(client, made, "style", False)
    assert response.status_code == 409 and response.json()["code"] == "read_only"
    assert update(client, made, "style", True).status_code == 200  # looking is allowed


def test_update_refuses_while_pictures_are_being_made(client, ctx, made):
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"})
    book = ctx.open_books[made]
    book.has_active_jobs = lambda: True  # type: ignore[method-assign]
    response = update(client, made, "style", False)
    assert response.status_code == 409 and response.json()["code"] == "jobs_running"
    assert book.store.spec.style.prompt == "Original prompt"


def test_format_update_replaces_the_formats_settings_and_says_what_changes(client, ctx, made):
    fmt = duplicate(client, "format", "square-picture-book")
    # the book is made from the built-in format; make one from the copy instead
    created = client.post(
        "/api/books",
        json={"title": "Second", "format_id": fmt["id"], "style_id": "storybook", "content_pages": 2},
    ).json()["book_id"]
    store = ctx.open_books[created].store
    assert store.spec.format.typography.body_pt == fmt["typography"]["body_pt"]
    client.put(f"/api/presets/format/{fmt['id']}", json={**body_of(fmt), "typography": {**fmt["typography"], "body_pt": 20}})
    assert store.spec.format.typography.body_pt == fmt["typography"]["body_pt"]  # not yet
    dry = update(client, created, "format", True).json()
    assert dry["differs"] is True and any("typography" in c for c in dry["changes"])
    assert update(client, created, "format", False).json()["applied"] is True
    assert store.spec.format.typography.body_pt == 20
    assert store.spec.page_size in store.spec.format.page_sizes


def test_format_update_is_refused_when_the_book_could_not_keep_its_pages(client, ctx, made):
    fmt = duplicate(client, "format", "square-picture-book")
    created = client.post(
        "/api/books", json={"title": "Third", "format_id": fmt["id"], "style_id": "storybook", "content_pages": 2}
    ).json()["book_id"]
    store = ctx.open_books[created].store
    page = Page(id="page-1", template="image_above_text",
                panels=[Panel(id="panel-1", beat_ids=[], illustration_id="ill-1", narration="", lines=[])])
    store.save_revision("plan", PagePlan(pages=[page], illustrations=[Illustration(id="ill-1", description="x", aspect_ratio=1.0)]))
    narrowed = {**body_of(fmt), "templates": ["full_page_caption"]}
    client.put(f"/api/presets/format/{fmt['id']}", json=narrowed)
    answer = update(client, created, "format", True).json()
    assert answer["blocked"] and "image_above_text" in answer["blocked"]
    refused = update(client, created, "format", False)
    assert refused.status_code == 409 and refused.json()["code"] == "cannot_update"
    assert store.spec.format.templates == fmt["templates"]

    sizes = {**body_of(fmt), "templates": fmt["templates"], "page_sizes": {"other": [100, 100]}, "default_page_size": "other"}
    client.put(f"/api/presets/format/{fmt['id']}", json=sizes)
    assert "page size" in update(client, created, "format", True).json()["blocked"].lower()

    comic = duplicate(client, "format", "a4-comic")
    kind = {**body_of(fmt), **{k: comic[k] for k in ("kind", "page_sizes", "default_page_size", "templates", "comic")}}
    client.put(f"/api/presets/format/{fmt['id']}", json=kind)
    assert "picture book" in update(client, created, "format", True).json()["blocked"].lower()


# ------------------------------------------------- what the author confirmed is what is applied


def test_apply_is_refused_when_the_preset_changed_after_the_dry_run(client, ctx, made):
    store = ctx.open_books[made].store
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "First change"})
    shown = update(client, made, "style", True).json()
    assert shown["token"]
    # the preset is edited while the dialog is open
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Second change"})
    refused = client.post(
        book_url(made, "preset-update"), json={"kind": "style", "dry_run": False, "token": shown["token"]}
    )
    assert refused.status_code == 409 and refused.json()["code"] == "preset_changed"
    assert store.spec.style.prompt == "Original prompt"  # nothing changed
    assert "Original prompt" in (store.root / "book.yaml").read_text(encoding="utf-8")
    # a fresh dry run gives a new token, and that one applies
    fresh = update(client, made, "style", True).json()
    assert fresh["token"] != shown["token"] and "prompt" in fresh["changes"]
    ok = client.post(book_url(made, "preset-update"), json={"kind": "style", "dry_run": False, "token": fresh["token"]})
    assert ok.status_code == 200 and ok.json()["applied"] is True
    assert store.spec.style.prompt == "Second change"


def test_apply_without_a_token_is_refused(client, ctx, made):
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"})
    answer = client.post(book_url(made, "preset-update"), json={"kind": "style", "dry_run": False})
    assert answer.status_code == 422
    assert ctx.open_books[made].store.spec.style.prompt == "Original prompt"


def test_the_token_goes_stale_when_the_books_own_copy_changes(client, ctx, made):
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"})
    shown = update(client, made, "style", True).json()
    # the book's snapshot moves on (an update made in another window)
    store = ctx.open_books[made].store
    store.save_spec(store.spec.model_copy(update={"style": store.spec.style.model_copy(update={"prompt": "Edited here"})}))
    refused = client.post(
        book_url(made, "preset-update"), json={"kind": "style", "dry_run": False, "token": shown["token"]}
    )
    assert refused.status_code == 409 and refused.json()["code"] == "preset_changed"


def test_a_dry_run_never_touches_the_shared_spec(client, ctx, made, monkeypatch):
    """Other requests and the picture jobs read `store.spec` without the write lock, so a dry run
    must not put the unapplied preset there, not even for a moment."""
    from bookcreator.core.store import BookStore
    from bookcreator.services import preset_update

    store = ctx.open_books[made].store
    mine = listed(client, "style", "my-look")
    client.put("/api/presets/style/my-look", json={**body_of(mine), "prompt": "Changed prompt"})

    assigned = []
    real_setattr = BookStore.__setattr__

    def watching(self, name, value):
        if self is store and name == "spec":
            assigned.append(value)
        real_setattr(self, name, value)

    monkeypatch.setattr(BookStore, "__setattr__", watching)
    seen_by_others = []
    real_usable = preset_update._usable

    def usable(*args, **kwargs):
        seen_by_others.append(store.spec.style.prompt)  # what a concurrent reader would see now
        return real_usable(*args, **kwargs)

    monkeypatch.setattr(preset_update, "_usable", usable)
    answer = update(client, made, "style", True).json()
    assert answer["differs"] is True and answer["stale"]["illustrations"]  # it did compute the effect
    assert assigned == []
    assert seen_by_others == ["Original prompt"] * len(seen_by_others) and len(seen_by_others) == 2
