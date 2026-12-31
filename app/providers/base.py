"""What every model provider must offer, and the errors it may raise."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

Message = dict[str, str]

ErrorKind = Literal["timeout", "rate_limited", "server_error", "connection", "auth", "bad_request"]
RETRYABLE: frozenset[ErrorKind] = frozenset({"rate_limited", "server_error", "connection"})


@dataclass(frozen=True)
class ProviderRequest:
    messages: list[Message]
    temperature: float
    max_tokens: int


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int  # Includes hidden "thinking" tokens, which are billed as output.
    estimated: bool = False


@dataclass(frozen=True)
class ProviderReply:
    text: str
    finish_reason: str
    usage: Usage
    model_version: str = ""  # What the provider says answered.


@dataclass(frozen=True)
class StreamChunk:
    text: str = ""
    finish_reason: str | None = None
    usage: Usage | None = None


class ProviderError(Exception):
    """`detail` is for our own logs. It must never hold user text, keys or raw provider output."""

    def __init__(self, kind: ErrorKind, detail: str = "", retry_after: float | None = None) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail
        self.retry_after = retry_after


class Provider(Protocol):
    model: str

    async def complete(self, request: ProviderRequest) -> ProviderReply: ...

    def stream(self, request: ProviderRequest) -> AsyncIterator[StreamChunk]: ...

    async def close(self) -> None: ...
