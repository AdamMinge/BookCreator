"""Server-sent events for the UI: jobs and other background work publish, WebSockets listen.

`EventHub.publish` may be called from any thread (job workers). Each listener lives on the event
loop that subscribed it, and a listener that falls behind loses its oldest events, never blocks
the publisher.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

_QUEUE_SIZE = 1000


class Subscription:
    def __init__(self, book_id: str | None):
        self.book_id = book_id  # None: every event
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(_QUEUE_SIZE)
        self._loop = asyncio.get_running_loop()

    def wants(self, book_id: str | None) -> bool:
        return self.book_id is None or book_id is None or book_id == self.book_id

    def _put(self, message: dict[str, Any]) -> None:
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(message)

    def deliver(self, message: dict[str, Any]) -> None:
        try:
            self._loop.call_soon_threadsafe(self._put, message)
        except RuntimeError:  # the loop is closed: the server is shutting down
            pass


class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscriptions: set[Subscription] = set()

    def subscribe(self, book_id: str | None = None) -> Subscription:
        """Start listening. Call from the event loop that will read the queue."""
        subscription = Subscription(book_id)
        with self._lock:
            self._subscriptions.add(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        with self._lock:
            self._subscriptions.discard(subscription)

    def publish(self, book_id: str | None, event: dict[str, Any]) -> None:
        """Send `event` (a JSON-able dict) to the listeners of `book_id` and of every book."""
        message = {**event, "book_id": book_id}
        with self._lock:
            listeners = [s for s in self._subscriptions if s.wants(book_id)]
        for listener in listeners:
            listener.deliver(message)
