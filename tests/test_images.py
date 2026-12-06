import base64
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from PIL import Image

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
    reference_inputs_fingerprint,
)
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.images.base import GenerationError, ImageRequest, Reference
from bookcreator.images.fake import FakeImageProvider
from bookcreator.images.local import local_capabilities
from bookcreator.images.openai import OpenAIImageProvider
from bookcreator.images.prompts import (
    NO_TEXT,
    aspect_size,
    design_request,
    scene_request,
    view_request,
)
from bookcreator.presets.loader import list_formats, list_styles

KEY = "sk-proj-SECRETKEY1234567890"
OPENAI_CAPS = OpenAIImageProvider.capabilities


# ---------------------------------------------------------------------- helpers


def png_bytes(color="red", size=(8, 6), fmt="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt)
    return out.getvalue()


def ok_response(png=None, **extra) -> httpx.Response:
    body = {"data": [{"b64_json": base64.b64encode(png or png_bytes()).decode()}], **extra}
    return httpx.Response(200, json=body, headers={"x-request-id": "req_123"})


def provider_with(handler, **kwargs) -> tuple[OpenAIImageProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    return OpenAIImageProvider(KEY, "gpt-image-test", "medium", client=client, **kwargs), seen


def text_request(**overrides) -> ImageRequest:
    fields = dict(
        operation="scene", prompt="a cat on a roof", avoid="", references=[], width=1536,
        height=1024, seed=None, options={},
    )  # fmt: skip
    return ImageRequest(**{**fields, **overrides})


def ref_files(tmp_path, names=("a.png", "b.png", "c.png")) -> list[Reference]:
    refs = []
    for i, name in enumerate(names):
        path = tmp_path / name
        path.write_bytes(png_bytes(color=(i * 40, 0, 0)))
        refs.append(Reference(str(path), sha256_file(path), f"char{i}", "face"))
    return refs


# ------------------------------------------------------------------- OpenAI wire


def test_text_only_uses_generations_json():
    provider, seen = provider_with(lambda r: ok_response(usage={"total_tokens": 7}))
    result = provider.generate(text_request())
    assert len(seen) == 1 and seen[0].url == "https://api.openai.com/v1/images/generations"
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert seen[0].headers["content-type"] == "application/json"
    body = json.loads(seen[0].content)
    assert body == {
        "model": "gpt-image-test",
        "prompt": "a cat on a roof",
        "size": "1536x1024",
        "quality": "medium",
        "n": 1,
    }  # no response_format: GPT Image models always return b64_json
    assert (result.width, result.height) == (8, 6)
    assert Image.open(io.BytesIO(result.png)).size == (8, 6)
    assert result.request_id == "req_123" and result.usage == {"total_tokens": 7}
    assert result.provider == "openai" and result.model == "gpt-image-test"
    assert result.settings["endpoint"] == "generations" and result.seed is None


def test_references_use_edits_multipart_in_order(tmp_path):
    refs = ref_files(tmp_path, ("first.png", "second.png", "third.png"))
    provider, seen = provider_with(lambda r: ok_response())
    provider.generate(text_request(references=refs, options={"kinds": ["human"]}))
    request = seen[0]
    assert request.url == "https://api.openai.com/v1/images/edits"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content
    parts = re.findall(rb'name="image\[\]"; filename="([^"]+)"', body)
    assert parts == [b"first.png", b"second.png", b"third.png"]
    # the bytes of each part are the reference file, in the same order
    positions = [body.index(Path(r.path).read_bytes()) for r in refs]
    assert positions == sorted(positions)
    for name, value in (("model", "gpt-image-test"), ("size", "1536x1024"), ("n", "1"),
                        ("quality", "medium"), ("prompt", "a cat on a roof")):  # fmt: skip
        assert re.search(rb'name="%s"\r\n\r\n%s\r\n' % (name.encode(), value.encode()), body)
    assert b"response_format" not in body


def test_unsupported_reference_format_is_converted_to_png(tmp_path):
    path = tmp_path / "photo.bmp"
    path.write_bytes(png_bytes(fmt="BMP"))
    ref = Reference(str(path), sha256_file(path), "max", "photo")
    provider, seen = provider_with(lambda r: ok_response())
    provider.generate(text_request(references=[ref]))
    assert b'filename="photo.png"' in seen[0].content and b"Content-Type: image/png" in seen[0].content


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "auth"), (403, "auth"), (400, "invalid"), (404, "invalid"), (429, "transient"),
     (500, "unknown"), (503, "unknown")],
)  # fmt: skip
def test_status_mapping(status, kind):
    def respond(request):
        return httpx.Response(status, json={"error": {"message": f"nope for {KEY}"}})

    provider, _ = provider_with(respond)
    with pytest.raises(GenerationError) as info:
        provider.generate(text_request())
    assert info.value.kind == kind
    assert KEY not in str(info.value) and "sk-" not in str(info.value)
    assert str(status) in str(info.value)


