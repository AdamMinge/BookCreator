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
    drawn_as,
    four_legged,
    species_of,
    scene_request,
    view_request,
    what_it_is,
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
    assert "Reference image 1: Max, the person — face; Reference image 2: Max, the person — full body;" in p
    assert "Reference image 4: Leo, the animal — face" in p
    assert "Reference image 6: Leo, the animal — three-quarter view" in p
    assert "- Max — a person: A tall boy with red hair" in p and "blue pyjamas" in p
    assert "- Leo — an animal: A small yellow dog" in p and "Max and Leo splash in a puddle" in p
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
        assert "Reference image 1: Max, the person — photo of the real person" in request.prompt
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
    assert "Reference image 1: Max, the person — approved design" in request.prompt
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
    leo = next(line for line in prompt.splitlines() if line.startswith("- Leo"))
    assert "change of clothes" not in leo  # Leo (a real animal, in no clothes) is as in his references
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


# ------------------------------------------- the cast: names, what each one is, nobody else

RUBY_LOOKS = "A golden retriever dog with a golden coat"


def wr_spec(tmp_path, provider="openai", ruby_body="real", places=()) -> BookSpec:
    """Wika (a human, with a Polish description and no `looks`), Ruby (an animal with `looks`)
    and Max (a human whose id is a word inside "maximum")."""
    spec = make_spec(tmp_path, provider)
    return spec.model_copy(update={
        "characters": [
            Character(id="wika", name="Wika", description="Dziewczynka z warkoczykami",
                      outfits={"everyday": "a yellow raincoat"}),
            Character(id="ruby", name="Ruby", kind="animal", description="Dog Girl - Golden Retriever",
                      looks=RUBY_LOOKS, animal_body=ruby_body, outfits={"everyday": "a red scarf"}),
            Character(id="max", name="Max", description="A tall boy with red hair"),
        ],
        "places": list(places),
    })  # fmt: skip


def wr_plan(*extra: Illustration) -> PagePlan:
    def ill(iid, description, *ids, kind="scene"):
        return Illustration(id=iid, kind=kind, description=description, aspect_ratio=1.0,
                            cast=[CastMember(character_id=c, outfit="everyday") for c in ids])  # fmt: skip

    illustrations = [
        ill("both", "wika and ruby slide down together, laughing", "wika", "ruby"),
        ill("dog", "ruby sniffs the flowers by wika's swing", "ruby"),
        ill("nobody", "An empty meadow"),
        ill("speed", "ruby runs to maximum speed past Max and RUBY", "ruby", "max"),
        ill("cover", "wika hugs ruby", "wika", "ruby", kind="cover"),
        *extra,
    ]
    pages = [
        Page(id=f"pg{n}", template="image_above_text",
             panels=[Panel(id=f"pn{n}", beat_ids=[f"b{n}"], illustration_id=i.id)])
        for n, i in enumerate(illustrations, 1)
    ]  # fmt: skip
    return PagePlan(pages=pages, illustrations=illustrations)


@pytest.fixture
def wr(tmp_path):
    s = BookStore.create(tmp_path / "wr-book", wr_spec(tmp_path))
    s.save_revision("plan", wr_plan())
    for cid in ("wika", "ruby", "max"):
        approve(s, cid)
    yield s
    s.close()


def wr_prompt(store, iid) -> str:
    return scene_request(store.spec, store, iid, capabilities=OPENAI_CAPS).prompt


