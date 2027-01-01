"""Saved answers for exactly repeated questions. Used only when temperature is 0.

The entry's name is a keyed hash that includes the API key's ID, so one customer can never
receive another's answer. Entries hold answer text, which is why they expire.
"""

import json
import logging
import uuid
from dataclasses import asdict, dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.security import keyed_hash
from app.core.settings import Role
from app.providers.base import Message

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CachedAnswer:
    text: str
    finish_reason: str
    role: Role
    prompt_tokens: int
    completion_tokens: int


class AnswerCache:
    def __init__(self, redis: Redis, secret: str, ttl_seconds: int) -> None:
        self.redis = redis
        self.secret = secret
        self.ttl_seconds = ttl_seconds

    def name(
        self,
        api_key_id: uuid.UUID,
        requested: str,
        messages: list[Message],
        max_tokens: int,
        versions: list[str],
    ) -> str:
        parts = [str(api_key_id), requested, messages, max_tokens, versions]
        text = json.dumps(parts, ensure_ascii=False, sort_keys=True)
        return "answer:" + keyed_hash(self.secret, "cache", text)

    async def get(self, name: str) -> CachedAnswer | None:
        try:
            saved = await self.redis.get(name)
            return CachedAnswer(**json.loads(saved)) if saved else None
        except (RedisError, ValueError, TypeError):  # A cache fault is only a missed saving.
            log.exception("could not read the cache")
            return None

    async def put(self, name: str, answer: CachedAnswer) -> None:
        try:
            await self.redis.set(
                name, json.dumps(asdict(answer), ensure_ascii=False), ex=self.ttl_seconds
            )
        except RedisError:
            log.exception("could not write the cache")
