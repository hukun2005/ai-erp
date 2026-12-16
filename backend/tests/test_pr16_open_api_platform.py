"""PR-16 开放 API 平台：写接口幂等、有效期/IP 白名单、Webhook 签名与重试。"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import SalesOrder, WebhookDelivery, WebhookEndpoint
from app.services import webhooks


def _create_client(api, scopes=None, **extra):
    resp = api.client.post(
        "/api/open/clients",
        json={
            "name": extra.pop("name", "测试客户端"),
            "scopes": scopes or ["stock:read", "orders:read", "orders:write"],
            **extra,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["client"], body["api_key"]


def _sales_payload(api, quantity=2):
    return {
        "customer_id": api.customer_id,
        "items": [{"sku": "SKU-1001", "quantity": quantity}],
    }


def test_write_api_creates_draft_and_is_idempotent(api):
    _client, api_key = _create_client(api, name="写入客户端")
    headers = {"X-API-Key": api_key, "Idempotency-Key": "pr16-1"}

    first = api.client.post("/api/open/v1/orders/sales", json=_sales_payload(api), headers=headers)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "draft", "开放 API 只能建草稿"
    assert body["total_amount"] == 300.0

    again = api.client.post("/api/open/v1/orders/sales", json=_sales_payload(api), headers=headers)
    assert again.status_code == 200
    assert again.json()["order_no"] == body["order_no"], "幂等键重复提交应返回首次结果"

    db = api.session()
    try:
        count = len(db.scalars(select(SalesOrder).where(SalesOrder.order_no == body["order_no"])).all())
        assert count == 1
        order = db.scalar(select(SalesOrder).where(SalesOrder.order_no == body["order_no"]))
        assert order.created_by.startswith("api:")
    finally:
        db.close()


def test_write_api_requires_write_scope(api):
    _client, api_key = _create_client(api, scopes=["stock:read"], name="只读客户端")
    resp = api.client.post(
        "/api/open/v1/orders/sales", json=_sales_payload(api), headers={"X-API-Key": api_key}
    )
    assert resp.status_code == 403, resp.text


def test_client_expiry_and_ip_allowlist(api):
    client, api_key = _create_client(
        api, name="受限客户端", expires_at=(datetime.now() - timedelta(minutes=1)).isoformat()
    )
    expired = api.client.get("/api/open/v1/stock", headers={"X-API-Key": api_key})
    assert expired.status_code == 401
    assert "过期" in expired.json()["detail"]

    fresh, fresh_key = _create_client(api, name="白名单客户端")
    patched = api.client.patch(
        f"/api/open/clients/{fresh['id']}", json={"ip_allowlist": ["10.9.9.9"]}
    )
    assert patched.status_code == 200
    assert patched.json()["ip_allowlist"] == ["10.9.9.9"]
    blocked = api.client.get("/api/open/v1/stock", headers={"X-API-Key": fresh_key})
    assert blocked.status_code == 403
    assert "白名单" in blocked.json()["detail"]

    # 调用统计：被拒绝的请求计入 error_count
    listed = api.client.get("/api/open/clients").json()["items"]
    row = next(item for item in listed if item["id"] == fresh["id"])
    assert row["error_count"] >= 1


def test_webhook_signature_and_success(api, monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200
        text = "ok"

    def fake_post(url, content=None, headers=None, timeout=None):
        calls.append({"url": url, "headers": headers or {}, "content": content})
        return FakeResponse()

    monkeypatch.setattr(webhooks.httpx, "post", fake_post)

    resp = api.client.post(
        "/api/open/webhooks",
        json={"name": "订单回调", "url": "https://example.test/hook", "events": ["sales_order.created"], "secret": "s3cret-key"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["has_secret"] is True

    _client, api_key = _create_client(api, name="回调客户端")
    created = api.client.post(
        "/api/open/v1/orders/sales",
        json=_sales_payload(api),
        headers={"X-API-Key": api_key, "Idempotency-Key": "pr16-hook"},
    )
    assert created.status_code == 200
    assert calls, "创建订单后应触发 webhook"
    headers = calls[0]["headers"]
    assert headers["X-ERP-Event"] == "sales_order.created"
    expected = webhooks.signature("s3cret-key", calls[0]["content"])
    assert headers["X-ERP-Signature"] == expected

    deliveries = api.client.get("/api/open/webhooks/deliveries").json()["items"]
    assert deliveries[0]["status"] == "success"


def test_webhook_retry_then_dead_letter(api, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("网络不可达")

    monkeypatch.setattr(webhooks.httpx, "post", boom)
    api.client.post(
        "/api/open/webhooks",
        json={"name": "失败回调", "url": "https://example.test/dead", "events": ["sales_order.created"], "secret": "s3cret-key"},
    )
    _client, api_key = _create_client(api, name="失败客户端")
    api.client.post(
        "/api/open/v1/orders/sales",
        json=_sales_payload(api),
        headers={"X-API-Key": api_key, "Idempotency-Key": "pr16-dead"},
    )

    db = api.session()
    try:
        delivery = db.scalars(select(WebhookDelivery).order_by(WebhookDelivery.id.desc())).first()
        assert delivery.status == "retrying"
        assert delivery.attempts == 1
        assert "RuntimeError" in delivery.last_error
        delivery_id = delivery.id
    finally:
        db.close()

    # 手动把重试时间提前，模拟调度器多轮推进，直到进入死信
    for _ in range(webhooks.MAX_ATTEMPTS + 1):
        db = api.session()
        try:
            delivery = db.get(WebhookDelivery, delivery_id)
            if delivery.status == "dead":
                break
            delivery.next_retry_at = datetime.now() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()
        webhooks.deliver_pending(api.session(), limit=10)

    db = api.session()
    try:
        delivery = db.get(WebhookDelivery, delivery_id)
        assert delivery.status == "dead"
        assert delivery.attempts >= webhooks.MAX_ATTEMPTS
        endpoint = db.get(WebhookEndpoint, delivery.endpoint_id)
        assert endpoint.failure_count >= 1
    finally:
        db.close()


def test_webhook_management_requires_permission(api):
    resp = api.client.get(
        "/api/open/webhooks", headers={"Authorization": f"Bearer {api.sales_token}"}
    )
    assert resp.status_code == 403