def test_what_it_is_reads_the_first_words_of_looks_and_falls_back_to_the_kind():
    def c(kind="human", looks="", name="Ruby"):
        return Character(id="c", name=name, kind=kind, looks=looks)

    assert what_it_is(c("animal", "A young golden retriever dog with a soft wavy golden coat")) == (
        "a golden retriever dog"
    )
    assert what_it_is(c("animal", RUBY_LOOKS)) == "a golden retriever dog"
    assert what_it_is(c(looks="A seven-year-old girl, small for her age, with two braids.")) == "a girl"
    assert what_it_is(c(looks="A tall slender woman in a long coat")) == "a woman"
    assert what_it_is(c("animal", "An orange cat; a white tip on its tail")) == "an orange cat"
    assert what_it_is(c("animal", "Ruby is a fluffy little puppy who loves sticks")) == "a puppy"
    assert what_it_is(c("other", "A unicorn of shining silver")) == "a unicorn"  # the article is kept
    # Looks that do not start like "a ..." say nothing reliable about what it is: the kind says it.
    assert what_it_is(c("animal", "Golden fur, floppy ears and a red collar.")) == "an animal"
    assert what_it_is(c(looks="Has two braids and a yellow raincoat")) == "a person"
    assert what_it_is(c("human")) == "a person"
    assert what_it_is(c("animal")) == "an animal"
    assert what_it_is(c("other")) == "a character"
    # A long run of words before the first break keeps only its last few (the noun ends it).
    long = "A cheerful round-faced freckled red-haired curly little girl wearing a hat"
    assert what_it_is(c(looks=long)) == "a red-haired curly little girl"


def test_drawn_as_puts_what_it_is_before_the_looks_and_falls_back_to_the_description():
    ruby = Character(id="ruby", name="Ruby", kind="animal", description="Pies", looks=RUBY_LOOKS + ".")
    assert drawn_as(ruby) == f"a golden retriever dog: {RUBY_LOOKS}"
    plain = Character(id="wika", name="Wika", description="Dziewczynka z warkoczykami.")
    assert drawn_as(plain) == "a person: Dziewczynka z warkoczykami"
    assert drawn_as(Character(id="x", name="X", kind="other")) == "a character"


def test_scene_prompt_introduces_characters_by_name_and_what_they_are(wr):
    p = wr_prompt(wr, "both")
    assert f"- Ruby — a golden retriever dog: {RUBY_LOOKS}." in p
    assert "- Wika — a person: Dziewczynka z warkoczykami." in p  # no looks: the description
    assert "- ruby (Ruby, animal)" not in p and "(Ruby, animal)" not in p and "(Wika, human)" not in p


def test_scene_prompt_states_exact_cast(wr):
    p = wr_prompt(wr, "both")
    assert (
        "Exactly 2 characters in this picture: Wika (a person) and Ruby (a golden retriever dog). "
        "Wika is the only person in it."
    ) in p
    dog = wr_prompt(wr, "dog")
    assert "Exactly 1 character in this picture: Ruby (a golden retriever dog)." in dog
    assert "There are no people in this picture." in dog and "only person" not in dog
    nobody = wr_prompt(wr, "nobody")
    assert "There are no characters and no people in this picture." in nobody
    assert "Exactly" not in nobody
    # covers and back covers follow the same rules
    assert "Exactly 2 characters in this picture" in wr_prompt(wr, "cover")
    # two people
    spec = wr.spec.model_copy(deep=True)
    wr.save_revision("plan", wr_plan(Illustration(
        id="three", description="all three", aspect_ratio=1.0,
        cast=[CastMember(character_id=c, outfit="everyday") for c in ("wika", "max", "ruby")],
    )))  # fmt: skip
    three = scene_request(spec, wr, "three", capabilities=OPENAI_CAPS).prompt
    assert "Exactly 3 characters in this picture: Wika (a person), Max (a person) and Ruby" in three
    assert "Wika and Max are the only people in it." in three


def test_real_animal_line(wr, tmp_path):
    p = wr_prompt(wr, "both")
    line = next(line for line in p.splitlines() if line.startswith("- Ruby"))
    assert (
        "Ruby is a real golden retriever dog: on four legs, with a dog's head, body and paws, "
        "and no clothes."
    ) in line
    assert "Wearing" not in line  # a real animal wears no outfit...
    assert line.endswith("and no clothes. Accessories: a red scarf")  # ...but keeps what it has on
    assert "Wearing (everyday): a yellow raincoat" in p  # Wika keeps her outfit line

    with BookStore.create(tmp_path / "storybook", wr_spec(tmp_path, ruby_body="storybook")) as s:
        s.save_revision("plan", wr_plan())
        for cid in ("wika", "ruby", "max"):
            approve(s, cid)
        story = wr_prompt(s, "both")
    assert "Ruby is a real" not in story and "on four legs" not in story and "no clothes" not in story
    assert f"- Ruby — a golden retriever dog: {RUBY_LOOKS}. Wearing (everyday): a red scarf" in story


