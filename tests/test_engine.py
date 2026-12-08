"""The local AI engine (an app-managed Ollama): install, run, models, GPU hand-off, routes.

Nothing here downloads the real engine or a real model: a small local HTTP server stands in for
GitHub and for Ollama's API, and the engine process is started through an injectable spawner.
"""

import hashlib
import io
import json
import os
import signal
import socket
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import zstandard
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext, use_fake_providers
from bookcreator.engine import checker_ready
from bookcreator.engine import runtime
from bookcreator.engine.models import MODELS, EngineModel
from bookcreator.engine.runtime import EngineError, LocalEngine
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences

WAIT = 10.0


def wait_for(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


# ------------------------------------------------------------------ test fixtures


class FakeHttp:
    """A tiny HTTP server on 127.0.0.1: `routes[(method, path)] = handler(body) -> (status, bytes
    or list of lines)`. Records every request as (method, path, parsed JSON body or None)."""

    def __init__(self, port: int = 0):
        self.routes: dict[tuple[str, str], object] = {}
        self.requests: list[tuple[str, str, object]] = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw) if raw else None
                except ValueError:
                    body = raw
                server.requests.append((method, self.path, body))
                handler = server.routes.get((method, self.path))
                if handler is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status, payload = handler(body)
                if isinstance(payload, list):  # streamed JSON lines
                    self.send_response(status)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    for line in payload:
                        self.wfile.write((json.dumps(line) + "\n").encode())
                        self.wfile.flush()
                    return
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

            def do_DELETE(self):
                self._serve("DELETE")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True)
        self._thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def http():
    servers = []

    def make(port: int = 0) -> FakeHttp:
        server = FakeHttp(port)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


def fake_archive(members: dict[str, bytes] | None = None, *, extra: list[tarfile.TarInfo] = ()) -> bytes:
    """A small `.tar.zst` laid out like Ollama's: bin/ollama and lib/ollama/..."""
    members = members if members is not None else {
        "bin/ollama": b"#!/bin/sh\necho fake ollama\n",
        "lib/ollama/libggml-base.so": b"\0" * 5000,
    }
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
        for info in extra:
            tar.addfile(info)
    return zstandard.ZstdCompressor().compress(raw.getvalue())


def engine_for(tmp_path, server=None, archive=b"", *, sha256=None, events=None, **kwargs) -> LocalEngine:
    if server is not None:
        server.routes[("GET", "/ollama.tar.zst")] = lambda body: (200, archive)
    return LocalEngine(
        tmp_path / "cache",
        publish=(events.append if events is not None else None),
        url=f"{server.url}/ollama.tar.zst" if server else "http://127.0.0.1:9/none",
        sha256=sha256 if sha256 is not None else hashlib.sha256(archive).hexdigest(),
        size=len(archive),
        system_url=kwargs.pop("system_url", None),
        **kwargs,
    )


class FakeProcess:
    """What the spawner returns: an Ollama stand-in answering on the port it was given."""

    def __init__(self, http, command, env):
        self.command, self.env = command, env
        port = int(env["OLLAMA_HOST"].rsplit(":", 1)[1])
        self.server = http(port)
        self.server.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.0.1"})
        self.stdin = None
        self.pid = 4242
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        if self.returncode is None:
            self.server.close()
            self.returncode = 0

    kill = terminate


class Spawner:
    def __init__(self, http):
        self.http = http
        self.started: list[FakeProcess] = []

    def __call__(self, command, env, log):
        proc = FakeProcess(self.http, command, env)
        self.started.append(proc)
        return proc


# --------------------------------------------------------------------- the pins


def test_pinned_release_is_the_linux_x86_64_zst_with_a_checksum():
    assert runtime.ENGINE_URL.startswith("https://github.com/ollama/ollama/releases/download/v")
    assert runtime.ENGINE_URL.endswith(f"/v{runtime.ENGINE_VERSION}/ollama-linux-amd64.tar.zst")
    assert len(runtime.ENGINE_SHA256) == 64 and int(runtime.ENGINE_SHA256, 16) >= 0
    assert runtime.ENGINE_BYTES > 100_000_000


def test_the_checker_model_is_a_fixed_ollama_tag():
    checker = MODELS["checker"]
    assert isinstance(checker, EngineModel)
    assert checker.purpose == "checker" and checker.name == "Picture checker"
    assert checker.tag == "qwen3-vl:4b-instruct"  # the instruct model Task 1 measured, not "thinking"
    assert 3_000_000_000 < checker.bytes < 4_000_000_000


# ------------------------------------------------------------------------ install


def test_install_checks_sha256_and_refuses_a_bad_download(tmp_path, http):
    server = http()
    events = []
    engine = engine_for(tmp_path, server, fake_archive(), sha256="0" * 64, events=events)
    assert engine.status()["state"] == "not_installed"
    engine.install()
    wait_for(lambda: engine.status()["state"] not in ("installing",))
    status = engine.status()
    assert status["state"] == "failed"
    assert "checksum" in status["message"] and "Nothing was installed" in status["message"]
    assert not engine.installed()
    engine_dir = tmp_path / "cache" / "engine"
    assert [p.name for p in engine_dir.iterdir()] == []  # no download.part, nothing unpacked
    assert events[-1]["type"] == "engine" and events[-1]["state"] == "failed"


