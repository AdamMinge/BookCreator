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
import threading
from pathlib import Path
from typing import Any

from bookcreator.core.models import BookSpec
from bookcreator.images.checker import CastEntry, CheckResult
from bookcreator.settings.secrets import Secrets
from bookcreator.testing.fakes import VaryingImageProvider


def _json_after(marker: str, text: str) -> Any:
    start = text.index(marker) + len(marker)
    value, _ = json.JSONDecoder().raw_decode(text[start:].lstrip())
    return value


# Sentences that make a fake picture-book page as long as the writer was asked for.
_FILLER = [
    "The sun is warm and the grass is soft.",
    "A small breeze carries the smell of flowers.",
    "Everyone laughs, and the day goes on.",
]

# Lines of dialogue that make a fake comic beat long enough.
_COMIC_FILLER = [
    "Look at the sky over there!",
    "I see it, and it is huge.",
    "Then let us go and find out.",
]


class FakeStoryLLM:
    """A text backend that writes a small, valid story from what the prompts say."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if "Plan the outline of this book" in user:
            return self._outline(user)
        if "of the story script for this book" in user:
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
                "premise_line": "Two friends want a perfect day out, but the weather has other plans.",
                "arc": ["Want: a perfect day out", "Obstacle: the weather", "Stakes: their friendship",
                        "Change: they learn to laugh at the rain"],
                "beats": [{"id": f"b{n}", "summary": f"Part {n} of the test story"} for n in range(1, count + 1)],
                "continuity": ["It is a sunny day"],
            }
        )

    def _story(self, user: str) -> str:
        """The beats a part of the story asks for (`- b5 (45–65 words): ...`). A picture book's
        narration is padded to the beat's lowest length, and a comic beat gets more lines of
        dialogue, so that neither is sent back for being short."""
        wanted = re.findall(r"^- ([a-z0-9-]+) \((?:(\d+)–\d+ words|no text)\): ", user, re.M)
        comic = "(kind: comic)" in user
        cast = self._characters(user)
        beats = []
        for index, (beat_id, low) in enumerate(wanted, start=1):
            number = re.search(r"\d+", beat_id)
            n = int(number.group()) if number else index
            who = [{"character_id": cid, "outfit": outfit} for cid, outfit in cast[:2]]
            lines = [{"speaker": cast[0][0], "text": f"Hello from page {n}!"}] if cast else []
            narration = f"This is page {n} of the test story."
            words = len(narration.split()) + sum(len(line["text"].split()) for line in lines)
            filler = 0
            while not comic and low and words < int(low):
                sentence = _FILLER[filler % len(_FILLER)]
                narration += " " + sentence
                words += len(sentence.split())
                filler += 1
            # a comic talks more instead: lines of dialogue (the caption stays one sentence) up to
            # half its lowest length, the least that is not sent back, so its panels stay roomy
            while comic and cast and low and words < (int(low) + 1) // 2:
                speaker = cast[filler % min(len(cast), 2)][0]
                sentence = _COMIC_FILLER[filler % len(_COMIC_FILLER)]
                lines.append({"speaker": speaker, "text": sentence})
                words += len(sentence.split())
                filler += 1
            beats.append(
                {
                    "id": beat_id,
                    "narration": narration,
                    "lines": lines,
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


CHECK_ANSWERS_FILE = "check-answers.json"  # in the e2e data folder: what the fake checker answers


class FakePictureChecker:
    """The picture checker in test mode: never loads a model. It answers from `answers`, then from
    the JSON file `answers_file` (read at every check, so a test can write it while the app
    runs), else "passed". Both map an illustration id to one answer `{"status", "problems"}`
    (a `CheckResult` in code) or a list of them, one per try of that illustration (the last one
    repeats). The illustration is `illustration_id`, else the folder of the picture
    (`images/<illustration id>/<version>.png`). `calls` records ("check", illustration id, path)
    and ("release",)."""

    def __init__(self, answers: dict[str, Any] | None = None, answers_file: Path | None = None) -> None:
        self._answers = dict(answers or {})
        self._file = Path(answers_file) if answers_file is not None else None
        self._tries: dict[str, int] = {}
        self._lock = threading.Lock()
        self.calls: list[tuple[str, ...]] = []

    def _answer_for(self, illustration_id: str) -> Any:
        if illustration_id in self._answers:
            return self._answers[illustration_id]
        if self._file is None:
            return None
        try:
            data = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data.get(illustration_id) if isinstance(data, dict) else None

    def check(self, png_path: Path, cast: list[CastEntry], *, illustration_id: str | None = None) -> CheckResult:
        illustration_id = illustration_id or Path(png_path).parent.name
        with self._lock:
            tried = self._tries.get(illustration_id, 0)
            self._tries[illustration_id] = tried + 1
            self.calls.append(("check", illustration_id, str(png_path)))
        answer = self._answer_for(illustration_id)
        if isinstance(answer, list):
            answer = answer[min(tried, len(answer) - 1)] if answer else None
        if isinstance(answer, CheckResult):
            return answer
        return CheckResult.from_dict(answer) or CheckResult("passed", [])

    def release(self) -> None:
        with self._lock:
            self.calls.append(("release",))


def fake_checker(answers: dict[str, Any] | None = None, answers_file: Path | None = None) -> FakePictureChecker:
    """A fake picture checker (see `FakePictureChecker`)."""
    return FakePictureChecker(answers, answers_file)


class FakeEngineModels:
    """The fake engine's models: every model reads installed (until removed); a pull is instant."""

    def __init__(self, engine: FakeLocalEngine) -> None:
        self._engine = engine
        self._removed: set[str] = set()

    def installed(self, model_id: str) -> bool:
        from bookcreator.engine.models import MODELS

        if model_id not in MODELS:
            raise KeyError(f"No engine model {model_id!r}")
        return self._engine.installed() and model_id not in self._removed

    def status(self, model_id: str) -> dict[str, Any]:
        from dataclasses import asdict

        from bookcreator.engine.models import MODELS

        installed = self.installed(model_id)
        model = MODELS[model_id]
        return {
            **asdict(model),
            "state": "installed" if installed else "not_installed",
            "installed": installed,
            "done": model.bytes if installed else 0,
            "total": model.bytes,
            "message": "",
        }

    def list(self) -> list[dict[str, Any]]:
        from bookcreator.engine.models import MODELS

        return [self.status(model_id) for model_id in MODELS]

    def pulling(self, model_id: str) -> bool:
        return False

    def pull(self, model_id: str) -> None:
        from bookcreator.engine.runtime import EngineError

        self.installed(model_id)  # an unknown id is refused
        if not self._engine.installed():
            raise EngineError("Install the local AI engine first.")
        self._removed.discard(model_id)
        self._engine.emit({"type": "engine_model", "model": model_id, **self.status(model_id)})

    def cancel(self, model_id: str) -> bool:
        return False

    def remove(self, model_id: str) -> None:
        self.installed(model_id)
        self._removed.add(model_id)
        self._engine.emit({"type": "engine_model", "model": model_id, **self.status(model_id)})