def test_ids_become_names_whole_words_only(wr):
    p = wr_prompt(wr, "speed")
    assert "A picture-book scene: Ruby runs to maximum speed past Max and Ruby" in p
    assert "Ruby slide" not in wr_prompt(wr, "dog")  # only that picture's own words
    assert "Ruby sniffs the flowers by wika's swing" in wr_prompt(wr, "dog")  # not in the cast: as is
    assert "A picture-book scene: Wika and Ruby slide down together, laughing" in wr_prompt(wr, "both")
    assert "A picture-book cover illustration with a clear focal point: Wika hugs Ruby" in wr_prompt(wr, "cover")


def test_reference_labels_use_names(wr):
    p = wr_prompt(wr, "both")
    assert "Reference image 1: Wika, the person — face; Reference image 2: Wika, the person — full body;" in p
    assert "Reference image 4: Ruby, the dog — face" in p
    assert not re.search(r"Reference images? \d+: (wika|ruby)\b", p)


def test_design_prompt_uses_looks_and_body_line(wr):
    ruby = design_request(wr.spec, wr, "ruby").prompt
    assert f"Character design of Ruby, a golden retriever dog: {RUBY_LOOKS}." in ruby
    assert "Ruby is a real golden retriever dog: on four legs" in ruby
    assert "Accessories: a red scarf" in ruby and "Outfit (" not in ruby and "full outfit" not in ruby
    assert "ONE single figure" in ruby and "plain light grey background, no scenery" in ruby
    wika = design_request(wr.spec, wr, "wika").prompt
    assert "Character design of Wika, a person: Dziewczynka z warkoczykami." in wika
    assert "Outfit (everyday): a yellow raincoat" in wika and "on four legs" not in wika


def test_view_prompt_uses_looks_and_body_line(wr, tmp_path):
    candidate = wr.add_candidate(Target(kind="design", id="ruby"), make_png(tmp_path / "r.png", "gold"), {})
    ruby = view_request(wr.spec, wr, "ruby", candidate.id, "body").prompt
    assert "Reference image 1: Ruby, the dog — approved design" in ruby
    assert f"Draw Ruby, a golden retriever dog: {RUBY_LOOKS}." in ruby
    assert "Ruby is a real golden retriever dog: on four legs" in ruby
    assert "Accessories: a red scarf" in ruby and "Outfit (" not in ruby
    assert "same face, body and colours" in ruby and "outfit" not in ruby.lower()
    candidate = wr.add_candidate(Target(kind="design", id="wika"), make_png(tmp_path / "w.png", "pink"), {})
    wika = view_request(wr.spec, wr, "wika", candidate.id, "face").prompt
    assert "Draw Wika, a person: Dziewczynka z warkoczykami." in wika
    assert "same face, hair, body, colours and outfit" in wika and "Outfit (everyday): a yellow raincoat" in wika


def test_empty_looks_falls_back_to_description(wr):
    p = wr_prompt(wr, "both")
    assert "Wika — a person: Dziewczynka z warkoczykami" in p
    assert "Dog Girl" not in p  # Ruby has looks: her description is not used


