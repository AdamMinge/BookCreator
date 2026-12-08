"""The job queue of each open book: progress, pause/resume/cancel, and the GPU worker."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel

from bookcreator.api.deps import ApiError, get_book, get_ctx, writable_book
from bookcreator.context import AppContext
from bookcreator.jobs.queue import JobError, JobNotFound, JobQueue

router = APIRouter()


class RunChoice(BaseModel):
    """Which run a control acts on; without one it acts on every run of the book."""

    run_id: str | None = None


def _empty() -> dict[str, Any]:
    return {"active": False, "runs": [], "counts": {}, "current": [], "errors": []}


def _queue(ctx: AppContext, book_id: str) -> JobQueue:
    book = writable_book(ctx, book_id)
    if book.queue is None:
        raise ApiError(409, "no_queue", "This book cannot run jobs.")
    return book.queue


def _act(queue: JobQueue, action: Any, *args: Any) -> dict[str, Any]:
    try:
        action(*args)
    except JobNotFound as exc:
        raise ApiError(404, "not_found", str(exc)) from exc
    except JobError as exc:
        raise ApiError(409, "jobs", str(exc)) from exc
    return queue.snapshot()


@router.get("/books/{book_id}/jobs")
def list_jobs(book_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    book = get_book(ctx, book_id)
    return book.queue.snapshot() if book.queue is not None else _empty()


@router.get("/books/{book_id}/jobs/{run_id}")
def job_details(book_id: str, run_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """One run with its history (a timeline with times) and its items, for the activity panel."""
    book = get_book(ctx, book_id)
    try:
        if book.queue is None:
            raise JobNotFound(f"No run {run_id!r} in this book.")
        return book.queue.details(run_id)
    except JobNotFound as exc:
        raise ApiError(404, "not_found", str(exc)) from exc


@router.post("/books/{book_id}/jobs/pause")
def pause(
    book_id: str,
    choice: RunChoice | None = Body(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    queue = _queue(ctx, book_id)
    return _act(queue, queue.pause, choice.run_id if choice else None)


@router.post("/books/{book_id}/jobs/resume")
def resume(
    book_id: str,
    choice: RunChoice | None = Body(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    queue = _queue(ctx, book_id)
    return _act(queue, queue.resume, choice.run_id if choice else None)


@router.post("/books/{book_id}/jobs/cancel")
def cancel(
    book_id: str,
    choice: RunChoice | None = Body(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    queue = _queue(ctx, book_id)
    return _act(queue, queue.cancel, choice.run_id if choice else None)


@router.post("/books/{book_id}/jobs/{run_id}/retry-unknown")
def retry_unknown(book_id: str, run_id: str, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Try again the items whose outcome is unknown (they may be made a second time)."""
    queue = _queue(ctx, book_id)
    return _act(queue, queue.retry_unknown, run_id)


@router.post("/gpu/release")
def release_gpu(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Free the image engines (and GPU memory) of every book that is not generating right now."""
    with ctx.books_lock:
        books = dict(ctx.open_books)
    busy = [
        book_id
        for book_id, book in books.items()
        if book.queue is not None and not book.queue.release_provider()
    ]
    return {"ok": True, "busy": busy}
