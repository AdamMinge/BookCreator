"""Story text through the OpenAI chat completions API."""

from __future__ import annotations

import httpx

from bookcreator.text.base import TextError, scrub

DEFAULT_MODEL = "gpt-5"
URL = "https://api.openai.com/v1/chat/completions"


class OpenAITextBackend:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise TextError("No OpenAI API key. Add one in Settings.")
        self.api_key = api_key
        self.model = model
        self._transport = transport  # tests inject a mock transport

    def __repr__(self) -> str:
        return f"OpenAITextBackend(model={self.model!r})"

    def complete(self, system: str, user: str) -> str:
        try:
            with httpx.Client(transport=self._transport, timeout=600) as client:
                r = client.post(
                    URL,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                    },
                )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status in (401, 403):
                raise TextError(
                    f"OpenAI refused the API key ({status}). Check the key in Settings."
                ) from None
            try:
                reason = e.response.json()["error"]["message"]
            except Exception:
                reason = e.response.text[:200]
            raise TextError(f"OpenAI request failed ({status}): {scrub(reason, self.api_key)}") from None
        except httpx.HTTPError as e:
            raise TextError(f"OpenAI request failed: {scrub(str(e), self.api_key)}") from None
        except (KeyError, IndexError, TypeError, ValueError):
            raise TextError("OpenAI sent an answer in an unexpected shape.") from None
