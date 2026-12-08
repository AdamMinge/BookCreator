"""The GPU worker: local image work in its own process, and the client the queue talks to.

    python -m bookcreator.jobs.gpu_worker --engine <module:Class>

The worker reads one JSON line per request on stdin, `{"id", "request", "staging"}`, writes the
PNG to `staging` and answers on stdout with `{"id", "ok": true, "metadata"}` or
`{"id", "ok": false, "kind", "message"}`. It logs to stderr and exits when stdin closes, which is
how it notices that its parent is gone. Credentials never travel on the command line; the
worker does not even inherit the API-key variables.

The engine class is built on the first request (so loading the model happens once per worker,
that is once per batch) and must offer `generate(request: dict, staging: Path) -> dict` and
`release()`. Torch and diffusers are only ever imported here, in the worker.
"""

from __future__ import annotations

import argparse
import importlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import IO, Any

from bookcreator.images.base import Capabilities, GenerationError, ImageRequest, ImageResult

log = logging.getLogger("bookcreator.gpu_worker")

_KINDS = {"auth", "invalid", "transient", "unknown"}
_RELEASE_TIMEOUT = 15.0
_CRASHED = (
    "The local image engine stopped while making this picture. It may not have finished; "
    "check, then retry it if you want."
)


# ----------------------------------------------------------------------- worker


def load_engine(spec: str) -> Any:
    module_name, _, class_name = spec.partition(":")
    if not module_name or not class_name:
        raise ValueError(f"expected module:Class, got {spec!r}")
    return getattr(importlib.import_module(module_name), class_name)()


def serve(engine_spec: str, stdin: IO[str], stdout: IO[str]) -> None:
    """Answer requests until stdin closes."""
    engine: Any = None
    load_error: str | None = None

    def reply(message: dict[str, Any]) -> None:
        stdout.write(json.dumps(message) + "\n")
        stdout.flush()

    try:
        while True:
            line = stdin.readline()
            if not line:
                log.info("stdin closed; exiting")
                return
            if not line.strip():
                continue
            try:
                message = json.loads(line)
                request_id = message["id"]
                request, staging = message["request"], Path(message["staging"])
            except (ValueError, KeyError, TypeError):
                log.warning("Ignoring a request line that is not valid")
                continue
            if engine is None and load_error is None:
                try:
                    engine = load_engine(engine_spec)
                except Exception as exc:
                    log.exception("Cannot load the engine %s", engine_spec)
                    load_error = (
                        f"The local image engine {engine_spec} cannot be loaded "
                        f"({type(exc).__name__}: {exc})."
                    )
            if load_error is not None:
                reply({"id": request_id, "ok": False, "kind": "invalid", "message": load_error})
                continue
            try:
                metadata = engine.generate(request, staging)
            except GenerationError as exc:
                kind = exc.kind if exc.kind in _KINDS else "unknown"
                reply({"id": request_id, "ok": False, "kind": kind, "message": exc.message})
            except Exception as exc:
                log.exception("The engine failed")
                reply(
                    {
                        "id": request_id,
                        "ok": False,
                        "kind": "invalid",
                        "message": f"The local image engine failed ({type(exc).__name__}: {exc}).",
                    }
                )
            else:
                reply({"id": request_id, "ok": True, "metadata": metadata or {}})
    finally:
        if engine is not None:
            try:
                engine.release()
            except Exception:
                log.exception("Releasing the engine failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bookcreator.jobs.gpu_worker")
    parser.add_argument("--engine", required=True, help="module:Class of the image engine")
    args = parser.parse_args(argv)
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="gpu-worker %(levelname)s %(message)s"
    )
    # Keep stdout for the protocol only: anything a library prints goes to stderr instead.
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    serve(args.engine, sys.stdin, protocol)
    return 0


# ----------------------------------------------------------------------- client


def _is_key(name: str) -> bool:
    """An API-key variable (`..._API_KEY`): the app reads none, and a local process needs none."""
    return name.upper().endswith("_API_KEY")


