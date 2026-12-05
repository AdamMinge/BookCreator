import httpx


class OllamaTextBackend:
    def __init__(self, model: str, host: str = "http://localhost:11434"):
        self.model, self.host = model, host

    def complete(self, system: str, user: str) -> str:
        try:
            r = httpx.post(f"{self.host}/api/chat", timeout=600, json={
                "model": self.model, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"Ollama request to {self.host} failed: {e}") from e
        return r.json()["message"]["content"]
