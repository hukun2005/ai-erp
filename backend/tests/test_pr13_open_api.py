"""PR-13：开放 API（API Key 鉴权、scope、限流、停用与轮换）。"""
from __future__ import annotations


def _create_client(api, name, scopes, rate=60, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return api.client.post(
        "/api/open/clients",
        json={"name": name, "scopes": scopes, "rate_limit_per_min": rate},
        headers=headers,
    )


def test_open_api_stock_requires_valid_key(api):
    created = _create_client(api, "ERP 集成-库存", ["stock:read"])
    assert created.status_code == 200, created.text
    key = created.json()["api_key"]
    assert key.startswith("erp_")

    missing = api.client.get("/api/open/v1/stock")
    assert missing.status_code == 401

    invalid = api.client.get("/api/open/v1/stock", headers={"X-API-Key": "erp_not-exists"})
    assert invalid.status_code == 401

    ok = api.client.get("/api/open/v1/stock", headers={"X-API-Key": key})
    assert ok.status_code == 200
    body = ok.json()
    assert body["count"] >= 1
    assert any(item["sku"] == "SKU-1001" for item in body["items"])
    # 只读接口不暴露成本价等内部字段
    assert "cost_price" not in body["items"][0]


def test_open_api_scope_is_enforced(api):
    created = _create_client(api, "ERP 集成-仅库存", ["stock:read"])
    key = created.json()["api_key"]

    denied = api.client.get("/api/open/v1/orders/sales", headers={"X-API-Key": key})
    assert denied.status_code == 403

    orders = _create_client(api, "ERP 集成-订单", ["orders:read"])
    order_key = orders.json()["api_key"]
    ok = api.client.get("/api/open/v1/orders/purchase", headers={"X-API-Key": order_key})
    assert ok.status_code == 200


def test_open_api_client_can_be_disabled_and_rotated(api):
    created = _create_client(api, "ERP 集成-停用", ["stock:read"])
    body = created.json()
    client_id, key = body["client"]["id"], body["api_key"]

    off = api.client.patch(f"/api/open/clients/{client_id}", json={"is_active": False})
    assert off.status_code == 200 and off.json()["is_active"] is False
    assert api.client.get("/api/open/v1/stock", headers={"X-API-Key": key}).status_code == 401

    api.client.patch(f"/api/open/clients/{client_id}", json={"is_active": True})
    rotated = api.client.post(f"/api/open/clients/{client_id}/rotate")
    assert rotated.status_code == 200
    new_key = rotated.json()["api_key"]
    assert new_key != key
    assert api.client.get("/api/open/v1/stock", headers={"X-API-Key": key}).status_code == 401
    assert api.client.get("/api/open/v1/stock", headers={"X-API-Key": new_key}).status_code == 200


def test_open_api_rate_limit(api):
    created = _create_client(api, "ERP 集成-限流", ["stock:read"], rate=1)
    key = created.json()["api_key"]

    first = api.client.get("/api/open/v1/stock", headers={"X-API-Key": key})
    assert first.status_code == 200
    second = api.client.get("/api/open/v1/stock", headers={"X-API-Key": key})
    assert second.status_code == 429


def test_open_api_management_requires_permission(api):
    denied = _create_client(api, "销售越权", ["stock:read"], token=api.sales_token)
    assert denied.status_code == 403

    listed = api.client.get(
        "/api/open/clients", headers={"Authorization": f"Bearer {api.sales_token}"}
    )
    assert listed.status_code == 403
