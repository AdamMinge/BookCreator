from typing import Protocol


class TextBackend(Protocol):
    def complete(self, system: str, user: str) -> str: ...
