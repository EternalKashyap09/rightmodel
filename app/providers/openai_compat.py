"""Client for any provider that speaks the OpenAI chat format (Groq, Gemini and others)."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.core.settings import ModelSpec
from app.providers.base import ProviderError, ProviderReply, ProviderRequest, StreamChunk, Usage


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either a number of seconds or an HTTP date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def error_from_status(response: httpx.Response) -> ProviderError:
    status = response.status_code
    detail = f"HTTP {status}"
    if status == 429:
        retry_after = parse_retry_after(response.headers.get("retry-after"))
        return ProviderError("rate_limited", detail, retry_after)
    if status in (408, 504):
        return ProviderError("timeout", detail)
    if status >= 500:
        retry_after = parse_retry_after(response.headers.get("retry-after"))
        return ProviderError("server_error", detail, retry_after)
    if status in (401, 403):
        return ProviderError("auth", detail)
    return ProviderError("bad_request", detail)


def parse_usage(raw: dict[str, Any]) -> Usage:
    """Read token counts, charging hidden thinking tokens as output.

    Some providers leave thinking tokens out of completion_tokens but include them in
    total_tokens, so we take whichever output figure is larger.
    """
    prompt = int(raw.get("prompt_tokens") or 0)
    completion = int(raw.get("completion_tokens") or 0)
    total = int(raw.get("total_tokens") or 0)
    return Usage(prompt, max(completion, total - prompt))


@contextmanager
def translate_errors() -> Iterator[None]:
    """Turn network and parsing failures into ProviderError, dropping their raw text."""
    try:
        yield
    except (httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
        raise ProviderError("connection", type(exc).__name__) from None
    except (httpx.TimeoutException, TimeoutError) as exc:
        raise ProviderError("timeout", type(exc).__name__) from None
    except httpx.TransportError as exc:
        raise ProviderError("connection", type(exc).__name__) from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderError("server_error", f"unreadable reply: {type(exc).__name__}") from None


class OpenAICompatProvider:
    def __init__(
        self, spec: ModelSpec, api_key: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.model = spec.name
        self._spec = spec
        self._has_key = bool(api_key) or spec.api_key_env is None
        self._client = httpx.AsyncClient(
            base_url=spec.base_url,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=httpx.Timeout(spec.timeout_seconds, connect=5),
            transport=transport,
        )

    def _payload(self, request: ProviderRequest) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": request.messages,
            "temperature": request.temperature,
            self._spec.max_tokens_field: request.max_tokens,
            **self._spec.extra_params,
        }

    def _require_key(self) -> None:
        if not self._has_key:
            raise ProviderError("auth", f"{self._spec.api_key_env} is not set")

    async def complete(self, request: ProviderRequest) -> ProviderReply:
        self._require_key()
        with translate_errors():
            # httpx limits the wait for each read; this limits the whole call.
            async with asyncio.timeout(self._spec.timeout_seconds):
                response = await self._client.post("chat/completions", json=self._payload(request))
            if response.status_code != 200:
                raise error_from_status(response)
            body = response.json()
            choice = body["choices"][0]
            return ProviderReply(
                text=choice["message"].get("content") or "",
                finish_reason=choice.get("finish_reason") or "stop",
                usage=parse_usage(body["usage"]),
                model_version=str(body.get("model") or ""),
            )

    async def stream(self, request: ProviderRequest) -> AsyncIterator[StreamChunk]:
        self._require_key()
        payload = {
            **self._payload(request),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        with translate_errors():
            async with self._client.stream("POST", "chat/completions", json=payload) as response:
                if response.status_code != 200:
                    raise error_from_status(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        return
                    if chunk := self._parse_chunk(json.loads(data)):
                        yield chunk

    @staticmethod
    def _parse_chunk(body: dict[str, Any]) -> StreamChunk | None:
        if "error" in body:
            raise ProviderError("server_error", "error inside stream")
        text, finish = "", None
        if choices := body.get("choices"):
            text = (choices[0].get("delta") or {}).get("content") or ""
            finish = choices[0].get("finish_reason")
        usage = parse_usage(body["usage"]) if body.get("usage") else None
        if not (text or finish or usage):
            return None
        return StreamChunk(text, finish, usage)

    async def close(self) -> None:
        await self._client.aclose()
