from __future__ import annotations

import os
import uuid

import pytest
import redis
from django.test import SimpleTestCase
from redis.exceptions import ConnectionError

from email_queue.rate_limiter import (
    RateLimiterUnavailable,
    SlidingWindowRateLimiter,
)
from email_queue.tests.fakes import InMemoryRedisEval


class SlidingWindowRateLimiterTests(SimpleTestCase):
    def test_two_hundred_are_allowed_and_next_request_is_delayed(self):
        fake_redis = InMemoryRedisEval()
        limiter = SlidingWindowRateLimiter(fake_redis, key="test-rate", limit=200, window_ms=60_000)

        decisions = [limiter.allow(now_ms=0, member=str(index)) for index in range(201)]

        self.assertTrue(all(decision.allowed for decision in decisions[:200]))
        self.assertFalse(decisions[200].allowed)
        self.assertEqual(decisions[200].count, 200)
        self.assertEqual(decisions[200].retry_after_ms, 60_001)
        self.assertTrue(limiter.allow(now_ms=60_001, member="after-window").allowed)

    def test_redis_failure_fails_closed(self):
        class BrokenRedis:
            def eval(self, *args, **kwargs):
                del args, kwargs
                raise ConnectionError("redis unavailable")

        limiter = SlidingWindowRateLimiter(BrokenRedis())

        with self.assertRaises(RateLimiterUnavailable):
            limiter.allow(now_ms=0, member="job")


@pytest.mark.redis_integration
def test_lua_script_against_live_redis():
    url = os.getenv("REDIS_INTEGRATION_URL")
    if not url:
        pytest.skip("Set REDIS_INTEGRATION_URL to run the live Redis atomicity smoke test.")
    client = redis.Redis.from_url(url, decode_responses=True)
    key = f"assessment-test:{uuid.uuid4().hex}"
    try:
        limiter = SlidingWindowRateLimiter(client, key=key, limit=2, window_ms=1_000)
        assert limiter.allow(now_ms=0, member="a").allowed
        assert limiter.allow(now_ms=0, member="b").allowed
        assert not limiter.allow(now_ms=1, member="c").allowed
        assert limiter.allow(now_ms=1_001, member="c").allowed
    finally:
        client.delete(key)