def without_secrets(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Our environment without any API-key variable, plus `extra` (never a key either)."""
    env = {k: v for k, v in os.environ.items() if not _is_key(k)}
    env.update({k: v for k, v in (extra or {}).items() if not _is_key(k)})
    return env


def _worker_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The worker's environment: ours without any API-key variable, plus `extra`.

    Triton's default FP fusion is set on (its default anyway) unless already set, which keeps
    it from warning that the variable is unset."""
    env = without_secrets(extra)
    env.setdefault("TRITON_DEFAULT_FP_FUSION", "1")
    return env


class GpuWorkerClient:
    """An `ImageProvider` that runs requests in a worker process, one at a time.

    The process starts on the first request and stays up for the batch; `release()` stops it
    (freeing GPU memory) and `interrupt()` kills it at once. If it dies mid-request the request
    fails with kind "unknown", and the next request starts a fresh worker.
    """

    serial = True  # the queue never runs two requests at once on one GPU
    local_gpu = True  # runs on this computer's graphics card (the queue hands it over first)

    def __init__(
        self,
        engine: str,
        capabilities: Capabilities | None = None,
        name: str = "local",
        python: str | None = None,
        env: dict[str, str] | None = None,
    ):
        self.engine = engine
        self.name = name
        self.extra_env = dict(env or {})  # set in the worker's environment (never a key)
        self.capabilities = capabilities or Capabilities(16, {"human", "animal", "other"}, None, True)
        self._python = python or sys.executable
        self._request_lock = threading.Lock()  # one request at a time
        self._lock = threading.Lock()  # guards _proc and _staging
        self._proc: subprocess.Popen[str] | None = None
        self._staging: str | None = None
        self._next_id = 0

    def __repr__(self) -> str:
        return f"GpuWorkerClient(engine={self.engine!r})"

    @property
    def pid(self) -> int | None:
        with self._lock:
            proc = self._proc
        return proc.pid if proc is not None and proc.poll() is None else None

    def _ensure(self) -> tuple[subprocess.Popen[str], Path]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is not None:
                self._close_pipes(self._proc)
                self._proc = None
            if self._proc is None:
                log.info("Starting the GPU worker for %s", self.engine)
                self._proc = subprocess.Popen(
                    [self._python, "-m", "bookcreator.jobs.gpu_worker", "--engine", self.engine],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                    env=_worker_env(self.extra_env),
                )
            if self._staging is None:
                self._staging = tempfile.mkdtemp(prefix="bookcreator-gpu-")
            return self._proc, Path(self._staging)

    def generate(self, request: ImageRequest) -> ImageResult:
        self.capabilities.check(request, list(request.options.get("kinds", [])))
        with self._request_lock:
            proc, staging_dir = self._ensure()
            self._next_id += 1
            request_id = str(self._next_id)
            staging = staging_dir / f"{request_id}.png"
            line = json.dumps(
                {"id": request_id, "request": request.to_dict(), "staging": str(staging)}
            )
            try:
                assert proc.stdin is not None
                proc.stdin.write(line + "\n")
                proc.stdin.flush()
                reply = self._read_reply(proc, request_id)
            except (OSError, ValueError):
                reply = None
            if reply is None:
                self._discard(proc)
                raise GenerationError(_CRASHED, "unknown")
            if not reply.get("ok"):
                kind = reply.get("kind") if reply.get("kind") in _KINDS else "unknown"
                message = str(reply.get("message") or "The local image engine failed.")
                raise GenerationError(message, kind)
            try:
                return self._result(staging, reply.get("metadata"), request)
            finally:
                staging.unlink(missing_ok=True)

    @staticmethod
    def _read_reply(proc: subprocess.Popen[str], request_id: str) -> dict[str, Any] | None:
        assert proc.stdout is not None
        while True:
            line = proc.stdout.readline()
            if not line:
                return None  # the worker is gone
            try:
                reply = json.loads(line)
            except ValueError:
                log.warning("Ignoring a line from the GPU worker that is not JSON")
                continue
            if isinstance(reply, dict) and reply.get("id") == request_id:
                return reply
            log.warning("Ignoring an unexpected reply from the GPU worker")

    def _result(self, staging: Path, metadata: Any, request: ImageRequest) -> ImageResult:
        from PIL import Image

        metadata = metadata if isinstance(metadata, dict) else {}
        try:
            png = staging.read_bytes()
            with Image.open(io.BytesIO(png)) as img:
                img.load()
                width, height = img.size
                if img.format != "PNG":
                    out = io.BytesIO()
                    img.save(out, "PNG")
                    png = out.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise GenerationError(
                "The local image engine finished but its picture cannot be read.", "unknown"
            ) from None
        return ImageResult(
            png=png,
            width=width,
            height=height,
            provider=self.name,
            model=str(metadata.get("model") or self.engine),
            settings=dict(metadata.get("settings") or {}),
            usage=dict(metadata.get("usage") or {}),
            request_id=str(metadata.get("request_id") or ""),
            seed=metadata.get("seed", request.seed),
        )

    @staticmethod
    def _close_pipes(proc: subprocess.Popen[str]) -> None:
        for pipe in (proc.stdin, proc.stdout):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass

    def _discard(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            if self._proc is proc:
                self._proc = None
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        self._close_pipes(proc)

    def interrupt(self) -> None:
        """Kill the worker now; a request in flight fails (and the queue knows it asked)."""
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def release(self) -> None:
        """Stop the worker (it frees the GPU as it exits). The next request starts a new one."""
        with self._lock:
            proc, self._proc = self._proc, None
            staging, self._staging = self._staging, None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(_RELEASE_TIMEOUT)
            except subprocess.TimeoutExpired:
                log.warning("The GPU worker did not exit; killing it")
                proc.kill()
                proc.wait()
            self._close_pipes(proc)
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
