import asyncio
import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import Illustration, Page, PagePlan, Panel, Target
from bookcreator.core.staleness import illustration_fingerprint, illustration_status
from bookcreator.core.store import BookError, BookStore, sha256_file
from bookcreator.images.base import GenerationError, ImageRequest, Reference
from bookcreator.images.fake import FakeImageProvider
from bookcreator.jobs.gpu_worker import GpuWorkerClient
from bookcreator.jobs.queue import RETRY_BACKOFF, ImageWork, JobError, JobQueue, TextWork
from bookcreator.services import OpenBook
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.settings.secrets import Secrets

FAKE_ENGINE = "bookcreator.testing.fakes:SlowFakeEngine"
WAIT = 10.0  # generous upper bound; the tests finish in milliseconds when nothing is wrong
FAST = (0.01, 0.01)  # retry backoff in tests (the real one is RETRY_BACKOFF)
IDS = ["ill-1", "ill-2", "ill-3", "ill-4"]


# ---------------------------------------------------------------------- helpers


class RecordingHub:
    def __init__(self):
        self.events: list[tuple[str | None, dict]] = []

    def publish(self, book_id, event):
        self.events.append((book_id, event))


class GatedProvider(FakeImageProvider):
    """A fake provider whose `gate`d calls (1-based) wait until the test opens the gate."""

    def __init__(self, gate=(), **kwargs):
        super().__init__(**kwargs)
        self.gate = set(gate)
        self.started = threading.Event()  # set when a gated call starts
        self.proceed = threading.Event()
        self.active = 0
        self.max_active = 0
        self._count_lock = threading.Lock()

    def generate(self, request):
        with self._count_lock:
            number = self.calls + 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if number in self.gate:
                self.started.set()
                assert self.proceed.wait(WAIT), "the test never opened the gate"
            time.sleep(0.02)  # long enough for a second worker to overlap
            return super().generate(request)
        finally:
            with self._count_lock:
                self.active -= 1


class SerialProvider(GatedProvider):
    serial = True


def make_plan(descriptions=None) -> PagePlan:
    descriptions = descriptions or {}
    return PagePlan(
        pages=[
            Page(
                id=f"pg{i}",
                template="image_above_text",
                panels=[Panel(id=f"pn{i}", beat_ids=[f"b{i}"], illustration_id=iid)],
            )
            for i, iid in enumerate(IDS, 1)
        ],
        illustrations=[
            Illustration(id=iid, description=descriptions.get(iid, f"Scene {iid}"), aspect_ratio=1.0)
            for iid in IDS
        ],
    )


@pytest.fixture
def store(tmp_path):
    prefs = Preferences(text_provider="anthropic")
    spec = new_book_spec(prefs, "Jobs", "square-picture-book", "anime-film", tmp_path / "presets")
    s = BookStore.create(tmp_path / "book", spec)
    s.save_revision("plan", make_plan())
    yield s
    s.close()


def work(store, iid: str) -> ImageWork:
    request = ImageRequest("scene", f"draw {iid}", "", [], 32, 32)
    return ImageWork(Target(kind="illustration", id=iid), request, illustration_fingerprint(store, iid))


def queue_for(store, provider, hub=None, limit=100, concurrency=1) -> JobQueue:
    return JobQueue(store, lambda: provider, hub or RecordingHub(), limit, concurrency, backoff=FAST)


def submit(queue, ids, store, label="Illustrations") -> str:
    return asyncio.run(queue.submit_images(label, [work(store, i) for i in ids]))


def run_of(queue, run_id) -> dict:
    return next(r for r in queue.snapshot()["runs"] if r["run_id"] == run_id)


def items_of(queue, run_id) -> list[str]:
    return [item["state"] for item in queue.run_items(run_id)]


def candidates(store, iid) -> list:
    return store.candidates(f"illustration/{iid}")


def reopen(store) -> BookStore:
    root = store.root
    store.close()
    return BookStore.open(root)


# ------------------------------------------------------------------------ queue


def test_batch_creates_candidates_and_never_selects(store):
    provider = FakeImageProvider()
    hub = RecordingHub()
    queue = queue_for(store, provider, hub, concurrency=2)
    run_id = submit(queue, IDS[:3], store)
    assert queue.wait_idle(WAIT)
    try:
        assert provider.calls == 3
        for iid in IDS[:3]:
            [candidate] = candidates(store, iid)
            assert candidate.metadata["fingerprint"] == illustration_fingerprint(store, iid)
            assert candidate.metadata["provider"] == "fake"
            assert candidate.metadata["prompt"] == f"draw {iid}"
            assert store.selected(f"illustration/{iid}") is None
        assert store.state.selections == {}
        run = run_of(queue, run_id)
        assert (run["state"], run["done"], run["total"], run["requests"]) == ("complete", 3, 3, 3)
        assert (store.root / "jobs" / f"{run_id}.jsonl").is_file()
        assert all(book_id == store.spec.id for book_id, _ in hub.events)
        last = hub.events[-1][1]
        assert last["type"] == "job" and last["state"] == "complete"
        assert {"run_id", "label", "state", "done", "total", "current", "error"} <= set(last)
        assert not queue.has_active()
        assert provider.released >= 1  # the provider is let go once the queue is idle
    finally:
        queue.close()


