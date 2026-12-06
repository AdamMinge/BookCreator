"""Setting up the local engine: readiness and the model download.

The main process never imports torch: `readiness()` asks a short subprocess
(`python -m bookcreator.images.local_setup probe`), and the download runs in its own worker
(`... download --models-dir DIR`), which uses `huggingface_hub.snapshot_download` with a
tqdm-to-event bridge and answers in JSON lines on stdout. Both subprocesses run without the
API-key variables and stop when their stdin closes (the app is gone).

Nothing downloads by itself: only `ModelDownload.start`, which only the Download button calls.
A cancelled download leaves its files; the model then reads "partial" and the next start
resumes it (`snapshot_download` keeps finished files and continues partial ones).
"""

from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bookcreator.images import local
from bookcreator.jobs.gpu_worker import _worker_env

log = logging.getLogger(__name__)

PROBE_TIMEOUT = 90.0  # importing torch and waking the GPU can take a while on a cold start
PROBE_PYTHON: str | None = None  # the interpreter for the probe; None: this one (tests swap it)
_DISTRIBUTIONS = (
    "torch",
    "diffusers",
    "transformers",
    "accelerate",
    "bitsandbytes",
    "huggingface-hub",
    "safetensors",
    "peft",
)
_EMIT_EVERY = 0.5  # seconds between progress events
_CANCEL_WAIT = 10.0


# ---------------------------------------------------------------------- readiness


def probe(find_spec: Callable[[str], Any] = importlib.util.find_spec) -> dict[str, Any]:
    """Packages and GPU, as seen from the process that runs it (the probe subprocess)."""
    missing = local.missing_dependencies(find_spec)
    versions = {}
    for name in _DISTRIBUTIONS:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    result: dict[str, Any] = {
        "deps": not missing,
        "missing": missing,
        "gpu": None,
        "vram_gb": None,
        "versions": versions,
    }
    if missing:
        return result
    try:
        import torch

        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            result["gpu"] = props.name
            result["vram_gb"] = round(props.total_memory / 2**30, 1)
    except Exception as exc:  # a broken CUDA install must not hide the rest of the answer
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def _probe_subprocess(python: str, timeout: float) -> dict[str, Any]:
    command = [python, "-I", "-m", "bookcreator.images.local_setup", "probe"]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_worker_env(),
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"The readiness check did not answer within {timeout:.0f} seconds."}
    except OSError as exc:
        return {"error": f"The readiness check could not start: {exc.strerror or exc}."}
    if done.returncode != 0:
        log.info("The readiness probe failed: %s", done.stderr[-2000:])
        return {"error": f"The readiness check failed (exit code {done.returncode})."}
    lines = done.stdout.strip().splitlines()
    try:
        answer = json.loads(lines[-1]) if lines else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        return {"error": "The readiness check gave an answer that cannot be read."}
    return answer


def readiness(
    models_dir: Path, *, python: str | None = None, timeout: float = PROBE_TIMEOUT
) -> dict[str, Any]:
    """Is the local engine usable here: packages, GPU, model files, and what to do if not.

    `{deps, missing, gpu, vram_gb, versions, models: {repo: missing|partial|ready}, ready,
    message, download_bytes, install_command, engine, revision}`. Never imports torch here.
    """
    answer = _probe_subprocess(python or PROBE_PYTHON or sys.executable, timeout)
    status = local.model_status(Path(models_dir))
    failed = answer.get("error") if "deps" not in answer else None  # the probe itself failed
    deps = bool(answer.get("deps")) and failed is None
    missing = [str(m) for m in answer.get("missing") or []]
    gpu = answer.get("gpu") if deps else None
    if failed:
        message = f"{failed} {local.OPENAI_ALTERNATIVE}"
    elif not deps:
        message = local.deps_message(missing or list(local.REQUIRED_MODULES))
    elif not gpu:
        message = local.NO_GPU_MESSAGE
        if answer.get("error"):
            message += f" ({answer['error']})"
    elif status != "ready":
        message = local.model_message(status)
    else:
        message = f"Ready: {gpu} with {answer.get('vram_gb')} GB, and the model is downloaded."
    return {
        "deps": deps,
        "missing": missing,
        "gpu": gpu,
        "vram_gb": answer.get("vram_gb") if gpu else None,
        "versions": answer.get("versions") or {},
        "models": {local.MODEL_REPO: status},
        "ready": deps and bool(gpu) and status == "ready",
        "message": message,
        "download_bytes": local.model_bytes(),
        "install_command": local.INSTALL_COMMAND,
        "engine": local.ENGINE_NAME,
        "revision": local.MODEL_REVISION,
    }


