"""Limits, budgets, cache, checker, stats, metrics and the public demo."""

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.api.demo import DEMO_KEY_ID
from app.core.security import keyed_hash, new_api_key
from app.db.models import ApiKey
from app.providers.base import ProviderError, ProviderReply, Usage
from app.providers.fake import FakeProvider
from app.services.cost import worst_case_usd
from tests.integration.conftest import Harness, MakeHarness
from tests.integration.test_chat import URL, body, down, saved


def reply(text: str, finish: str = "stop") -> ProviderReply:
    return ProviderReply(text, finish, Usage(10, 10))


def statuses(responses: list[httpx.Response]) -> list[int]:
    return sorted(r.status_code for r in responses)


async def spent(api: Harness, owner: Any) -> int:
    names = await api.services.redis.keys(f"spend:{owner}:*")
    return int(await api.services.redis.get(names[0]) or 0) if names else 0


# --- Rate limits ---


async def test_parallel_requests_cannot_pass_the_rate_limit(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c"), FakeProvider("s"), per_minute=5) as api:
        responses = await asyncio.gather(*(api.client.post(URL, json=body()) for _ in range(20)))
        assert statuses(responses) == [200] * 5 + [429] * 15
        refused = next(r for r in responses if r.status_code == 429)
        assert 1 <= int(refused.headers["retry-after"]) <= 60
        assert refused.json()["error"]["code"] == "rate_limited"
        assert len(api.cheap.requests) == 5


async def test_places_come_back_after_the_window(api: Harness) -> None:
    await api.services.limits.take("t", 1, 1)
    with pytest.raises(Exception, match="rate_limited"):
        await api.services.limits.take("t", 1, 1)
    await asyncio.sleep(1.1)
    await api.services.limits.take("t", 1, 1)


# --- Budgets ---


@pytest.mark.parametrize("limited", ["key", "service"])
async def test_parallel_requests_cannot_pass_a_budget(
    make_harness: MakeHarness, limited: str
) -> None:
    cheap = FakeProvider("c", delay_seconds=0.3)  # All requests overlap, so none has settled.
    async with make_harness(cheap, FakeProvider("s")) as api:
        models = api.services.chat.models
        worst = worst_case_usd(models, body()["messages"], 1024)
        budget = worst * 3 + worst / 2  # Room for three requests at once, not four.
        if limited == "key":
            async with api.services.sessions.begin() as session:
                row = await session.get(ApiKey, api.key_id)
                assert row is not None
                row.daily_budget_usd = budget
        else:
            api.services.limits.global_daily_usd = budget
        responses = await asyncio.gather(*(api.client.post(URL, json=body()) for _ in range(12)))
        assert statuses(responses) == [200] * 3 + [402] * 9
        assert len(cheap.requests) == 3


async def test_reservation_is_corrected_to_the_real_cost(api: Harness) -> None:
    info = (await api.client.post(URL, json=body())).json()["rightmodel"]
    real = round(info["estimated_cost_usd"] * 100_000_000)
    assert abs(await spent(api, api.key_id) - real) <= 1
    assert abs(await spent(api, "all") - real) <= 1


async def test_failed_requests_and_streams_give_the_reservation_back(
    make_harness: MakeHarness,
) -> None:
    async with make_harness(FakeProvider("c", down()), FakeProvider("s", down())) as api:
        assert (await api.client.post(URL, json=body())).status_code == 502
        assert await spent(api, api.key_id) == 0
        await api.client.post(URL, json=body(stream=True))
        assert 0 < await spent(api, api.key_id) < 1000


async def test_no_redis_means_no_answers(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c"), FakeProvider("s")) as api:
        api.services.limits.__init__(  # type: ignore[misc]
            api.services.redis.from_url("redis://127.0.0.1:1/0"), Decimal(1)
        )
        for path, sent in ((URL, body()), ("/demo/ask", {"question": "hi"})):
            response = await api.client.post(path, json=sent)
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "limits_unavailable"
        assert api.cheap.requests == []


# --- Cache ---


async def test_repeated_question_is_answered_from_the_cache(api: Harness) -> None:
    first = (await api.client.post(URL, json=body(temperature=0))).json()
    again = (await api.client.post(URL, json=body(temperature=0))).json()
    assert len(api.cheap.requests) == 1
    assert again["choices"] == first["choices"]
    assert (first["rightmodel"]["cache_hit"], again["rightmodel"]["cache_hit"]) == (False, True)
    assert again["rightmodel"]["estimated_cost_usd"] == 0
    assert again["rightmodel"]["estimated_saving_usd"] > 0
    row, calls = await saved(api, again["rightmodel"]["request_id"])
    assert (row.cache_hit, calls) == (True, [])
    for name in await api.services.redis.keys("answer:*"):
        assert 0 < await api.services.redis.ttl(name) <= 3600


async def test_cached_answers_never_cross_api_keys(api: Harness) -> None:
    await api.client.post(URL, json=body(temperature=0))
    key = new_api_key()
    async with api.services.sessions.begin() as session:
        session.add(
            ApiKey(
                id=uuid.uuid4(), name="other", key_hash=keyed_hash("test-secret", "api_key", key)
            )
        )
    other = await api.client.post(
        URL, json=body(temperature=0), headers={"Authorization": f"Bearer {key}"}
    )
    assert other.json()["rightmodel"]["cache_hit"] is False
    assert len(api.cheap.requests) == 2


async def test_random_degraded_and_failed_answers_are_not_cached(
    make_harness: MakeHarness,
) -> None:
    async with make_harness(FakeProvider("c"), FakeProvider("s", down())) as api:
        await api.client.post(URL, json=body())  # The default temperature is not 0.
        info = (await api.client.post(URL, json=body("strong", temperature=0))).json()["rightmodel"]
        assert info["degraded"] is True
        assert await api.services.redis.keys("answer:*") == []
    async with make_harness(FakeProvider("c", down()), FakeProvider("s", down())) as api:
        await api.client.post(URL, json=body(temperature=0))
        assert await api.services.redis.keys("answer:*") == []


# --- Checker ---


async def test_bad_cheap_answer_goes_to_the_strong_model_once(make_harness: MakeHarness) -> None:
    cheap, strong = FakeProvider("c", [reply("")]), FakeProvider("s", [reply("")])
    async with make_harness(cheap, strong) as api:
        info = (await api.client.post(URL, json=body("auto"))).json()["rightmodel"]
        assert (info["route"], info["escalated"]) == ("strong", True)
        assert info["reason"] == "checker_empty_answer"
        assert (len(cheap.requests), len(strong.requests)) == (1, 1)
        row, calls = await saved(api, info["request_id"])
        assert [c.purpose for c in calls] == ["answer", "escalation"]
        assert row.estimated_cost_usd == sum(c.estimated_cost_usd for c in calls)
        assert row.estimated_saving_usd < 0  # Two calls cost more than one strong call.


async def test_bad_answer_is_kept_and_marked_if_the_strong_model_is_down(
    make_harness: MakeHarness,
) -> None:
    async with make_harness(
        FakeProvider("c", [reply("Half an", "length")]), FakeProvider("s", down())
    ) as api:
        data = (await api.client.post(URL, json=body("auto"))).json()
        info = data["rightmodel"]
        assert data["choices"][0]["message"]["content"] == "Half an"
        assert (info["route"], info["escalated"], info["degraded"]) == ("cheap", False, True)


async def test_no_check_when_the_caller_asked_for_cheap(make_harness: MakeHarness) -> None:
    async with make_harness(FakeProvider("c", [reply("")]), FakeProvider("s")) as api:
        await api.client.post(URL, json=body("cheap"))
        assert api.strong.requests == []


# --- Stats and metrics ---


async def test_stats_show_only_the_callers_own_requests(api: Harness) -> None:
    for model in ("cheap", "cheap", "strong"):
        await api.client.post(URL, json=body(model))
    data = (await api.client.get("/v1/stats")).json()
    assert data["cost_note"] == "estimated at list price"
    assert [d["requests"] for d in data["by_day"]] == [3]
    assert {r["name"]: r["requests"] for r in data["by_route"]} == {"cheap": 2, "strong": 1}
    assert sum(m["calls"] for m in data["by_model"]) == 3
    assert (await api.client.get("/v1/stats?days=0")).status_code == 422
    no_key = await api.client.get("/v1/stats", headers={"Authorization": ""})
    assert no_key.status_code == 401


async def test_metrics_need_the_admin_key(make_harness: MakeHarness, api: Harness) -> None:
    assert (
        await api.client.get("/metrics", headers={"Authorization": "Bearer "})
    ).status_code == 401
    admin = "a" * 40
    async with make_harness(
        FakeProvider("c"), FakeProvider("s"), admin_key=SecretStr(admin)
    ) as opened:
        await opened.client.post(URL, json=body())
        assert (await opened.client.get("/metrics")).status_code == 401
        page = await opened.client.get("/metrics", headers={"Authorization": f"Bearer {admin}"})
        assert 'rightmodel_requests_total{route="cheap",status="ok"} 1' in page.text


# --- Public demo ---


async def ask(api: Harness, question: str = "hello", **headers: str) -> httpx.Response:
    return await api.client.post("/demo/ask", json={"question": question}, headers=headers)


async def test_demo_answers_without_a_key(api: Harness) -> None:
    response = await ask(api, Authorization="")
    assert response.status_code == 200
    assert response.json()["answer"] == "This is a fake answer from cheap-model."
    row, _ = await saved(api, response.json()["rightmodel"]["request_id"])
    assert row.api_key_id == DEMO_KEY_ID
    assert api.cheap.requests[0].max_tokens == 600


async def test_demo_refuses_long_empty_and_extra_input(api: Harness) -> None:
    assert (await ask(api, "x" * 501)).status_code == 422
    assert (await ask(api, "   ")).status_code == 422
    extra = await api.client.post("/demo/ask", json={"question": "hi", "model": "strong"})
    assert extra.status_code == 422


async def test_demo_limits_each_visitor_and_everyone_together(make_harness: MakeHarness) -> None:
    async with make_harness(
        FakeProvider("c"),
        FakeProvider("s"),
        demo_questions_per_visitor_hour=2,
        demo_questions_per_day=3,
        trusted_proxies=1,
    ) as api:
        # Only the last address was written by our own proxy. The first can be faked.
        seen = [
            (await ask(api, f"q{i}", **{"X-Forwarded-For": f"9.9.9.{i}, {ip}"})).status_code
            for i, ip in enumerate(["1.1.1.1", "1.1.1.1", "1.1.1.1", "2.2.2.2", "3.3.3.3"])
        ]
        assert seen == [200, 200, 429, 200, 429]


async def test_demo_has_its_own_budget_and_off_switches(make_harness: MakeHarness) -> None:
    async with make_harness(
        FakeProvider("c"), FakeProvider("s"), demo_daily_budget_usd=Decimal(0)
    ) as api:
        assert (await ask(api)).status_code == 402
        assert (await api.client.post(URL, json=body())).status_code == 200
    async with make_harness(FakeProvider("c"), FakeProvider("s"), demo_enabled=False) as api:
        assert (await ask(api)).json()["error"]["code"] == "demo_off"
    async with make_harness(FakeProvider("c"), FakeProvider("s")) as api:
        await ask(api)
        for active in (False, True):
            async with api.services.sessions.begin() as session:
                row = await session.get(ApiKey, DEMO_KEY_ID)
                assert row is not None
                row.is_active = active
            assert (await ask(api, "again")).status_code == (200 if active else 503)


async def test_provider_error_kinds_are_counted(make_harness: MakeHarness) -> None:
    async with make_harness(
        FakeProvider("c", [ProviderError("timeout")]), FakeProvider("s")
    ) as api:
        await api.client.post(URL, json=body())
        assert 'failures_total{kind="timeout",role="cheap"} 1' in api.services.metrics.render()
