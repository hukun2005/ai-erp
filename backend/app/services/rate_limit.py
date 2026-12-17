"""API 限流：可插拔后端。

- `memory`（默认）：进程内滑动窗口，零依赖，适合单实例桌面版；
- `redis`：多实例共享额度，需要安装 redis 并配置 `REDIS_URL`；
  Redis 不可用时自动降级为进程内限流并记录告警，避免集成侧被限流组件拖垮。

对外只暴露 `get_limiter().hit(key, limit, window)`：超限抛 429，调用方不需要关心后端。
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional

from fastapi import HTTPException, status

from ..config import settings

logger = logging.getLogger(__name__)


class MemoryRateLimiter:
    """进程内滑动窗口限流。"""

    backend_name = "memory"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: Dict[str, Deque[float]] = {}

    def hit(self, key: str, limit: int, window: float = 60.0) -> None:
        limit = max(1, int(limit))
        now = time.monotonic()
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and now - bucket[0] >= window:
                bucket.popleft()
            if len(bucket) >= limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"调用频率超过限制（{limit} 次/分钟）",
                )
            bucket.append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RedisRateLimiter:
    """Redis 固定窗口计数：多实例共享同一额度。"""

    backend_name = "redis"

    def __init__(self, url: str) -> None:
        self._url = url
        self._client = None
        self._fallback = MemoryRateLimiter()

    def _connect(self):
        if self._client is None:
            import redis  # 延迟导入：未启用 Redis 时不要求安装

            self._client = redis.Redis.from_url(self._url, decode_responses=True, socket_timeout=1.5)
        return self._client

    def hit(self, key: str, limit: int, window: float = 60.0) -> None:
        limit = max(1, int(limit))
        try:
            client = self._connect()
            redis_key = f"erp:rate:{key}"
            count = int(client.incr(redis_key))
            if count == 1:
                client.expire(redis_key, int(window))
            if count > limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"调用频率超过限制（{limit} 次/分钟）",
                )
            return
        except HTTPException:
            raise
        except Exception as error:  # noqa: BLE001 - Redis 故障降级，不影响业务
            logger.warning("Redis 限流不可用，降级为进程内限流：%s", error)
            self._fallback.hit(key, limit, window)

    def reset(self) -> None:
        self._fallback.reset()


_limiter = None
_limiter_lock = threading.Lock()


def get_limiter():
    """按配置返回限流器；配置为 redis 但缺少 URL 时退回进程内。"""
    global _limiter
    if _limiter is not None:
        return _limiter
    with _limiter_lock:
        if _limiter is None:
            backend = (settings.API_RATE_LIMIT_BACKEND or "memory").strip().lower()
            if backend == "redis" and settings.REDIS_URL:
                _limiter = RedisRateLimiter(settings.REDIS_URL)
            else:
                _limiter = MemoryRateLimiter()
    return _limiter


def reset_limiter(limiter=None) -> None:
    """测试与热切换用：重建限流器。"""
    global _limiter
    with _limiter_lock:
        _limiter = limiter


def describe() -> dict:
    limiter = get_limiter()
    return {
        "backend": limiter.backend_name,
        "configured_backend": settings.API_RATE_LIMIT_BACKEND,
        "redis_configured": bool(settings.REDIS_URL),
    }