# ----------------------------------------------------------------------- download


def _complete_bytes(models_dir: Path) -> int:
    snapshot = local.snapshot_dir(models_dir)
    done = 0
    for name, size in local.MODEL_FILES.items():
        try:
            if (snapshot / name).stat().st_size == size:
                done += size
        except OSError:
            pass
    return done


def _progress_class(report: Callable[[int], None]) -> type:
    """A tqdm class for `snapshot_download` that reports the bytes written.

    huggingface_hub sums every file into one "Reconstructing" byte bar (unit "B"); that bar's
    count is what we report. Other bars (files fetched, bytes on the wire) are kept quiet."""
    try:
        from tqdm.auto import tqdm as base
    except ImportError:  # only in tests: huggingface_hub always brings tqdm
        base = _QuietBar

    class Bridge(base):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._reports = kwargs.get("unit") == "B" and str(kwargs.get("desc", "")).startswith(
                "Reconstructing"
            )
            kwargs.pop("name", None)
            kwargs["file"] = open(os.devnull, "w")  # noqa: SIM115 - closed with the bar
            kwargs["disable"] = False  # a disabled bar does not count
            super().__init__(*args, **kwargs)

        def update(self, n: float | None = 1) -> bool | None:
            shown = super().update(n)
            if self._reports:
                report(int(self.n))
            return shown

        def close(self) -> None:
            if getattr(self, "_reports", False):
                report(int(self.n))
            file = getattr(self, "fp", None)
            super().close()
            try:
                if file is not None:
                    file.close()
            except (OSError, ValueError):
                pass

    return Bridge


class _QuietBar:
    """The few tqdm calls a progress bar gets, for when tqdm itself is not installed."""

    def __init__(self, iterable: Any = None, total: float | None = None, initial: float = 0, **_: Any):
        self.iterable, self.total, self.n, self.fp = iterable, total, initial, _.get("file")

    def __iter__(self) -> Any:
        return iter(self.iterable or ())

    def __enter__(self) -> _QuietBar:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def update(self, n: float | None = 1) -> None:
        self.n += n or 0

    def refresh(self, *args: Any, **kwargs: Any) -> None:
        pass

    def set_description(self, *args: Any, **kwargs: Any) -> None:
        pass

    set_description_str = set_postfix_str = set_description

    def close(self) -> None:
        pass


def run_download(
    models_dir: Path,
    emit: Callable[[dict[str, Any]], None],
    snapshot_download: Callable[..., Any] | None = None,
) -> None:
    """Download the pinned model into `models_dir`, reporting `{state, done, total}` events.

    Ends with a "done" or a "failed" event; never raises."""
    models_dir = Path(models_dir)
    total = local.model_bytes()
    try:
        if snapshot_download is None:
            from huggingface_hub import snapshot_download
        models_dir.mkdir(parents=True, exist_ok=True)
        already = _complete_bytes(models_dir)  # files finished earlier are skipped, not counted
        last = {"at": 0.0, "done": -1}

        def report(written: int) -> None:
            done = min(total, already + written)
            now = time.monotonic()
            if done == last["done"] or (now - last["at"] < _EMIT_EVERY and done < total):
                return
            last.update(at=now, done=done)
            emit({"state": "running", "done": done, "total": total})

        emit({"state": "running", "done": already, "total": total})
        snapshot_download(
            local.MODEL_REPO,
            revision=local.MODEL_REVISION,
            cache_dir=str(models_dir),
            allow_patterns=list(local.MODEL_FILES),
            tqdm_class=_progress_class(report),
        )
    except Exception as exc:
        log.warning("The model download failed", exc_info=True)
        emit({"state": "failed", "message": f"The download failed: {type(exc).__name__}: {exc}"})
        return
    status = local.model_status(models_dir)
    if status != "ready":
        emit(
            {
                "state": "failed",
                "message": "The download ended but some model files are missing or the wrong "
                "size. Start it again to finish it.",
            }
        )
        return
    emit({"state": "done", "done": total, "total": total})


