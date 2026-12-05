import os

import httpx


class OpenAITextBackend:
    def __init__(self, model: str = "gpt-5"):
        self.key = os.environ.get("OPENAI_API_KEY")
        if not self.key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Export your OpenAI API key (export OPENAI_API_KEY=...), "
                "or pick another provider (codex, anthropic, ollama).")
        self.model = model

    def complete(self, system: str, user: str) -> str:
        try:
            r = httpx.post("https://api.openai.com/v1/chat/completions", timeout=600,
                           headers={"Authorization": f"Bearer {self.key}"},
                           json={"model": self.model,
                                 "messages": [{"role": "system", "content": system},
                                              {"role": "user", "content": user}]})
            r.raise_for_status()
        except httpx.HTTPStatusError as e:
            try:
                reason = e.response.json()["error"]["message"]
            except Exception:
                reason = e.response.text[:200]
            raise RuntimeError(f"OpenAI request failed ({e.response.status_code}): {reason}") from e
        except httpx.HTTPError as e:
            raise RuntimeError(f"OpenAI request failed: {e}") from e
        return r.json()["choices"][0]["message"]["content"]
