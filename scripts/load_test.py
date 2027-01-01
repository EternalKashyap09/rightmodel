"""Measure the delay RightModel itself adds, using fake models that answer after a fixed time.

    uv run python -m scripts.load_test

Needs TEST_DATABASE_URL (name ending in _test) and TEST_REDIS_URL (ending in /15), like the
integration tests. The real app runs in this process with real Postgres and Redis, so the result
leaves out network travel and the web server. It writes artifacts/load_test.json.
"""

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from alembic import command
from alembic.config import Config
from redis.asyncio import Redis

from app.core.security import keyed_hash, new_api_key
from app.core.settings import DEV_HASH_SECRET, Settings
from app.db.models import ApiKey
from app.db.session import make_engine, make_sessionmaker
from app.main import create_app
from app.providers.fake import FakeProvider

OUTPUT = Path("artifacts/load_test.json")
MODEL_DELAY_SECONDS = 0.1
WARM_UP_REQUESTS = 20


def percentile(values: list[float], percent: int) -> float:
    """The smallest value that at least `percent` of the values do not exceed."""
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * percent // 100) - 1)]


def summarise(added_ms: list[float], seconds: float) -> dict[str, float | int]:
    return {
        "requests": len(added_ms),
        "median_added_ms": round(statistics.median(added_ms), 1),
        "p95_added_ms": round(percentile(added_ms, 95), 1),
        "requests_per_second": round(len(added_ms) / seconds, 1),
    }


async def run(client: httpx.AsyncClient, parallel: int, requests: int) -> tuple[list[float], float]:
    """Keep `parallel` requests going at once. Every question differs, so none is cached."""
    added: list[float] = []
    waiting = iter(range(requests))

    async def worker() -> None:
        for _ in waiting:
            question = f"What is the capital of India? ({uuid.uuid4()})"
            body = {
                "model": "auto",
                "messages": [{"role": "user", "content": question}],
                "temperature": 0,
            }
            started = time.perf_counter()
            response = await client.post("/v1/chat/completions", json=body)
            total = time.perf_counter() - started
            info = response.json().get("rightmodel", {})
            # One model call exactly. A second call would count model time as our delay.
            if response.status_code != 200 or info["escalated"] or info["cache_hit"]:
                raise RuntimeError(f"unexpected answer: {response.status_code} {info}")
            added.append((total - MODEL_DELAY_SECONDS) * 1000)

    started = time.perf_counter()
    async with asyncio.TaskGroup() as group:
        for _ in range(parallel):
            group.create_task(worker())
    return added, time.perf_counter() - started


async def measure(database_url: str, redis_url: str, requests: int) -> dict[str, Any]:
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        redis_url=redis_url,
        global_daily_budget_usd=Decimal("1000"),
        log_level="WARNING",
    )
    engine = make_engine(database_url)
    key = new_api_key()
    row = ApiKey(
        name="load test",
        key_hash=keyed_hash(DEV_HASH_SECRET, "api_key", key),
        rate_limit_per_minute=1_000_000,
        daily_budget_usd=Decimal("1000"),
    )
    async with make_sessionmaker(engine).begin() as session:
        session.add(row)
    await engine.dispose()
    redis = Redis.from_url(redis_url)
    await redis.flushdb()
    await redis.aclose()

    app = create_app(
        settings,
        {
            "cheap": FakeProvider("fake-cheap", delay_seconds=MODEL_DELAY_SECONDS),
            "strong": FakeProvider("fake-strong", delay_seconds=MODEL_DELAY_SECONDS),
        },
    )
    results = {}
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        headers = {"Authorization": f"Bearer {key}"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers=headers, timeout=60
        ) as client:
            await run(client, 5, WARM_UP_REQUESTS)
            for parallel in (1, 10, 50):
                # One at a time is slow, and a smaller sample is enough there.
                count = requests if parallel > 1 else requests // 5
                added, seconds = await run(client, parallel, count)
                results[str(parallel)] = summarise(added, seconds)
                print(f"{parallel} at once: {results[str(parallel)]}")
        router_version = app.state.services.chat.router.version
    return {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "what": "Time per request minus the fake model's fixed delay. "
        "Leaves out network travel and the web server.",
        "fake_model_delay_ms": MODEL_DELAY_SECONDS * 1000,
        "router_version": router_version,
        "machine": f"{platform.system()}, {os.cpu_count()} logical CPUs",
        "python": platform.python_version(),
        "by_parallel_requests": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the delay RightModel adds.")
    parser.add_argument("--requests", type=int, default=1000)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    database_url = os.environ.get("TEST_DATABASE_URL", "")
    redis_url = os.environ.get("TEST_REDIS_URL", "")
    if not database_url.endswith("_test") or not redis_url.endswith("/15"):
        sys.exit("Set TEST_DATABASE_URL (ending in _test) and TEST_REDIS_URL (ending in /15).")
    os.environ["DATABASE_URL"] = database_url  # Read by the migrations.
    command.upgrade(Config("alembic.ini"), "head")
    report = asyncio.run(measure(database_url, redis_url, args.requests))
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
