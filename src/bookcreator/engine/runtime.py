"""The local AI engine: a pinned Ollama release that the app downloads, unpacks and runs itself.

    <cache_dir>/engine/download.part            the download while it is under way
    <cache_dir>/engine/ollama-<version>/        the unpacked release (bin/ollama, lib/ollama/...)
    <cache_dir>/engine/ollama.log               the engine's own output (the last start only)
    <cache_dir>/engine/home/                    HOME for the engine (Ollama's ~/.ollama)
    <cache_dir>/engine-models/                  the models it pulls (OLLAMA_MODELS)

Nothing installs by itself: only `install()`, which only the Install button calls. The download
is checked against the pinned size and SHA-256, unpacked into a temporary folder next to its
place and renamed into place, so a failed or cancelled install leaves nothing behind.

The engine runs as a child of the app (`ollama serve` bound to 127.0.0.1 on a free port, under a
small supervisor that stops it when the app goes, however it goes), without the API-key
variables. If the app's engine is not installed and an Ollama already answers on
127.0.0.1:11434, that one is used instead ("system"); the app never stops it.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, Protocol

import httpx

from bookcreator.engine import local_http

log = logging.getLogger(__name__)

# The pinned release: Ollama v0.40.21 (published 2026-12-04), the latest stable release on
# 2026-12-07. Size and SHA-256 as GitHub's release API lists the asset ("digest"), the same
# SHA-256 as the release's own sha256sum.txt.
ENGINE_VERSION = "0.40.21"
ENGINE_URL = (
    f"https://github.com/ollama/ollama/releases/download/v{ENGINE_VERSION}/ollama-linux-amd64.tar.zst"
)
ENGINE_SHA256 = "cd138f8e33433ad7d5c227859e7dc04f6333e69fb1ad1729da5d972602064d7b"
ENGINE_BYTES = 1_678_084_821

SYSTEM_URL = "http://127.0.0.1:11434"  # an Ollama the author runs themselves
SYSTEM_MESSAGE = (
    "Using the Ollama already running on this computer; its own settings decide what it sends "
    "online."
)

# Ollama's switches for what it would send online without being asked. In v0.40.21 (read in
# its source: envconfig/config.go, server/model_recommendations.go,
# server/model_show_cache.go) OLLAMA_NO_CLOUD stops the model-recommendations fetch from
# ollama.com at start (and every few hours), the cloud hydration of the model-show cache and
# cloud models. We found no update check or telemetry in the server's code (the updater is in
# Ollama's desktop app, which we do not use). Checked by hand: with it, `serve` opened no connection
# off 127.0.0.1 over a start, tags, show, a generate and a minute idle. A pull the author
# starts still goes to the registry, as it must.
ENGINE_SWITCHES = {"OLLAMA_NO_CLOUD": "1"}
ENGINE_DIR = "engine"  # in the cache folder
MODELS_DIR = "engine-models"  # in the cache folder
LOG_FILE = "ollama.log"
PART_FILE = "download.part"
_UNPACK_PREFIX = ".unpack-"

START_TIMEOUT = 60.0  # seconds `ollama serve` gets to answer (it answers within a second or two)
STOP_TIMEOUT = 15.0
# The longest the app waits for the engine to let go of its models (`/api/ps` lists none) before
# the picture worker loads; a model usually leaves the card within a second.
UNLOAD_TIMEOUT = 10.0
_UNLOAD_POLL = 0.1
_PROBE_TIMEOUT = 0.5  # asking whether an Ollama answers on 127.0.0.1
_EMIT_EVERY = 0.5  # seconds between progress events
_CHUNK = 1 << 20

NOT_INSTALLED = "The local AI engine is not installed. Install it in Settings, Local AI engine."


class EngineError(Exception):
    """The engine cannot do this now. The message is for the author."""


class _Cancelled(Exception):
    pass


class Process(Protocol):
    stdin: IO[str] | None
    pid: int

    def poll(self) -> int | None: ...
    def wait(self, timeout: float | None = None) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...


Spawner = Callable[[list[str], dict[str, str], IO[bytes]], Process]


def free_port() -> int:
    """A TCP port free on 127.0.0.1 right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def engine_env(port: int, models_dir: Path, home: Path) -> dict[str, str]:
    """The engine's environment: ours without API keys and without the author's own OLLAMA_*
    settings, bound to 127.0.0.1:<port>, with the app's models folder, Ollama's cloud models
    off, and `home` as HOME (Ollama keeps a key and a cache in ~/.ollama: they stay in the
    engine's folder instead of the author's home)."""
    from bookcreator.jobs.gpu_worker import without_secrets

    env = {k: v for k, v in without_secrets().items() if not k.startswith("OLLAMA_")}
    env["OLLAMA_HOST"] = f"127.0.0.1:{port}"
    env["OLLAMA_MODELS"] = str(models_dir)
    env.update(ENGINE_SWITCHES)
    env["HOME"] = str(home)
    return env