def test_concurrency_is_bounded_and_a_serial_provider_runs_one_at_a_time(store):
    remote = GatedProvider()
    queue = queue_for(store, remote, concurrency=2)
    submit(queue, IDS, store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert remote.max_active == 2

    local = SerialProvider()
    queue = queue_for(store, local, concurrency=2)
    submit(queue, IDS, store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert local.max_active == 1


def test_transient_errors_retry_twice_then_fail_the_item(store):
    assert RETRY_BACKOFF == (2.0, 8.0)
    busy = GenerationError("OpenAI is busy", "transient")
    provider = FakeImageProvider(fail={1: busy, 2: busy, 3: busy})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 4  # three tries for item 1, then item 2
    assert items_of(queue, run_id) == ["failed", "complete"]
    run = run_of(queue, run_id)
    assert run["state"] == "failed" and "OpenAI is busy" in run["error"]


def test_limit_counts_retries_and_survives_resume(store):
    provider = FakeImageProvider(fail={1: GenerationError("busy", "transient")})
    queue = queue_for(store, provider, limit=3)
    run_id = submit(queue, IDS, store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 3  # item 1 twice (one retry), item 2 once
    assert items_of(queue, run_id) == ["complete", "complete", "cancelled", "cancelled"]
    run = run_of(queue, run_id)
    assert run["state"] == "failed" and "limit of 3 requests" in run["error"]
    assert run["requests"] == 3

    store = reopen(store)
    again = FakeImageProvider()
    queue = queue_for(store, again, limit=3)
    asyncio.run(queue.reconcile())
    queue.resume()
    assert queue.wait_idle(WAIT)
    queue.close()
    assert again.calls == 0
    assert run_of(queue, run_id)["requests"] == 3
    store.close()


def test_request_count_persists_across_a_restart(store):
    provider = GatedProvider(gate={2})
    queue = queue_for(store, provider, limit=3)
    run_id = submit(queue, IDS, store)
    assert provider.started.wait(WAIT)
    queue.pause()
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 2 and run_of(queue, run_id)["state"] == "paused"

    store = reopen(store)
    again = FakeImageProvider()
    queue = queue_for(store, again, limit=10)  # the run keeps the limit it started with
    asyncio.run(queue.reconcile())
    queue.resume()
    assert queue.wait_idle(WAIT)
    queue.close()
    assert again.calls == 1
    assert items_of(queue, run_id) == ["complete", "complete", "complete", "cancelled"]
    assert run_of(queue, run_id)["requests"] == 3
    store.close()


def test_pause_stops_after_current_item(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert provider.started.wait(WAIT)
    queue.pause()
    assert run_of(queue, run_id)["state"] == "paused"
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    try:
        assert provider.calls == 1
        assert len(candidates(store, "ill-1")) == 1  # the current item still lands
        run = run_of(queue, run_id)
        assert (run["state"], run["done"]) == ("paused", 1)
        assert not queue.has_active()
        queue.resume()
        assert queue.wait_idle(WAIT)
        assert provider.calls == 3
        assert run_of(queue, run_id)["state"] == "complete"
    finally:
        queue.close()


def test_cancel_keeps_completed_candidates(store):
    provider = GatedProvider(gate={2})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert provider.started.wait(WAIT)
    queue.cancel()
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 2
    assert len(candidates(store, "ill-1")) == 1
    assert len(candidates(store, "ill-2")) == 1  # the request in flight was paid for: kept
    assert candidates(store, "ill-3") == []
    assert items_of(queue, run_id) == ["complete", "complete", "cancelled"]
    assert run_of(queue, run_id)["state"] == "cancelled"
    assert store.state.selections == {}


def test_unknown_outcome_not_retried_on_resume(store):
    provider = GatedProvider(gate={2}, fail={1: GenerationError("timed out", "unknown")})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert provider.started.wait(WAIT)
    queue.pause()
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.close()
    assert items_of(queue, run_id) == ["unknown", "complete", "pending"]

    store = reopen(store)
    again = FakeImageProvider()
    queue = queue_for(store, again)
    asyncio.run(queue.reconcile())
    queue.resume()
    assert queue.wait_idle(WAIT)
    try:
        assert [r.prompt for r in again.requests] == ["draw ill-3"]
        assert items_of(queue, run_id) == ["unknown", "complete", "complete"]
        run = run_of(queue, run_id)
        assert run["state"] == "unknown" and run["unknown"] == 1

        queue.retry_unknown(run_id)  # only ever on the author's request
        assert queue.wait_idle(WAIT)
        assert [r.prompt for r in again.requests] == ["draw ill-3", "draw ill-1"]
        assert run_of(queue, run_id)["state"] == "complete"
        assert run_of(queue, run_id)["requests"] == 4
    finally:
        queue.close()
        store.close()


def test_auth_error_stops_run(store):
    provider = FakeImageProvider(fail={1: GenerationError("OpenAI refused the API key", "auth")})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 1
    assert items_of(queue, run_id) == ["failed", "cancelled", "cancelled"]
    run = run_of(queue, run_id)
    assert run["state"] == "failed" and run["error"] == "OpenAI refused the API key"


def test_a_provider_that_cannot_start_fails_the_run(store):
    def no_key():
        raise GenerationError("No OpenAI API key. Add one in Settings.", "auth")

    queue = JobQueue(store, no_key, RecordingHub(), 100, 2, backoff=FAST)
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    queue.close()
    run = run_of(queue, run_id)
    assert run["state"] == "failed" and "No OpenAI API key" in run["error"]
    assert run["requests"] == 0


def test_edit_during_batch_result_is_stale(store):
    first = FakeImageProvider().generate(ImageRequest("scene", "old", "", [], 8, 8))
    staged = store.root / "old.png"
    staged.write_bytes(first.png)
    old = store.add_candidate(
        Target(kind="illustration", id="ill-1"),
        staged,
        {"fingerprint": illustration_fingerprint(store, "ill-1")},
    )
    store.select("illustration/ill-1", old.id)

    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    submit(queue, ["ill-1"], store)
    assert provider.started.wait(WAIT)
    store.save_revision("plan", make_plan({"ill-1": "The dragon is now purple"}))  # the author edits
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.close()

    found = candidates(store, "ill-1")
    assert len(found) == 2
    assert store.selected("illustration/ill-1").id == old.id  # selection untouched
    new = found[-1]
    store.select("illustration/ill-1", new.id)
    assert illustration_status(store, "ill-1") == "stale"


def test_reconcile_marks_interrupted_running_as_unknown(store, tmp_path):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert provider.started.wait(WAIT)
    crashed = tmp_path / "crashed"
    shutil.copytree(store.root, crashed)  # the disk as a crash would leave it
    provider.proceed.set()
    queue.close()

    copy = BookStore.open(crashed)
    try:
        again = FakeImageProvider()
        hub = RecordingHub()
        queue = queue_for(copy, again, hub)
        asyncio.run(queue.reconcile())
        assert items_of(queue, run_id) == ["unknown", "pending", "pending"]
        run = run_of(queue, run_id)
        assert run["state"] == "paused"  # interrupted work waits for Resume
        assert again.calls == 0
        assert any(e["state"] == "paused" for _, e in hub.events)
        log = (crashed / "jobs" / f"{run_id}.jsonl").read_text().splitlines()
        assert json.loads(log[-1])  # reconciling appends to the record
        queue.resume()
        assert queue.wait_idle(WAIT)
        assert [r.prompt for r in again.requests] == ["draw ill-2", "draw ill-3"]
        queue.close()
    finally:
        copy.close()


def test_reconcile_commits_a_staged_result_once(store, tmp_path):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = submit(queue, ["ill-1"], store)
    assert provider.started.wait(WAIT)
    crashed = tmp_path / "crashed"
    shutil.copytree(store.root, crashed)
    provider.proceed.set()
    queue.close()

    # The picture had come back and was staged, but was not stored yet.
    result = FakeImageProvider().generate(ImageRequest("scene", "draw ill-1", "", [], 32, 32))
    staging = crashed / "jobs" / "staging" / run_id
    staging.mkdir(parents=True)
    (staging / "0.json").write_text(json.dumps({"provider": "fake", "fingerprint": "f"}))
    (staging / "0.png").write_bytes(result.png)

    copy = BookStore.open(crashed)
    try:
        for _ in range(2):
            queue = queue_for(copy, FakeImageProvider())
            asyncio.run(queue.reconcile())
            queue.close()
        assert items_of(queue, run_id) == ["complete"]
        assert len(candidates(copy, "ill-1")) == 1
        assert not staging.exists()
    finally:
        copy.close()


def test_text_work_runs_counts_and_commits(store):
    committed = []
    queue = queue_for(store, FakeImageProvider())
    run_id = asyncio.run(queue.submit_text("Write the story", TextWork("story", lambda: "draft", committed.append)))
    assert queue.wait_idle(WAIT)
    assert committed == ["draft"]
    run = run_of(queue, run_id)
    assert (run["state"], run["done"], run["total"], run["requests"]) == ("complete", 1, 1, 1)

    def broken():
        raise RuntimeError("model said no")

    run_id = asyncio.run(queue.submit_text("Plan pages", TextWork("plan", broken, committed.append)))
    assert queue.wait_idle(WAIT)
    queue.close()
    assert run_of(queue, run_id)["state"] == "failed"
    assert committed == ["draft"]


def test_text_runs_carry_their_target_in_events_summaries_and_the_record(store):
    hub = RecordingHub()
    queue = queue_for(store, FakeImageProvider(), hub)
    story_id = asyncio.run(queue.submit_text("Write the story", TextWork("story", lambda: 1, lambda r: None)))
    plan_id = asyncio.run(queue.submit_text("Plan pages", TextWork("plan", lambda: 1, lambda r: None)))
    image_id = submit(queue, IDS[:1], store)
    assert queue.wait_idle(WAIT)
    assert run_of(queue, story_id)["target"] == "story"
    assert run_of(queue, plan_id)["target"] == "plan"
    assert run_of(queue, image_id)["target"] is None
    events = [event for _, event in hub.events if event["run_id"] == story_id]
    assert events and all(event["target"] == "story" for event in events)
    queue.close()

    store.close()
    reopened = BookStore.open(store.root)
    try:
        again = queue_for(reopened, FakeImageProvider())
        again.reconcile_now()
        assert run_of(again, story_id)["target"] == "story"
        assert run_of(again, plan_id)["target"] == "plan"
        again.close()
    finally:
        reopened.close()


def test_two_text_runs_for_one_target_cannot_both_start(store):
    from bookcreator.jobs.queue import JobRunning

    gate = threading.Event()
    queue = queue_for(store, FakeImageProvider())
    barrier = threading.Barrier(2)
    results: list = []

    def attempt():
        barrier.wait()
        try:
            results.append(asyncio.run(queue.submit_text("Write the story", TextWork("story", lambda: gate.wait(WAIT), lambda r: None))))
        except JobRunning as exc:
            results.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert sorted(type(r).__name__ for r in results) == ["JobRunning", "str"]
    assert isinstance(results[0], JobRunning) or isinstance(results[1], JobRunning)
    # another target, and picture runs, are not in its way
    assert asyncio.run(queue.submit_text("Plan pages", TextWork("plan", lambda: 1, lambda r: None)))
    gate.set()
    assert queue.wait_idle(WAIT)
    assert asyncio.run(queue.submit_text("Write the story", TextWork("story", lambda: 1, lambda r: None)))  # free again
    assert queue.wait_idle(WAIT)
    queue.close()


def test_interrupted_text_work_is_failed_on_reopen_not_rerun(store, tmp_path):
    started, proceed = threading.Event(), threading.Event()

    def slow():
        started.set()
        assert proceed.wait(WAIT)
        return "draft"

    queue = queue_for(store, FakeImageProvider())
    run_id = asyncio.run(queue.submit_text("Write the story", TextWork("story", slow, lambda r: None)))
    assert started.wait(WAIT)
    crashed = tmp_path / "crashed"
    shutil.copytree(store.root, crashed)
    proceed.set()
    queue.close()

    copy = BookStore.open(crashed)
    try:
        queue = queue_for(copy, FakeImageProvider())
        asyncio.run(queue.reconcile())
        run = run_of(queue, run_id)
        assert run["state"] == "failed" and "Nothing was saved" in run["error"]
        assert not queue.has_active()
        queue.close()
    finally:
        copy.close()


# ------------------------------------------------------------------ open books


def make_ctx(root: Path) -> AppContext:
    config = root / "config"
    prefs = Preferences(
        books_dir=str(root / "books"), cache_dir=str(root / "cache"), text_provider="anthropic"
    )
    return AppContext(
        config_dir=config,
        prefs=prefs,
        secrets=Secrets(),
        library=Library(config),
        presets_dir=config / "presets",
    )


def test_open_book_finish_waits_for_the_current_item(store, tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.prefs.openai_concurrency = 1
    provider = GatedProvider(gate={1})
    ctx.image_factory = lambda spec, secrets: provider
    book = OpenBook.open(store, ctx)
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(store, i) for i in IDS[:3]]))
    assert provider.started.wait(WAIT)
    assert book.has_active_jobs()

    stopper = threading.Thread(target=book.stop_jobs, args=("finish",))
    stopper.start()
    stopper.join(0.2)
    assert stopper.is_alive()  # it blocks until the current item is done
    provider.proceed.set()
    stopper.join(WAIT)
    assert not stopper.is_alive()
    assert len(candidates(store, "ill-1")) == 1
    assert provider.calls == 1
    assert run_of(book.queue, run_id)["state"] == "paused"  # resumable next time
    assert not book.has_active_jobs()
    book.close()
    assert provider.released >= 1 and store.read_only


def test_open_book_cancel_stops_pending_work(store, tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.prefs.openai_concurrency = 1
    provider = GatedProvider(gate={1})
    ctx.image_factory = lambda spec, secrets: provider
    book = OpenBook.open(store, ctx)
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(store, i) for i in IDS[:3]]))
    assert provider.started.wait(WAIT)
    book.stop_jobs("cancel")
    assert run_of(book.queue, run_id)["state"] == "cancelled"
    provider.proceed.set()
    assert book.queue.wait_idle(WAIT)
    assert provider.calls == 1
    book.close()