@pytest.mark.parametrize("code", ["insufficient_quota", "billing_hard_limit_reached"])
def test_no_quota_429_stops_instead_of_retrying(code):
    def respond(request):
        body = {"error": {"message": f"You exceeded your quota ({KEY})", "type": code, "code": code}}
        return httpx.Response(429, json=body)

    provider, _ = provider_with(respond)
    with pytest.raises(GenerationError) as info:
        provider.generate(text_request())
    assert info.value.kind == "auth"  # not retryable: it stops the run
    assert info.value.message.startswith("Your OpenAI account has no remaining quota")
    assert KEY not in info.value.message


def test_ordinary_rate_limit_429_stays_transient():
    def respond(request):
        body = {"error": {"message": "Rate limit reached", "type": "requests", "code": "rate_limit_exceeded"}}
        return httpx.Response(429, json=body)

    provider, _ = provider_with(respond)
    with pytest.raises(GenerationError) as info:
        provider.generate(text_request())
    assert info.value.kind == "transient"


def test_read_timeout_is_unknown_and_connect_error_is_transient():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    def broken(request):
        raise httpx.RemoteProtocolError("closed mid-answer", request=request)

    for handler, kind in ((timeout, "unknown"), (refused, "transient"), (broken, "unknown")):
        provider, _ = provider_with(handler)
        with pytest.raises(GenerationError) as info:
            provider.generate(text_request())
        assert info.value.kind == kind


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"data": [{"b64_json": "!!not base64!!"}]}),
        httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(b"not a png").decode()}]}),
        httpx.Response(200, json={"data": []}),
        httpx.Response(200, json={"oops": 1}),
        httpx.Response(200, content=b"<html>"),
    ],
)
def test_invalid_b64_is_unknown_not_crash(response):
    provider, _ = provider_with(lambda r: response)
    with pytest.raises(GenerationError) as info:
        provider.generate(text_request())
    assert info.value.kind == "unknown"


def test_too_many_references_rejected_before_send():
    def never(request):
        raise AssertionError("the transport must not be called")

    provider, _ = provider_with(never)
    refs = [Reference(f"/nowhere/{i}.png", "0" * 64, f"c{i // 3}", "face") for i in range(17)]
    with pytest.raises(GenerationError) as info:
        provider.generate(text_request(references=refs))
    assert info.value.kind == "invalid" and "17" in str(info.value) and "16" in str(info.value)


def test_missing_or_changed_reference_rejected_before_send(tmp_path):
    def never(request):
        raise AssertionError("the transport must not be called")

    provider, _ = provider_with(never)
    refs = ref_files(tmp_path)
    Path(refs[1].path).write_bytes(png_bytes(color="blue"))  # changed after approval
    with pytest.raises(GenerationError, match="changed after it was approved") as info:
        provider.generate(text_request(references=refs))
    assert info.value.kind == "invalid" and "char1" in str(info.value)
    Path(refs[1].path).unlink()
    with pytest.raises(GenerationError, match="missing") as info:
        provider.generate(text_request(references=refs))
    assert info.value.kind == "invalid"


def test_unsupported_character_kind_is_rejected_by_capabilities():
    provider, _ = provider_with(lambda r: ok_response())
    with pytest.raises(GenerationError, match="robot") as info:
        provider.capabilities.check(text_request(), ["human", "robot"])
    assert info.value.kind == "invalid"
    provider.capabilities.check(text_request(), ["human", "animal", "other"])


