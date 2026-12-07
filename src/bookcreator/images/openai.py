"""Pictures through the OpenAI Images API (GPT Image models).

No references: `POST /v1/images/generations` (JSON). With references: `POST /v1/images/edits`
(multipart, one `image[]` part per reference, in request order). GPT Image models always answer
with base64 data, so `response_format` is never sent. The API key is only ever used for the
Authorization header and never appears in errors, reprs or logs.
"""

from __future__ import annotations

import base64
import binascii
import io
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from bookcreator.images.base import (
    Capabilities,
    GenerationError,
    ImageRequest,
    ImageResult,
    Reference,
)
from bookcreator.text.base import scrub

BASE_URL = "https://api.openai.com/v1"
SIZES: list[tuple[int, int]] = [(1024, 1024), (1536, 1024), (1024, 1536)]
_SEND_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def closest_size(width: int, height: int) -> tuple[int, int]:
    """The supported size whose aspect ratio is nearest to `width`:`height`."""
    aspect = width / height
    return min(SIZES, key=lambda s: abs(s[0] / s[1] - aspect))


# A 429 with one of these codes means the account is out of money, not busy: retrying cannot help.
_NO_QUOTA_CODES = {"insufficient_quota", "billing_hard_limit_reached"}


def _error_text(response: httpx.Response, api_key: str) -> str:
    try:
        reason = response.json()["error"]["message"]
    except Exception:
        reason = response.text[:200]
    return scrub(str(reason), api_key)


def _error_codes(response: httpx.Response) -> set[str]:
    try:
        error = response.json()["error"]
        return {str(error.get(field)) for field in ("code", "type") if error.get(field)}
    except Exception:
        return set()


def raise_for_status(response: httpx.Response, api_key: str) -> None:
    """Map an error status to a `GenerationError` kind (see the module table in the task brief)."""
    status = response.status_code
    if status < 400:
        return
    reason = _error_text(response, api_key)
    if status in (401, 403):
        raise GenerationError(
            f"OpenAI refused the API key ({status}). Check the key in Settings.", "auth"
        )
    if status == 429 and _error_codes(response) & _NO_QUOTA_CODES:
        raise GenerationError(
            "Your OpenAI account has no remaining quota. Add credit or raise the spending limit "
            "in your OpenAI account, then try again.",
            "auth",
        )
    if status == 429:
        raise GenerationError(f"OpenAI is busy or rate-limiting ({status}): {reason}", "transient")
    if status >= 500:
        raise GenerationError(f"OpenAI had a server error ({status}): {reason}", "unknown")
    raise GenerationError(f"OpenAI rejected the request ({status}): {reason}", "invalid")