def test_read_only_book_has_no_queue(store, tmp_path):
    ctx = make_ctx(tmp_path)
    other = BookStore.open(store.root)  # the lock is held by `store`
    assert other.read_only
    book = OpenBook.open(other, ctx)
    assert book.queue is None and not book.has_active_jobs()
    book.stop_jobs("finish")
    book.close()


# ------------------------------------------------------------------- GPU worker


def gpu_request(**options) -> ImageRequest:
    return ImageRequest("scene", "a fox", "", [], 48, 32, seed=7, options=options)


def test_gpu_worker_roundtrip_and_crash():
    client = GpuWorkerClient(engine=FAKE_ENGINE)
    try:
        result = client.generate(gpu_request(fake_delay=0.01))
        assert result.png.startswith(b"\x89PNG")
        assert (result.width, result.height) == (48, 32)
        assert result.provider == "local" and result.seed == 7
        first = client.pid
        client.generate(gpu_request())
        assert client.pid == first  # one process for the whole batch

        with pytest.raises(GenerationError) as info:
            client.generate(gpu_request(fake_crash=True))
        assert info.value.kind == "unknown"
        assert client.pid is None

        client.generate(gpu_request())
        assert client.pid not in (None, first)  # a new worker
    finally:
        client.release()
    assert client.pid is None


