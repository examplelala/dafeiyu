"""Frozen cross-module shapes (S1 subset).

Nothing here imports another project module, so every layer can depend on it
without a cycle. Adding a field with a default is safe; renaming is breaking.
"""
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Event:
    id: str
    source: str          # feishu | desktop | web | timer
    actor: str
    text: str
    at: str
    ref: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Message:
    channel: str
    text: str
    key: str = ""
    target: str | None = None


@dataclass(frozen=True)
class Receipt:
    channel: str
    message_id: str
    at: str


class Channel(Protocol):
    def send(self, message: Message) -> Receipt: ...
