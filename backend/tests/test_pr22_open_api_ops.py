"""PR-22 开放 API 运维收尾：可插拔限流、Webhook 异步队列、运行时状态接口。"""
from __future__ import annotations

import time

from app.config import settings
from app.models import WebhookDelivery
from app.services import rate_limit, webhook_queue, webhooks


def _create_endpoint(api) -> int:
    created = api.client.post(
        "/api/open/webhooks",
        json={
            "name": "PR-22 订阅",
            "url": "https://example.test/hook",
            "secret": "pr22-secret",
            "events": ["*"],
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def test_rate_limiter_is_pluggable_and_degrades_to_memory(api, monkeypatch):
    monkeypatch.setattr(settings, "API_RATE_LIMIT_BACKEND", "redis")
    monkeypatch.setattr(settings, "REDIS_URL", "")
    rate_limit.reset_limiter()
    assert rate_limit.get_limiter().backend_name == "memory"
    assert rate_limit.describe()["configured_backend"] == "redis"

    # Redis 不可用时自动降级，限流仍然生效（不会因为 Redis 故障放行全部请求）
    limiter = rate_limit.RedisRateLimiter("redis://127.0.0.1:1/0")
    limiter.hit("pr22-key", 1)
    try:
        limiter.hit("pr22-key", 1)
    except Exception as error:  # noqa: BLE001
        assert getattr(error, "status_code", None) == 429
    else:  # pragma: no cover
        raise AssertionError("Redis 降级后限流应仍然生效")

    rate_limit.reset_limiter()
    monkeypatch.setattr(settings, "API_RATE_LIMIT_BACKEND", "memory")
    assert rate_limit.get_limiter().backend_name == "memory"


def test_webhook_async_queue_delivers_without_blocking(api, monkeypatch):
    endpoint_id = _create_endpoint(api)
    monkeypatch.setattr(settings, "WEBHOOK_DELIVERY_MODE", "async")
    monkeypatch.setattr(webhook_queue, "SESSION_FACTORY", api.session)
    webhook_queue._stats.update({"enqueued": 0, "delivered": 0, "failed": 0, "dropped": 0})

    calls = []

    def fake_post(url, content=None, headers=None, timeout=None):
        calls.append({"url": url, "content": content})

        class Response:
            status_code = 200
            text = "ok"

        return Response()

    monkeypatch.setattr(webhooks.httpx, "post", fake_post)

    db = api.session()
    try:
        result = webhooks.emit(
            db,
            "sales_order.created",
            {"id": 9001, "order_no": "SO-PR22"},
            dedupe_key="pr22-async-1",
        )
        assert result["mode"] == "async"
        assert result["queued"] == 1
        assert result["enqueued"] == 1

        deadline = time.time() + 5
        status = ""
        while time.time() < deadline:
            check = api.session()
            row = check.query(WebhookDelivery).filter_by(dedupe_key="pr22-async-1").first()
            status = row.status if row else ""
            check.close()
            if status == "success":
                break
            time.sleep(0.1)
        assert status == "success", status
        assert calls and calls[0]["url"] == "https://example.test/hook"
        assert webhook_queue.stats()["delivered"] >= 1
    finally:
        db.close()
        webhook_queue.stop()


def test_runtime_status_reports_limiter_and_queue(api):
    response = api.client.get("/api/open/runtime")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rate_limit"]["backend"] in ("memory", "redis")
    assert "queue_size" in body["webhook_queue"]
    assert body["webhook_queue"]["mode"] in ("sync", "async")

    denied = api.client.get(
        "/api/open/runtime", headers={"Authorization": f"Bearer {api.sales_token}"}
    )
    assert denied.status_code == 403