def _spawn(command: list[str], env: dict[str, str], log_file: IO[bytes]) -> Process:
    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
    )


def _safe_member(member: tarfile.TarInfo, root: Path) -> bool:
    """True if the member stays inside `root` (the `data` filter checks again when extracting)."""
    name = member.name
    if not name or name.startswith("/") or ".." in Path(name).parts:
        return False
    try:
        (root / name).resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def unpack(archive: Path, engine_dir: Path, target: Path, cancelled: Callable[[], bool]) -> None:
    """Unpack a `.tar.zst` Ollama release into `target` (which must not exist yet).

    Everything goes into a temporary folder in `engine_dir` first and is renamed into place at
    the end; on any error the temporary folder is removed and nothing is left. Members that would
    land outside the folder (absolute paths, `..`, links pointing out) are refused."""
    import zstandard

    tmp = Path(tempfile.mkdtemp(prefix=_UNPACK_PREFIX, dir=engine_dir))
    try:
        with (
            open(archive, "rb") as fh,
            zstandard.ZstdDecompressor().stream_reader(fh) as reader,
            tarfile.open(fileobj=reader, mode="r|") as tar,
        ):
            for member in tar:
                if cancelled():
                    raise _Cancelled
                if not _safe_member(member, tmp):
                    raise EngineError(
                        "The downloaded engine has a file outside its folder, so it was refused. "
                        "Nothing was installed."
                    )
                if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                    continue
                tar.extract(member, tmp, filter="data")
        binary = tmp / "bin" / "ollama"
        if not binary.is_file():
            raise EngineError(
                "The downloaded engine does not have the program it should (bin/ollama). "
                "Nothing was installed."
            )
        binary.chmod(binary.stat().st_mode | 0o700)
        tmp.replace(target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


class LocalEngine:
    """The one local AI engine of the app: install (a click), run on demand, stop with the app.

    `publish(event)` gets `{"type": "engine", **status()}` as the install goes and when the
    engine starts or stops. `cache_dir` is a folder or a function giving it (the setting can
    change while the app runs)."""

    def __init__(
        self,
        cache_dir: Path | Callable[[], Path],
        publish: Callable[[dict[str, Any]], None] | None = None,
        *,
        url: str = ENGINE_URL,
        sha256: str = ENGINE_SHA256,
        size: int = ENGINE_BYTES,
        version: str = ENGINE_VERSION,
        spawner: Spawner | None = None,
        system_url: str | None = SYSTEM_URL,
        start_timeout: float = START_TIMEOUT,
    ):
        from bookcreator.engine.models import EngineModels

        self._cache_dir = cache_dir if callable(cache_dir) else (lambda: Path(cache_dir))
        self._publish = publish or (lambda event: None)
        self.url, self.sha256, self.size, self.version = url, sha256.lower(), size, version
        self._spawner = spawner or _spawn
        self.system_url = system_url
        self.start_timeout = start_timeout
        self.unload_timeout = UNLOAD_TIMEOUT
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()  # one start at a time
        self._installing = False
        self._unpacking = False  # the download is done and checked; it is being unpacked
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._done = 0
        self._failed: str | None = None  # the last failure, in words (cleared by the next try)
        self._note = ""  # a word on the last install that did not fail (cancelled)
        self._proc: Process | None = None
        self._log: IO[bytes] | None = None
        self._base_url: str | None = None
        self._starting = False
        self.models = EngineModels(self, self._publish)

    # ------------------------------------------------------------------ places

    @property
    def cache_dir(self) -> Path:
        return Path(self._cache_dir()).expanduser()

    @property
    def engine_dir(self) -> Path:
        return self.cache_dir / ENGINE_DIR

    @property
    def models_dir(self) -> Path:
        return self.cache_dir / MODELS_DIR

    @property
    def install_dir(self) -> Path:
        return self.engine_dir / f"ollama-{self.version}"

    @property
    def binary(self) -> Path:
        return self.install_dir / "bin" / "ollama"

    @property
    def home_dir(self) -> Path:
        """HOME for the engine (Ollama writes ~/.ollama: its key and a cache)."""
        return self.engine_dir / "home"

    @property
    def log_path(self) -> Path:
        return self.engine_dir / LOG_FILE

    def installed(self) -> bool:
        """The pinned release is unpacked in the cache folder."""
        return self.binary.is_file()

    # ------------------------------------------------------------------ status

    def _system_answers(self) -> bool:
        return self.system_url is not None and _answers(self.system_url, _PROBE_TIMEOUT)

    def _uses_system(self) -> bool:
        return not self.installed() and self._system_answers()

    def status(self) -> dict[str, Any]:
        """`{state, source, message, done, total, installed}`: state is not_installed, installing,
        stopped, starting, running or failed; source is "app" or "system"."""
        base = {"source": "app", "done": 0, "total": self.size}
        with self._lock:
            if self._installing:
                message = "Unpacking…" if self._unpacking else ""
                return {**base, "state": "installing", "message": message, "done": self._done, "installed": False}
            self._reap_locked()
            if self._proc is not None:
                state = "starting" if self._starting else "running"
                return {**base, "state": state, "message": "", "installed": True}
            failed, note = self._failed, self._note
        installed = self.installed()
        if failed:
            return {**base, "state": "failed", "message": failed, "installed": installed}
        if installed:
            return {**base, "state": "stopped", "message": "", "installed": True}
        if self._system_answers():
            return {
                **base,
                "state": "running",
                "source": "system",
                "message": SYSTEM_MESSAGE,
                "installed": False,
            }
        return {**base, "state": "not_installed", "message": note, "installed": False}

    def _emit(self) -> None:
        self._publish({"type": "engine", **self.status()})

    def _reap_locked(self) -> None:
        """Notice an engine process that ended by itself."""
        proc = self._proc
        if proc is None or self._starting:
            return
        code = proc.poll()
        if code is None:
            return
        self._proc, self._base_url = None, None
        self._close_log_locked()
        self._failed = (
            f"The local AI engine stopped unexpectedly (exit code {code}). "
            f"Its log is in {self.log_path}."
        )

    # ----------------------------------------------------------------- install

    def install(self) -> None:
        """Start downloading and unpacking the pinned release in the background."""
        with self._lock:
            if self._installing:
                raise EngineError("The local AI engine is already being installed.")
            if self.installed():
                raise EngineError("The local AI engine is already installed.")
            self._installing = True
            self._cancel.clear()
            self._failed, self._note, self._done = None, "", 0
            self._thread = threading.Thread(target=self._install, name="engine-install", daemon=True)
            self._thread.start()
        self._emit()

    def cancel_install(self, wait: float = 0.0) -> None:
        """Stop an install; nothing of it is kept. It ends at the next piece downloaded (or
        unpacked); `wait` seconds are given for that."""
        with self._lock:
            if not self._installing:
                return
            self._cancel.set()
            thread = self._thread
        if wait > 0 and thread is not None and thread is not threading.current_thread():
            thread.join(wait)

    def _install(self) -> None:
        engine_dir = self.engine_dir
        part = engine_dir / PART_FILE
        failed: str | None = None
        note = ""
        try:
            engine_dir.mkdir(parents=True, exist_ok=True)
            for stale in engine_dir.glob(_UNPACK_PREFIX + "*"):
                shutil.rmtree(stale, ignore_errors=True)
            self._download(part)
            with self._lock:
                self._unpacking = True
            self._emit()
            unpack(part, engine_dir, self.install_dir, self._cancel.is_set)
            for old in engine_dir.glob("ollama-*"):  # an earlier pinned release
                if old != self.install_dir and old.is_dir():
                    shutil.rmtree(old, ignore_errors=True)
        except _Cancelled:
            note = "Install cancelled. Nothing was kept."
        except EngineError as exc:
            failed = str(exc)
        except httpx.HTTPStatusError as exc:
            failed = (
                f"The engine download failed (the server answered {exc.response.status_code}). "
                "Nothing was installed. Try again later."
            )
        except httpx.HTTPError as exc:
            failed = f"The engine download failed ({type(exc).__name__}). Nothing was installed. Check the internet connection and try again."
        except OSError as exc:
            failed = f"Cannot write the engine into the cache folder: {exc.strerror or exc}. Nothing was installed."
        except Exception as exc:  # a damaged archive (zstd or tar errors) and anything else
            log.warning("The engine install failed", exc_info=True)
            failed = f"The downloaded engine cannot be unpacked ({type(exc).__name__}). Nothing was installed."
        finally:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            with self._lock:
                self._installing = self._unpacking = False
                self._failed, self._note = failed, note
                self._thread = None
        if failed:
            log.warning("The engine install failed: %s", failed)
        self._emit()

    def _download(self, part: Path) -> None:
        digest = hashlib.sha256()
        done = 0
        last = 0.0
        self._emit()
        timeout = httpx.Timeout(30.0, read=120.0)
        with (
            httpx.Client(timeout=timeout, follow_redirects=True) as client,
            client.stream("GET", self.url) as response,
        ):
            response.raise_for_status()
            with open(part, "wb") as out:
                for chunk in response.iter_bytes(_CHUNK):
                    if self._cancel.is_set():
                        raise _Cancelled
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if done > self.size:
                        break
                    with self._lock:
                        self._done = done
                    now = time.monotonic()
                    if now - last >= _EMIT_EVERY:
                        last = now
                        self._emit()
        if self._cancel.is_set():
            raise _Cancelled
        if done != self.size or digest.hexdigest() != self.sha256:
            raise EngineError(
                "The engine download is not the expected file (its size or checksum does not "
                "match). Nothing was installed. Try again later."
            )
        with self._lock:
            self._done = done
        self._emit()

    # ----------------------------------------------------------------- running

    def ensure_running(self) -> str:
        """The base URL of a running engine, starting the app's own if needed.

        Uses a system Ollama (127.0.0.1:11434) when the app's engine is not installed and one
        answers there. `EngineError` says why it cannot run."""
        with self._start_lock:
            with self._lock:
                self._reap_locked()
                if self._proc is not None and self._base_url:
                    return self._base_url
                if self._installing:
                    raise EngineError("The local AI engine is still being installed.")
            if not self.installed():
                if self._system_answers():
                    return str(self.system_url)
                raise EngineError(NOT_INSTALLED)
            return self._start()

    def _start(self) -> str:
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        self.engine_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        command = [
            sys.executable, "-I", "-m", "bookcreator.engine.runtime", "supervise",
            str(self.binary), "serve",
        ]
        log_file = open(self.log_path, "wb")  # noqa: SIM115 - closed when the engine stops
        try:
            proc = self._spawner(command, engine_env(port, self.models_dir, self.home_dir), log_file)
        except OSError as exc:
            log_file.close()
            with self._lock:
                self._failed = f"The local AI engine cannot start: {exc.strerror or exc}."
            self._emit()
            raise EngineError(self._failed) from None
        with self._lock:
            self._proc, self._log, self._base_url = proc, log_file, base_url
            self._starting, self._failed = True, None
        self._emit()
        deadline = time.monotonic() + self.start_timeout
        while True:
            if _answers(base_url, 1.0):
                break
            code = proc.poll()
            if code is not None or time.monotonic() > deadline:
                why = (
                    f"stopped as it started (exit code {code})" if code is not None
                    else f"did not answer within {self.start_timeout:.0f} seconds"
                )
                self._halt(proc)
                with self._lock:
                    if self._proc is proc:
                        self._proc, self._base_url = None, None
                        self._close_log_locked()
                    self._starting = False
                    self._failed = f"The local AI engine {why}. Its log is in {self.log_path}."
                    message = self._failed
                self._emit()
                raise EngineError(message)
            time.sleep(0.1)
        with self._lock:
            self._starting = False
        log.info("The local AI engine is running at %s", base_url)
        self._emit()
        return base_url

    def _close_log_locked(self) -> None:
        if self._log is not None:
            try:
                self._log.close()
            except OSError:
                pass
            self._log = None

    @staticmethod
    def _halt(proc: Process) -> None:
        """Stop the supervisor (which stops `ollama serve`): close its stdin, then signals."""
        if proc.poll() is not None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(STOP_TIMEOUT)
                return
            except subprocess.TimeoutExpired:
                pass
        proc.terminate()
        try:
            proc.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            log.warning("The local AI engine did not stop; killing it")
            proc.kill()
            proc.wait()

    def stop(self) -> None:
        """Stop the app's engine (a system Ollama is never stopped). Safe to call any time."""
        with self._lock:
            proc, self._proc, self._base_url = self._proc, None, None
            was_running = proc is not None
        if proc is not None:
            self._halt(proc)
        with self._lock:
            self._close_log_locked()
            self._starting = False
        if was_running:
            self._emit()

    def close(self) -> None:
        """For quitting: stop an install (nothing is kept) and the engine."""
        self.cancel_install(wait=STOP_TIMEOUT)
        self.stop()

    def running_url(self) -> str | None:
        """The URL of an engine that is up now (the app's, or a system one in use), else None.
        Never starts anything."""
        with self._lock:
            self._reap_locked()
            if self._proc is not None and not self._starting:
                return self._base_url
        if self._uses_system():
            return str(self.system_url)
        return None

    def runnable(self) -> bool:
        """The engine is installed, or a system Ollama is there to be used."""
        return self.installed() or self._system_answers()

    def unload_all(self) -> None:
        """Ask a running engine to let go of every loaded model (`keep_alive: 0`), so the picture
        worker has the GPU, and wait until it lists none (at most `unload_timeout` seconds: an
        unload answers before the model has left the card). Does nothing when no engine runs.
        Never raises."""
        url = self.running_url()
        if url is None:
            return
        try:
            with local_http.client(base_url=url, timeout=30.0) as client:
                loaded = _loaded(client)
                for name in loaded:
                    client.post("/api/generate", json={"model": name, "keep_alive": 0})
        except (httpx.HTTPError, ValueError, AttributeError):
            log.warning("Could not unload the local AI engine's models", exc_info=True)
            return
        if loaded:
            self.wait_unloaded()

    def wait_unloaded(self, model: str | None = None, timeout: float | None = None) -> bool:
        """Wait until the engine lists no loaded model (or not `model`), for at most `timeout`
        seconds (`unload_timeout` if None). True once it is so, or when no engine runs; False
        when the time ran out or the engine could not be asked. Never raises."""
        url = self.running_url()
        if url is None:
            return True
        deadline = time.monotonic() + (self.unload_timeout if timeout is None else timeout)
        try:
            with local_http.client(base_url=url, timeout=5.0) as client:
                while True:
                    loaded = _loaded(client)
                    gone = model not in loaded if model is not None else not loaded
                    if gone:
                        return True
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(_UNLOAD_POLL)
        except (httpx.HTTPError, ValueError, AttributeError):
            log.warning("Could not ask the local AI engine what it has loaded", exc_info=True)
            return False
        log.warning("The local AI engine still holds %s after %.0f s", model or "models", self.unload_timeout)
        return False


def _loaded(client: httpx.Client) -> list[str]:
    """The names of the models the engine has loaded now (`/api/ps`)."""
    response = client.get("/api/ps")
    response.raise_for_status()
    names = []
    for model in response.json().get("models") or []:
        name = model.get("model") or model.get("name")
        if name:
            names.append(str(name))
    return names


def _answers(base_url: str, timeout: float) -> bool:
    try:
        with local_http.client(timeout=timeout) as client:
            response = client.get(f"{base_url}/api/version")
    except httpx.HTTPError:
        return False
    return response.status_code == 200


# ------------------------------------------------------------------ the supervisor


def _die_with_parent() -> None:
    """In the child, before exec: get SIGTERM when the supervisor dies (Linux only)."""
    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


def _end_group(pgid: int) -> None:
    """Kill what is left of the child's process group (the model runners `ollama serve` started:
    they would hold the graphics card if serve died before them)."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def supervise(argv: list[str]) -> int:
    """Run `argv` (`ollama serve`) and stop it when our stdin closes (the app is gone or asked)
    or when we get SIGTERM or SIGINT. If we are killed outright, the kernel stops it too.

    The child runs in its own process group (with its own children, the model runners): once it
    has ended, whatever is left of the group is killed, so no runner outlives a serve that was
    killed or crashed.

    Only the main thread ever waits on the child, and only with `poll()`: the signal handler and
    the stdin watcher just raise a flag (a handler that waited on the child would deadlock with
    a main thread already blocked in `wait()`)."""
    child = subprocess.Popen(  # noqa: PLW1509
        argv, stdin=subprocess.DEVNULL, preexec_fn=_die_with_parent, start_new_session=True
    )
    stop = threading.Event()

    def on_signal(signum: int, frame: Any) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    def watch() -> None:
        try:
            while sys.stdin.readline():
                pass
        finally:
            stop.set()

    threading.Thread(target=watch, daemon=True).start()
    while child.poll() is None and not stop.is_set():
        stop.wait(0.2)
    if child.poll() is not None:
        _end_group(child.pid)
        return int(child.returncode)
    child.terminate()  # serve alone: it stops its runners itself
    deadline = time.monotonic() + 10
    while child.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if child.poll() is None:
        child.kill()
        child.wait()
    _end_group(child.pid)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) < 2 or args[0] != "supervise":
        print("usage: python -m bookcreator.engine.runtime supervise PROGRAM [ARGS...]", file=sys.stderr)
        return 2
    return supervise(args[1:])


if __name__ == "__main__":
    sys.exit(main())
