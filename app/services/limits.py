"""Rate limits and daily budgets, kept in Redis.

Each check is one Lua script. Redis runs a script without interruption, so two requests that
arrive together cannot both take the last place or the last cent. If Redis is down we refuse
the request, because we could no longer promise any limit.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import AppError

log = logging.getLogger(__name__)

UNITS_PER_USD = 100_000_000  # Whole numbers of 0.00000001 dollars, as in the database.
TWO_DAYS = 172_800

# Remembers the time of each accepted request. Returns 0, or the milliseconds to wait.
_TAKE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  if not oldest[2] then return window end
  return math.max(1, tonumber(oldest[2]) + window - now)
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window)
return 0
"""

# Adds the amount to both totals, or to neither. Returns 0, or which limit was reached.
_RESERVE = """
local amount = tonumber(ARGV[1])
for i = 1, 2 do
  if tonumber(redis.call('GET', KEYS[i]) or '0') + amount > tonumber(ARGV[i + 1]) then
    return i
  end
end
for i = 1, 2 do
  redis.call('INCRBY', KEYS[i], amount)
  redis.call('EXPIRE', KEYS[i], ARGV[4])
end
return 0
"""


@dataclass(frozen=True)
class Reservation:
    """Money set aside for one request. The keys hold the date, in case midnight passes."""

    keys: tuple[str, str]
    units: int


def to_units(usd: Decimal) -> int:
    return int((usd * UNITS_PER_USD).to_integral_value(ROUND_CEILING))


class Limits:
    def __init__(self, redis: Redis, global_daily_usd: Decimal) -> None:
        self.redis = redis
        self.global_daily_usd = global_daily_usd
        self._take = redis.register_script(_TAKE)
        self._reserve = redis.register_script(_RESERVE)

    async def take(self, name: str, limit: int, window_seconds: int) -> None:
        """Count one request, or refuse it with 429 if `limit` was reached in the window."""
        try:
            wait_ms = await self._take(
                keys=[f"rate:{name}"], args=[limit, window_seconds * 1000, uuid.uuid4().hex]
            )
        except RedisError as exc:
            raise _no_redis(exc) from None
        if wait_ms:
            retry_after = -(-int(wait_ms) // 1000)
            raise AppError(
                429,
                "rate_limited",
                "Too many requests. Please try again later.",
                {"Retry-After": str(retry_after)},
            )

    async def reserve(self, owner: str, daily_usd: Decimal, worst_case: Decimal) -> Reservation:
        """Set aside the most this request could cost, or refuse it with 402."""
        today = datetime.now(UTC).date().isoformat()
        keys = (f"spend:{owner}:{today}", f"spend:all:{today}")
        units = to_units(worst_case)
        try:
            reached = await self._reserve(
                keys=list(keys),
                args=[units, to_units(daily_usd), to_units(self.global_daily_usd), TWO_DAYS],
            )
        except RedisError as exc:
            raise _no_redis(exc) from None
        if reached:
            whose = "This API key's" if reached == 1 else "The service's"
            raise AppError(
                402,
                "budget_reached",
                f"{whose} daily budget cannot cover this request. It resets at 00:00 UTC.",
            )
        return Reservation(keys, units)

    async def settle(self, reservation: Reservation, actual: Decimal) -> None:
        """Replace the reserved amount with the real one.

        If this fails, the larger reserved amount stays counted until the next day. That can
        refuse requests too early but can never overspend.
        """
        change = to_units(actual) - reservation.units
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                for key in reservation.keys:
                    pipe.incrby(key, change)
                    pipe.expire(key, TWO_DAYS)
                await pipe.execute()
        except RedisError:
            log.exception("could not settle a budget reservation")


def _no_redis(exc: RedisError) -> AppError:
    log.error("limits unavailable", extra={"fields": {"error": type(exc).__name__}})
    return AppError(
        503,
        "limits_unavailable",
        "The service cannot check its limits right now. Please try again soon.",
        {"Retry-After": "10"},
    )