def test_gpu_worker_engine_errors_keep_their_kind():
    client = GpuWorkerClient(engine=FAKE_ENGINE)
    try:
        with pytest.raises(GenerationError) as info:
            client.generate(gpu_request(fake_error="invalid"))
        assert info.value.kind == "invalid" and "fake engine refused" in info.value.message
        assert client.generate(gpu_request()).png  # the worker is still alive and usable
    finally:
        client.release()


def test_gpu_worker_reports_a_missing_engine_plainly():
    client = GpuWorkerClient(engine="bookcreator.testing.fakes:NoSuchEngine")
    try:
        with pytest.raises(GenerationError) as info:
            client.generate(gpu_request())
        assert info.value.kind == "invalid" and "NoSuchEngine" in info.value.message
    finally:
        client.release()


def test_cancel_at_quit_interrupts_local_work(store):
    client = GpuWorkerClient(engine=FAKE_ENGINE)
    queue = queue_for(store, client, concurrency=2)
    slow = ImageRequest("scene", "slow", "", [], 32, 32, options={"fake_delay": 30})
    items = [ImageWork(Target(kind="illustration", id=i), slow, "fp") for i in IDS[:2]]
    run_id = asyncio.run(queue.submit_images("Local", items))
    deadline = time.monotonic() + WAIT
    while client.pid is None or items_of(queue, run_id)[0] != "running":
        assert time.monotonic() < deadline
        time.sleep(0.01)
    started = time.monotonic()
    queue.stop("cancel")
    assert queue.wait_idle(WAIT)
    queue.close()
    assert time.monotonic() - started < WAIT  # nobody waited for the 30 s picture
    assert items_of(queue, run_id) == ["cancelled", "cancelled"]
    assert run_of(queue, run_id)["state"] == "cancelled"
    assert client.pid is None


def test_worker_exits_when_parent_closes_stdin():
    proc = subprocess.Popen(
        [sys.executable, "-m", "bookcreator.jobs.gpu_worker", "--engine", FAKE_ENGINE],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        proc.stdin.close()
        assert proc.wait(WAIT) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.stderr.close()


# -------------------------------------------------------------------------- API

TOKEN = "t0ken"
PORT = 5556
BASE = f"http://127.0.0.1:{PORT}"
NEW_BOOK = {"title": "Job Book", "format_id": "square-picture-book", "style_id": "anime-film"}


@pytest.fixture
def api(tmp_path):
    ctx = make_ctx(tmp_path)
    app = create_app(ctx, TOKEN, PORT, web_dist=tmp_path / "no-dist")
    with TestClient(app, base_url=BASE) as client:
        client.headers.update({"X-BookCreator-Token": TOKEN})
        book_id = client.post("/api/books", json=NEW_BOOK).json()["book_id"]
        book = ctx.open_books[book_id]
        book.store.save_revision("plan", make_plan())
        yield client, ctx, book_id, book
    ctx.shutdown()


def test_api_progress_events(api):
    client, ctx, book_id, book = api
    provider = FakeImageProvider()
    ctx.image_factory = lambda spec, secrets: provider
    with client.websocket_connect(f"ws://127.0.0.1:{PORT}/api/events?book_id={book_id}") as ws:
        run_id = asyncio.run(
            book.queue.submit_images("Pictures", [work(book.store, i) for i in IDS[:3]])
        )
        seen = []
        while not seen or seen[-1]["state"] not in ("complete", "failed", "cancelled", "unknown"):
            event = ws.receive_json()
            assert event["type"] == "job" and event["run_id"] == run_id
            seen.append(event)
    assert seen[-1]["state"] == "complete", seen[-1]
    done = [e["done"] for e in seen]
    assert done[0] == 0 and done[-1] == 3 and done == sorted(done)
    assert all(e["total"] == 3 and e["book_id"] == book_id for e in seen)

    snapshot = client.get(f"/api/books/{book_id}/jobs").json()
    [run] = snapshot["runs"]
    assert (run["run_id"], run["state"], run["done"]) == (run_id, "complete", 3)


def test_job_routes(api):
    client, ctx, book_id, book = api
    provider = GatedProvider(gate={1})
    ctx.image_factory = lambda spec, secrets: provider
    base = f"/api/books/{book_id}/jobs"
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(book.store, i) for i in IDS[:2]]))
    assert provider.started.wait(WAIT)

    reload = client.post(f"/api/books/{book_id}/reload")
    assert reload.status_code == 409 and reload.json()["code"] == "jobs_running"

    paused = client.post(f"{base}/pause")
    assert paused.status_code == 200 and paused.json()["runs"][0]["state"] == "paused"
    provider.proceed.set()
    assert book.queue.wait_idle(WAIT)
    assert client.post(f"/api/books/{book_id}/reload").status_code == 200

    assert client.post(f"{base}/resume").json()["runs"][0]["state"] in ("pending", "running", "complete")
    assert book.queue.wait_idle(WAIT)
    assert client.get(base).json()["runs"][0]["state"] == "complete"
    assert client.post(f"{base}/cancel").status_code == 200

    nothing = client.post(f"{base}/{run_id}/retry-unknown")
    assert nothing.status_code == 409
    missing = client.post(f"{base}/20260101-000000-abcdef/retry-unknown")
    assert missing.status_code == 404
    assert client.post("/api/books/nope/jobs/pause").status_code == 404
    assert client.post("/api/gpu/release").status_code == 200


