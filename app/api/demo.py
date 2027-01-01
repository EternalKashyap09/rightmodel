"""POST /demo/ask: the question box on the website. Public, so it is limited in many ways."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.api.chat import ERRORS
from app.api.deps import ServicesDep
from app.api.schemas import RightModelInfo
from app.core.errors import AppError
from app.core.logging import request_id_var
from app.core.security import keyed_hash, new_api_key
from app.db.models import ApiKey
from app.db.session import SessionMaker
from app.services.chat import Caller, ChatInput

MAX_QUESTION_CHARS = 500
MAX_ANSWER_TOKENS = 600
# Demo requests are recorded under this ID. Its key is thrown away, so nobody can log in with it.
DEMO_KEY_ID = uuid.UUID("00000000-0000-4000-8000-00000000de30")
HOUR, DAY = 3600, 86_400

router = APIRouter(tags=["demo"])


class DemoQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS)
    ]


class DemoAnswer(BaseModel):
    answer: str
    model: str
    cut_off: bool
    rightmodel: RightModelInfo


@router.post(
    "/demo/ask",
    response_model=DemoAnswer,
    responses={status: detail for status, detail in ERRORS.items() if status != 401},
)
async def ask(body: DemoQuestion, request: Request, services: ServicesDep) -> dict[str, Any]:
    settings = services.settings
    if not settings.demo_enabled or not await _demo_is_on(services.sessions):
        raise AppError(503, "demo_off", "The demo is switched off right now.")
    # Only a keyed hash of the address is used, and Redis forgets it after an hour.
    visitor = keyed_hash(
        settings.hash_secret.get_secret_value(),
        "visitor",
        _address(request, settings.trusted_proxies),
    )
    await services.limits.take(f"demo:{visitor}", settings.demo_questions_per_visitor_hour, HOUR)
    await services.limits.take("demo:all", settings.demo_questions_per_day, DAY)
    chat = ChatInput("auto", [{"role": "user", "content": body.question}], 0.0, MAX_ANSWER_TOKENS)
    result = await services.chat.complete(
        chat,
        Caller(DEMO_KEY_ID, settings.demo_daily_budget_usd),
        uuid.UUID(request_id_var.get()),
    )
    return {
        "answer": result.text,
        "model": result.model,
        "cut_off": result.finish_reason == "length",
        "rightmodel": result.info,
    }


def _address(request: Request, trusted_proxies: int) -> str:
    """The visitor's address. Each trusted proxy adds one entry to the end of the header."""
    if trusted_proxies:
        entries = request.headers.get("x-forwarded-for", "").split(",")
        if len(entries) >= trusted_proxies and entries[-trusted_proxies].strip():
            return entries[-trusted_proxies].strip()
    return request.client.host if request.client else "unknown"


async def _demo_is_on(sessions: SessionMaker) -> bool:
    """Create the demo's record on first use. Disabling that key also switches the demo off."""
    async with sessions.begin() as session:
        unknown = keyed_hash(new_api_key(), "api_key", new_api_key())
        # Two first visitors may arrive together, so the database settles who creates the row.
        await session.execute(
            insert(ApiKey)
            .values(id=DEMO_KEY_ID, name="website demo", key_hash=unknown)
            .on_conflict_do_nothing()
        )
        return bool(await session.scalar(select(ApiKey.is_active).where(ApiKey.id == DEMO_KEY_ID)))
