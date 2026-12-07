"""The models the local AI engine runs: a fixed list (no free text), pulled only on a click.

Each model has a fixed Ollama tag. `EngineModels` pulls one through the engine's `/api/pull`
with progress events `{"type": "engine_model", "model": id, state, done, total, message}`
(state: not_installed, pulling, installed or failed), and removes one through `/api/delete`.
A cancelled pull keeps what is downloaded; Ollama continues it next time.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx

from bookcreator.engine import local_http

if TYPE_CHECKING:
    from bookcreator.engine.runtime import LocalEngine

log = logging.getLogger(__name__)

_EMIT_EVERY = 0.5


@dataclass(frozen=True)
class EngineModel:
    id: str
    tag: str  # the Ollama tag, fixed in code
    name: str  # what the author sees
    bytes: int  # the download size
    purpose: Literal["checker", "story"]
    # A story model's request settings (`text.local`): whether the engine is asked for JSON
    # (`format: "json"`; a model whose engine cannot do that has its replies read by the
    # planner's `_extract_json` instead), whether it thinks first, and its Ollama `options`
    # (`num_ctx` is the smallest context; a larger request gets more, see `text.local`).
    json_mode: bool = True
    think: bool = False
    options: dict[str, Any] = field(default_factory=dict, hash=False)


# The picture checker: Qwen3-VL 4B Instruct in 4-bit (Q4_K_M), the model Task 1 measured.
# "qwen3-vl:4b" on the Ollama library is the *thinking* variant (same digests as
# "qwen3-vl:4b-thinking"), so the tag names the instruct one; "4b-instruct" and
# "4b-instruct-q4_K_M" are the same manifest. Size: the manifest's layers and config as
# registry.ollama.ai/v2/library/qwen3-vl/manifests/4b-instruct listed them on 2026-12-07
# (model 2.50 GB + vision projector 0.84 GB).
MODELS: dict[str, EngineModel] = {
    "checker": EngineModel(
        id="checker",
        tag="qwen3-vl:4b-instruct",
        name="Picture checker",
        bytes=3_337_225_651,
        purpose="checker",
    ),
    # The story model: Qwen3.5 9B in 4-bit, the pick of the story-model spike (Task 4,
    # docs/superpowers/notes/2026-12-07-story-model-spike.md, "The pick, after the rerun"): every
    # answer valid, a 12-page book in about 4 minutes, fully on an 8 GB card at num_ctx 8192.
    # Its Polish needs a read-through. No alternative is listed: Bielik 11B writes better Polish
    # but this engine cannot run it in JSON mode. Size: the registry manifest, 2026-12-07.
    "qwen3.5:9b": EngineModel(
        id="qwen3.5:9b",
        tag="qwen3.5:9b",
        name="Qwen3.5 9B — recommended",
        bytes=6_550_825_550,
        purpose="story",
        json_mode=True,
        think=False,
        options={"temperature": 0.7, "top_p": 0.9, "num_ctx": 8192},
    ),
}

DEFAULT_STORY_MODEL = "qwen3.5:9b"


def story_models() -> list[EngineModel]:
    """The story models, in the order Settings lists them (the recommended one first)."""
    return [m for m in MODELS.values() if m.purpose == "story"]


def is_story_model(model_id: object) -> bool:
    return isinstance(model_id, str) and model_id in MODELS and MODELS[model_id].purpose == "story"


def manifest_path(models_dir: Path, tag: str) -> Path:
    """Where Ollama keeps a pulled model's manifest (written last, once every part is there)."""
    name, _, version = tag.partition(":")
    namespace, _, model = name.rpartition("/")
    return (
        Path(models_dir) / "manifests" / "registry.ollama.ai" / (namespace or "library") / model
        / (version or "latest")
    )


def _known(model_id: str) -> EngineModel:
    try:
        return MODELS[model_id]
    except KeyError:
        raise KeyError(f"No engine model {model_id!r}") from None


