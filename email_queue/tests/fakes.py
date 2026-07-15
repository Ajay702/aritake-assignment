from __future__ import annotations

from collections import defaultdict
from threading import Lock


class InMemoryRedisEval:
    """Deterministic test double for the production Lua script's Redis contract."""

    def __init__(self):
        self.members = defaultdict(dict)
        self.calls = []
        self._lock = Lock()

    def eval(self, script, number_of_keys, key, *args):
        assert number_of_keys == 1
        assert "ZREMRANGEBYSCORE" in script
        assert "ZCARD" in script
        assert "ZADD" in script
        now_ms, window_ms, limit, member, ttl_ms = args
        now_ms = int(now_ms)
        window_ms = int(window_ms)
        limit = int(limit)
        ttl_ms = int(ttl_ms)
        with self._lock:
            self.calls.append((key, now_ms, member, ttl_ms))
            cutoff = now_ms - window_ms
            bucket = self.members[key]
            expired = [name for name, score in bucket.items() if score <= cutoff]
            for name in expired:
                del bucket[name]
            if len(bucket) >= limit:
                oldest = min(bucket.values())
                return [0, max(1, oldest + window_ms - now_ms + 1), len(bucket)]
            bucket[str(member)] = now_ms
            return [1, 0, len(bucket)]


class RecordingProvider:
    def __init__(self, *, fail_once_job_id: str | None = None, always_fail: bool = False):
        self.fail_once_job_id = fail_once_job_id
        self.always_fail = always_fail
        self.current_time_ms = 0
        self.attempts = []
        self.attempts_by_job = defaultdict(int)

    def send(self, *, recipient, template, payload, idempotency_key):
        del recipient, template, payload
        from email_queue.provider import TemporaryProviderError

        self.attempts.append(self.current_time_ms)
        self.attempts_by_job[idempotency_key] += 1
        if self.always_fail:
            raise TemporaryProviderError("intentional temporary provider failure")
        if self.fail_once_job_id == idempotency_key and self.attempts_by_job[idempotency_key] == 1:
            raise TemporaryProviderError("intentional one-time provider failure")
