"""The wizard's only contact with the terminal, so the whole flow can be tested with scripted answers."""
from contextlib import contextmanager
from typing import Callable, ContextManager, Iterator, Protocol

import questionary
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn


class Prompter(Protocol):
    def say(self, text: str) -> None: ...
    def text(self, question: str, default: str = "") -> str: ...
    def choice(self, question: str, options: list[tuple[str, str]]) -> str: ...
    def confirm(self, question: str, default: bool = True) -> bool: ...
    def busy(self, message: str) -> ContextManager[None]: ...
    def progress(self, label: str) -> ContextManager[Callable[[int, int, int], None]]: ...


class TerminalPrompter:
    """Arrow-key menus (questionary) and Rich output."""

    def __init__(self) -> None:
        self.console = Console()

    @staticmethod
    def _answer(value):
        if value is None:  # questionary returns None on Ctrl-C
            raise KeyboardInterrupt
        return value

    def say(self, text: str) -> None:
        self.console.print(text)

    def text(self, question: str, default: str = "") -> str:
        return self._answer(questionary.text(question, default=default).ask()).strip()

    def choice(self, question: str, options: list[tuple[str, str]]) -> str:
        choices = [questionary.Choice(title=label, value=value) for value, label in options]
        return self._answer(questionary.select(question, choices=choices).ask())

    def confirm(self, question: str, default: bool = True) -> bool:
        return self._answer(questionary.confirm(question, default=default).ask())

    @contextmanager
    def busy(self, message: str) -> Iterator[None]:
        with self.console.status(message):
            yield

    @contextmanager
    def progress(self, label: str) -> Iterator[Callable[[int, int, int], None]]:
        with Progress(TextColumn("{task.description}"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
                      TimeElapsedColumn(), console=self.console) as bar:
            task = bar.add_task(f"{label} (loading the models can take a minute)", total=None)

            def update(i: int, total: int, scene_id: int) -> None:
                bar.update(task, total=total, completed=i, description=f"Drew page {scene_id}")

            yield update
