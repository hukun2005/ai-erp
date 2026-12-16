"""企业级并发连接池配置回归。"""
from __future__ import annotations

from app.config import settings
from app.database import engine


def test_database_pool_can_cover_100_concurrent_requests():
    if settings.DATABASE_URL.startswith("sqlite"):
        assert settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW >= 100
    assert engine.pool.size() == settings.DB_POOL_SIZE
    assert engine.pool._max_overflow == settings.DB_MAX_OVERFLOW
    assert engine.pool._timeout == settings.DB_POOL_TIMEOUT
