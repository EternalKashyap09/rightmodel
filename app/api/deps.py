"""Objects shared by the routes."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy import select

from app.core.errors import AppError
from app.core.metrics import Metrics
from app.core.security import KEY_PREFIX, keyed_hash
from app.core.settings import Settings
from app.db.models import ApiKey
from app.db.session import SessionMaker
from app.services.chat import ChatService
from app.services.limits import Limits


@dataclass
class Services:
    settings: Settings
    sessions: SessionMaker
    redis: Redis
    chat: ChatService
    limits: Limits
    metrics: Metrics


def get_services(request: Request) -> Services:
    services = request.app.state.services
    assert isinstance(services, Services)  # noqa: S101 - narrows the type for mypy
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


async def require_api_key(request: Request, services: ServicesDep) -> ApiKey:
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and key.startswith(KEY_PREFIX):
        key_hash = keyed_hash(services.settings.hash_secret.get_secret_value(), "api_key", key)
        async with services.sessions() as session:
            found = await session.scalar(select(ApiKey).where(ApiKey.key_hash == key_hash))
        if found is not None and found.is_active:
            return found
    # One message for every case, so callers cannot learn whether a key once existed.
    raise AppError(
        401, "invalid_api_key", "Missing or invalid API key.", {"WWW-Authenticate": "Bearer"}
    )


ApiKeyDep = Annotated[ApiKey, Depends(require_api_key)]