class OpenAIImageProvider:
    name = "openai"
    paid = True  # every request costs money: the queue checks its pictures but never remakes them
    capabilities = Capabilities(
        16,
        {"human", "animal", "other"},
        list(SIZES),
        False,
        scene_roles={"character": ("face", "body", "three_quarter"), "item": ("canonical",)},
        light_roles=("body",),
    )

    def __init__(
        self,
        api_key: str,
        model: str,
        quality: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise GenerationError("No OpenAI API key. Add one in Settings.", "auth")
        self._api_key = api_key
        self.model = model
        self.quality = quality
        self._client = client
        self._owns_client = client is None

    def __repr__(self) -> str:
        return f"OpenAIImageProvider(model={self.model!r}, quality={self.quality!r})"

    # ------------------------------------------------------------------ plumbing

    def _http(self) -> httpx.Client:
        if self._client is None:
            timeout = httpx.Timeout(600, connect=30)
            self._client = httpx.Client(timeout=timeout)
            self._owns_client = True
        return self._client

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._http().request(
                method, url, headers={"Authorization": f"Bearer {self._api_key}"}, **kwargs
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise GenerationError(
                f"Could not reach OpenAI: {scrub(str(exc), self._api_key)}", "transient"
            ) from None
        except httpx.HTTPError as exc:  # sent, but no complete answer: it may have been charged
            raise GenerationError(
                f"OpenAI did not finish answering ({type(exc).__name__}). The picture may or may "
                "not have been made; check before retrying.",
                "unknown",
            ) from None
        raise_for_status(response, self._api_key)
        return response

    def release(self) -> None:
        """Close the HTTP client if this provider made it (an injected one is the caller's)."""
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    # --------------------------------------------------------------------- check

    def check(self) -> str:
        """Prove the key works and the model is available, without generating anything."""
        try:
            self._send("GET", f"{BASE_URL}/models/{self.model}")
        except GenerationError as exc:
            if exc.kind == "invalid":
                raise GenerationError(
                    f"The key works but model {self.model!r} is not available to it. "
                    "Pick another model in Settings.",
                    "invalid",
                ) from None
            raise
        finally:
            self.release()
        return f"Connected. Model {self.model} is available."

    # ------------------------------------------------------------------ generate

    def generate(self, request: ImageRequest) -> ImageResult:
        self.capabilities.check(request, list(request.options.get("kinds", [])))
        width, height = closest_size(request.width, request.height)
        size = f"{width}x{height}"
        fields = {
            "model": self.model,
            "prompt": request.prompt,
            "size": size,
            "quality": self.quality,
            "n": 1,
        }
        if request.references:
            parts = [self._part(ref) for ref in request.references]
            response = self._send(
                "POST",
                f"{BASE_URL}/images/edits",
                data={k: str(v) for k, v in fields.items()},
                files=[("image[]", part) for part in parts],
            )
            endpoint = "edits"
        else:
            response = self._send("POST", f"{BASE_URL}/images/generations", json=fields)
            endpoint = "generations"
        png, out_w, out_h, usage = self._read(response)
        return ImageResult(
            png=png,
            width=out_w,
            height=out_h,
            provider=self.name,
            model=self.model,
            settings={
                "endpoint": endpoint,
                "size": size,
                "quality": self.quality,
                "n": 1,
                "reference_count": len(request.references),
                "references": [f"{r.character_id}:{r.role}" for r in request.references],
            },
            usage=usage,
            request_id=response.headers.get("x-request-id", ""),
            seed=None,
        )

    @staticmethod
    def _part(ref: Reference) -> tuple[str, bytes, str]:
        path = Path(ref.path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise GenerationError(
                f"The reference image for {ref.character_id} ({ref.role}) cannot be read: "
                f"{exc.strerror or exc}.",
                "invalid",
            ) from None
        content_type = _SEND_TYPES.get(path.suffix.lower())
        if content_type is not None:
            return path.name, data, content_type
        # OpenAI takes PNG, JPEG and WebP only; convert anything else (e.g. a BMP or TIFF photo).
        try:
            with Image.open(io.BytesIO(data)) as img:
                img.load()
                out = io.BytesIO()
                img.convert("RGBA" if "A" in img.mode else "RGB").save(out, "PNG")
        except (OSError, ValueError, Image.DecompressionBombError):
            raise GenerationError(
                f"The reference image {path.name} for {ref.character_id} is not a readable image.",
                "invalid",
            ) from None
        return f"{path.stem}.png", out.getvalue(), "image/png"

    @staticmethod
    def _read(response: httpx.Response) -> tuple[bytes, int, int, dict[str, Any]]:
        unreadable = GenerationError(
            "OpenAI answered, but the picture could not be read. It may have been charged; "
            "check before retrying.",
            "unknown",
        )
        try:
            body = response.json()
            raw = base64.b64decode(body["data"][0]["b64_json"], validate=True)
            with Image.open(io.BytesIO(raw)) as img:
                img.load()
                width, height = img.size
                if img.format == "PNG":
                    png = raw
                else:
                    out = io.BytesIO()
                    img.save(out, "PNG")
                    png = out.getvalue()
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            binascii.Error,
            OSError,
            Image.DecompressionBombError,
        ):
            raise unreadable from None
        usage = body.get("usage") if isinstance(body, dict) else None
        return png, width, height, usage if isinstance(usage, dict) else {}