def test_install_unpacks_into_the_cache_and_reports_progress(tmp_path, http, monkeypatch):
    monkeypatch.setattr(runtime, "_EMIT_EVERY", 0.0)
    monkeypatch.setattr(runtime, "_CHUNK", 1024)
    server = http()
    big = os.urandom(102400)  # does not compress: the download has many pieces
    archive = fake_archive({"bin/ollama": b"#!/bin/sh\n", "lib/ollama/big.so": big})
    events = []
    engine = engine_for(tmp_path, server, archive, events=events)
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    assert engine.status()["state"] == "stopped" and engine.installed()
    binary = tmp_path / "cache" / "engine" / f"ollama-{runtime.ENGINE_VERSION}" / "bin" / "ollama"
    assert binary.is_file() and binary.stat().st_mode & 0o100
    assert (binary.parent.parent / "lib" / "ollama" / "big.so").read_bytes() == big
    assert not (tmp_path / "cache" / "engine" / "download.part").exists()
    progress = [e for e in events if e["state"] == "installing"]
    assert progress[0]["done"] == 0 and progress[0]["total"] == len(archive)
    assert len({e["done"] for e in progress}) > 2  # it moved along the way
    assert progress[-1]["message"] == "Unpacking…" and progress[-1]["done"] == len(archive)
    assert all(e["type"] == "engine" for e in events)
    assert events[-1]["state"] == "stopped"


def test_install_refuses_members_outside_the_engine_folder(tmp_path, http):
    server = http()
    evil = tarfile.TarInfo("../../escaped")
    evil.size = 0
    archive = fake_archive(extra=[evil])
    engine = engine_for(tmp_path, server, archive)
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    assert engine.status()["state"] == "failed" and not engine.installed()
    assert not (tmp_path / "escaped").exists() and not (tmp_path / "cache" / "escaped").exists()
    assert list((tmp_path / "cache" / "engine").iterdir()) == []


def test_install_needs_bin_ollama_in_the_archive(tmp_path, http):
    server = http()
    engine = engine_for(tmp_path, server, fake_archive({"README": b"hi"}))
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    assert engine.status()["state"] == "failed" and not engine.installed()


def test_cancelled_install_leaves_nothing(tmp_path, http, monkeypatch):
    monkeypatch.setattr(runtime, "_CHUNK", 256)
    server = http()
    archive = fake_archive({"bin/ollama": b"x", "lib/ollama/a": bytes(200_000)})
    gate = threading.Event()

    def slow(body):
        gate.wait(WAIT)
        return 200, archive

    server.routes[("GET", "/ollama.tar.zst")] = slow
    engine = LocalEngine(
        tmp_path / "cache", url=f"{server.url}/ollama.tar.zst",
        sha256=hashlib.sha256(archive).hexdigest(), size=len(archive), system_url=None,
    )
    engine.install()
    assert engine.status()["state"] == "installing"
    engine.cancel_install()
    gate.set()
    wait_for(lambda: engine.status()["state"] != "installing")
    status = engine.status()
    assert status["state"] == "not_installed" and "cancelled" in status["message"].lower()
    assert list((tmp_path / "cache" / "engine").iterdir()) == []


def test_install_twice_is_refused(tmp_path, http):
    server = http()
    archive = fake_archive()
    engine = engine_for(tmp_path, server, archive)
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    with pytest.raises(EngineError):
        engine.install()


# -------------------------------------------------------------------- running it


def installed_engine(tmp_path, http, **kwargs) -> tuple[LocalEngine, Spawner]:
    server = http()
    spawner = Spawner(http)
    engine = engine_for(tmp_path, server, fake_archive(), spawner=spawner, **kwargs)
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    assert engine.installed()
    return engine, spawner


def test_ensure_running_starts_serve_on_localhost_with_app_models_dir(tmp_path, http, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "sk-secret-engine")  # an API key in the author's shell
    monkeypatch.setenv("other_api_key", "sk-other-secret")
    monkeypatch.setenv("OLLAMA_ORIGINS", "*")  # the author's own Ollama settings are not passed on
    engine, spawner = installed_engine(tmp_path, http)
    url = engine.ensure_running()
    assert len(spawner.started) == 1
    proc = spawner.started[0]
    binary = tmp_path / "cache" / "engine" / f"ollama-{runtime.ENGINE_VERSION}" / "bin" / "ollama"
    assert proc.command[-2:] == [str(binary), "serve"]
    host, port = proc.env["OLLAMA_HOST"].rsplit(":", 1)
    assert host == "127.0.0.1" and url == f"http://127.0.0.1:{port}"
    assert proc.env["OLLAMA_MODELS"] == str(tmp_path / "cache" / "engine-models")
    assert "SOME_API_KEY" not in proc.env and "other_api_key" not in proc.env
    assert "sk-secret-engine" not in json.dumps(proc.env) and "sk-other" not in json.dumps(proc.env)
    assert "OLLAMA_ORIGINS" not in proc.env
    assert proc.env["OLLAMA_NO_CLOUD"] == "1"  # no cloud models: everything stays on this computer
    assert proc.env["HOME"] == str(tmp_path / "cache" / "engine" / "home")  # not the author's ~/.ollama
    status = engine.status()
    assert status["state"] == "running" and status["source"] == "app"

    assert engine.ensure_running() == url and len(spawner.started) == 1  # already up: same one
    engine.stop()
    assert proc.returncode is not None and engine.status()["state"] == "stopped"


