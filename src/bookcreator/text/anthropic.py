"""Story text through the Anthropic API."""

from __future__ import annotations

from typing import Any

from bookcreator.text.base import TextError, scrub

DEFAULT_MODEL = "claude-sonnet-5-5"


class AnthropicTextBackend:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, client: Any = None) -> None:
        if not api_key:
            raise TextError("No Anthropic API key. Add one in Settings.")
        self.model = model
        self._key = api_key
        self._client = client  # tests inject one; otherwise it is built on first use

    def __repr__(self) -> str:
        return f"AnthropicTextBackend(model={self.model!r})"

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(api_key=self._key)
        return self._client

    def complete(self, system: str, user: str) -> str:
        try:
            msg = self._get_client().messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except Exception as exc:  # the SDK has many error types; all become one for the user
            status = getattr(exc, "status_code", None)
            if status in (401, 403):
                raise TextError(
                    f"Anthropic refused the API key ({status}). Check the key in Settings."
                ) from None
            where = f" ({status})" if status else ""
            reason = scrub(str(exc) or type(exc).__name__, self._key)
            raise TextError(f"Anthropic request failed{where}: {reason}") from None
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