def test_size_follows_the_requested_aspect():
    provider, seen = provider_with(lambda r: ok_response())
    for (w, h), size in (((1536, 1024), "1536x1024"), ((1024, 1536), "1024x1536"),
                         ((1000, 1000), "1024x1024"), ((1920, 1080), "1536x1024")):  # fmt: skip
        provider.generate(text_request(width=w, height=h))
        assert json.loads(seen[-1].content)["size"] == size


def test_key_is_never_in_repr_and_needs_a_value():
    provider, _ = provider_with(lambda r: ok_response())
    assert KEY not in repr(provider) and KEY not in str(vars(provider).get("model"))
    with pytest.raises(GenerationError) as info:
        OpenAIImageProvider("", "m", "low")
    assert info.value.kind == "auth"


def test_check_never_generates_and_maps_errors():
    provider, seen = provider_with(lambda r: httpx.Response(200, json={"id": "gpt-image-test"}))
    assert "gpt-image-test" in provider.check()
    assert [(r.method, str(r.url)) for r in seen] == [
        ("GET", "https://api.openai.com/v1/models/gpt-image-test")
    ]
    provider, _ = provider_with(lambda r: httpx.Response(401, json={"error": {"message": KEY}}))
    with pytest.raises(GenerationError) as info:
        provider.check()
    assert info.value.kind == "auth" and KEY not in str(info.value)
    provider, _ = provider_with(lambda r: httpx.Response(404, json={"error": {"message": "x"}}))
    with pytest.raises(GenerationError, match="not available") as info:
        provider.check()
    assert "gpt-image-test" in str(info.value)


def test_release_closes_only_its_own_client():
    provider, _ = provider_with(lambda r: ok_response())
    provider.release()
    assert not provider._client.is_closed  # an injected client belongs to the caller
    owned = OpenAIImageProvider(KEY, "m", "low")
    owned._http()
    client = owned._client
    owned.release()
    assert client.is_closed


def test_import_does_not_load_torch():
    code = (
        "import sys, bookcreator.images.openai, bookcreator.images.prompts, "
        "bookcreator.images.fake, bookcreator.context; "
        "assert 'torch' not in sys.modules and 'diffusers' not in sys.modules"
    )
    subprocess.run([sys.executable, "-I", "-c", code], check=True)


# ------------------------------------------------------------------------ fake


def test_fake_provider_is_deterministic_labels_references_and_fails_on_demand(tmp_path):
    refs = ref_files(tmp_path)
    error = GenerationError("busy", "transient")
    fake = FakeImageProvider(fail={2: error})
    first = fake.generate(text_request(references=refs))
    assert Image.open(io.BytesIO(first.png)).size == (1536, 1024)
    assert first.settings["reference_count"] == 3 and first.provider == "fake"
    with pytest.raises(GenerationError) as info:
        fake.generate(text_request())
    assert info.value is error
    again = fake.generate(text_request(references=refs))
    assert again.png == first.png  # same prompt, same picture
    other = fake.generate(text_request(prompt="a dog"))
    assert other.png != first.png and fake.calls == 4
    fake.release()
    assert fake.released == 1


def test_fake_provider_delay():
    fake = FakeImageProvider(delay=0.05)
    start = time.monotonic()
    fake.generate(text_request(width=64, height=64))
    assert time.monotonic() - start >= 0.05


# -------------------------------------------------------------- request building


def make_png(path: Path, color) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 6), color).save(path)
    return path


def approve(store: BookStore, character_id: str, color="red") -> None:
    rev = f"ref-{color}"
    files, hashes = {}, {}
    for role in ("face", "body", "three_quarter"):
        rel = f"characters/{character_id}/references/{rev}/{role}.png"
        make_png(store.root / rel, color if role == "face" else "blue")
        files[role] = rel
        hashes[role] = sha256_file(store.root / rel)
    store.state.references[character_id] = ReferenceSet(
        revision=rev,
        files=files,
        hashes=hashes,
        fingerprint=reference_inputs_fingerprint(store, character_id),
    )
    store.save_state()


