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


@dataclass(frozen=True)
class InvocationContext:
    source: str
    actor: str = 'owner'
    request_id: str = ''
    conversation_id: str = ''
    confirmed: bool = False
    # Set by the chat entry point from the current request, never by a tool proposal.
    user_text: str = ''


@dataclass(frozen=True)
class BackendCapabilities:
    name: str
    streaming: bool = False
    cancellation: str = 'cooperative'
    recovery: str = 'restart'
    read_only: bool = False


@dataclass(frozen=True)
class RunRequest:
    key: str
    backend: str
    params: dict
    deadline: str | None = None
    budget_usd: float | None = None


@dataclass(frozen=True)
class RunResult:
    status: str
    payload: dict = field(default_factory=dict)
    error: str = ''
    cost_usd: float | None = None
    verification: str = 'not_verified'


@dataclass(frozen=True)
class MessageIntent:
    key: str
    kind: str
    title: str
    text: str
    channels: tuple[str, ...] = ('web',)
    source: str = ''
    run_id: str = ''
    task_id: str = ''
    conversation_id: str = ''
    url: str = ''
    priority: int = 10
    expires_at: str | None = None
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key or not isinstance(self.text, str) or not self.text.strip():
            raise ValueError('发言意图需要有效的去重键和文本')
        if self.kind not in ('feedback', 'reminder', 'proactive', 'direct'):
            raise ValueError('发言意图类型无效')
        if not self.channels or any(c not in ('web', 'desktop', 'feishu') for c in self.channels):
            raise ValueError('发言意图渠道无效')


@dataclass(frozen=True)
class DeliveryReceipt:
    channel: str
    message_id: str = ''
    target: str = ''
    status: str = 'sent'
