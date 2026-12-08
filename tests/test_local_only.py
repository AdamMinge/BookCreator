"""BookCreator is local only: no paid provider, no API key, no money, and old books still open
with their pictures exactly as up to date as they were."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import (
    BookSpec,
    CastMember,
    Character,
    GenerationSettings,
    Illustration,
    Page,
    PagePlan,
    Panel,
    ReferenceSet,
    StoryInputs,
    Target,
)
from bookcreator.core.staleness import (
    illustration_fingerprint,
    illustration_status,
    reference_input_parts,
    reference_inputs_fingerprint,
    references_status,
)
from bookcreator.core.staleness_view import StalenessView
from bookcreator.core.store import BOOK_FILE, BookStore, sha256_file
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

SRC = Path(__file__).resolve().parents[1] / "src" / "bookcreator"
PAID = re.compile(r"anthropic|openai|codex", re.IGNORECASE)

# The only files that may still name a paid provider: the migration of old books and prefs
# (models), and the staleness code that reads what an old book recorded (the photo rule of a
# picture made under OpenAI and the subject's old consent it reads, the recorded provider, the
# style's old OpenAI wording that is part of the style's fingerprint).
ALLOWED = {
    "core/models.py",
    "core/staleness.py",
    "core/staleness_view.py",
    "core/subjects.py",
}


def test_only_the_migration_and_the_staleness_code_name_a_paid_provider():
    hits: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*")):
        rel = path.relative_to(SRC).as_posix()
        if not path.is_file() or rel.startswith("web_dist/") or "__pycache__" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # fonts and pictures
        found = [line.strip() for line in text.splitlines() if PAID.search(line)]
        if found:
            hits[rel] = found
    assert set(hits) <= ALLOWED, {k: v for k, v in hits.items() if k not in ALLOWED}


def test_the_paid_provider_code_is_gone():
    for gone in ("text/anthropic.py", "text/openai.py", "text/codex.py", "text/ollama.py",
                 "images/openai.py", "settings/secrets.py"):
        assert not (SRC / gone).exists(), gone


def test_the_app_reads_nothing_from_the_keyring_and_imports_no_paid_library():
    code = (
        "import sys, bookcreator.app, bookcreator.api.server, bookcreator.context;"
        "print(sorted(m for m in ('keyring', 'anthropic', 'openai') if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_no_paid_package_is_a_dependency():
    text = (SRC.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    dependencies = text.split("[project.optional-dependencies]")[0]
    assert not PAID.search(dependencies)
    assert '"keyring' not in dependencies  # the key store is gone; `uvx keyring` removes old keys


# ----------------------------------------------------------------------- the API


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config"
    ctx = AppContext(
        config_dir=config,
        prefs=Preferences(books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache")),
        library=Library(config),
        presets_dir=config / "presets",
    )
    headers = {"X-BookCreator-Token": "t"}
    with TestClient(create_app(ctx, "t", 5555, web_dist=tmp_path / "nope"),
                    base_url="http://127.0.0.1:5555", headers=headers) as c:
        yield c
    ctx.shutdown()


def test_no_route_accepts_or_returns_an_api_key(client):
    for name in ("openai_api_key", "anthropic_api_key"):
        assert client.put(f"/api/secrets/{name}", json={"value": "sk-abcdef1234"}).status_code in (404, 405)
        assert client.delete(f"/api/secrets/{name}").status_code in (404, 405)
    assert client.get("/api/secrets").status_code in (404, 405)
    schema = client.app.openapi()
    paths = " ".join(schema["paths"])
    assert "secret" not in paths
    assert not re.search(r"api_key|secret", str(schema.get("components", {})), re.IGNORECASE)


def test_settings_carry_no_paid_option(client):
    shown = client.get("/api/settings").json()
    assert not [key for key in shown if PAID.search(key)]
    assert (shown["text_provider"], shown["image_provider"]) == ("local", "local")


# ------------------------------------------------------------------- an old book

def _png(path: Path, color: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 6), color).save(path)
    return path


def _old_openai_book(tmp_path) -> Path:
    """A book made under OpenAI before this version: Max has a photo he never shared with OpenAI,
    his references, a design and a scene were made by OpenAI, and the book.yaml names the paid
    providers and carries the OpenAI settings."""
    styles = list_styles(tmp_path / "user")
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    spec = BookSpec(
        id="old-book",
        title="Old Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[Character(id="max", name="Max", description="A tall boy")],
        style=styles[0],
        format=fmt,
        generation=GenerationSettings(local_engine=""),
    )
    root = tmp_path / "book"
    store = BookStore.create(root, spec)
    rel = store.import_photo("max", _png(tmp_path / "max.png", "red"))
    store.save_spec(store.spec.model_copy(update={
        "characters": [store.spec.characters[0].model_copy(update={"photos": [rel]})]
    }))
    files, hashes = {}, {}
    for role in ("canonical", "face", "body", "three_quarter"):
        file = f"characters/max/references/r1/{role}.png"
        _png(root / file, "blue")
        files[role], hashes[role] = file, sha256_file(root / file)
    store.state.references["max"] = ReferenceSet(
        revision="r1", files=files, hashes=hashes,
        fingerprint=reference_inputs_fingerprint(store, "max", "openai"),
        inputs=reference_input_parts(store, "max", "openai"),
        provider="openai",
    )
    store.save_state()
    store.add_candidate(
        Target(kind="design", id="max"), _png(tmp_path / "design.png", "green"),
        {"provider": "openai", "fingerprint": reference_inputs_fingerprint(store, "max", "openai")},
    )
    store.save_revision("plan", PagePlan(
        pages=[Page(id="pg1", template="image_above_text",
                    panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-1")])],
        illustrations=[Illustration(id="ill-1", description="Max climbs a hill",
                                    cast=[CastMember(character_id="max", outfit="everyday")],
                                    aspect_ratio=1.5)],
    ))
    scene = store.add_candidate(
        Target(kind="illustration", id="ill-1"), _png(tmp_path / "scene.png", "yellow"),
        {"provider": "openai", "fingerprint": illustration_fingerprint(store, "ill-1")},
    )
    store.select("illustration/ill-1", scene.id)
    store.close()
    # what an older BookCreator wrote
    data = yaml.safe_load((root / BOOK_FILE).read_text(encoding="utf-8"))
    data["generation"].update(
        text_provider="anthropic", text_model="llama3.1", image_provider="openai",
        openai_model="gpt-image-2.5-flare", openai_quality="medium",
    )
    data["characters"][0]["use_photos_with_openai"] = False
    (root / BOOK_FILE).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return root


def _staleness(store: BookStore) -> tuple:
    view = StalenessView(store)
    return (
        references_status(store, "max"),
        illustration_status(store, "ill-1"),
        reference_inputs_fingerprint(store, "max", "openai"),
        illustration_fingerprint(store, "ill-1"),
        [view.candidate_is_stale(c) for c in store.all_candidates()],
    )


def test_an_old_openai_book_opens_as_local_and_nothing_reads_as_out_of_date(tmp_path):
    root = _old_openai_book(tmp_path)
    with BookStore.open(root) as store:
        generation = store.spec.generation
        assert (generation.text_provider, generation.image_provider) == ("local", "local")
        assert generation.text_model is None  # an Ollama-era name: the chosen story model
        assert not [k for k in generation.model_dump() if PAID.search(k)]
        loaded = _staleness(store)
        assert loaded[:2] == ("fresh", "fresh")
        assert loaded[4] == [False, False]  # the old design is judged as it was made
        store.save_spec(store.spec.model_copy(deep=True))  # the next save
    saved = yaml.safe_load((root / BOOK_FILE).read_text(encoding="utf-8"))
    assert "openai_model" not in saved["generation"] and "openai_quality" not in saved["generation"]
    assert (saved["generation"]["text_provider"], saved["generation"]["image_provider"]) == ("local", "local")
    # kept: it decides whether Max's photo shaped the pictures OpenAI made
    assert saved["characters"][0]["use_photos_with_openai"] is False
    with BookStore.open(root) as store:
        assert _staleness(store) == loaded


def test_a_new_design_in_an_old_openai_book_uses_the_photos_and_is_up_to_date(tmp_path):
    from bookcreator.images.prompts import design_request

    root = _old_openai_book(tmp_path)
    with BookStore.open(root) as store:
        request = design_request(store.spec, store, "max")
        assert len(request.references) == 1  # the photo: it stays on this computer
        made = store.add_candidate(
            Target(kind="design", id="max"), _png(tmp_path / "new.png", "purple"),
            {"provider": "local", "fingerprint": request.options["fingerprint"]},
        )
        assert StalenessView(store).candidate_is_stale(made) is False
        assert references_status(store, "max") == "fresh"  # the old approval, judged as made


@pytest.mark.parametrize("old", ["anthropic", "openai", "codex", "ollama", "local"])
def test_every_old_text_provider_loads_as_local(old):
    generation = GenerationSettings.model_validate(
        {"text_provider": old, "image_provider": "openai", "openai_model": "m", "local_engine": ""}
    )
    assert (generation.text_provider, generation.image_provider) == ("local", "local")


def test_a_candidate_that_names_no_known_provider_is_judged_and_approved_as_local(tmp_path):
    """One rule (`staleness.made_with`) for staleness and approval: a candidate whose provider is
    not one a book can use (a test's fake) was made now, locally, whatever the old references
    were made under."""
    from bookcreator.core.staleness import made_with

    root = _old_openai_book(tmp_path)
    with BookStore.open(root) as store:
        assert made_with(store.spec, {"provider": "fake"}) == "local"
        assert made_with(store.spec, {}) == "local"
        assert made_with(store.spec, {"provider": "openai"}) == "openai"
        local = reference_inputs_fingerprint(store, "max", "local")
        old = reference_inputs_fingerprint(store, "max", "openai")
        assert local != old  # Max's photo counts locally only
        view = StalenessView(store)
        target = Target(kind="design", id="max")
        fresh = store.add_candidate(target, _png(tmp_path / "f.png", "pink"), {"provider": "fake", "fingerprint": local})
        stale = store.add_candidate(target, _png(tmp_path / "s.png", "grey"), {"provider": "fake", "fingerprint": old})
        assert (view.candidate_is_stale(fresh), view.candidate_is_stale(stale)) == (False, True)