def make_spec(tmp_path, provider="openai", **max_overrides) -> BookSpec:
    styles = list_styles(tmp_path / "user")
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    style = styles[0].model_copy(update={"openai_prompt": "Gentle OpenAI tweak.", "avoid": "gore"})
    return BookSpec(
        id="my-book",
        title="My Book",
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out"),
        characters=[
            Character(
                id="max", name="Max", description="A tall boy with red hair",
                outfits={"everyday": "a green jumper", "pj": "blue pyjamas"}, **max_overrides,
            ),
            Character(id="leo", name="Leo", description="A small yellow dog", kind="animal"),
            Character(id="zoe", name="Zoe", description="A girl with braids"),
        ],
        style=style,
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic",
            image_provider=provider,
            openai_model="gpt-image-1",
            local_engine="sdxl",
        ),
    )  # fmt: skip


def make_plan() -> PagePlan:
    both = [CastMember(character_id="max", outfit="pj"), CastMember(character_id="leo", outfit="everyday")]
    return PagePlan(
        pages=[
            Page(id="pg1", template="image_above_text",
                 panels=[Panel(id="pn1", beat_ids=["b1"], illustration_id="ill-both")]),
            Page(id="pg2", template="image_above_text",
                 panels=[Panel(id="pn2", beat_ids=["b2"], illustration_id="ill-zoe")]),
        ],
        illustrations=[
            Illustration(id="ill-both", description="Max and Leo splash in a puddle", cast=both, aspect_ratio=1.5),
            Illustration(id="ill-zoe", description="Zoe reads under a tree",
                         cast=[CastMember(character_id="zoe", outfit="everyday")], aspect_ratio=0.75),
            Illustration(id="cover", kind="cover", description="Max and Leo wave", cast=both, aspect_ratio=1.0),
            Illustration(id="empty", description="An empty meadow", aspect_ratio=1.5),
        ],
    )  # fmt: skip


@pytest.fixture
def store(tmp_path):
    spec = make_spec(tmp_path)
    s = BookStore.create(tmp_path / "book", spec)
    s.save_revision("plan", make_plan())
    approve(s, "max")
    approve(s, "leo", "orange")
    approve(s, "zoe", "pink")
    yield s
    s.close()


def test_scene_request_includes_every_cast_member_labeled(store):
    request = scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)
    assert len(request.references) == 6
    assert {r.character_id for r in request.references} == {"max", "leo"}
    assert [(r.character_id, r.role) for r in request.references] == [
        ("max", "face"), ("max", "body"), ("max", "three_quarter"),
        ("leo", "face"), ("leo", "body"), ("leo", "three_quarter"),
    ]  # fmt: skip
    for ref in request.references:
        assert Path(ref.path).is_absolute() and ref.sha256 == sha256_file(Path(ref.path))
    p = request.prompt
    assert "Reference image 1: max — face; Reference image 2: max — full body;" in p
    assert "Reference image 4: leo — face" in p and "Reference image 6: leo — three-quarter view" in p
    assert "max (Max, human): A tall boy with red hair" in p and "blue pyjamas" in p
    assert "leo (Leo, animal): A small yellow dog" in p and "Max and Leo splash in a puddle" in p
    assert p.endswith(NO_TEXT)
    assert request.operation == "scene" and (request.width, request.height) == (1536, 1024)
    assert request.options["fingerprint"] == illustration_fingerprint(store, "ill-both")
    assert request.options["kinds"] == ["animal", "human"]
    json.dumps(request.to_dict())  # crosses to the GPU worker as JSON
    assert ImageRequest.from_dict(request.to_dict()) == request


def test_scene_request_works_end_to_end_with_openai_edits(store):
    request = scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)
    provider, seen = provider_with(lambda r: ok_response())
    provider.generate(request)
    assert len(re.findall(rb'name="image\[\]"', seen[0].content)) == 6
    assert request.prompt.encode() in seen[0].content


def test_scene_request_blocks_unapproved_character(store):
    del store.state.references["leo"]
    with pytest.raises(BookError, match="Leo") as info:
        scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)
    assert "approved" in str(info.value)