# ------------------------------------------------------------ review fix round 1


def test_retry_unknown_is_refused_when_the_run_has_no_requests_left(store):
    provider = FakeImageProvider(fail={1: GenerationError("timed out", "unknown")})
    queue = queue_for(store, provider, limit=2)
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    try:
        with pytest.raises(JobError, match="limit"):
            queue.retry_unknown(run_id)
        assert items_of(queue, run_id) == ["unknown", "complete"]
        run = run_of(queue, run_id)
        assert (run["state"], run["unknown"]) == ("unknown", 1)
        assert provider.calls == 2
    finally:
        queue.close()


def test_a_retried_unknown_item_stays_unknown_when_the_limit_stops_it(store):
    busy = GenerationError("busy", "transient")
    provider = FakeImageProvider(fail={1: GenerationError("timed out", "unknown"), 3: busy})
    queue = queue_for(store, provider, limit=3)
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    queue.retry_unknown(run_id)  # one request left for one unknown item: allowed
    assert queue.wait_idle(WAIT)
    queue.close()
    assert provider.calls == 3  # the retry failed transiently and the limit stopped the next try
    assert items_of(queue, run_id) == ["unknown", "complete"]
    run = run_of(queue, run_id)
    assert run["unknown"] == 1 and "limit of 3 requests" in run["error"]
    assert "not made" not in run["error"]

    store = reopen(store)  # the mark survives a restart too
    queue = queue_for(store, FakeImageProvider())
    asyncio.run(queue.reconcile())
    queue.close()
    assert items_of(queue, run_id) == ["unknown", "complete"]
    store.close()


class CheckingProvider(GatedProvider):
    """Checks the references like a real provider does (the plain fake skips that)."""

    def generate(self, request):
        self.capabilities.check(request, [])
        return super().generate(request)


def test_resume_after_the_book_folder_moved(store, tmp_path):
    face = store.root / "characters" / "max" / "references" / "r1" / "face.png"
    face.parent.mkdir(parents=True)
    face.write_bytes(FakeImageProvider().generate(ImageRequest("scene", "max", "", [], 8, 8)).png)
    items = []
    for iid in IDS[:2]:
        ref = Reference(str(face), sha256_file(face), "max", "face")
        request = ImageRequest("scene", f"draw {iid}", "", [ref], 32, 32)
        items.append(ImageWork(Target(kind="illustration", id=iid), request, "fp"))
    provider = CheckingProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = asyncio.run(queue.submit_images("Pictures", items))
    assert provider.started.wait(WAIT)
    queue.pause()
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.close()
    old_root = store.root
    store.close()
    assert str(old_root) not in (old_root / "jobs" / f"{run_id}.jsonl").read_text()

    moved = tmp_path / "moved"
    shutil.move(old_root, moved)
    store = BookStore.open(moved)
    again = CheckingProvider()
    queue = queue_for(store, again)
    asyncio.run(queue.reconcile())
    queue.resume()
    assert queue.wait_idle(WAIT)
    queue.close()
    try:
        assert items_of(queue, run_id) == ["complete", "complete"]
        [request] = again.requests
        assert Path(request.references[0].path) == moved / face.relative_to(old_root)
    finally:
        store.close()


def two_books(tmp_path, store):
    ctx = make_ctx(tmp_path)
    ctx.prefs.openai_concurrency = 1
    prefs = Preferences(text_provider="anthropic")
    spec = new_book_spec(prefs, "Other", "square-picture-book", "anime-film", tmp_path / "presets")
    other = BookStore.create(tmp_path / "other", spec)
    other.save_revision("plan", make_plan())
    providers = {store.spec.id: GatedProvider(gate={1}), other.spec.id: GatedProvider(gate={1})}
    ctx.image_factory = lambda spec, secrets: providers[spec.id]
    books = [OpenBook.open(s, ctx) for s in (store, other)]
    for book in books:
        ctx.open_books[book.store.spec.id] = book
        asyncio.run(book.queue.submit_images("Pictures", [work(book.store, i) for i in IDS[:3]]))
    for provider in providers.values():
        assert provider.started.wait(WAIT)
    return ctx, books, [providers[b.store.spec.id] for b in books]


