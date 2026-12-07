"""Story text from a story model in the app's local AI engine (`engine.models`, purpose "story").

Each request goes to the engine's `/api/chat` with the model's own settings (`EngineModel`):
`format: "json"` when the model has a JSON mode, `think`, and its `options`. The answer streams
in, so the run can show how many words are written and can stop between two pieces of it: a
stopped run (`text.base.checkpoint`) closes the stream, and the engine then stops writing. All
HTTP goes through `engine.local_http.client()`, never through the author's proxy.

The context (`num_ctx`) is the model's own (8192) unless the request is estimated larger, at
about 4 characters a token plus room for the answer; then 16384 or 24576 (the spike measured the
largest real request since Task 4b at 4.4K tokens with its answer, so 8192 is the normal case).

Engine errors in plain words:
- a 500 "token repeat limit" (the model looped) is a `BadAnswer`: `ask_json` asks again;
- a request longer than the context (400), a model the engine cannot sample (400), an answer cut
  off by the context (`done_reason: "length"`) are `TextError`s that say what to do;
- an engine that is not installed or does not answer says to install or start it.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from bookcreator.engine import local_http
from bookcreator.engine.models import EngineModel
from bookcreator.text.base import BadAnswer, TextError, checkpoint, written

log = logging.getLogger(__name__)

TIMEOUT = 1800.0  # seconds for one answer (a long comic plan part takes minutes)
CONNECT_TIMEOUT = 10.0
KEEP_ALIVE = "5m"  # the model stays loaded between the parts of a run; the run unloads it at its end
CONTEXT_SIZES = (8192, 16384, 24576)
CHARS_PER_TOKEN = 4
ANSWER_ROOM = 3072  # tokens kept for the answer when the context is sized
_REPORT_EVERY = 0.5  # seconds between two "words written" updates (and stop checks)
_WORD = re.compile(r"\w+")

SETTINGS = "Settings, Local AI engine"
INSTALL = f"Install the local AI engine and a story model in {SETTINGS}."
UNREACHABLE = f"The local AI engine did not answer. Start it again, or install it, in {SETTINGS}."
CUT_OFF = "The story model's answer was cut off. Try again, or try a shorter book."
TOO_LONG = "This request is too long for the story model. Try a shorter book, or fewer characters and places."
TOO_SLOW = "The story model took longer than 30 minutes to answer. Try again."
ENDED_EARLY = "The local AI engine stopped before the answer was finished. Try again."
REPEATED = "The story model repeated itself until the engine stopped it."


def context_size(system: str, user: str, smallest: int = CONTEXT_SIZES[0]) -> int:
    """The context for a request: `smallest`, or the next size up that holds the request (about
    4 characters a token) and room for its answer; at most the largest size (the engine then
    says the request is too long)."""
    need = (len(system) + len(user)) // CHARS_PER_TOKEN + 1 + ANSWER_ROOM
    sizes = [s for s in CONTEXT_SIZES if s >= smallest] or [smallest]
    return next((s for s in sizes if need <= s), sizes[-1])


def _words(text: str) -> int:
    return len(_WORD.findall(text))


def _error_of(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return ""
    return str(error)[:300] if error else ""


class LocalTextBackend:
    """`complete(system, user)` with a story model in the local AI engine."""

    def __init__(
        self,
        engine: Any,
        model: EngineModel,
        *,
        before_request: Callable[[], None] | None = None,
        json_answers: bool = True,
        transport: httpx.BaseTransport | None = None,
        timeout: float = TIMEOUT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`before_request` runs before every request (the app frees the graphics card there,
        see `engine.gpu.before_story_request`). `json_answers`: the engine is asked for JSON
        when the model can do it (the planner's calls); False for a plain-text answer.
        `transport` and `clock` are for tests."""
        self._engine = engine
        self.model = model
        self.json_answers = json_answers
        self._before_request = before_request
        self._transport = transport
        self.timeout = timeout
        self._clock = clock

    def __repr__(self) -> str:
        return f"LocalTextBackend(model={self.model.id!r})"

    def plain_text(self) -> LocalTextBackend:
        """The same backend, asking for a plain-text answer (not JSON)."""
        return LocalTextBackend(
            self._engine, self.model, before_request=self._before_request, json_answers=False,
            transport=self._transport, timeout=self.timeout, clock=self._clock,
        )  # fmt: skip

    def _client(self, timeout: httpx.Timeout | float) -> httpx.Client:
        if self._transport is not None:
            return local_http.client(timeout=timeout, transport=self._transport)
        return local_http.client(timeout=timeout)

    def _body(self, system: str, user: str) -> dict[str, Any]:
        options = dict(self.model.options)
        options["num_ctx"] = context_size(system, user, int(options.get("num_ctx") or CONTEXT_SIZES[0]))
        body: dict[str, Any] = {
            "model": self.model.tag,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": True,
            "think": self.model.think,
            "options": options,
            "keep_alive": KEEP_ALIVE,
        }
        if self.model.json_mode and self.json_answers:
            body["format"] = "json"
        return body

    def _engine_error(self, status: int | None, error: str) -> TextError:
        """An error the engine answered with, in words the author can act on."""
        low = error.lower()
        if "repeat" in low:
            return BadAnswer(REPEATED)
        if status == 404 or ("not found" in low and "model" in low):
            return TextError(f"The story model {self.model.name} is not installed. Install it in {SETTINGS}.")
        if "num_ctx" in low or "context length" in low or "too long" in low or "longer than" in low:
            return TextError(TOO_LONG)
        if "sampler" in low:
            return TextError(
                f"The story model {self.model.name} cannot give its answer in the form the app needs. "
                f"Choose another story model in {SETTINGS}."
            )
        if "memory" in low or "cuda" in low:
            return TextError(
                "The story model did not fit in the graphics card's memory. Close other programs "
                "that use the graphics card, then try again."
            )
        where = f" ({status})" if status else ""
        return TextError(f"The local AI engine could not write the text{where}{': ' + error if error else ''}.")

    def complete(self, system: str, user: str) -> str:
        from bookcreator.engine.runtime import EngineError

        checkpoint()
        if self._before_request is not None:
            self._before_request()
        try:
            base_url = self._engine.ensure_running()
        except EngineError as exc:
            message = str(exc).strip()
            if "not installed" in message:
                raise TextError(INSTALL) from None
            raise TextError(f"{message} Start it again, or install it, in {SETTINGS}.") from None
        body = self._body(system, user)
        pieces: list[str] = []
        started = last = self._clock()
        finished, done_reason = False, None
        try:
            with (
                self._client(httpx.Timeout(self.timeout, connect=CONNECT_TIMEOUT)) as client,
                client.stream("POST", f"{base_url}/api/chat", json=body) as response,
            ):
                if response.status_code != 200:
                    response.read()
                    raise self._engine_error(response.status_code, _error_of(response))
                for line in response.iter_lines():
                    if not line.strip():
                        continue
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    if message.get("error"):
                        raise self._engine_error(None, str(message["error"]))
                    content = (message.get("message") or {}).get("content")
                    if isinstance(content, str) and content:
                        pieces.append(content)
                    if message.get("done"):
                        finished, done_reason = True, message.get("done_reason")
                        break
                    now = self._clock()
                    if now - started > self.timeout:
                        raise TextError(TOO_SLOW)
                    if now - last >= _REPORT_EVERY:
                        last = now
                        checkpoint()  # a stopped run leaves here: the stream closes, the engine stops
                        written(_words("".join(pieces)))
        except httpx.ConnectError:
            raise TextError(UNREACHABLE) from None
        except httpx.TimeoutException:
            raise TextError(TOO_SLOW) from None
        except httpx.HTTPError as exc:
            log.warning("The story request failed", exc_info=True)
            raise TextError(f"The local AI engine stopped answering ({type(exc).__name__}). Try again.") from None
        if not finished:
            raise TextError(ENDED_EARLY)
        if done_reason == "length":
            raise TextError(CUT_OFF)
        answer = "".join(pieces)
        written(_words(answer))
        return answer

    def check(self) -> str:
        """For Settings' connection test: whether the engine and the model are there (no request)."""
        if not self._engine.runnable():
            raise TextError(INSTALL)
        if not self._engine.models.installed(self.model.id):
            raise TextError(f"The story model {self.model.name} is not installed. Install it in {SETTINGS}.")
        return f"The local AI engine and {self.model.name} are ready."

    def release(self) -> None:
        """Unload the story model (`keep_alive: 0`) and wait until it has left the graphics card,
        so the next picture batch has it (as the picture checker's `release`). Does nothing when
        the engine is not running; never raises."""
        url = self._engine.running_url()
        if url is None:
            return
        try:
            with self._client(30.0) as client:
                client.post(f"{url}/api/generate", json={"model": self.model.tag, "keep_alive": 0})
        except httpx.HTTPError:
            log.warning("Could not unload the story model", exc_info=True)
            return
        self._engine.wait_unloaded(self.model.tag)
