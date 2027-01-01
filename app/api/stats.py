"""GET /v1/stats: one API key's own totals. GET /metrics: counters for the operator."""

import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import ColumnElement, func, select

from app.api.deps import ApiKeyDep, ServicesDep
from app.core.errors import AppError
from app.db.models import ModelCall, RequestRecord

router = APIRouter(tags=["stats"])


@router.get("/v1/stats")
async def stats(
    key: ApiKeyDep, services: ServicesDep, days: Annotated[int, Query(ge=1, le=90)] = 7
) -> dict[str, Any]:
    """Totals for the last `days` days (UTC). Costs are estimated at list price."""
    await services.limits.take(f"stats:{key.id}", key.rate_limit_per_minute, 60)
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    mine = (
        RequestRecord.api_key_id == key.id,
        RequestRecord.created_at >= today - timedelta(days=days - 1),
    )
    day = func.date(func.timezone("UTC", RequestRecord.created_at))

    async with services.sessions() as session:

        async def totals(group: ColumnElement[Any] | Any) -> list[dict[str, Any]]:
            rows = await session.execute(
                select(
                    group,
                    func.count(),
                    func.count().filter(RequestRecord.cache_hit),
                    func.count().filter(RequestRecord.escalated),
                    func.sum(RequestRecord.estimated_cost_usd),
                    func.sum(RequestRecord.estimated_saving_usd),
                )
                .where(*mine)
                .group_by(group)
                .order_by(group)
            )
            return [
                {
                    "name": str(name),
                    "requests": count,
                    "cache_hits": hits,
                    "escalated": escalated,
                    "estimated_cost_usd": float(cost),
                    "estimated_saving_usd": float(saving),
                }
                for name, count, hits, escalated, cost, saving in rows
            ]

        by_day, by_route = await totals(day), await totals(RequestRecord.route)
        models = await session.execute(
            select(
                ModelCall.model,
                func.count(),
                func.sum(ModelCall.prompt_tokens),
                func.sum(ModelCall.completion_tokens),
                func.sum(ModelCall.estimated_cost_usd),
            )
            .join(RequestRecord, RequestRecord.id == ModelCall.request_id)
            .where(*mine)
            .group_by(ModelCall.model)
            .order_by(ModelCall.model)
        )
        by_model = [
            {
                "name": name,
                "calls": calls,
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "estimated_cost_usd": float(cost),
            }
            for name, calls, prompt, completion, cost in models
        ]
    return {
        "days": days,
        "cost_note": "estimated at list price",
        "by_day": by_day,
        "by_route": by_route,
        "by_model": by_model,
    }


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request, services: ServicesDep) -> PlainTextResponse:
    expected = services.settings.admin_key.get_secret_value()
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        raise AppError(
            401,
            "invalid_admin_key",
            "Missing or invalid admin key.",
            {"WWW-Authenticate": "Bearer"},
        )
    return PlainTextResponse(services.metrics.render(), media_type="text/plain; version=0.0.4")