def test_finish_at_quit_stops_every_book_before_waiting(store, tmp_path):
    ctx, (first, second), (p1, p2) = two_books(tmp_path, store)
    stopper = threading.Thread(target=ctx.stop_jobs, args=("finish",))
    stopper.start()
    try:
        deadline = time.monotonic() + WAIT
        while second.queue.has_active() and second.queue.snapshot()["runs"][0]["state"] != "paused":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        p2.proceed.set()  # the second book's current item finishes while we wait on the first
        deadline = time.monotonic() + WAIT
        while not candidates(second.store, "ill-1"):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        time.sleep(0.1)
        assert p2.calls == 1  # it started nothing new
        assert stopper.is_alive()
    finally:
        p1.proceed.set()
        p2.proceed.set()
        stopper.join(WAIT)
    assert not stopper.is_alive()
    assert p1.calls == 1
    assert [b.queue.snapshot()["runs"][0]["state"] for b in (first, second)] == ["paused", "paused"]
    ctx.shutdown()


def test_finish_at_quit_has_one_deadline_for_all_books(store, tmp_path):
    ctx, books, providers = two_books(tmp_path, store)
    try:
        started = time.monotonic()
        ctx.stop_jobs("finish", timeout=0.3)
        assert time.monotonic() - started < 0.55  # not 0.3 s per book
    finally:
        for provider in providers:
            provider.proceed.set()
        for book in books:
            assert book.queue.wait_idle(WAIT)
        ctx.shutdown()


