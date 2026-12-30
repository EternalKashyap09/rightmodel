import asyncio
import json
import logging
import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.db.models import ApiKey, ModelCall, RequestRecord
from app.providers.base import ProviderError, ProviderReply, Usage
from app.providers.fake import FakeProvider
from tests.integration.conftest import Harness, MakeHarness

URL = "/v1/chat/completions"


def body(model: str = "cheap", text: str = "What is the capital of India?", **extra: Any) -> Any:
    return {"model": model, "messages": [{"role": "user", "content": text}], **extra}


def down(times: int = 3) -> list[ProviderError]:
    return [ProviderError("server_error", "HTTP 503")] * times


async def saved(api: Harness, request_id: str) -> tuple[RequestRecord, list[ModelCall]]:
    async with api.services.sessions() as session:
        row = await session.get(RequestRecord, uuid.UUID(request_id))
        assert row is not None
        calls = await session.scalars(
            select(ModelCall).where(ModelCall.request_id == row.id).order_by(ModelCall.id)
        )
        return row, list(calls)


def events(text: str) -> list[Any]:
    lines = [line.removeprefix("data: ") for line in text.split("\n\n") if line]
    return [line if line == "[DONE]" else json.loads(line) for line in lines]


# --- Normal answers ---


@pytest.mark.parametrize("model", ["cheap", "strong"])
async def test_named_model_answers_and_is_recorded(api: Harness, model: str) -> None:
    response = await api.client.post(URL, json=body(model))
    assert response.status_code == 200
    data = response.json()
    info = data["rightmodel"]
    assert data["choices"][0]["message"]["content"] == f"This is a fake answer from {model}-model."
    assert (info["route"], info["reason"]) == (model, "requested_by_caller")
    assert info["request_id"] == response.headers["x-request-id"]
    row, calls = await saved(api, info["request_id"])
    assert (row.status, row.route, row.api_key_id) == ("ok", model, api.key_id)
    assert [(c.purpose, c.status) for c in calls] == [("answer", "ok")]
    assert float(row.estimated_cost_usd) == pytest.approx(info["estimated_cost_usd"], abs=1e-8)


async def test_auto_uses_the_rule(api: Harness) -> None:
    easy = await api.client.post(URL, json=body("auto"))
    hard = await api.client.post(URL, json=body("auto", "Prove Fermat's little theorem"))
    assert easy.json()["rightmodel"]["route"] == "cheap"
    assert hard.json()["rightmodel"]["route"] == "strong"


async def test_saving_compares_with_the_strong_price(make_harness: MakeHarness) -> None:
    reply = ProviderReply("ok", "stop", Usage(1_000_000, 1_000_000))
    async with make_harness(FakeProvider("c", [reply]), FakeProvider("s", [reply])) as api:
        cheap = (await api.client.post(URL, json=body("cheap"))).json()["rightmodel"]
        strong = (await api.client.post(URL, json=body("strong"))).json()["rightmodel"]
        specs = api.services.chat.models.models
        cheap_price = specs["cheap"].input_usd_per_million + specs["cheap"].output_usd_per_million
        strong_price = (
            specs["strong"].input_usd_per_million + specs["strong"].output_usd_per_million
        )
        assert cheap["estimated_cost_usd"] == pytest.approx(float(cheap_price))
        assert cheap["estimated_saving_usd"] == pytest.approx(float(strong_price - cheap_price))
        assert strong["estimated_saving_usd"] == 0


