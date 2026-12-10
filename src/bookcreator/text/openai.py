"""Story text from OpenAI, for a book whose author chose it (`GenerationSettings.story_writer`).

Only text is sent: what the planner asks, which holds the idea, the story and the descriptions of
the characters and places. No photo or picture ever goes through here. `store: false` asks OpenAI
not to keep the answers for its dashboard.

The answer streams in, as the local story model's does (`text.local`), so the run shows how many
words are written and a stopped run (`text.base.checkpoint`) closes the stream.

A server that is busy, fails or cannot be reached is asked again (`BACKOFF`), since one lost
request would otherwise lose the whole story run. What asking again cannot fix (the key, the
credit, the model's name) is said at once. No message holds the key.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from bookcreator.text.base import BadAnswer, TextError, checkpoint, written

log = logging.getLogger(__name__)

BASE_URL = "https://api.openai.com/v1"
READ_TIMEOUT = 300.0  # seconds without a word: the model thinks before it starts to write
CONNECT_TIMEOUT = 15.0
BACKOFF = (2.0, 8.0)  # seconds before the 2nd and the 3rd try
LONGEST_WAIT = 60.0  # the most a server's own "try again after" is followed
_REPORT_EVERY = 0.5  # seconds between two "words written" updates (and stop checks)
_WORD = re.compile(r"\w+")

SETTINGS = "Settings, Stories"
ADD_KEY = f"Add your OpenAI API key in {SETTINGS}."


class _TryAgain(Exception):
    """Asking again may work. `message` is for the author if it does not; `after` is how long
    the server asked to wait."""

    def __init__(self, message: str, after: float | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.after = after


def _words(text: str) -> int:
    return len(_WORD.findall(text))


def _seconds(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value else None
    except ValueError:
        return None  # a date: the normal wait will do


class OpenAITextBackend:
    """`complete(system, user)` with an OpenAI model."""

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        json_answers: bool = True,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], Any] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """`json_answers`: ask for JSON (the planner's calls); False for plain text.
        `transport`, `sleep` and `clock` are for tests."""
        self.api_key = api_key
        self.model = model
        self.json_answers = json_answers
        self._transport = transport
        self._sleep = sleep
        self._clock = clock

    def __repr__(self) -> str:
        return f"OpenAITextBackend(model={self.model!r})"

    def plain_text(self) -> OpenAITextBackend:
        """The same backend, asking for a plain-text answer (not JSON)."""
        return OpenAITextBackend(
            self.api_key, self.model, json_answers=False,
            transport=self._transport, sleep=self._sleep, clock=self._clock,
        )  # fmt: skip

    def complete(self, system: str, user: str) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": True,
            "store": False,
        }
        if self.json_answers:
            body["response_format"] = {"type": "json_object"}
        return self._trying(lambda client: self._ask(client, body))

    def check(self) -> str:
        """For Settings' connection test: whether the key may use the model. Nothing is written,
        so it costs nothing."""

        def look(client: httpx.Client) -> str:
            response = client.get(f"{BASE_URL}/models/{self.model}")
            if response.status_code != 200:
                raise self._error(response)
            return f"OpenAI accepted the key, and {self.model} is available."

        return self._trying(look)

    # ------------------------------------------------------------------ one request

    def _trying(self, ask: Callable[[httpx.Client], str]) -> str:
        for wait in (*BACKOFF, None):
            checkpoint()
            try:
                with httpx.Client(
                    transport=self._transport,
                    timeout=httpx.Timeout(READ_TIMEOUT, connect=CONNECT_TIMEOUT),
                    headers={"Authorization": f"Bearer {self.api_key}"},
                ) as client:
                    return ask(client)
            except _TryAgain as exc:
                trouble = exc
            except httpx.TimeoutException:
                trouble = _TryAgain("OpenAI took too long to answer. Try again.")
            except httpx.ConnectError:
                trouble = _TryAgain("Cannot reach OpenAI. Check your internet connection, then try again.")
            except httpx.HTTPError as exc:
                trouble = _TryAgain(f"The connection to OpenAI was lost ({type(exc).__name__}). Try again.")
            if wait is None:
                break
            log.info("OpenAI: %s Asking again.", trouble.message)
            self._wait(min(max(wait, trouble.after or 0.0), LONGEST_WAIT))
        raise TextError(trouble.message)

    def _wait(self, seconds: float) -> None:
        """Wait, in short steps, so that a stopped run does not wait to the end."""
        while seconds > 0:
            checkpoint()
            step = min(seconds, 0.5)
            self._sleep(step)
            seconds -= step

    def _error(self, response: httpx.Response) -> Exception:
        """An error OpenAI answered with, in words the author can act on."""
        status = response.status_code
        try:
            error = response.json()["error"]
            code, reason = str(error.get("code") or ""), str(error.get("message") or "")
        except (ValueError, KeyError, TypeError, AttributeError):
            code = reason = ""
        reason = reason.replace(self.api_key, "[key]")[:300]
        if status == 401:
            return TextError(f"OpenAI refused the API key. Check it in {SETTINGS}.")
        if status == 403:
            return TextError(f"This OpenAI key is not allowed to do this{': ' + reason if reason else '.'}")
        if status == 404:
            return TextError(
                f"OpenAI has no model {self.model} for this key. Check the model's name in {SETTINGS}."
            )
        if code in ("insufficient_quota", "billing_hard_limit_reached"):
            return TextError(
                "Your OpenAI account has no credit left, or reached its spending limit. Add credit at "
                "platform.openai.com, then try again."
            )
        if status == 429:
            return _TryAgain(
                "OpenAI is getting too many requests from this key. Wait a minute, then try again.",
                _seconds(response.headers.get("retry-after")),
            )
        if status >= 500 or status == 408:
            return _TryAgain(
                f"OpenAI has a problem right now ({status}). Try again in a few minutes.",
                _seconds(response.headers.get("retry-after")),
            )
        return TextError(f"OpenAI could not write the text ({status}){': ' + reason if reason else '.'}")

    def _ask(self, client: httpx.Client, body: dict[str, Any]) -> str:
        pieces: list[str] = []
        refused, finish = False, None
        last = self._clock()
        with client.stream("POST", f"{BASE_URL}/chat/completions", json=body) as response:
            if response.status_code != 200:
                response.read()
                raise self._error(response)
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("error"):
                    raise _TryAgain("OpenAI stopped in the middle of an answer. Try again.")
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if isinstance(delta.get("content"), str):
                        pieces.append(delta["content"])
                    refused = refused or bool(delta.get("refusal"))
                    finish = choice.get("finish_reason") or finish
                now = self._clock()
                if now - last >= _REPORT_EVERY:
                    last = now
                    checkpoint()  # a stopped run leaves here, and the stream closes
                    written(_words("".join(pieces)))
        if refused or finish == "content_filter":
            raise TextError("OpenAI declined to write this. Change the idea or the story, then try again.")
        if finish == "length":
            raise TextError("OpenAI's answer was cut off. Try fewer pages, or fewer characters and places.")
        if finish is None:
            raise _TryAgain("OpenAI stopped before the answer was finished. Try again.")
        answer = "".join(pieces)
        if not answer.strip():
            raise BadAnswer("OpenAI sent an empty answer.")
        written(_words(answer))
        return answer
