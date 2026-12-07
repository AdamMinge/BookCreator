"""Story text through a local Ollama server."""

from __future__ import annotations

import httpx

from bookcreator.engine.local_http import is_loopback
from bookcreator.text.base import TextError

DEFAULT_HOST = "http://localhost:11434"


class OllamaTextBackend:
    def __init__(
        self,
        model: str,
        host: str = DEFAULT_HOST,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model, self.host = model, host
        self._transport = transport  # tests inject a mock transport

    def complete(self, system: str, user: str) -> str:
        try:
            # an Ollama on this computer is never asked through the author's proxy
            with httpx.Client(
                transport=self._transport, timeout=600, trust_env=not is_loopback(self.host)
            ) as client:
                r = client.post(
                    f"{self.host}/api/chat",
                    json={
                        "model": self.model,
                        "stream": False,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user},
                        ],
                    },
                )
            r.raise_for_status()
            return r.json()["message"]["content"]
        except httpx.HTTPError as e:
            raise TextError(f"Ollama request to {self.host} failed: {e}") from None
        except (KeyError, TypeError, ValueError):
            raise TextError("Ollama sent an answer in an unexpected shape.") from None
