"""A provider that never touches the network. Used by tests, load tests and keyless demos."""

import asyncio
from collections.abc import AsyncIterator, Sequence

from app.providers.base import ProviderError, ProviderReply, ProviderRequest, StreamChunk, Usage

Outcome = ProviderReply | ProviderError


class FakeProvider:
    """Returns `script` items in order, one per call, then repeats a default reply."""

    def __init__(
        self,
        model: str,
        script: Sequence[Outcome] = (),
        delay_seconds: float = 0,
        break_stream_after: int | None = None,
    ) -> None:
        self.model = model
        self.script = list(script)
        self.delay_seconds = delay_seconds
        self.break_stream_after = break_stream_after
        self.requests: list[ProviderRequest] = []
        self.closed_streams = 0

    def _next(self, request: ProviderRequest) -> ProviderReply:
        self.requests.append(request)
        outcome = self.script.pop(0) if self.script else self._default(request)
        if isinstance(outcome, ProviderError):
            raise outcome
        return outcome

    def _default(self, request: ProviderRequest) -> ProviderReply:
        prompt_tokens = sum(len(m["content"].split()) for m in request.messages)
        text = f"This is a fake answer from {self.model}."
        return ProviderReply(text, "stop", Usage(prompt_tokens, len(text.split())))

    async def complete(self, request: ProviderRequest) -> ProviderReply:
        await asyncio.sleep(self.delay_seconds)
        return self._next(request)

    async def stream(self, request: ProviderRequest) -> AsyncIterator[StreamChunk]:
        await asyncio.sleep(self.delay_seconds)
        reply = self._next(request)
        try:
            for i, word in enumerate(reply.text.split(" ")):
                if i == self.break_stream_after:
                    raise ProviderError("connection", "stream broke")
                yield StreamChunk(text=word if i == 0 else f" {word}")
                await asyncio.sleep(0)
            yield StreamChunk(finish_reason=reply.finish_reason, usage=reply.usage)
        finally:
            self.closed_streams += 1

    async def close(self) -> None:
        return None
