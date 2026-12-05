"""Story text through the Codex CLI, so a ChatGPT/Codex login works without an API key."""
import shutil
import subprocess
import tempfile
from pathlib import Path


class CodexCliBackend:
    def __init__(self, model: str | None = None):
        self.exe = shutil.which("codex")
        if not self.exe:
            raise RuntimeError("the `codex` command was not found. Install Codex CLI and log in "
                               "(run `codex` once), or pick another provider (openai, anthropic, ollama).")
        self.model = model

    def complete(self, system: str, user: str) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "answer.txt"
            cmd = [self.exe, "exec", "--skip-git-repo-check", "-s", "read-only", "--ephemeral", "-o", str(out)]
            if self.model:
                cmd += ["-m", self.model]
            cmd.append("-")
            r = subprocess.run(cmd, input=f"{system}\n\n{user}", capture_output=True, text=True, timeout=900, cwd=tmp)
            if r.returncode != 0 or not out.is_file():
                raise RuntimeError(f"codex failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}")
            return out.read_text(encoding="utf-8")
