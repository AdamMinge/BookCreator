"""Story text through the Codex CLI, so a ChatGPT/Codex login works without an API key."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from bookcreator.text.base import TextError, scrub

INSTALL_HINT = (
    "The `codex` command was not found. Install Codex CLI and log in (run `codex` once), "
    "or pick another provider (Anthropic, OpenAI, Ollama)."
)


class CodexCliBackend:
    def __init__(self, model: str | None = None, executable: str | None = None) -> None:
        self.exe = executable or shutil.which("codex")
        if not self.exe:
            raise TextError(INSTALL_HINT)
        self.model = model

    def complete(self, system: str, user: str) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "answer.txt"
            cmd = [self.exe, "exec", "--skip-git-repo-check", "-s", "read-only", "--ephemeral",
                   "-o", str(out)]
            if self.model:
                cmd += ["-m", self.model]
            cmd.append("-")
            try:
                r = subprocess.run(cmd, input=f"{system}\n\n{user}", capture_output=True,
                                   text=True, timeout=900, cwd=tmp)
            except subprocess.TimeoutExpired:
                raise TextError("Codex took too long to answer (15 minutes).") from None
            except OSError as e:
                raise TextError(f"Codex could not be started: {e.strerror or e}") from None
            if r.returncode != 0 or not out.is_file():
                detail = scrub((r.stderr or r.stdout).strip()[-400:])
                raise TextError(f"Codex failed (exit {r.returncode}): {detail}")
            return out.read_text(encoding="utf-8")
