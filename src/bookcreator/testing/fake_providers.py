"""Fake text and image providers for walking through the whole app without keys, GPU or cost.

DEVELOPMENT ONLY. The test-mode switch (`context.FAKE_PROVIDERS_ENV` set to `1`, read in `bookcreator.context.default_context`
and nowhere else) makes the app use these instead of the real providers, and the UI shows a
"Test mode: fake providers" banner. The text is a deterministic stand-in (it answers the planner's
prompts with plain, valid JSON built from the prompt) and the pictures are flat colours that
change with every request, so versions can be told apart.
"""

from __future__ import annotations

import json
import re
from typing import Any

from bookcreator.core.models import BookSpec
from bookcreator.settings.secrets import Secrets
from bookcreator.testing.fakes import VaryingImageProvider


def _json_after(marker: str, text: str) -> Any:
    start = text.index(marker) + len(marker)
    value, _ = json.JSONDecoder().raw_decode(text[start:].lstrip())
    return value


class FakeStoryLLM:
    """A text backend that writes a small, valid story from what the prompts say."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if "Plan the outline of this book" in user:
            return self._outline(user)
        if "Write the story script" in user:
            return self._story(user)
        if "Plan the pages of this book" in user:
            return self._pages(user)
        if "tell an illustrator how to draw this character" in user:
            return "A friendly character with a round face, warm brown eyes and a soft smile."
        return "OK"

    @staticmethod
    def _characters(user: str) -> list[tuple[str, str]]:
        """(id, default outfit) of each declared character, from the characters block."""
        found = []
        for line in user.splitlines():
            head = re.match(r"- id `([^`]+)`", line)
            if head:
                outfit = re.search(r"default outfit `([^`]+)`", line)
                found.append((head.group(1), outfit.group(1) if outfit else "everyday"))
        return found

    def _outline(self, user: str) -> str:
        count = int((re.search(r"about (\d+) beats", user) or re.search(r"between (\d+) and", user)).group(1))
        if "(kind: comic)" in user:  # two panels to a page, so that the comic pages have panels to lay out
            pages = int(re.search(r"Content pages: exactly (\d+)", user).group(1))
            high = int(re.search(r"between \d+ and (\d+) beats", user).group(1))
            count = min(high, max(count, 2 * pages))
        count = max(1, count)
        return json.dumps(
            {
                "title_suggestion": "A Test Story",
                "beats": [{"id": f"b{n}", "summary": f"Part {n} of the test story"} for n in range(1, count + 1)],
                "continuity": ["It is a sunny day"],
            }
        )

    def _story(self, user: str) -> str:
        outline = _json_after("Outline:", user)
        cast = self._characters(user)
        beats = []
        for n, beat in enumerate(outline["beats"], start=1):
            who = [{"character_id": cid, "outfit": outfit} for cid, outfit in cast[:2]]
            beats.append(
                {
                    "id": beat["id"],
                    "narration": f"This is page {n} of the test story.",
                    "lines": [{"speaker": cast[0][0], "text": f"Hello from page {n}!"}] if cast else [],
                    "action": f"the characters do something fun, part {n}",
                    "location": "a sunny meadow",
                    "time": "day",
                    "cast": who,
                }
            )
        return json.dumps({"beats": beats})

    def _pages(self, user: str) -> str:
        beats = _json_after("Story beats, in order:", user)
        wanted = int(re.search(r"Make exactly (\d+) content pages", user).group(1))
        template = re.search(r'"template": "([a-z_0-9]+)"', user).group(1)
        per_page = [[] for _ in range(wanted)]
        for index, beat in enumerate(beats):  # in order, spread as evenly as possible
            per_page[min(index * wanted // max(len(beats), 1), wanted - 1)].append(beat["id"])
        if template.startswith("comic_"):  # one panel for each beat of a page
            pages = [
                {
                    "template": f"comic_{len(ids)}",
                    "panels": [
                        {
                            "beats": [beat_id],
                            "illustration": {"description": f"A cheerful scene for page {n}, panel {q}, with plenty of detail"},
                        }
                        for q, beat_id in enumerate(ids, start=1)
                    ],
                }
                for n, ids in enumerate(per_page, start=1)
                if ids
            ]
        else:
            pages = [
                {
                    "template": template,
                    "panels": [
                        {
                            "beats": ids,
                            "illustration": {"description": f"A cheerful scene for page {n}, with plenty of detail"},
                        }
                    ],
                }
                for n, ids in enumerate(per_page, start=1)
                if ids
            ]
        return json.dumps({"pages": pages, "cover": {"description": "A bright cover picture"}, "back_cover": {"description": "A calm back cover"}})


# One provider for the whole session, so that its numbering of the versions never repeats.
_images = VaryingImageProvider()


def fake_text_backend(spec: BookSpec, secrets: Secrets) -> FakeStoryLLM:
    return FakeStoryLLM()


def fake_image_provider(spec: BookSpec, secrets: Secrets) -> Any:
    return _images


__all__ = ["FakeStoryLLM", "fake_image_provider", "fake_text_backend"]
