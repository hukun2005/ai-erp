"""库存实时口径 2.2：实际/预留/冻结/可用/待入/待出/在途与冻结拦截。"""
from __future__ import annotations


def _stock_row(client, keyword: str):
    data = client.get("/api/inventory/stock", params={"keyword": keyword, "page_size": 50}).json()
    rows = [row for row in data["items"] if row["sku"] == keyword]
    assert rows, f"未找到库存行 {keyword}"
    return rows[0]


def test_freeze_reduces_available_and_blocks_outbound(api):
    client = api.client
    detail = client.get(f"/api/inventory/stock/{api.product_id}").json()
    balance_id = detail["distribution"][0]["balance_id"]

    frozen = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 3, "reason": "质检待判定"},
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["frozen_qty"] == 3
    assert frozen.json()["available_qty"] == 2

    row = _stock_row(client, "SKU-1001")
    assert row["stock_qty"] == 5
    assert row["frozen_qty"] == 3
    assert row["available_qty"] == 2

    # 冻结部分不能出库：出 3 应被拒绝
    blocked = client.post(
        "/api/inventory/adjust",
        json={"product_id": api.product_id, "change_type": "out", "quantity": 3, "reason": "测试"},
    )
    assert blocked.status_code == 400
    # 跨库位扣减按「可用量」判断，冻结的 3 不参与出库
    assert "可用库存 2" in blocked.json()["detail"]

    ok = client.post(
        "/api/inventory/adjust",
        json={"product_id": api.product_id, "change_type": "out", "quantity": 2, "reason": "测试"},
    )
    assert ok.status_code == 200, ok.text

    over = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 99, "reason": "超限"},
    )
    assert over.status_code == 400

    release = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 0, "reason": "质检通过解冻"},
    )
    assert release.status_code == 200
    assert release.json()["available_qty"] == release.json()["quantity"]


def test_pending_in_and_reserved_out(api):
    client = api.client
    purchase = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 10, "unit_price": 38.5}],
        },
    )
    assert purchase.status_code == 200, purchase.text

    material = _stock_row(client, "RM-2001")
    assert material["pending_in_qty"] == 10

    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": 2, "unit_price": 150}],
        },
    )
    assert order.status_code == 200, order.text
    confirmed = client.post(
        f"/api/sales-orders/{order.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text

    row = _stock_row(client, "SKU-1001")
    assert row["reserved_qty"] == 2
    assert row["pending_out_qty"] == 2
    assert row["available_qty"] == row["stock_qty"] - 2 - row["frozen_qty"]

    snapshot = client.get(f"/api/inventory/realtime/{api.product_id}").json()
    assert snapshot["summary"]["reserved_qty"] == 2
    assert snapshot["summary"]["pending_out_qty"] == 2
    assert snapshot["summary"]["available_qty"] == snapshot["summary"]["actual_qty"] - 2


def test_last_move_and_realtime_detail(api):
    client = api.client
    inbound = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "items": [{"product_id": api.material_id, "quantity": 5, "unit_price": 38.5}],
        },
    )
    assert inbound.status_code == 200, inbound.text
    confirmed = client.post(f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text

    material = _stock_row(client, "RM-2001")
    assert material["last_in_at"] is not None
    assert material["last_out_at"] is None

    snapshot = client.get(f"/api/inventory/realtime/{api.material_id}").json()
    assert snapshot["summary"]["actual_qty"] == 5
    assert snapshot["summary"]["last_in_at"] is not None
    assert snapshot["balances"][0]["available_qty"] == 5
    assert snapshot["logs"][0]["change_type"] == "in"