def test_a_full_scene_prompt_stays_short(tmp_path):
    """Three characters with long `looks` and two places fit the local engine's text length."""
    from bookcreator.core.models import Place

    looks = ("A young golden retriever dog with a soft wavy golden coat, floppy ears, dark brown "
             "eyes, a black nose, a feathery tail that never stops wagging, big soft paws and a red "
             "collar with a small round silver tag; slim and quick, always bouncing about on the "
             "grass in the park, chasing every ball and leaf that blows past. ")  # fmt: skip
    assert 290 <= len(looks) <= 320
    spec = wr_spec(tmp_path, "local", places=[
        Place(id="hill", name="Hill", description="A grassy hill with a long red slide on top and an old oak tree beside it."),
        Place(id="sled", name="Sled", kind="thing", description="A small wooden sled with red runners and a rope."),
    ])  # fmt: skip
    spec.characters = [c.model_copy(update={"looks": looks}) for c in spec.characters]
    with BookStore.create(tmp_path / "long", spec) as s:
        s.save_revision("plan", wr_plan(Illustration(
            id="full", description="wika, max and ruby slide down the hill together on the sled, laughing",
            aspect_ratio=1.5, places=["hill", "sled"],
            cast=[CastMember(character_id=c, outfit="everyday") for c in ("wika", "max", "ruby")],
        )))  # fmt: skip
        for cid in ("wika", "ruby", "max"):
            approve(s, cid)
        for pid in ("hill", "sled"):
            rel = f"places/{pid}/look.png"
            make_png(s.root / rel, "green")
            s.state.references[pid] = ReferenceSet(
                revision="r1", files={"canonical": rel}, hashes={"canonical": sha256_file(s.root / rel)},
                fingerprint=reference_inputs_fingerprint(s, pid),
            )  # fmt: skip
        s.save_state()
        # three reference images per character: more labels than the local engine's two
        prompt = scene_request(s.spec, s, "full", capabilities=OPENAI_CAPS).prompt
    assert "Places and things in this picture:" in prompt and prompt.count(looks.strip()) == 3
    assert len(prompt) <= 3000, len(prompt)


@pytest.mark.parametrize(
    ("looks", "expected"),
    [
        ("A brown bear holding a honey pot", "a brown bear"),
        ("A girl about seven years old, with braids", "a girl"),
        ("A tabby cat sitting on a wall", "a tabby cat"),
        ("A boy aged 7 with red hair", "a boy"),
        ("Ruby, a golden retriever with a red collar", "a golden retriever"),
        ("A golden retriever dog and Wika's best friend", "a golden retriever dog"),
        ("A white rabbit or maybe a hare", "a white rabbit"),
        ("A puppy like a little cloud", "a puppy"),
        ("A cat 3 years old", "a cat"),
        ("A yellow duckling paddling about", "a yellow duckling"),  # an -ing noun is kept
        ("A lion king to his friends", "a lion king"),
        # compound colours stay whole
        ("A black and white cat with green eyes", "a black and white cat"),
        ("A red and white rooster", "a red and white rooster"),
        ("A brown and white dog", "a brown and white dog"),
        ("A black and white spotted cow", "a white spotted cow"),  # at most 4 words, never "and ..."
        ("A ginger or tabby kitten", "a ginger or tabby kitten"),
        # no leading article, or a phrase that ends in no known noun: the first known word in looks
        ("Golden retriever with a red collar", "a golden retriever"),
        ("Fluffy, friendly, always muddy: a corgi with short legs", "a corgi"),
        ("A cuddly fuzzball, really a guinea pig", "a guinea pig"),
        ("A wonderful thing that is part dog", "a dog"),
        ("A knightly young girl", "a knightly young girl"),  # a person word ends it
        ("A glorp with three eyes", "a glorp"),  # nothing known anywhere: the phrase as found
    ],
)
def test_what_it_is_ends_at_the_noun_whatever_follows_it(looks, expected):
    assert what_it_is(Character(id="ruby", name="Ruby", kind="animal", looks=looks)) == expected


def test_the_search_through_looks_finds_only_words_of_the_characters_kind():
    def c(kind, looks):
        return what_it_is(Character(id="pip", name="Pip", kind=kind, looks=looks))

    assert c("animal", "A glorp that follows the girl everywhere") == "a glorp"
    assert c("human", "A dreamer who loves her dog") == "a dreamer"
    assert c("human", "Freckles and two braids, a girl of seven") == "a girl"
    assert c("other", "Shiny metal, shaped like a dog") == "a dog"  # any kind for "other"


def real_animal(looks, name="Pip", body="real"):
    return Character(id="pip", name=name, kind="animal", looks=looks, animal_body=body)


