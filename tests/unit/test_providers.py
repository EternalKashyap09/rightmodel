"""The real HTTP client, tested against a pretend server. No network is used."""

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.utils import format_datetime

import httpx
import pytest

from app.core.settings import ModelSpec
from app.providers.base import ErrorKind, ProviderError, ProviderReply, ProviderRequest, Usage
from app.providers.fake import FakeProvider
from app.providers.openai_compat import OpenAICompatProvider, parse_retry_after, parse_usage
from app.providers.retry import RetryPolicy, call_with_retries

# A made-up provider, so these tests do not depend on which models we use today.
SPEC = ModelSpec(
    name="test-model",
    base_url="https://provider.test/v1",
    api_key_env="GEMINI_API_KEY",
    input_usd_per_million=Decimal(1),
    output_usd_per_million=Decimal(2),
    price_source="none",
    price_checked_on=date(2026, 12, 31),
    timeout_seconds=5,
    max_tokens_field="max_completion_tokens",
    extra_params={"reasoning_effort": "low"},
)
REQUEST = ProviderRequest([{"role": "user", "content": "hi"}], 0.0, 50)
OK_BODY = {
    "choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
}


def provider(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAICompatProvider:
    return OpenAICompatProvider(SPEC, "test-key", httpx.MockTransport(handler))


async def test_sends_the_expected_request_and_reads_the_reply() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK_BODY)

    reply = await provider(handler).complete(REQUEST)
    assert reply == ProviderReply("hello", "stop", Usage(3, 2))
    assert str(seen[0].url) == "https://provider.test/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer test-key"
    body = json.loads(seen[0].content)
    assert body["model"] == SPEC.name
    assert body["max_completion_tokens"] == 50
    assert body["reasoning_effort"] == "low"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (429, "rate_limited"),
        (500, "server_error"),
        (503, "server_error"),
        (504, "timeout"),
        (401, "auth"),
        (400, "bad_request"),
    ],
)
async def test_http_errors_are_classified_without_leaking_the_body(
    status: int, kind: ErrorKind
) -> None:
    with pytest.raises(ProviderError) as caught:
        await provider(lambda _: httpx.Response(status, text="raw secret detail")).complete(REQUEST)
    assert caught.value.kind == kind
    assert "raw secret detail" not in str(caught.value)


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ReadTimeout("x"), "timeout"),
        (httpx.ConnectTimeout("x"), "connection"),
        (httpx.ConnectError("x"), "connection"),
    ],
)
async def test_network_errors_are_classified(error: Exception, kind: ErrorKind) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(ProviderError) as caught:
        await provider(handler).complete(REQUEST)
    assert caught.value.kind == kind


@pytest.mark.parametrize("body", [{}, {"choices": []}, [], {"choices": [{"message": {}}]}])
async def test_unreadable_reply_is_a_server_error(body: object) -> None:
    with pytest.raises(ProviderError) as caught:
        await provider(lambda _: httpx.Response(200, json=body)).complete(REQUEST)
    assert caught.value.kind == "server_error"


async def test_missing_key_fails_without_calling_the_provider() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("must not be called")

    client = OpenAICompatProvider(SPEC, "", httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as caught:
        await client.complete(REQUEST)
    assert caught.value.kind == "auth"


async def test_local_server_without_a_key_is_called() -> None:
    spec = SPEC.model_copy(update={"api_key_env": None})
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=OK_BODY)

    client = OpenAICompatProvider(spec, "", httpx.MockTransport(handler))
    assert (await client.complete(REQUEST)).text == "hello"
    assert "authorization" not in seen[0].headers


async def test_stream_joins_chunks_and_reads_usage() -> None:
    lines = [
        ": keep-alive",
        'data: {"choices":[{"delta":{"role":"assistant"}}]}',
        'data: {"choices":[{"delta":{"content":"नम"}}]}',
        'data: {"choices":[{"delta":{"content":"स्ते"},"finish_reason":"stop"}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":4,"completion_tokens":6,"total_tokens":10}}',
        "data: [DONE]",
    ]
    content = "\n\n".join(lines).encode()
    chunks = [
        c async for c in provider(lambda _: httpx.Response(200, content=content)).stream(REQUEST)
    ]
    assert "".join(c.text for c in chunks) == "नमस्ते"
    assert chunks[-1].usage == Usage(4, 6)


async def test_error_inside_a_stream_is_raised() -> None:
    content = b'data: {"error":{"message":"raw"}}\n\n'
    with pytest.raises(ProviderError) as caught:
        async for _ in provider(lambda _: httpx.Response(200, content=content)).stream(REQUEST):
            pass
    assert "raw" not in str(caught.value)


def test_hidden_thinking_tokens_are_billed_as_output() -> None:
    usage = parse_usage({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 115})
    assert usage == Usage(10, 105)


def test_retry_after_accepts_seconds_dates_and_rubbish() -> None:
    assert parse_retry_after("2.5") == 2.5
    later = parse_retry_after(format_datetime(datetime.now(UTC) + timedelta(seconds=60)))
    assert later is not None
    assert 55 < later <= 60
    assert parse_retry_after("soon") is None
    assert parse_retry_after(None) is None


OK = ProviderReply("fine", "stop", Usage(1, 1))


async def run_with_retries(fake: FakeProvider) -> tuple[ProviderReply | ErrorKind, list[float]]:
    waits: list[float] = []

    async def no_sleep(seconds: float) -> None:
        waits.append(seconds)

    try:
        reply = await call_with_retries(lambda: fake.complete(REQUEST), RetryPolicy(), no_sleep)
    except ProviderError as exc:
        return exc.kind, waits
    return reply, waits


async def test_retries_twice_with_growing_delays_then_succeeds() -> None:
    fake = FakeProvider("m", [ProviderError("server_error"), ProviderError("connection"), OK])
    result, waits = await run_with_retries(fake)
    assert result == OK
    assert 0.25 <= waits[0] <= 0.5 <= waits[1] <= 1.0


async def test_gives_up_after_two_retries() -> None:
    fake = FakeProvider("m", [ProviderError("rate_limited")] * 5)
    result, _ = await run_with_retries(fake)
    assert result == "rate_limited"
    assert len(fake.requests) == 3


@pytest.mark.parametrize("kind", ["timeout", "auth", "bad_request"])
async def test_other_errors_are_not_retried(kind: ErrorKind) -> None:
    fake = FakeProvider("m", [ProviderError(kind)])
    assert (await run_with_retries(fake))[0] == kind
    assert len(fake.requests) == 1


async def test_retry_after_is_respected_and_long_waits_are_refused() -> None:
    fake = FakeProvider("m", [ProviderError("rate_limited", retry_after=3), OK])
    assert await run_with_retries(fake) == (OK, [3])
    fake = FakeProvider("m", [ProviderError("rate_limited", retry_after=600), OK])
    assert await run_with_retries(fake) == ("rate_limited", [])
