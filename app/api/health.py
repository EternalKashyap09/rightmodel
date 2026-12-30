import asyncio
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import ServicesDep

log = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(services: ServicesDep) -> JSONResponse:
    try:
        async with asyncio.timeout(3):
            async with services.sessions() as session:
                await session.execute(text("SELECT 1 FROM api_keys LIMIT 1"))
            await services.redis.ping()
            services.chat.router.decide("ready?")
    except Exception:  # The caller learns only "not ready"; the log says why.
        log.exception("not ready")
        return JSONResponse({"status": "not_ready"}, status_code=503)
    return JSONResponse({"status": "ready"})