def test_controls_can_act_on_one_run(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    first = submit(queue, IDS[:2], store, label="First")
    second = submit(queue, IDS[2:], store, label="Second")
    assert provider.started.wait(WAIT)
    try:
        queue.pause(second)
        assert [run_of(queue, r)["state"] for r in (first, second)] == ["running", "paused"]
        queue.cancel(second)
        assert run_of(queue, second)["state"] == "cancelled"
        assert run_of(queue, first)["state"] == "running"
        with pytest.raises(JobError):
            queue.pause("20260101-000000-abcdef")
        provider.proceed.set()
        assert queue.wait_idle(WAIT)
        assert run_of(queue, first)["state"] == "complete"
        assert provider.calls == 2
    finally:
        provider.proceed.set()
        queue.close()


def test_job_routes_can_target_one_run(api):
    client, ctx, book_id, book = api
    provider = GatedProvider(gate={1})
    ctx.image_factory = lambda spec, secrets: provider
    first = asyncio.run(book.queue.submit_images("A", [work(book.store, "ill-1")]))
    second = asyncio.run(book.queue.submit_images("B", [work(book.store, "ill-2")]))
    assert provider.started.wait(WAIT)
    base = f"/api/books/{book_id}/jobs"
    try:
        states = {r["run_id"]: r["state"] for r in client.post(f"{base}/pause", json={"run_id": second}).json()["runs"]}
        assert states == {first: "running", second: "paused"}
        assert client.post(f"{base}/cancel", json={"run_id": "20260101-000000-abcdef"}).status_code == 404
        assert client.post(f"{base}/resume", json={"run_id": second}).status_code == 200
    finally:
        provider.proceed.set()
    assert book.queue.wait_idle(WAIT)


def test_a_result_in_flight_when_the_book_closes_is_kept(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = submit(queue, ["ill-1"], store)
    assert provider.started.wait(WAIT)
    queue.close()  # the author closes the book while the picture is being made
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    assert candidates(store, "ill-1") == []
    staged = store.root / "jobs" / "staging" / run_id
    assert (staged / "0.png").is_file() and (staged / "0.json").is_file()

    queue = queue_for(store, FakeImageProvider())
    asyncio.run(queue.reconcile())  # the next open stores it
    queue.close()
    assert items_of(queue, run_id) == ["complete"]
    assert len(candidates(store, "ill-1")) == 1


def test_a_failed_save_keeps_the_staged_picture(store, monkeypatch):
    real = store.add_candidate
    calls = []

    def flaky(target, staged, metadata):
        calls.append(target)
        if len(calls) == 1:
            raise BookError("disk full")
        return real(target, staged, metadata)

    monkeypatch.setattr(store, "add_candidate", flaky)
    provider = FakeImageProvider()
    queue = queue_for(store, provider)
    run_id = submit(queue, ["ill-1"], store)
    assert queue.wait_idle(WAIT)
    queue.close()
    assert items_of(queue, run_id) == ["failed"]
    staged = store.root / "jobs" / "staging" / run_id
    assert (staged / "0.png").is_file()  # the paid picture is not thrown away

    queue = queue_for(store, FakeImageProvider())
    asyncio.run(queue.reconcile())
    queue.close()
    assert items_of(queue, run_id) == ["complete"]
    assert len(candidates(store, "ill-1")) == 1
    assert not staged.exists()
    assert provider.calls == 1


def test_picture_runs_can_carry_a_target_and_one_live_run_per_target(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    try:
        first = asyncio.run(queue.submit_images("Batch", [work(store, "ill-1")], target="illustrations"))
        assert provider.started.wait(WAIT)
        summary = next(r for r in queue.snapshot()["runs"] if r["run_id"] == first)
        assert summary["target"] == "illustrations"
        with pytest.raises(JobError):
            asyncio.run(queue.submit_images("Again", [work(store, "ill-2")], target="illustrations"))
        other = asyncio.run(queue.submit_images("One", [work(store, "ill-2")], target="illustration:ill-2"))
        assert other != first
        provider.proceed.set()
        assert queue.wait_idle(WAIT)
        # a run with a target is listed with it after a restart, too
        again = queue_for(store, FakeImageProvider())
        again.reconcile_now()
        assert {r["target"] for r in again.snapshot()["runs"]} == {"illustrations", "illustration:ill-2"}
    finally:
        provider.proceed.set()
        queue.close()


# ------------------------------------------------------------- activity: times, timeline, details


def log_events(store, run_id) -> list[dict]:
    path = store.root / "jobs" / f"{run_id}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def labelled(store, iid: str, label: str) -> ImageWork:
    item = work(store, iid)
    item.label = label
    return item


def test_events_carry_at(store):
    queue = queue_for(store, FakeImageProvider())
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    queue.pause()  # a no-op on a finished run must not break the record
    queue.close()
    events = log_events(store, run_id)
    assert {e["event"] for e in events} >= {"created", "request", "item", "run"}
    for event in events:
        assert datetime.fromisoformat(event["at"]).tzinfo is not None, event
    run = run_of(queue, run_id)
    assert run["created_at"] and run["ended_at"] == events[-1]["at"]


def test_an_old_log_without_at_still_loads_and_its_timeline_has_at_null(store):
    queue = queue_for(store, FakeImageProvider())
    run_id = submit(queue, IDS[:2], store)
    assert queue.wait_idle(WAIT)
    queue.close()
    path = store.root / "jobs" / f"{run_id}.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    path.write_text("\n".join(json.dumps({k: v for k, v in e.items() if k != "at"}) for e in lines) + "\n")

    again = queue_for(store, FakeImageProvider())
    again.reconcile_now()
    try:
        run = run_of(again, run_id)
        assert run["state"] == "complete" and run["ended_at"] is None
        details = again.details(run_id)
        assert [entry["kind"] for entry in details["timeline"]] == ["started", "finished"]
        assert all(entry["at"] is None for entry in details["timeline"][1:])
        assert details["timeline"][0]["at"] == run["created_at"]  # `created_at` was always kept
        assert details["run"]["ended_at"] is None
    finally:
        again.close()


def test_pause_and_resume_appear_in_the_timeline(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = submit(queue, IDS[:3], store)
    assert provider.started.wait(WAIT)
    queue.pause(run_id)
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    queue.resume(run_id)
    assert queue.wait_idle(WAIT)
    try:
        timeline = queue.details(run_id)["timeline"]
        assert [(e["kind"], e["text"]) for e in timeline] == [
            ("started", "Started (3 pictures)"),
            ("paused", "Paused by you"),
            ("resumed", "Resumed"),
            ("finished", "Finished"),
        ]
        assert all(e["at"] for e in timeline)
        assert [e["at"] for e in timeline] == sorted(e["at"] for e in timeline)
    finally:
        queue.close()
    # the same events replayed after a restart give the same timeline
    again = queue_for(store, FakeImageProvider())
    again.reconcile_now()
    try:
        assert again.details(run_id)["timeline"] == timeline
    finally:
        again.close()


def test_the_timeline_says_cancelled_failed_and_the_limit_in_plain_words(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    cancelled = submit(queue, IDS[:2], store, label="A")
    assert provider.started.wait(WAIT)
    queue.cancel(cancelled)
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    limited = queue_for(store, FakeImageProvider(), limit=1)
    stopped = submit(limited, IDS[:2], store, label="B")
    assert limited.wait_idle(WAIT)
    failing = queue_for(store, FakeImageProvider(fail={1: GenerationError("The key was refused", "auth")}))
    broken = submit(failing, IDS[:1], store, label="C")
    assert failing.wait_idle(WAIT)
    try:
        assert [e["text"] for e in queue.details(cancelled)["timeline"]][-1] == "Cancelled by you"
        assert [e["text"] for e in limited.details(stopped)["timeline"]][-1] == "Stopped at the request limit"
        last = failing.details(broken)["timeline"][-1]
        assert (last["kind"], last["text"]) == ("failed", "Failed: The key was refused")
    finally:
        for q in (queue, limited, failing):
            q.close()


def test_details_lists_items_with_label_state_error_and_an_open_target_for_a_picture(store):
    provider = FakeImageProvider(fail={2: GenerationError("The picture was refused", "rejected")})
    queue = queue_for(store, provider)
    run_id = asyncio.run(
        queue.submit_images(
            "Pictures",
            [labelled(store, "ill-1", "Page 3: version 2 of 3"), labelled(store, "ill-2", "Cover: version 1 of 3")],
            target="illustrations",
        )
    )
    assert queue.wait_idle(WAIT)
    try:
        details = queue.details(run_id)
        assert details["run"]["run_id"] == run_id and details["run"]["limit"] == 100
        assert details["items"] == [
            {"index": 0, "label": "Page 3, version 2", "state": "complete", "error": None,
             "open": {"step": "illustrations", "id": "ill-1"}},
            {"index": 1, "label": "Cover, version 1", "state": "failed",
             "error": details["items"][1]["error"], "open": None},  # nothing was made: nothing to open
        ]
        assert "refused" in details["items"][1]["error"]
    finally:
        queue.close()


def test_only_a_picture_that_was_made_or_may_have_been_has_an_open_target(store):
    provider = GatedProvider(gate={1})
    queue = queue_for(store, provider)
    run_id = asyncio.run(
        queue.submit_images(
            "Pictures",
            [labelled(store, i, f"Page {n}: version 1 of 1") for n, i in enumerate(IDS[:3], 1)],
            target="illustrations",
        )
    )
    assert provider.started.wait(WAIT)
    queue.cancel(run_id)
    provider.proceed.set()
    assert queue.wait_idle(WAIT)
    try:
        states = {i["state"]: i["open"] for i in queue.details(run_id)["items"]}
        assert states["complete"] == {"step": "illustrations", "id": "ill-1"}
        assert states["cancelled"] is None
        # a pending item (before it is dropped) is not a picture either
        from bookcreator.jobs.details import item_view
        from bookcreator.jobs.records import Item

        waiting = Item(0, "Page 1: version 1 of 1", "illustration/ill-1", state="pending")
        unclear = Item(1, "Page 2: version 1 of 1", "illustration/ill-2", state="unknown")
        failed = Item(2, "Page 3: version 1 of 1", "illustration/ill-3", state="failed")
        run = queue._runs[run_id]
        assert item_view(run, waiting)["open"] is None
        assert item_view(run, failed)["open"] is None
        assert item_view(run, unclear)["open"] == {"step": "illustrations", "id": "ill-2"}
    finally:
        queue.close()


def test_picture_labels_and_targets_for_characters_and_places(store):
    queue = queue_for(store, FakeImageProvider())
    request = ImageRequest("scene", "draw", "", [], 32, 32)

    def pic(kind, subject, label, role=None):
        return ImageWork(Target(kind=kind, id=subject, role=role), request, "f", label)

    garden = asyncio.run(
        queue.submit_images("Designs for Garden", [pic("design", "garden", "Garden: design 2 of 3")], target="place:garden")
    )
    max_ = asyncio.run(
        queue.submit_images(
            "Views of Max",
            [pic("view", "max", "Max: face view", "face"), pic("view", "max", "Max: three quarter view", "three_quarter")],
            target="character:max",
        )
    )
    assert queue.wait_idle(WAIT)
    try:
        [look] = queue.details(garden)["items"]
        assert (look["label"], look["open"]) == ("Look 2 of Garden", {"step": "places", "id": "garden"})
        face, three = queue.details(max_)["items"]
        assert (face["label"], face["open"]) == ("Face of Max", {"step": "characters", "id": "max"})
        assert three["label"] == "Three-quarter view of Max"
    finally:
        queue.close()


def test_details_of_text_work_have_no_open_target(store):
    queue = queue_for(store, FakeImageProvider())
    run_id = asyncio.run(queue.submit_text("Story", TextWork("story", lambda: 1, lambda r: None)))
    assert queue.wait_idle(WAIT)
    try:
        [item] = queue.details(run_id)["items"]
        assert item["open"] is None
        assert queue.details(run_id)["timeline"][0]["text"] == "Started"
    finally:
        queue.close()


def test_a_run_whose_log_was_deleted_has_no_details(api):
    client, ctx, book_id, book = api
    ctx.image_factory = lambda spec, secrets: FakeImageProvider()
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(book.store, "ill-1")]))
    assert book.queue.wait_idle(WAIT)
    base = f"/api/books/{book_id}/jobs"
    assert client.get(f"{base}/{run_id}").status_code == 200
    (book.store.root / "jobs" / f"{run_id}.jsonl").unlink()
    gone = client.get(f"{base}/{run_id}")
    assert gone.status_code == 404 and gone.json()["code"] == "not_found"
    from bookcreator.jobs.queue import JobNotFound

    with pytest.raises(JobNotFound):
        book.queue.details(run_id)


def test_the_details_route_and_unknown_runs(api):
    client, ctx, book_id, book = api
    ctx.image_factory = lambda spec, secrets: FakeImageProvider()
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(book.store, "ill-1")]))
    assert book.queue.wait_idle(WAIT)
    base = f"/api/books/{book_id}/jobs"
    got = client.get(f"{base}/{run_id}")
    assert got.status_code == 200
    body = got.json()
    assert set(body) == {"run", "timeline", "items"}
    assert body["run"]["state"] == "complete" and body["run"]["ended_at"]
    assert [e["kind"] for e in body["timeline"]] == ["started", "finished"]
    missing = client.get(f"{base}/20260101-000000-abcdef")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    assert client.get(f"{base}/not-a-run").status_code == 404
    assert client.get(f"/api/books/nope/jobs/{run_id}").status_code == 404