class EngineModels:
    """Pull, remove and look at the engine's models (one pull at a time per model)."""

    def __init__(self, engine: LocalEngine, publish: Any = None):
        self._engine = engine
        self._publish = publish or (lambda event: None)
        self._lock = threading.Lock()
        self._pulls: dict[str, dict[str, Any]] = {}  # model id -> {done, total, cancel}
        self._failed: dict[str, str] = {}

    def installed(self, model_id: str) -> bool:
        model = _known(model_id)
        engine = self._engine
        if engine.installed():
            return manifest_path(engine.models_dir, model.tag).is_file()
        url = engine.running_url()
        if url is None:
            return False
        try:
            with local_http.client(timeout=5.0) as client:
                response = client.get(f"{url}/api/tags")
            response.raise_for_status()
            names = {m.get("model") or m.get("name") for m in response.json().get("models") or []}
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
        return model.tag in names

    def status(self, model_id: str) -> dict[str, Any]:
        model = _known(model_id)
        with self._lock:
            pull = self._pulls.get(model_id)
            failed = self._failed.get(model_id)
        info = {**asdict(model), "done": 0, "total": model.bytes, "message": ""}
        if pull is not None:
            return {**info, "state": "pulling", "installed": False, "done": pull["done"], "total": pull["total"]}
        installed = self.installed(model_id)
        if installed:
            return {**info, "state": "installed", "installed": True}
        if failed:
            return {**info, "state": "failed", "installed": False, "message": failed}
        return {**info, "state": "not_installed", "installed": False}

    def list(self) -> list[dict[str, Any]]:
        return [self.status(model_id) for model_id in MODELS]

    def _emit(self, model_id: str) -> None:
        self._publish({"type": "engine_model", "model": model_id, **self.status(model_id)})

    def pull(self, model_id: str) -> None:
        """Start pulling a model in the background (the engine starts if it is not running)."""
        from bookcreator.engine.runtime import EngineError

        model = _known(model_id)
        if not self._engine.runnable():
            raise EngineError("Install the local AI engine first.")
        with self._lock:
            if model_id in self._pulls:
                raise EngineError(f"{model.name} is already downloading.")
            self._failed.pop(model_id, None)
            self._pulls[model_id] = {"done": 0, "total": model.bytes, "cancel": threading.Event()}
        threading.Thread(
            target=self._pull, args=(model,), name=f"engine-pull-{model_id}", daemon=True
        ).start()
        self._emit(model_id)

    def cancel(self, model_id: str) -> bool:
        """Stop a pull (what is downloaded stays; the next pull continues it). False if none."""
        _known(model_id)
        with self._lock:
            pull = self._pulls.get(model_id)
        if pull is None:
            return False
        pull["cancel"].set()
        return True

    def pulling(self, model_id: str) -> bool:
        with self._lock:
            return model_id in self._pulls

    def _pull(self, model: EngineModel) -> None:
        from bookcreator.engine.runtime import EngineError

        with self._lock:
            pull = self._pulls[model.id]
        cancel: threading.Event = pull["cancel"]
        failed: str | None = None
        try:
            url = self._engine.ensure_running()
            layers: dict[str, tuple[int, int]] = {}
            last = 0.0
            with (
                local_http.client(base_url=url, timeout=httpx.Timeout(30.0, read=600.0)) as client,
                client.stream("POST", "/api/pull", json={"model": model.tag, "stream": True}) as response,
            ):
                response.raise_for_status()
                for line in response.iter_lines():
                    if cancel.is_set():
                        failed = "Download stopped. What is downloaded is kept; Install continues it."
                        break
                    if not line.strip():
                        continue
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    if message.get("error"):
                        failed = f"{model.name} could not be downloaded: {message['error']}"
                        break
                    digest = message.get("digest")
                    if digest and message.get("total"):
                        layers[digest] = (int(message.get("completed") or 0), int(message["total"]))
                        done = sum(c for c, _ in layers.values())
                        total = max(model.bytes, sum(t for _, t in layers.values()))
                        with self._lock:
                            pull["done"], pull["total"] = min(done, total), total
                        now = time.monotonic()
                        if now - last >= _EMIT_EVERY:
                            last = now
                            self._emit(model.id)
                    if message.get("status") == "success":
                        break
                else:
                    if not failed:
                        failed = f"The download of {model.name} ended before it was finished. Install continues it."
        except EngineError as exc:
            failed = str(exc)
        except httpx.HTTPError as exc:
            failed = f"{model.name} could not be downloaded ({type(exc).__name__}). Check the internet connection and try again."
        except Exception as exc:
            log.warning("The model pull failed", exc_info=True)
            failed = f"{model.name} could not be downloaded ({type(exc).__name__})."
        with self._lock:
            self._pulls.pop(model.id, None)
            if failed:
                self._failed[model.id] = failed
        if failed:
            log.warning("Pulling %s failed: %s", model.tag, failed)
        self._emit(model.id)

    def remove(self, model_id: str) -> None:
        """Delete a model from the engine (the engine starts if needed)."""
        from bookcreator.engine.runtime import EngineError

        model = _known(model_id)
        if self.pulling(model_id):
            raise EngineError(f"{model.name} is downloading. Cancel the download first.")
        url = self._engine.ensure_running()
        try:
            with local_http.client(timeout=30.0) as client:
                response = client.request("DELETE", f"{url}/api/delete", json={"model": model.tag})
        except httpx.HTTPError as exc:
            raise EngineError(f"{model.name} could not be removed ({type(exc).__name__}).") from None
        if response.status_code not in (200, 404):  # 404: it was not there
            raise EngineError(f"{model.name} could not be removed (the engine answered {response.status_code}).")
        with self._lock:
            self._failed.pop(model_id, None)
        self._emit(model_id)