def test_engine_that_dies_reads_failed_and_starts_again(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    spawner.started[0].server.close()
    spawner.started[0].returncode = 3
    status = engine.status()
    assert status["state"] == "failed" and "stopped unexpectedly" in status["message"]
    engine.ensure_running()
    assert len(spawner.started) == 2 and engine.status()["state"] == "running"
    engine.stop()


def test_ensure_running_without_an_engine_says_so(tmp_path):
    engine = LocalEngine(tmp_path / "cache", system_url=None)
    with pytest.raises(EngineError, match="not installed"):
        engine.ensure_running()


def test_system_ollama_is_used_when_app_engine_not_installed(tmp_path, http):
    system = http()
    system.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.9.0"})
    spawner = Spawner(http)
    engine = LocalEngine(tmp_path / "cache", system_url=system.url, spawner=spawner)
    status = engine.status()
    assert status["state"] == "running" and status["source"] == "system"
    assert status["message"] == (
        "Using the Ollama already running on this computer; its own settings decide what it "
        "sends online."
    )
    assert engine.ensure_running() == system.url and spawner.started == []
    engine.stop()  # never stops an Ollama the app did not start
    assert engine.status()["source"] == "system"
    assert ("GET", "/api/version", None) in system.requests


def test_system_ollama_is_not_used_once_the_app_engine_is_installed(tmp_path, http):
    system = http()
    system.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.9.0"})
    engine, spawner = installed_engine(tmp_path, http, system_url=system.url)
    assert engine.status()["source"] == "app" and engine.status()["state"] == "stopped"
    assert engine.ensure_running() != system.url and len(spawner.started) == 1
    engine.stop()


def test_unload_all_sets_keep_alive_zero_for_every_loaded_model(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.unload_all()  # not running: nothing to do, nothing started
    assert spawner.started == []
    engine.ensure_running()
    ollama = spawner.started[0].server
    loaded_models(ollama, ["qwen3-vl:4b-instruct"])
    engine.unload_all()
    assert ("POST", "/api/generate", {"model": "qwen3-vl:4b-instruct", "keep_alive": 0}) in ollama.requests
    engine.stop()


def loaded_models(server, names, lingers=0):
    """`/api/ps` lists `names` until each is unloaded (`keep_alive: 0`), and then still for
    `lingers` more asks (a model takes a moment to leave the card)."""
    loaded = {name: None for name in names}
    left = {"asks": lingers}

    def ps(body):
        listed = [{"name": n, "model": n} for n, gone in loaded.items() if gone is None or gone > 0]
        for n, gone in loaded.items():
            if gone is not None and gone > 0:
                loaded[n] = gone - 1
        return 200, {"models": listed}

    def generate(body):
        if body.get("keep_alive") == 0 and body.get("model") in loaded:
            loaded[body["model"]] = left["asks"]
        return 200, {"done": True}

    server.routes[("GET", "/api/ps")] = ps
    server.routes[("POST", "/api/generate")] = generate


def ps_asks(server) -> int:
    return sum(1 for method, path, _ in server.requests if (method, path) == ("GET", "/api/ps"))


def test_unload_all_waits_until_the_engine_lists_no_models(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    ollama = spawner.started[0].server
    loaded_models(ollama, ["qwen3-vl:4b-instruct", "llama3:8b"], lingers=3)
    engine.unload_all()
    assert ps_asks(ollama) >= 5  # the first look, three while they linger, one that is empty
    assert ollama.routes[("GET", "/api/ps")](None)[1] == {"models": []}
    engine.stop()


def test_unload_all_gives_up_waiting_after_its_time(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    ollama = spawner.started[0].server
    ollama.routes[("GET", "/api/ps")] = lambda body: (200, {"models": [{"model": "stuck:1b"}]})
    ollama.routes[("POST", "/api/generate")] = lambda body: (200, {"done": True})
    assert runtime.UNLOAD_TIMEOUT == 10.0
    engine.unload_timeout = 0.3
    started = time.monotonic()
    engine.unload_all()  # never raises
    assert time.monotonic() - started < 3
    assert engine.wait_unloaded(timeout=0.2) is False
    engine.stop()


def test_wait_unloaded_waits_for_one_model_only(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    assert engine.wait_unloaded("qwen3-vl:4b-instruct") is True  # no engine running: nothing loaded
    engine.ensure_running()
    ollama = spawner.started[0].server
    loaded_models(ollama, ["qwen3-vl:4b-instruct", "llama3:8b"], lingers=2)
    import httpx

    httpx.post(f"{ollama.url}/api/generate", json={"model": "qwen3-vl:4b-instruct", "keep_alive": 0})
    assert engine.wait_unloaded("qwen3-vl:4b-instruct", timeout=5) is True
    assert engine.wait_unloaded(timeout=0.2) is False  # the other one is still there
    engine.stop()


def test_unload_all_works_against_a_system_ollama(tmp_path, http):
    system = http()
    system.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.9.0"})
    loaded_models(system, ["llama3:8b"])
    engine = LocalEngine(tmp_path / "cache", system_url=system.url)
    engine.unload_all()
    assert ("POST", "/api/generate", {"model": "llama3:8b", "keep_alive": 0}) in system.requests


# ------------------------------------------------------------------------- models


def test_pull_progress_and_installed(tmp_path, http, monkeypatch):
    from bookcreator.engine import models

    monkeypatch.setattr(models, "_EMIT_EVERY", 0.0)
    events = []
    engine, spawner = installed_engine(tmp_path, http, events=events)
    assert engine.models.installed("checker") is False
    engine.ensure_running()
    ollama = spawner.started[0].server
    tag = MODELS["checker"].tag
    models_dir = tmp_path / "cache" / "engine-models"

    def pull(body):
        assert body == {"model": tag, "stream": True}
        manifest = models_dir / "manifests" / "registry.ollama.ai" / "library" / "qwen3-vl" / "4b-instruct"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("{}")
        return 200, [
            {"status": "pulling manifest"},
            {"status": "pulling aaa", "digest": "sha256:aaa", "total": 3000, "completed": 0},
            {"status": "pulling aaa", "digest": "sha256:aaa", "total": 3000, "completed": 1500},
            {"status": "pulling bbb", "digest": "sha256:bbb", "total": 1000, "completed": 1000},
            {"status": "pulling aaa", "digest": "sha256:aaa", "total": 3000, "completed": 3000},
            {"status": "verifying sha256 digest"},
            {"status": "success"},
        ]

    ollama.routes[("POST", "/api/pull")] = pull
    events.clear()
    engine.models.pull("checker")
    wait_for(lambda: engine.models.status("checker")["state"] != "pulling")
    assert engine.models.status("checker")["state"] == "installed"
    assert engine.models.installed("checker") is True
    pulled = [e for e in events if e["type"] == "engine_model"]
    assert all(e["model"] == "checker" for e in pulled)
    dones = [e["done"] for e in pulled if e["state"] == "pulling"]
    assert dones == sorted(dones) and 1500 in dones and 4000 in dones
    assert pulled[-1]["state"] == "installed"
    assert checker_ready_for(engine)

    ollama.routes[("DELETE", "/api/delete")] = lambda body: (200, {})
    engine.models.remove("checker")
    assert ("DELETE", "/api/delete", {"model": tag}) in ollama.requests
    engine.stop()


def checker_ready_for(engine) -> bool:
    class Ctx:
        pass

    ctx = Ctx()
    ctx.engine = engine
    return checker_ready(ctx)


def test_pull_error_reads_failed_with_words(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    spawner.started[0].server.routes[("POST", "/api/pull")] = lambda body: (
        200, [{"status": "pulling manifest"}, {"error": "pull model manifest: file does not exist"}]
    )
    engine.models.pull("checker")
    wait_for(lambda: engine.models.status("checker")["state"] != "pulling")
    status = engine.models.status("checker")
    assert status["state"] == "failed" and "file does not exist" in status["message"]
    assert not engine.models.installed("checker")
    engine.stop()


def test_unknown_model_is_refused(tmp_path):
    engine = LocalEngine(tmp_path / "cache", system_url=None)
    with pytest.raises(KeyError):
        engine.models.pull("gpt-5")


def test_installed_against_a_system_ollama_reads_its_tags(tmp_path, http):
    system = http()
    system.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.9.0"})
    system.routes[("GET", "/api/tags")] = lambda body: (
        200, {"models": [{"name": "qwen3-vl:4b-instruct", "model": "qwen3-vl:4b-instruct"}]}
    )
    engine = LocalEngine(tmp_path / "cache", system_url=system.url)
    assert engine.models.installed("checker") is True


# ------------------------------------------------------- the picture worker hand-off


def test_gpu_worker_client_is_marked_local_gpu():
    from bookcreator.jobs.gpu_worker import GpuWorkerClient

    assert GpuWorkerClient.local_gpu is True


# ---------------------------------------------------------------- context, routes


def make_ctx(root: Path) -> AppContext:
    config = root / "config"
    prefs = Preferences(books_dir=str(root / "books"), cache_dir=str(root / "cache"), text_provider="anthropic")
    return AppContext(config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets")


def test_context_engine_lives_in_the_cache_folder_and_stops_on_shutdown(tmp_path, http):
    ctx = make_ctx(tmp_path)
    assert isinstance(ctx.engine, LocalEngine)
    assert ctx.engine.engine_dir == tmp_path / "cache" / "engine"
    assert ctx.engine.models_dir == tmp_path / "cache" / "engine-models"
    spawner = Spawner(http)
    server = http()
    archive = fake_archive()
    server.routes[("GET", "/a")] = lambda body: (200, archive)
    ctx.engine = LocalEngine(
        lambda: Path(ctx.prefs.cache_dir), url=f"{server.url}/a", sha256=hashlib.sha256(archive).hexdigest(),
        size=len(archive), spawner=spawner, system_url=None,
    )
    ctx.engine.install()
    wait_for(lambda: ctx.engine.installed())
    ctx.engine.ensure_running()
    ctx.shutdown()
    assert spawner.started[0].returncode is not None


def api_client(ctx, port=5591):
    app = create_app(ctx, "tok", port, web_dist=Path("/nonexistent-web-dist"))
    client = TestClient(app, base_url=f"http://127.0.0.1:{port}")
    client.headers.update({"X-BookCreator-Token": "tok"})
    return client


def test_engine_routes_with_the_fake_engine_never_download_or_spawn(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the fake engine must not start processes or download")

    monkeypatch.setattr(runtime.subprocess, "Popen", refuse)
    monkeypatch.setattr(runtime.httpx, "Client", refuse)
    ctx = use_fake_providers(make_ctx(tmp_path))
    with api_client(ctx) as client:
        status = client.get("/api/engine").json()
        assert status["state"] == "not_installed" and status["download_bytes"] == runtime.ENGINE_BYTES
        assert [m["id"] for m in status["models"]] == ["checker", "qwen3.5:9b"]
        assert status["models"][0]["bytes"] == MODELS["checker"].bytes
        assert not checker_ready(ctx)
        assert client.post("/api/engine/install").status_code == 202
        status = client.get("/api/engine").json()
        assert status["state"] == "running" and status["models"][0]["installed"] is True
        assert checker_ready(ctx)
        assert client.delete("/api/engine/models/checker").status_code == 200
        assert client.get("/api/engine").json()["models"][0]["installed"] is False
        assert not checker_ready(ctx)
        assert client.post("/api/engine/models/checker").status_code == 202
        assert client.get("/api/engine").json()["models"][0]["installed"] is True
        assert client.post("/api/engine/models/nope").status_code == 404
        assert client.delete("/api/engine/install").status_code == 200
    assert not list((tmp_path / "cache").glob("engine*"))  # nothing written by the fake


def test_engine_routes_refuse_a_model_before_the_engine(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.engine = LocalEngine(tmp_path / "cache", system_url=None)
    with api_client(ctx, 5592) as client:
        refused = client.post("/api/engine/models/checker")
        assert refused.status_code == 409 and "Install the local AI engine first" in refused.json()["message"]


def test_check_pictures_pref_round_trips_through_the_api(tmp_path):
    from bookcreator.settings.prefs import load_prefs

    ctx = make_ctx(tmp_path)
    with api_client(ctx, 5593) as client:
        assert client.get("/api/settings").json()["check_pictures"] is True
        assert client.put("/api/settings", json={"check_pictures": False}).json()["check_pictures"] is False
    assert load_prefs(ctx.config_dir).check_pictures is False


def test_free_port_is_on_localhost():
    port = runtime.free_port()
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))  # still free


# ------------------------------------------------------ the real supervisor process

FAKE_OLLAMA = """#!{python}
import http.server, json, os, sys
host, port = os.environ["OLLAMA_HOST"].rsplit(":", 1)
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        body = json.dumps({{"version": "fake", "pid": os.getpid()}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
print("fake ollama", sys.argv[1:], flush=True)
http.server.HTTPServer((host, int(port)), H).serve_forever()
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is gone for our purposes
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


def real_engine(tmp_path, http):
    import sys

    server = http()
    script = FAKE_OLLAMA.format(python=sys.executable).encode()
    archive = fake_archive({"bin/ollama": script})
    engine = engine_for(tmp_path, server, archive)
    engine.install()
    wait_for(lambda: engine.status()["state"] != "installing")
    return engine


@pytest.mark.parametrize("how", ["stop", "app killed"])
def test_supervisor_stops_serve_when_asked_or_when_the_app_goes(tmp_path, http, how):
    import httpx

    engine = real_engine(tmp_path, http)
    url = engine.ensure_running()
    pid = httpx.get(f"{url}/api/version").json()["pid"]
    assert _alive(pid)
    assert "fake ollama ['serve']" in engine.log_path.read_text()
    if how == "stop":
        engine.stop()
    else:  # the supervisor dies without a word: the kernel tells serve (PR_SET_PDEATHSIG)
        engine._proc.kill()
        engine._proc.wait()
    wait_for(lambda: not _alive(pid))
    engine.stop()


def _children(pid: int) -> list[int]:
    try:
        return [int(p) for p in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
    except OSError:
        return []


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_supervisor_ends_with_its_child_on_a_signal(signum):
    import subprocess
    import sys

    supervisor = subprocess.Popen(
        [sys.executable, "-I", "-m", "bookcreator.engine.runtime", "supervise", "/bin/sleep", "300"],
        stdin=subprocess.PIPE,  # kept open: only the signal may end it
    )
    try:
        wait_for(lambda: _children(supervisor.pid))
        child = _children(supervisor.pid)[0]
        time.sleep(0.3)  # the supervisor is waiting on its child by now
        supervisor.send_signal(signum)
        supervisor.wait(5)  # raises TimeoutExpired if it hangs
        wait_for(lambda: not _alive(child), timeout=5)
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait()


def test_supervisor_stops_what_serve_left_behind():
    """`ollama serve` runs its models in child processes; if serve dies first (killed, or it
    crashed), they must not live on holding the graphics card: serve runs in its own process
    group, and the supervisor ends the whole group."""
    import subprocess
    import sys

    supervisor = subprocess.Popen(
        [sys.executable, "-I", "-m", "bookcreator.engine.runtime", "supervise",
         "/bin/sh", "-c", "sleep 300 & wait"],
        stdin=subprocess.PIPE,
    )  # fmt: skip
    try:
        wait_for(lambda: _children(supervisor.pid))
        serve = _children(supervisor.pid)[0]
        wait_for(lambda: _children(serve))
        runner = _children(serve)[0]
        assert os.getpgid(serve) == serve != os.getpgid(0)
        supervisor.stdin.close()  # the app asks it to stop: serve (the shell) dies, its child would not
        supervisor.wait(15)
        wait_for(lambda: not _alive(serve), timeout=5)
        wait_for(lambda: not _alive(runner), timeout=5)
    finally:
        if supervisor.poll() is None:
            supervisor.kill()
            supervisor.wait()


def test_engine_env_turns_off_everything_that_goes_online_unasked(tmp_path, monkeypatch):
    # Ollama v0.40.21: OLLAMA_NO_CLOUD gates the model-recommendations fetch at start, the
    # show-cache cloud hydration and cloud models; the author's own value cannot turn it back on.
    monkeypatch.setenv("OLLAMA_NO_CLOUD", "0")
    env = runtime.engine_env(5000, tmp_path / "models", tmp_path / "home")
    for name, value in runtime.ENGINE_SWITCHES.items():
        assert env[name] == value
    assert runtime.ENGINE_SWITCHES["OLLAMA_NO_CLOUD"] == "1"


# ------------------------------------------------- the author's proxy is not used for the engine


def test_engine_calls_do_not_go_through_the_authors_proxy(tmp_path, http, behind_a_proxy):
    # The system Ollama path: the start probe (`_answers`), `/api/tags`, the unload and its wait.
    system = http()
    system.routes[("GET", "/api/version")] = lambda body: (200, {"version": "0.9.0"})
    system.routes[("GET", "/api/tags")] = lambda body: (
        200, {"models": [{"name": "qwen3-vl:4b-instruct", "model": "qwen3-vl:4b-instruct"}]}
    )
    loaded_models(system, ["llama3:8b"])
    engine = LocalEngine(tmp_path / "cache", system_url=system.url)
    assert engine.status()["state"] == "running"
    assert engine.models.installed("checker") is True
    engine.unload_all()
    assert ("POST", "/api/generate", {"model": "llama3:8b", "keep_alive": 0}) in system.requests
    assert engine.wait_unloaded(timeout=1) is True


def test_model_pull_and_remove_do_not_go_through_the_authors_proxy(tmp_path, http, proxy_env):
    engine, spawner = installed_engine(tmp_path, http, start_timeout=3)  # installed without a proxy
    proxy_env()
    engine.ensure_running()  # the start probe answers
    ollama = spawner.started[0].server
    ollama.routes[("POST", "/api/pull")] = lambda body: (200, [{"status": "success"}])
    ollama.routes[("DELETE", "/api/delete")] = lambda body: (200, {})
    engine.models.pull("checker")
    wait_for(lambda: engine.models.status("checker")["state"] != "pulling")
    assert ("POST", "/api/pull", {"model": MODELS["checker"].tag, "stream": True}) in ollama.requests
    assert engine.models.status("checker")["state"] != "failed", engine.models.status("checker")["message"]
    engine.models.remove("checker")
    assert ("DELETE", "/api/delete", {"model": MODELS["checker"].tag}) in ollama.requests
    engine.stop()


def test_a_local_url_is_loopback():
    from bookcreator.engine.local_http import is_loopback

    for url in ("http://127.0.0.1:5000", "http://localhost:11434", "http://[::1]:80", "http://127.8.0.1"):
        assert is_loopback(url), url
    for url in ("http://192.168.1.4:11434", "https://ollama.example.com", "not a url"):
        assert not is_loopback(url), url


def test_the_engine_itself_keeps_the_authors_proxy_for_its_model_downloads(tmp_path, behind_a_proxy):
    # A model pull is made by `ollama serve` (the app only asks it on 127.0.0.1), so the proxy
    # the author set stays in the engine's environment.
    env = runtime.engine_env(5000, tmp_path / "models", tmp_path / "home")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        assert env[name] == behind_a_proxy


# ------------------------------------------------- cancelling a download never removes the model


def _installed_model(engine, server):
    tag = MODELS["checker"].tag

    def pull(body):
        manifest = engine.models_dir / "manifests" / "registry.ollama.ai" / "library" / "qwen3-vl" / "4b-instruct"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("{}")
        return 200, [{"status": "success"}]

    server.routes[("POST", "/api/pull")] = pull
    server.routes[("DELETE", "/api/delete")] = lambda body: (200, {})
    return tag


def test_cancel_download_after_the_pull_finished_keeps_the_model(tmp_path, http):
    # "Cancel download" pressed just after the download finished: nothing to stop, nothing removed.
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    ollama = spawner.started[0].server
    _installed_model(engine, ollama)
    ctx = make_ctx(tmp_path)
    ctx.engine = engine
    with api_client(ctx, 5594) as client:
        assert client.post("/api/engine/models/checker").status_code == 202
        wait_for(lambda: not engine.models.pulling("checker"))
        assert engine.models.installed("checker")
        cancelled = client.delete("/api/engine/models/checker/pull")
        assert cancelled.status_code == 200
        assert cancelled.json()["models"][0]["installed"] is True
        assert client.delete("/api/engine/models/nope/pull").status_code == 404
    assert engine.models.installed("checker")
    assert not any(path == "/api/delete" for _, path, _ in ollama.requests)
    engine.stop()


def test_cancel_route_stops_a_pull_and_remove_route_refuses_while_pulling(tmp_path, http):
    engine, spawner = installed_engine(tmp_path, http)
    engine.ensure_running()
    ollama = spawner.started[0].server
    asked, release = threading.Event(), threading.Event()

    def slow_pull(body):
        asked.set()
        assert release.wait(WAIT)
        return 200, [{"status": "pulling manifest"}, {"status": "success"}]

    ollama.routes[("POST", "/api/pull")] = slow_pull
    ollama.routes[("DELETE", "/api/delete")] = lambda body: (200, {})
    ctx = make_ctx(tmp_path)
    ctx.engine = engine
    with api_client(ctx, 5595) as client:
        assert client.post("/api/engine/models/checker").status_code == 202
        assert asked.wait(WAIT)
        refused = client.delete("/api/engine/models/checker")  # Remove is not Cancel
        assert refused.status_code == 409 and "Cancel the download first" in refused.json()["message"]
        assert client.delete("/api/engine/models/checker/pull").status_code == 200
        release.set()
        wait_for(lambda: not engine.models.pulling("checker"))
    status = engine.models.status("checker")
    assert status["state"] == "failed" and status["message"].startswith("Download stopped.")
    assert not any(path == "/api/delete" for _, path, _ in ollama.requests)
    engine.stop()


# ------------------------------------------------------------------ the story model


def test_the_story_model_is_installed_and_removed_through_the_engine_routes(tmp_path):
    ctx = use_fake_providers(make_ctx(tmp_path))
    with api_client(ctx, 5594) as client:
        client.post("/api/engine/install")
        story = next(m for m in client.get("/api/engine").json()["models"] if m["purpose"] == "story")
        assert (story["id"], story["name"], story["bytes"]) == ("qwen3.5:9b", "Qwen3.5 9B — recommended", 6_550_825_550)
        assert story["installed"] is True
        assert client.delete("/api/engine/models/qwen3.5%3A9b").status_code == 200
        story = next(m for m in client.get("/api/engine").json()["models"] if m["purpose"] == "story")
        assert story["installed"] is False
        assert client.post("/api/engine/models/qwen3.5%3A9b").status_code == 202


def test_the_story_model_pref_round_trips_through_the_api(tmp_path):
    from bookcreator.settings.prefs import load_prefs

    ctx = make_ctx(tmp_path)
    with api_client(ctx, 5595) as client:
        assert client.get("/api/settings").json()["story_model"] == "qwen3.5:9b"
        assert client.put("/api/settings", json={"story_model": "qwen3.5:9b"}).json()["story_model"] == "qwen3.5:9b"
    assert load_prefs(ctx.config_dir).story_model == "qwen3.5:9b"


class StubQueue:
    """A book's job queue as the graphics card's hand-off sees it."""

    def __init__(self, lease=None):
        self.lease = lease
        self.released = 0

    def release_idle_gpu(self):
        self.released += 1
        if self.lease is not None:
            self.lease.release(self)  # its worker is gone, so is its hold on the card


class StubBook:
    def __init__(self, queue):
        self.queue = queue


def gpu_ctx(*queues, lease=None):
    from bookcreator.engine.gpu import GpuLease

    class Ctx:
        books_lock = threading.RLock()
        open_books = {f"book-{i}": StubBook(q) for i, q in enumerate(queues)}
        gpu = lease or GpuLease()

    return Ctx()


def test_the_card_has_one_owner_and_its_owner_may_take_it_again():
    from bookcreator.engine.gpu import GpuLease

    lease, a, b = GpuLease(), object(), object()
    assert lease.try_acquire(a, "pictures") and lease.try_acquire(a, "pictures")
    lease.acquire(a, "pictures")  # no wait for its own owner
    assert not lease.try_acquire(b, "story") and lease.holder_kind() == "pictures"
    lease.release(b)  # not b's to let go
    assert lease.held_by(a)
    lease.release(a)
    assert lease.holder_kind() is None and lease.try_acquire(b, "story") and lease.held_by(b)


def test_a_waiter_says_it_waits_and_gets_the_card_when_it_is_let_go():
    from bookcreator.engine.gpu import GpuLease

    lease, a, b = GpuLease(), object(), object()
    lease.try_acquire(a, "pictures")
    seen: list = []
    let_go = threading.Timer(0.1, lambda: lease.release(a))
    let_go.start()
    lease.acquire(b, "story", waiting=seen.append, check=lambda: None, poll=0.01)
    assert seen == ["pictures", None] and lease.held_by(b)  # it says what holds the card


def test_a_waiter_says_when_the_card_changes_hands_to_another_kind():
    from bookcreator.engine.gpu import GpuLease

    lease, a, b, c = GpuLease(), object(), object(), object()
    lease.try_acquire(a, "story")
    seen: list = []

    def check():
        if seen == ["story"]:  # a's story ends and c's pictures take the card first
            lease.release(a)
            lease.try_acquire(c, "pictures")
        elif seen == ["story", "pictures"]:
            lease.release(c)

    lease.acquire(b, "pictures", waiting=seen.append, check=check, poll=0.001)
    assert seen == ["story", "pictures", None] and lease.held_by(b)


def test_a_waiter_that_is_stopped_stops_waiting_without_the_card():
    from bookcreator.engine.gpu import GpuLease

    class Stopped(Exception):
        pass

    lease, a, b = GpuLease(), object(), object()
    lease.try_acquire(a, "pictures")
    looks: list = []

    def check():
        looks.append(1)
        if len(looks) == 3:
            raise Stopped

    seen: list = []
    with pytest.raises(Stopped):
        lease.acquire(b, "story", check=check, waiting=seen.append, poll=0.001)
    assert seen == ["pictures", None] and lease.held_by(a)


def test_before_a_story_model_takes_the_card_every_book_lets_go_of_its_idle_worker():
    from bookcreator.engine.gpu import GpuLease, StoryCard

    lease = GpuLease()
    idle_a, idle_b = StubQueue(lease), StubQueue(lease)
    lease.try_acquire(idle_b, "pictures")  # b's worker is loaded but idle (b runs an export)
    ctx = gpu_ctx(idle_a, idle_b, lease=lease)
    owner = object()
    StoryCard(ctx).take(owner)
    assert (idle_a.released, idle_b.released) == (1, 1) and lease.held_by(owner)
    assert StoryCard(ctx).holds(owner)
    StoryCard(ctx).take(owner)  # again: no wait, nothing let go again
    assert idle_a.released == 1
    StoryCard(ctx).give_back(owner)
    assert lease.holder_kind() is None


def test_a_story_run_waits_for_the_pictures_says_so_and_can_be_stopped():
    from bookcreator.engine.gpu import GpuLease, StoryCard
    from bookcreator.text.base import RunHooks, run_hooks

    class Stopped(Exception):
        pass

    lease = GpuLease()
    batch = object()
    lease.try_acquire(batch, "pictures")
    looks: list = []

    def check():
        looks.append(1)
        if len(looks) == 3:
            raise Stopped

    seen: list = []
    with run_hooks(RunHooks(checkpoint=check, waiting=seen.append)), pytest.raises(Stopped):
        StoryCard(gpu_ctx(lease=lease)).take(object())
    assert seen == ["pictures", None] and lease.held_by(batch)

    seen.clear()
    owner = object()
    threading.Timer(0.1, lambda: lease.release(batch)).start()
    with run_hooks(RunHooks(checkpoint=lambda: None, waiting=seen.append)):
        StoryCard(gpu_ctx(lease=lease)).take(owner)
    assert seen == ["pictures", None] and lease.held_by(owner)


def test_a_story_request_outside_a_run_does_not_wait_it_says_who_has_the_card():
    from bookcreator.engine.gpu import PICTURES_BUSY, STORY_BUSY, GpuLease, StoryCard
    from bookcreator.text.base import TextError

    lease = GpuLease()
    lease.try_acquire(object(), "pictures")
    with pytest.raises(TextError) as info:
        StoryCard(gpu_ctx(lease=lease)).take(object())
    assert str(info.value) == PICTURES_BUSY
    lease = GpuLease()
    lease.try_acquire(object(), "story")
    with pytest.raises(TextError) as info:
        StoryCard(gpu_ctx(lease=lease)).take(object())
    assert str(info.value) == STORY_BUSY
