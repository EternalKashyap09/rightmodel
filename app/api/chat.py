"""POST /v1/chat/completions"""

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.api.deps import ApiKeyDep, ServicesDep
from app.api.schemas import (
    AnswerMessage,
    ChatRequest,
    ChatResponse,
    Choice,
    ErrorResponse,
    RightModelInfo,
    UsageOut,
)
from app.core.errors import error_body
from app.core.logging import request_id_var
from app.providers.base import Usage
from app.services.chat import Caller, ChatInput, ChatStream

router = APIRouter(tags=["chat"])

ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (401, 402, 422, 429, 502, 503, 504)
}


@router.post("/v1/chat/completions", response_model=ChatResponse, responses=ERRORS)
async def chat_completions(
    body: ChatRequest, key: ApiKeyDep, services: ServicesDep
) -> ChatResponse | StreamingResponse:
    await services.limits.take(f"key:{key.id}", key.rate_limit_per_minute, 60)
    request_id = uuid.UUID(request_id_var.get())
    caller = Caller(key.id, key.daily_budget_usd)
    chat = ChatInput(
        requested=body.model,
        messages=[m.model_dump() for m in body.messages],
        temperature=body.temperature,
        max_tokens=body.max_tokens,
    )
    if body.stream:
        return RecordedStream(await services.chat.open_stream(chat, caller, request_id))

    result = await services.chat.complete(chat, caller, request_id)
    return ChatResponse(
        id=f"chatcmpl-{request_id}",
        created=int(time.time()),
        model=result.model,
        choices=[
            Choice(message=AnswerMessage(content=result.text), finish_reason=result.finish_reason)
        ],
        usage=usage_out(result.usage),
        rightmodel=RightModelInfo.model_validate(result.info),
    )


def usage_out(usage: Usage) -> UsageOut:
    return UsageOut(
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.prompt_tokens + usage.completion_tokens,
    )


class RecordedStream(StreamingResponse):
    """Saves the request record however the stream ends, including when the reader leaves."""

    def __init__(self, stream: ChatStream) -> None:
        super().__init__(
            sse_events(stream),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self._stream = stream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._stream.finish()


async def sse_events(stream: ChatStream) -> AsyncIterator[str]:
    """OpenAI-style events. The last one before [DONE] adds `usage` and `rightmodel`."""
    base = {
        "id": f"chatcmpl-{stream.trace.request_id}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": stream.model,
    }

    def event(delta: dict[str, str], finish: str | None = None, **extra: Any) -> str:
        choices = [{"index": 0, "delta": delta, "finish_reason": finish}]
        return sse({**base, "choices": choices, **extra})

    yield event({"role": "assistant", "content": ""})
    async for piece in stream.text():
        yield event({"content": piece})
    if stream.failed:
        yield sse(error_body("provider_unavailable", "The answer was cut short. Please retry."))
        return
    yield event(
        {},
        stream.finish_reason,
        usage=usage_out(stream.usage).model_dump(),
        rightmodel=asdict(stream.info()),
    )
    yield "data: [DONE]\n\n"


def sse(body: dict[str, Any]) -> str:
    return f"data: {json.dumps(body, ensure_ascii=False)}\n\n"