def test_scene_request_blocks_stale_references(store):
    spec = store.spec.model_copy(deep=True)
    spec.characters[0].description = "Now with a blue beard"
    store.save_spec(spec)
    with pytest.raises(BookError, match="Max") as info:
        scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)
    assert "again" in str(info.value)
    scene_request(store.spec, store, "ill-zoe", capabilities=OPENAI_CAPS)  # others are unaffected


def test_scene_request_blocks_incomplete_or_changed_reference_files(store):
    del store.state.references["max"].files["body"]
    with pytest.raises(BookError, match="Max.*body"):
        scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)
    approve(store, "max")
    make_png(store.root / store.state.references["max"].files["face"], "black")
    with pytest.raises(BookError, match="Max.*changed after it was approved"):
        scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS)


def test_scene_request_cover_and_empty_cast(store):
    cover = scene_request(store.spec, store, "cover", capabilities=OPENAI_CAPS)
    assert cover.operation == "cover" and len(cover.references) == 6
    assert cover.prompt.endswith(NO_TEXT) and (cover.width, cover.height) == (1024, 1024)
    empty = scene_request(store.spec, store, "empty", capabilities=OPENAI_CAPS)
    assert empty.references == [] and empty.prompt.endswith(NO_TEXT)
    portrait = scene_request(store.spec, store, "ill-zoe", capabilities=OPENAI_CAPS)
    assert (portrait.width, portrait.height) == (1024, 1536)
    with pytest.raises(BookError, match="nope"):
        scene_request(store.spec, store, "nope", capabilities=OPENAI_CAPS)


def test_scene_request_openai_prompt_and_avoid_are_inline_and_local_uses_roles(store):
    request = scene_request(store.spec, store, "ill-zoe", capabilities=OPENAI_CAPS)
    assert "Gentle OpenAI tweak." in request.prompt and "Avoid: gore" in request.prompt
    assert request.prompt.endswith(NO_TEXT) and request.avoid == "gore"

    local = store.spec.model_copy(deep=True)
    local.generation.image_provider = "local"
    request = scene_request(local, store, "ill-both", roles=["face"], capabilities=local_capabilities(""))
    assert [(r.character_id, r.role) for r in request.references] == [("max", "face"), ("leo", "face")]
    assert "Gentle OpenAI tweak." not in request.prompt and "Avoid:" not in request.prompt
    assert request.avoid == "gore" and request.prompt.endswith(NO_TEXT)
    assert (request.width % 64, request.height % 64) == (0, 0)


def test_design_request_asks_for_one_figure_and_no_text(store):
    request = design_request(store.spec, store, "max")
    assert request.operation == "design" and request.references == []
    assert "ONE single figure" in request.prompt and "No character sheet" in request.prompt
    assert "plain light grey background, no scenery" in request.prompt and "a green jumper" in request.prompt
    assert request.prompt.endswith(NO_TEXT)
    assert request.options["fingerprint"] == reference_inputs_fingerprint(store, "max")
    assert request.options["kinds"] == ["human"] and (request.width, request.height) == (1024, 1536)


def photo_store(tmp_path, provider, **max_overrides):
    spec = make_spec(tmp_path, provider, **max_overrides)
    source = make_png(tmp_path / "me.jpg", "tan")
    store = BookStore.create(tmp_path / "photo-book", spec)
    rel = store.import_photo("max", source)
    spec = store.spec.model_copy(deep=True)
    spec.characters[0].photos = [rel]
    store.save_spec(spec)
    return store


def test_photos_not_sent_to_openai_without_opt_in(tmp_path):
    with photo_store(tmp_path, "openai") as store:
        request = design_request(store.spec, store, "max")
        assert request.references == [] and "Reference image" not in request.prompt
    with photo_store(tmp_path / "b", "openai", use_photos_with_openai=True) as store:
        request = design_request(store.spec, store, "max")
        assert [(r.character_id, r.role) for r in request.references] == [("max", "photo")]
        assert "Reference image 1: max — photo of the real person" in request.prompt
        assert request.prompt.endswith(NO_TEXT)
    with photo_store(tmp_path / "c", "local") as store:  # local never leaves the machine
        assert len(design_request(store.spec, store, "max").references) == 1


