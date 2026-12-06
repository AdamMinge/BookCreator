"""Check every picture request against the image engine before any of them is queued.

A request the engine cannot honor (too many references, a kind of character it cannot draw, a
reference that went missing) fails here, naming what it was for, and nothing is started. So a
batch never makes half its pictures and then fails, and no run is paid for in part by mistake.
"""

from __future__ import annotations

import asyncio

from bookcreator.core.store import BookError
from bookcreator.images.base import Capabilities, GenerationError, ImageRequest
from bookcreator.services import OpenBook


def check_requests(
    book: OpenBook,
    checks: list[tuple[str, ImageRequest]],
    capabilities: Capabilities | None = None,
) -> None:
    """Raise `BookError("<name>: <what is wrong>")` for the first request the engine refuses.

    `capabilities` are what the caller already asked the queue for; None asks it here."""
    if capabilities is None:
        try:
            capabilities = book.require_queue().capabilities()
        except GenerationError as exc:
            raise BookError(exc.message) from None
    for name, request in checks:
        try:
            capabilities.check(request, list(request.options.get("kinds", [])))
        except GenerationError as exc:
            raise BookError(f"{name}: {exc.message}") from None


async def check_requests_async(
    book: OpenBook,
    checks: list[tuple[str, ImageRequest]],
    capabilities: Capabilities | None = None,
) -> None:
    """The same, off the event loop (making the engine may take a moment)."""
    await asyncio.to_thread(check_requests, book, checks, capabilities)
