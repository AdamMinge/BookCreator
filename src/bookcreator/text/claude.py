import os


class ClaudeTextBackend:
    def __init__(self, model: str = "claude-sonnet-5-5"):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Export your Anthropic API key "
                "(export ANTHROPIC_API_KEY=...) or use a local model with `--ollama <model>`.")
        self.model = model

    def complete(self, system: str, user: str) -> str:
        import anthropic

        msg = anthropic.Anthropic().messages.create(
            model=self.model, max_tokens=16000, system=system,
            messages=[{"role": "user", "content": user}])
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
