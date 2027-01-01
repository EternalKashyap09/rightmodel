"""Builds the FastAPI app and owns startup and shutdown."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from app.api import chat, demo, health, stats, web
from app.api.deps import Services
from app.core.errors import install_error_handlers
from app.core.logging import setup_logging
from app.core.metrics import Metrics
from app.core.middleware import RequestContextMiddleware
from app.core.settings import ModelsConfig, Role, Settings, get_settings, load_models
from app.db.session import make_engine, make_sessionmaker
from app.providers.base import Provider
from app.providers.fake import FakeProvider
from app.providers.openai_compat import OpenAICompatProvider
from app.providers.retry import RetryPolicy
from app.routing.policy import Router, StrongOnlyRouter
from app.routing.trained import load_router
from app.services.cache import AnswerCache
from app.services.chat import ChatService
from app.services.limits import Limits

log = logging.getLogger(__name__)


def build_providers(settings: Settings, models: ModelsConfig) -> dict[Role, Provider]:
    providers: dict[Role, Provider] = {}
    for role, spec in models.models.items():
        if role == "cheap" and settings.cheap_base_url:
            spec = spec.model_copy(update={"base_url": settings.cheap_base_url})
        if settings.provider_mode == "fake":
            providers[role] = FakeProvider(spec.name)
            continue
        key = settings.provider_key(spec.api_key_env)
        if spec.api_key_env and not key:
            log.warning("provider key missing", extra={"fields": {"variable": spec.api_key_env}})
        providers[role] = OpenAICompatProvider(spec, key)
    return providers


def build_router() -> Router:
    try:
        return load_router()
    except Exception:  # The service still works without its router, only at a higher cost.
        log.exception("the trained router could not load, so the strong model answers everything")
        return StrongOnlyRouter()


def create_app(
    settings: Settings | None = None,
    providers: dict[Role, Provider] | None = None,
    retry: RetryPolicy | None = None,
    router: Router | None = None,
) -> FastAPI:
    """Tests pass their own settings, providers, retry timing and router."""
    config = settings or get_settings()
    setup_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        models = load_models(config.models_file)
        active = providers or build_providers(config, models)
        engine = make_engine(config.database_url)
        sessions = make_sessionmaker(engine)
        redis = Redis.from_url(
            config.redis_url, socket_connect_timeout=2, socket_timeout=2, decode_responses=True
        )
        secret = config.hash_secret.get_secret_value()
        limits = Limits(redis, config.global_daily_budget_usd)
        metrics = Metrics()
        chat_service = ChatService(
            active,
            models,
            router or build_router(),
            sessions,
            secret,
            limits,
            AnswerCache(redis, secret, config.cache_ttl_seconds),
            metrics,
            retry,
        )
        app.state.services = Services(config, sessions, redis, chat_service, limits, metrics)
        log.info("started", extra={"fields": {"provider_mode": config.provider_mode}})
        try:
            yield
        finally:
            for provider in active.values():
                await provider.close()
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(title="RightModel", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(stats.router)
    app.include_router(demo.router)
    app.include_router(web.router)
    app.mount("/static", StaticFiles(directory=web.FOLDER), name="static")
    return app