class FakeLocalEngine:
    """The local AI engine in test mode: installs at once, never downloads, never starts a
    process, writes nothing; once installed it reads as running and its models as installed."""

    def __init__(self, publish: Any = None, installed: bool = False) -> None:
        from bookcreator.engine.runtime import ENGINE_BYTES

        self._publish = publish or (lambda event: None)
        self._installed = installed
        self.size = ENGINE_BYTES
        self.models = FakeEngineModels(self)
        self.unloads = 0

    def emit(self, event: dict[str, Any]) -> None:
        self._publish(event)

    def installed(self) -> bool:
        return self._installed

    def runnable(self) -> bool:
        return self._installed

    def status(self) -> dict[str, Any]:
        state = "running" if self._installed else "not_installed"
        return {"state": state, "source": "app", "message": "", "done": 0, "total": self.size,
                "installed": self._installed}

    def install(self) -> None:
        from bookcreator.engine.runtime import EngineError

        if self._installed:
            raise EngineError("The local AI engine is already installed.")
        self._installed = True
        self.emit({"type": "engine", **self.status()})

    def cancel_install(self, wait: float = 0.0) -> None:
        pass

    def ensure_running(self) -> str:
        from bookcreator.engine.runtime import NOT_INSTALLED, EngineError

        if not self._installed:
            raise EngineError(NOT_INSTALLED)
        return "http://127.0.0.1:0"  # never called: the fake checker does not use HTTP

    def running_url(self) -> str | None:
        return None

    def unload_all(self) -> None:
        self.unloads += 1

    def wait_unloaded(self, model: str | None = None, timeout: float | None = None) -> bool:
        return True  # nothing is ever loaded

    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass


__all__ = [
    "CHECK_ANSWERS_FILE",
    "FakeLocalEngine",
    "FakePictureChecker",
    "FakeStoryLLM",
    "fake_checker",
    "fake_image_provider",
    "fake_text_backend",
]