async def test_question_text_is_not_stored_or_logged(
    api: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    secret_text = "mera PAN number zebra-9931 hai"
    response = await api.client.post(URL, json=body("cheap", secret_text))
    row, _ = await saved(api, response.json()["rightmodel"]["request_id"])
    stored = " ".join(str(getattr(row, c.key)) for c in RequestRecord.__table__.columns)
    assert "zebra" not in stored
    assert row.prompt_chars == len(secret_text)
    logs = capsys.readouterr().out
    assert "zebra" not in logs
    assert api.key not in logs


# --- Refused requests ---


async def test_bad_missing_and_disabled_keys_get_401(api: Harness) -> None:
    for header in ("", "Bearer rm_wrong", "Bearer other", f"Basic {api.key}"):
        response = await api.client.post(URL, json=body(), headers={"Authorization": header})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_api_key"
    async with api.services.sessions.begin() as session:
        row = await session.get(ApiKey, api.key_id)
        assert row is not None
        row.is_active = False
    assert (await api.client.post(URL, json=body())).status_code == 401
    assert api.cheap.requests == []


@pytest.mark.parametrize(
    ("bad", "field"),
    [
        (body(tools=[]), "tools"),
        (body(model="gpt-4"), "model"),
        (body(temperature=3), "temperature"),
        (body(max_tokens=0), "max_tokens"),
        ({"model": "auto", "messages": []}, "messages"),
        ({"model": "auto", "messages": [{"role": "assistant", "content": "x"}]}, "last message"),
        (body(text="   "), "last message"),
    ],
)
async def test_invalid_requests_get_a_clear_422(api: Harness, bad: Any, field: str) -> None:
    response = await api.client.post(URL, json=bad)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert field in response.json()["error"]["message"]


# --- Provider trouble ---


async def test_429_is_retried(make_harness: MakeHarness) -> None:
    cheap = FakeProvider("c", [ProviderError("rate_limited", retry_after=0.001)])
    async with make_harness(cheap, FakeProvider("s")) as api:
        info = (await api.client.post(URL, json=body("cheap"))).json()["rightmodel"]
        assert info["route"] == "cheap"
        assert len(cheap.requests) == 2


async def test_cheap_down_uses_strong(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c", down()), FakeProvider("s")) as api:
        info = (await api.client.post(URL, json=body("auto"))).json()["rightmodel"]
        assert (info["route"], info["reason"]) == ("strong", "cheap_model_unavailable")
        assert info["degraded"] is False
        _, calls = await saved(api, info["request_id"])
        assert [(c.purpose, c.status) for c in calls] == [
            ("answer", "server_error"),
            ("fallback", "ok"),
        ]


async def test_strong_down_returns_cheap_marked_degraded(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c"), FakeProvider("s", down())) as api:
        info = (await api.client.post(URL, json=body("strong"))).json()["rightmodel"]
        assert (info["route"], info["degraded"]) == ("cheap", True)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("failures", "status"), [(down(), 502), ([ProviderError("timeout")], 504)])
async def test_both_down_is_a_clean_error(
    make_harness: MakeHarness, failures: list[ProviderError], status: int, stream: bool
) -> None:
    async with make_harness(FakeProvider("c", failures), FakeProvider("s", failures)) as api:
        response = await api.client.post(URL, json=body("auto", stream=stream))
        assert response.status_code == status
        assert "503" not in response.text
        row, calls = await saved(api, response.json()["error"]["request_id"])
        assert row.status == "provider_error"
        assert len(calls) == 2


async def test_unexpected_crash_hides_details(
    api: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def crash(*_: object) -> None:
        raise RuntimeError("internal detail")

    monkeypatch.setattr(api.services.chat, "complete", crash)
    response = await api.client.post(URL, json=body())
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "internal detail" not in response.text


async def test_answer_survives_a_failed_database_write(
    api: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenSessions:
        def begin(self) -> None:
            raise OSError("database went away")

    monkeypatch.setattr(api.services.chat, "sessions", BrokenSessions())
    logging.getLogger().addHandler(caplog.handler)
    assert (await api.client.post(URL, json=body())).status_code == 200
    assert "could not save the request record" in caplog.text


# --- Streaming ---


async def test_stream_sends_text_then_details(api: Harness) -> None:
    response = await api.client.post(URL, json=body("cheap", stream=True))
    assert response.headers["content-type"].startswith("text/event-stream")
    items = events(response.text)
    assert items[-1] == "[DONE]"
    text = "".join(e["choices"][0]["delta"].get("content", "") for e in items[:-1])
    assert text == "This is a fake answer from cheap-model."
    last = items[-2]
    assert last["choices"][0]["finish_reason"] == "stop"
    assert last["usage"]["completion_tokens"] == len(text.split())
    row, calls = await saved(api, last["rightmodel"]["request_id"])
    assert (row.streamed, row.status, row.answer_chars) == (True, "ok", len(text))
    assert [c.tokens_estimated for c in calls] == [False]


async def test_stream_falls_back_before_any_text_is_sent(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c", down()), FakeProvider("s")) as api:
        items = events((await api.client.post(URL, json=body(stream=True))).text)
        assert items[-2]["rightmodel"]["route"] == "strong"


async def test_stream_that_breaks_midway_ends_with_an_error(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c", break_stream_after=3), FakeProvider("s")) as api:
        items = events((await api.client.post(URL, json=body(stream=True))).text)
        error = items[-1]["error"]
        assert error["code"] == "provider_unavailable"
        row, calls = await saved(api, error["request_id"])
        assert row.status == "provider_error"
        assert calls[0].tokens_estimated
        assert calls[0].estimated_cost_usd > 0


async def test_reader_leaving_midway_stops_the_provider_and_is_recorded(
    make_harness: MakeHarness,
) -> None:
    long_reply = ProviderReply("word " * 5000, "stop", Usage(1, 5000))
    cheap = FakeProvider("c", [long_reply])
    async with make_harness(cheap, FakeProvider("s")) as api:
        app = api.client._transport.app  # type: ignore[attr-defined]
        request = json.dumps(body(stream=True)).encode()
        gone = asyncio.Event()
        request_id = ""
        sent_body = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": request, "more_body": False}
            await gone.wait()
            return {"type": "http.disconnect"}

        received = 0

        async def send(message: dict[str, Any]) -> None:
            nonlocal request_id, received
            if message["type"] == "http.response.start":
                request_id = dict(message["headers"])[b"x-request-id"].decode()
            else:
                received += 1
                if received == 5:
                    gone.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "path": URL,
            "raw_path": URL.encode(),
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "headers": [
                (b"authorization", f"Bearer {api.key}".encode()),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
        }
        await app(scope, receive, send)
        assert received < 100
        assert cheap.closed_streams == 1
        row, calls = await saved(api, request_id)
        assert row.status == "client_disconnected"
        assert (calls[0].status, calls[0].tokens_estimated) == ("client_disconnected", True)
