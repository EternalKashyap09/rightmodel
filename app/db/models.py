"""Database tables. Question and answer text is never stored."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Usd = Numeric(14, 8)


class Base(DeclarativeBase):
    pass


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    rate_limit_per_minute: Mapped[int] = mapped_column(default=60)
    daily_budget_usd: Mapped[Decimal] = mapped_column(Usd, default=Decimal("1"))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RequestRecord(Base):
    __tablename__ = "requests"
    __table_args__ = (Index("ix_requests_key_time", "api_key_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    api_key_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("api_keys.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    language: Mapped[str] = mapped_column(String(16))
    route: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(100))
    p_cheap_ok: Mapped[float | None]
    escalated: Mapped[bool]
    degraded: Mapped[bool]
    cache_hit: Mapped[bool]
    streamed: Mapped[bool]
    status: Mapped[str] = mapped_column(String(32))
    latency_ms: Mapped[int]
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Usd)
    estimated_saving_usd: Mapped[Decimal] = mapped_column(Usd)
    router_version: Mapped[str] = mapped_column(String(64))
    prompt_hash: Mapped[str] = mapped_column(String(64))
    prompt_chars: Mapped[int]
    answer_chars: Mapped[int]


class ModelCall(Base):
    __tablename__ = "model_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("requests.id", ondelete="CASCADE"), index=True
    )
    model: Mapped[str] = mapped_column(String(100))
    purpose: Mapped[str] = mapped_column(String(32))
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    tokens_estimated: Mapped[bool]
    latency_ms: Mapped[int]
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Usd)
    status: Mapped[str] = mapped_column(String(32))