def test_the_list_includes_created_at_and_ended_at(api):
    client, ctx, book_id, book = api
    provider = GatedProvider(gate={1})
    ctx.image_factory = lambda spec, secrets: provider
    run_id = asyncio.run(book.queue.submit_images("Pictures", [work(book.store, "ill-1")]))
    assert provider.started.wait(WAIT)
    base = f"/api/books/{book_id}/jobs"
    [live] = client.get(base).json()["runs"]
    assert live["created_at"] and live["ended_at"] is None
    provider.proceed.set()
    assert book.queue.wait_idle(WAIT)
    [done] = client.get(base).json()["runs"]
    assert done["run_id"] == run_id and done["created_at"] == live["created_at"] and done["ended_at"]


# ------------------------------------------------- the GPU hand-off with the local AI engine


class LocalGpuProvider(FakeImageProvider):
    serial = True
    local_gpu = True  # what the picture worker (GpuWorkerClient) says of itself

    def __init__(self, order, **kwargs):
        super().__init__(**kwargs)
        self.order = order

    def generate(self, request):
        self.order.append("generate")
        return super().generate(request)


def test_picture_worker_start_unloads_engine_models(store):
    order: list[str] = []
    provider = LocalGpuProvider(order)
    queue = JobQueue(
        store, lambda: provider, RecordingHub(), 100, 1, backoff=FAST,
        before_local_gpu=lambda: order.append("unload"),
    )
    submit(queue, IDS[:3], store)
    assert queue.wait_idle(WAIT)
    assert order == ["unload", "generate", "generate", "generate"]  # once, before the first
    submit(queue, IDS[3:], store, label="Again")
    assert queue.wait_idle(WAIT)
    assert order[4:] == ["unload", "generate"]  # a new batch, a new hand-off
    queue.close()


def test_remote_provider_needs_no_gpu_hand_off(store):
    order: list[str] = []
    queue = JobQueue(
        store, FakeImageProvider, RecordingHub(), 100, 1, backoff=FAST,
        before_local_gpu=lambda: order.append("unload"),
    )
    submit(queue, IDS[:1], store)
    assert queue.wait_idle(WAIT)
    assert order == []
    queue.close()


def test_a_failing_unload_does_not_stop_the_pictures(store):
    def broken():
        raise RuntimeError("engine gone")

    provider = LocalGpuProvider([])
    queue = JobQueue(store, lambda: provider, RecordingHub(), 100, 1, backoff=FAST, before_local_gpu=broken)
    run_id = submit(queue, IDS[:1], store)
    assert queue.wait_idle(WAIT)
    assert items_of(queue, run_id) == ["complete"]
    queue.close()


def test_open_book_queue_unloads_the_context_engine(tmp_path, store):
    from bookcreator.services import OpenBook

    class Engine:
        unloads = 0

        def unload_all(self):
            Engine.unloads += 1

    ctx = AppContext(
        config_dir=tmp_path / "c", prefs=Preferences(), secrets=Secrets(), library=Library(tmp_path / "c"),
        presets_dir=tmp_path / "p",
    )
    ctx.engine = Engine()
    provider = LocalGpuProvider([])
    ctx.image_factory = lambda spec, secrets: provider
    book = OpenBook.open(store, ctx)
    submit(book.queue, IDS[:1], store)
    assert book.queue.wait_idle(WAIT)
    assert Engine.unloads == 1
    book.queue.close()


def test_worker_env_sets_triton_fusion_unless_set(monkeypatch):
    from bookcreator.jobs.gpu_worker import _worker_env

    monkeypatch.delenv("TRITON_DEFAULT_FP_FUSION", raising=False)
    assert _worker_env()["TRITON_DEFAULT_FP_FUSION"] == "1"
    monkeypatch.setenv("TRITON_DEFAULT_FP_FUSION", "0")
    assert _worker_env()["TRITON_DEFAULT_FP_FUSION"] == "0"
