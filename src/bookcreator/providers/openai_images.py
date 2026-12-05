"""OpenAI Image API transport. One durable candidate per request."""
import base64
import io
import os
from contextlib import ExitStack
from pathlib import Path

import httpx
from PIL import Image

from bookcreator.core.generation import Capabilities, GenerationError, ImageRequest, ImageResult
from bookcreator.core.models import OpenAISettings


class OpenAIImages:
    def __init__(self, api_key: str | None = None, client: httpx.Client | None = None):
        self.key = api_key or os.environ.get("OPENAI_API_KEY")
        if not self.key:
            raise GenerationError("Add an OpenAI API key in Settings")
        self.client = client or httpx.Client(timeout=httpx.Timeout(600, connect=30))

    def generate(self, request: ImageRequest) -> ImageResult:
        Capabilities.for_provider("openai").validate(request)
        options = OpenAISettings.model_validate(request.options)
        prompt = request.prompt + "\nDo not render lettering, speech bubbles, captions, or watermarks."
        if request.references:
            prompt += "\nReference images, in order:\n" + "\n".join(
                f"{i}: {r.character_id}, {r.purpose}. Preserve this character's identity and outfit."
                for i, r in enumerate(request.references, 1))
        fields = {"model": options.model, "prompt": prompt, "n": 1,
                  "size": f"{request.width}x{request.height}", "quality": options.quality, "output_format": "png"}
        headers = {"Authorization": f"Bearer {self.key}"}
        try:
            with ExitStack() as stack:
                if request.references:
                    files = [("image[]", (f"reference-{i}.png", stack.enter_context(Path(r.path).open("rb")), "image/png"))
                             for i, r in enumerate(request.references)]
                    response = self.client.post("https://api.openai.com/v1/images/edits", headers=headers,
                                                data={k: str(v) for k, v in fields.items()}, files=files)
                else:
                    response = self.client.post("https://api.openai.com/v1/images/generations", headers=headers, json=fields)
            if response.status_code >= 400:
                code = response.status_code
                message = {401: "Check the OpenAI API key in Settings", 403: "This account cannot access the selected image model",
                           429: "OpenAI rate or quota limit reached", 400: "OpenAI rejected these image settings or content"}.get(code, "OpenAI image service failed")
                raise GenerationError(f"{message} (HTTP {code})", retryable=code == 429, uncertain=code >= 500)
            payload = response.json()
            raw = base64.b64decode(payload["data"][0]["b64_json"], validate=True)
            with Image.open(io.BytesIO(raw)) as image:
                image.load()
                size = list(image.size)
            return ImageResult(raw, {"provider": "openai", "model": options.model,
                "settings": options.model_dump(), "dimensions": size, "usage": payload.get("usage", {}),
                "request_id": response.headers.get("x-request-id", "")})
        except GenerationError:
            raise
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError) as e:
            raise GenerationError("Connection ended after submission; the image request outcome is unknown. Review before retrying.", uncertain=True) from e
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:
            raise GenerationError("Could not connect to OpenAI", retryable=True) from e
        except (ValueError, KeyError, IndexError, OSError) as e:
            raise GenerationError("OpenAI returned an unusable image result", uncertain=True) from e
        except httpx.HTTPError as e:
            raise GenerationError("OpenAI transport failed; request outcome is unknown", uncertain=True) from e
