"""Redis sliding-window limiter implemented as one atomic Lua operation."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import redis
from django.conf import settings
from redis.exceptions import RedisError

SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local ttl_ms = tonumber(ARGV[5])
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)

if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_after_ms = math.max(1, tonumber(oldest[2]) + window_ms - now_ms + 1)
    return {0, retry_after_ms, count}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, ttl_ms)
return {1, 0, count + 1}
""".strip()


class RateLimiterUnavailable(RuntimeError):
    """Fail-closed signal: no email may be sent while Redis cannot decide."""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_ms: int
    count: int


class SlidingWindowRateLimiter:
    def __init__(
        self,
        client=None,
        *,
        key: str | None = None,
        limit: int | None = None,
        window_ms: int | None = None,
    ) -> None:
        self.client = client or redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        self.key = key or settings.EMAIL_RATE_LIMIT_KEY
        self.limit = limit or settings.EMAIL_RATE_LIMIT
        self.window_ms = window_ms or settings.EMAIL_RATE_WINDOW_MS

    def allow(self, *, now_ms: int | None = None, member: str | None = None) -> RateLimitDecision:
        timestamp = now_ms if now_ms is not None else time.time_ns() // 1_000_000
        unique_member = member or uuid.uuid4().hex
        try:
            raw = self.client.eval(
                SLIDING_WINDOW_LUA,
                1,
                self.key,
                timestamp,
                self.window_ms,
                self.limit,
                unique_member,
                self.window_ms * 2,
            )
        except RedisError as exc:
            raise RateLimiterUnavailable(
                "Redis is unavailable; email sending is paused to preserve the provider limit."
            ) from exc
        return RateLimitDecision(
            allowed=bool(int(raw[0])), retry_after_ms=int(raw[1]), count=int(raw[2])
        )