def default_command(models_dir: Path) -> list[str]:
    return [
        sys.executable,
        "-I",
        "-m",
        "bookcreator.images.local_setup",
        "download",
        "--models-dir",
        str(models_dir),
    ]


class DownloadError(Exception):
    """The download cannot start now. The message is for the user."""


class ModelDownload:
    """The one model download of the app: start (a click), progress events, cancel.

    `publish(event)` gets `{"type": "local_download", state, done, total, message}`; state is
    idle, running, done, failed or cancelled."""

    def __init__(
        self,
        publish: Callable[[dict[str, Any]], None] | None = None,
        command: Callable[[Path], list[str]] = default_command,
    ):
        self._publish = publish or (lambda event: None)
        self._command = command
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._cancelled = False
        self._state: dict[str, Any] = {
            "state": "idle",
            "done": 0,
            "total": local.model_bytes(),
            "message": "",
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **changes: Any) -> dict[str, Any]:
        """Change the state (hold the lock) and return the event to publish."""
        self._state.update(changes)
        return {"type": "local_download", **self._state}

    def start(self, models_dir: Path) -> None:
        models_dir = Path(models_dir)
        with self._lock:
            if self._proc is not None:
                raise DownloadError("The model is already downloading.")
            try:
                models_dir.mkdir(parents=True, exist_ok=True)
                proc = subprocess.Popen(
                    self._command(models_dir),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                    env=_worker_env({"HF_HUB_DISABLE_TELEMETRY": "1"}),
                )
            except OSError as exc:
                raise DownloadError(f"The download cannot start: {exc.strerror or exc}") from None
            self._proc = proc
            self._cancelled = False
            event = self._set(state="running", done=0, total=local.model_bytes(), message="")
            self._thread = threading.Thread(
                target=self._pump, args=(proc,), name="local-download", daemon=True
            )
            self._thread.start()
        self._publish(event)

    def _pump(self, proc: subprocess.Popen[str]) -> None:
        final: dict[str, Any] | None = None
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("state") == "running":
                with self._lock:
                    event = self._set(
                        done=int(message.get("done") or 0),
                        total=int(message.get("total") or self._state["total"]),
                    )
                self._publish(event)
            elif message.get("state") in ("done", "failed"):
                final = message
        code = proc.wait()
        for pipe in (proc.stdin, proc.stdout):
            try:
                if pipe is not None:
                    pipe.close()
            except OSError:
                pass
        with self._lock:
            if self._cancelled:
                event = self._set(
                    state="cancelled",
                    message="Download stopped. What is downloaded is kept; Download continues it.",
                )
            elif final and final.get("state") == "done":
                event = self._set(state="done", done=self._state["total"], message="")
            elif final:
                event = self._set(state="failed", message=str(final.get("message") or ""))
            else:
                event = self._set(
                    state="failed", message=f"The download stopped unexpectedly (exit code {code})."
                )
            self._proc = None
        self._publish(event)

    def cancel(self) -> None:
        """Stop the download now (the files so far stay, so it reads "partial")."""
        with self._lock:
            proc, thread = self._proc, self._thread
            if proc is None:
                return
            if proc.poll() is None:  # one that already finished keeps its own result
                self._cancelled = True
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(_CANCEL_WAIT)
            except subprocess.TimeoutExpired:
                proc.kill()
        if thread is not None:
            thread.join(_CANCEL_WAIT)


# -------------------------------------------------------------- subprocess entries


def _exit_when_parent_goes() -> None:
    """Stop this process when stdin closes: the app that started it is gone."""

    def watch() -> None:
        try:
            while sys.stdin.readline():
                pass
        finally:
            os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bookcreator.images.local_setup")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="print the packages and GPU as JSON")
    download = commands.add_parser("download", help="download the model, as JSON lines")
    download.add_argument("--models-dir", required=True)
    args = parser.parse_args(argv)
    logging.basicConfig(
        stream=sys.stderr, level=logging.INFO, format="local-setup %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # not one line per file request
    # Keep stdout for our JSON: anything a library prints goes to stderr instead.
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr

    def emit(message: dict[str, Any]) -> None:
        out.write(json.dumps(message) + "\n")
        out.flush()

    if args.command == "probe":
        emit(probe())
        return 0
    _exit_when_parent_goes()
    run_download(Path(args.models_dir), emit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
