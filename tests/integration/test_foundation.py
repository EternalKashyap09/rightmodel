import httpx
import pytest
from alembic import command
from alembic.config import Config

from app.core.settings import Settings
from app.main import create_app
from tests.integration.conftest import Harness


async def test_health_and_ready(api: Harness) -> None:
    health = await api.client.get("/healthz")
    ready = await api.client.get("/readyz")
    assert (health.status_code, health.json()) == (200, {"status": "ok"})
    assert (ready.status_code, ready.json()) == (200, {"status": "ready"})
    assert health.headers["x-request-id"] != ready.headers["x-request-id"]


@pytest.mark.parametrize("broken", ["database_url", "redis_url"])
async def test_not_ready_hides_the_cause(settings: Settings, migrated: None, broken: str) -> None:
    urls = {
        "database_url": "postgresql+asyncpg://nobody:pw@127.0.0.1:1/none_test",
        "redis_url": "redis://127.0.0.1:1/0",
    }
    app = create_app(settings.model_copy(update={broken: urls[broken]}))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.get("/readyz")
        assert (response.status_code, response.json()) == (503, {"status": "not_ready"})
        assert (await client.get("/healthz")).status_code == 200


def test_migrations_match_the_models(alembic_config: Config, migrated: None) -> None:
    command.check(alembic_config)


async def test_unknown_page_uses_the_shared_error_shape(api: Harness) -> None:
    response = await api.client.get("/nope")
    assert response.status_code == 404
    assert set(response.json()["error"]) == {"code", "message", "request_id"}