def test_view_request_only_canonical_reference(store, tmp_path):
    staged = make_png(tmp_path / "design.png", "purple")
    candidate = store.add_candidate(Target(kind="design", id="max"), staged, {})
    other = store.add_candidate(Target(kind="design", id="max"), make_png(tmp_path / "d2.png", "teal"), {})
    request = view_request(store.spec, store, "max", candidate.id, "body")
    assert len(request.references) == 1 and other.id != candidate.id
    ref = request.references[0]
    assert (ref.character_id, ref.role) == ("max", "canonical")
    assert ref.path == str(store.path(candidate.path)) and ref.sha256 == candidate.fingerprint
    assert "Reference image 1: max — approved design" in request.prompt
    assert "whole body" in request.prompt and "ONE single figure" in request.prompt
    assert request.prompt.endswith(NO_TEXT) and request.operation == "view"
    assert request.options["role"] == "body"
    face = view_request(store.spec, store, "max", candidate.id, "face")
    assert "close-up head-and-shoulders portrait, face fills most of the frame" in face.prompt
    assert (face.width, face.height) == (1024, 1024)
    # every view asks for the plain background in the same words, and the body views are not
    # asked for a close-up
    for request in (face, request):
        assert "plain light grey background, no scenery" in request.prompt
    assert "close-up" not in view_request(store.spec, store, "max", candidate.id, "three_quarter").prompt
    with pytest.raises(BookError, match="cnope"):
        view_request(store.spec, store, "max", "cnope", "face")


def test_scene_fingerprint_matches_a_candidate_stored_with_it(store, tmp_path):
    request = scene_request(store.spec, store, "ill-zoe", capabilities=OPENAI_CAPS)
    target = Target(kind="illustration", id="ill-zoe")
    candidate = store.add_candidate(
        target, make_png(tmp_path / "s.png", "green"), {"fingerprint": request.options["fingerprint"]}
    )
    store.select(target.key, candidate.id)
    assert illustration_status(store, "ill-zoe") == "fresh"


def test_aspect_size():
    assert aspect_size(1.5, "openai") == (1536, 1024)
    assert aspect_size(0.75, "openai") == (1024, 1536)
    assert aspect_size(1.0, "openai") == (1024, 1024)
    assert aspect_size(1.1, "openai") == (1024, 1024)
    for aspect in (0.3, 0.75, 1.0, 1.5, 4.0):
        w, h = aspect_size(aspect, "local")
        assert w % 64 == 0 and h % 64 == 0 and 512 <= w <= 1536 and 512 <= h <= 1536
    assert aspect_size(1.0, "local") == (1024, 1024)


def test_scene_prompt_calls_a_non_default_outfit_a_change_of_clothes(store):
    prompt = scene_request(store.spec, store, "ill-both", capabilities=OPENAI_CAPS).prompt  # Max in pyjamas, Leo as usual
    assert "Wearing (pj), a change of clothes from the reference images: blue pyjamas" in prompt
    assert "Wearing (everyday): " in prompt  # Leo keeps the outfit of his references
    assert "same face, body and identity" in prompt
    # no longer demands the references' outfit from a character who is wearing something else
    assert "colours and outfit" not in prompt
    assert "keeps the outfit shown in its references" in prompt

    plain = scene_request(store.spec, store, "ill-zoe", capabilities=OPENAI_CAPS).prompt  # everyone in the default outfit
    assert "change of clothes" not in plain and "same face, hair, body shape, colours and outfit" in plain


def test_the_wording_is_provider_neutral_and_the_fingerprints_do_not_move(store, tmp_path):
    """The stronger wording applies to OpenAI and the local engine alike, and changing wording
    alone is not a reason to call every picture out of date (PROMPT_VERSION is not bumped)."""
    from bookcreator.core.staleness import PROMPT_VERSION

    assert PROMPT_VERSION == 1
    openai = design_request(store.spec, store, "max")
    local_spec = store.spec.model_copy(update={"generation": store.spec.generation.model_copy(update={"image_provider": "local"})})
    local = design_request(local_spec, store, "max")
    for request in (openai, local):
        assert "plain light grey background, no scenery" in request.prompt
        assert "light background" not in request.prompt.replace("light grey background", "")
