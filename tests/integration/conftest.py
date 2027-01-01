"""These tests need a real Postgres and a Redis. They fail, rather than skip, without them."""

import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from app.api.deps import Services
from app.core.security import keyed_hash, new_api_key
from app.core.settings import Settings, get_settings
from app.db.models import ApiKey
from app.main import create_app
from app.providers.fake import FakeProvider
from app.providers.retry import RetryPolicy
from tests.fakes import SimpleRuleRouter


def check_test_redis(url: str) -> str:
    if not url.endswith("/15"):
        pytest.fail("TEST_REDIS_URL must use database 15, because tests empty it.")
    return url


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(f"Set {name} to run integration tests. See CLAUDE.md.")
    return value


@pytest.fixture(scope="session")
def settings() -> Settings:
    url = required("TEST_DATABASE_URL")
    if not (make_url(url).database or "").endswith("_test"):
        pytest.fail("The test database name must end in _test, because tests write to it.")
    return Settings(
        _env_file=None,
        database_url=url,
        redis_url=check_test_redis(required("TEST_REDIS_URL")),
        hash_secret=SecretStr("test-secret"),
    )


@pytest.fixture(scope="session")
def alembic_config(settings: Settings) -> Iterator[Config]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATABASE_URL", settings.database_url)
        get_settings.cache_clear()
        yield Config("alembic.ini")
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")


@dataclass
class Harness:
    client: httpx.AsyncClient
    services: Services
    cheap: FakeProvider
    strong: FakeProvider
    key: str
    key_id: uuid.UUID


MakeHarness = Callable[..., AbstractAsyncContextManager[Harness]]


@pytest.fixture
def make_harness(settings: Settings, migrated: None) -> MakeHarness:
    @asynccontextmanager
    async def make(
        cheap: FakeProvider, strong: FakeProvider, **changes: Any
    ) -> AsyncIterator[Harness]:
        """`changes` are settings, or `per_minute` and `daily_usd` for the API key."""
        limits = {
            "rate_limit_per_minute": changes.pop("per_minute", 1000),
            "daily_budget_usd": changes.pop("daily_usd", Decimal(1)),
        }
        app = create_app(
            settings.model_copy(update=changes),
            {"cheap": cheap, "strong": strong},
            RetryPolicy(base_delay=0.001),
            SimpleRuleRouter(),
        )
        async with app.router.lifespan_context(app):
            services: Services = app.state.services
            key = new_api_key()
            row = ApiKey(
                id=uuid.uuid4(),
                name="test",
                key_hash=keyed_hash("test-secret", "api_key", key),
                **limits,
            )
            await services.redis.flushdb()
            async with services.sessions.begin() as session:
                session.add(row)
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"Authorization": f"Bearer {key}"},
            ) as client:
                yield Harness(client, services, cheap, strong, key, row.id)

    return make


@pytest.fixture
async def api(make_harness: MakeHarness) -> AsyncIterator[Harness]:
    async with make_harness(FakeProvider("cheap-model"), FakeProvider("strong-model")) as harness:
        yield harness
