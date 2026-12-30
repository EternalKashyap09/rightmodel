"""Retries with growing random delays."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.providers.base import RETRYABLE, ProviderError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 2
    base_delay: float = 0.5
    # A provider that asks for a longer wait than this is treated as down.
    max_wait: float = 8.0


async def call_with_retries[T](
    call: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    attempt = 0
    while True:
        try:
            return await call()
        except ProviderError as exc:
            if exc.kind not in RETRYABLE or attempt >= policy.max_retries:
                raise
            # The random part stops many clients from retrying at the same moment.
            ceiling = policy.base_delay * 2**attempt
            wait = random.uniform(ceiling / 2, ceiling)  # noqa: S311 - not used for security
            if exc.retry_after is not None:
                if exc.retry_after > policy.max_wait:
                    raise
                wait = max(wait, exc.retry_after)
            attempt += 1
            log.warning(
                "retrying provider call",
                extra={"fields": {"kind": exc.kind, "detail": exc.detail, "attempt": attempt}},
            )
        await sleep(wait)