def body_line_of(character) -> str:
    from bookcreator.images.prompts import _body_line

    return _body_line(character)


def test_the_real_animal_line_fits_the_animal():
    dog = body_line_of(real_animal("A golden retriever dog with a red collar", "Ruby"))
    assert dog == (
        "Ruby is a real golden retriever dog: on four legs, with a dog's head, body and paws, "
        "and no clothes."
    )
    horse = body_line_of(real_animal("A brown horse with a white blaze"))
    assert horse == "Pip is a real brown horse: on four legs, with a horse's head, body and hooves, and no clothes."
    parrot = body_line_of(real_animal("A green parrot with a red tail"))
    assert parrot == "Pip is a real green parrot: with wings, a beak and feathers, and no clothes."
    assert "four legs" not in parrot and "paws" not in parrot
    fish = body_line_of(real_animal("An orange goldfish with long fins"))
    assert fish == "Pip is a real orange goldfish: with fins, swimming, and no clothes."
    snake = body_line_of(real_animal("A green snake with yellow spots"))
    assert "four legs" not in snake and "legless" in snake and snake.endswith("and no clothes.")
    glorp = body_line_of(real_animal("A glorp with three eyes"))
    assert glorp == (
        "Pip is a real glorp: with the head, body and feet of a real glorp, moving like one, "
        "and no clothes."
    )
    assert "legs" not in glorp
    # without looks, "an animal" is an unknown species: the generic line
    assert "with the head, body and feet of a real animal" in body_line_of(real_animal(""))
    # the noun is found among the words, not only at the end
    assert "paws" in body_line_of(real_animal("A golden retriever with a red collar"))
    assert body_line_of(real_animal("A green parrot", body="storybook")) == ""
    cat = real_animal("A black and white cat")
    assert body_line_of(cat).startswith("Pip is a real black and white cat: on four legs, with a cat's")
    assert four_legged(cat)
    assert "a guinea pig's head, body and paws" in body_line_of(real_animal("A brown guinea pig"))


def test_four_legged_is_true_only_for_a_real_animal_of_a_four_legged_kind():
    assert four_legged(real_animal("A golden retriever dog"))
    assert four_legged(real_animal("A brown horse"))  # hooves are still four legs
    assert not four_legged(real_animal("A green parrot"))
    assert not four_legged(real_animal("An orange goldfish"))
    assert not four_legged(real_animal("A green snake"))
    assert not four_legged(real_animal("A glorp"))  # unknown: no leg count is asked for
    assert not four_legged(real_animal(""))
    assert not four_legged(real_animal("A golden retriever dog", body="storybook"))  # stands upright
    assert not four_legged(Character(id="w", name="W", looks="A dog-like girl"))  # a person


def test_a_real_animal_without_outfit_text_has_no_accessories_line(wr, tmp_path):
    spec = wr_spec(tmp_path)
    spec.characters[1] = spec.characters[1].model_copy(update={"outfits": {"everyday": ""}})
    with BookStore.create(tmp_path / "bare", spec) as s:
        s.save_revision("plan", wr_plan())
        for cid in ("wika", "ruby", "max"):
            approve(s, cid)
        prompt = wr_prompt(s, "both")
        design = design_request(s.spec, s, "ruby").prompt
    assert "Accessories" not in prompt and "Accessories" not in design
    assert "everyday" not in next(line for line in prompt.splitlines() if line.startswith("- Ruby"))


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("golden retriever dog", "dog"),
        ("a golden retriever", "dog"),
        ("labrador retriever", "dog"),
        ("puppies", "dog"),
        ("a brown bear cub", "bear"),
        ("elephant calf", "elephant"),
        ("calf", "cow"),
        ("owl chick", "owl"),
        ("guinea pig", "guinea pig"),
        ("black and white cat", "cat"),
        ("blue bird", "bird"),
        ("mice", "mouse"),
        ("animal", None),
        ("girl", None),
        ("glorp", None),
    ],
)
def test_species_of_names_the_kind_of_animal(text, kind):
    assert species_of(text) == kind
