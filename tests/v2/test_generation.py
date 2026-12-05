import base64
import io
import json
import subprocess
import sys

import httpx
import pytest
from PIL import Image


def png():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, format="PNG")
    return out.getvalue()


def test_openai_text_generation_and_reference_edit(tmp_path):
    from bookcreator.core.generation import ImageRequest, Reference
    from bookcreator.providers.openai_images import OpenAIImages
    received = []

    def respond(request):
        received.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png()).decode()}], "usage": {"total_tokens": 9}})

    provider = OpenAIImages("secret-key", httpx.Client(transport=httpx.MockTransport(respond)))
    req = ImageRequest(prompt="A boy in a forest", provider="openai")
    result = provider.generate(req)
    assert Image.open(io.BytesIO(result.image)).size == (40, 30)
    assert received[0].url.path == "/v1/images/generations"
    assert json.loads(received[0].content)["n"] == 1
    path = tmp_path / "approved.png"
    path.write_bytes(png())
    req.references = [Reference(path=str(path), character_id="max", purpose="face")]
    provider.generate(req)
    assert received[1].url.path == "/v1/images/edits"
    assert b'name="image[]"' in received[1].content
    assert png() in received[1].content
    assert b"seed" not in received[1].content


@pytest.mark.parametrize("status,retryable", [(401, False), (400, False), (429, True)])
def test_openai_errors_do_not_expose_secrets(status, retryable):
    from bookcreator.core.generation import GenerationError, ImageRequest
    from bookcreator.providers.openai_images import OpenAIImages
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"error": {"message": "secret-key"}})))
    with pytest.raises(GenerationError) as error:
        OpenAIImages("secret-key", client).generate(ImageRequest(prompt="test", provider="openai"))
    assert error.value.retryable == retryable
    assert "secret-key" not in str(error.value)


def test_timeout_is_uncertain_not_automatically_retried():
    from bookcreator.core.generation import GenerationError, ImageRequest
    from bookcreator.providers.openai_images import OpenAIImages
    def timeout(req):
        raise httpx.ReadTimeout("secret-key")
    with pytest.raises(GenerationError) as error:
        OpenAIImages("secret-key", httpx.Client(transport=httpx.MockTransport(timeout))).generate(ImageRequest(prompt="test", provider="openai"))
    assert error.value.uncertain
    assert not error.value.retryable


def test_capabilities_reject_missing_and_unsupported_references(tmp_path):
    from bookcreator.core.generation import Capabilities, ImageRequest, Reference, GenerationError
    with pytest.raises(GenerationError, match="reference"):
        Capabilities.for_provider("openai").validate(ImageRequest(prompt="test", references=[Reference(path=str(tmp_path / "missing"))]))
    with pytest.raises(GenerationError, match="human"):
        Capabilities.for_provider("local").validate(ImageRequest(prompt="cat", character_kinds=["animal"]))


def test_local_arguments_do_not_condition_establishing_scenes(tmp_path):
    from bookcreator.core.generation import ImageRequest, Reference
    from bookcreator.providers.local_images import local_inputs
    plain = local_inputs(ImageRequest(prompt="forest"))
    assert plain["references"] == []
    path = tmp_path / "approved.png"
    path.write_bytes(png())
    ref = Reference(path=str(path), character_id="max", purpose="face", x=0.25)
    conditioned = local_inputs(ImageRequest(prompt="max", references=[ref]))
    assert conditioned["references"][0].path == str(path)
    assert conditioned["boxes"] == [(0, 0, 1024, 1024)]


def test_provider_imports_do_not_load_torch():
    completed = subprocess.run([sys.executable, "-c", "import sys; import bookcreator.providers.local_images; assert 'torch' not in sys.modules"], capture_output=True)
    assert completed.returncode == 0, completed.stderr.decode()
