"""生产旧接口与生产协同中心的共享读取契约。

旧接口仍是兼容入口，但必须与新中心读写同一批 ProductionOrder 数据；本测试防止
两套接口重新分叉成各自的数据源。旧接口同时必须返回弃用提示，便于调用方迁移。
"""
from __future__ import annotations

from app.models import ProductionOrder


def _active_bom(client, api) -> int:
    created = client.post(
        "/api/boms",
        json={
            "product_id": api.product_id,
            "name": "生产兼容读取契约 BOM",
            "items": [{"product_id": api.material_id, "quantity": 1}],
        },
    )
    assert created.status_code == 200, created.text
    bom_id = created.json()["id"]
    assert client.post(f"/api/boms/{bom_id}/audit", json={"action": "submit"}).status_code == 200
    approved = client.post(f"/api/boms/{bom_id}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return bom_id


def test_old_and_new_order_apis_read_the_same_order(api):
    client = api.client
    bom_id = _active_bom(client, api)

    old = client.post(
        "/api/production-orders",
        json={
            "product_id": api.product_id,
            "quantity": 2,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert old.status_code == 200, old.text
    old_order = old.json()

    new_order = client.post(
        "/api/production-center/orders",
        json={
            "product_id": api.product_id,
            "bom_id": bom_id,
            "quantity": 3,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert new_order.status_code == 200, new_order.text
    new_order = new_order.json()

    # 旧订单可被新中心读取；新订单也能被旧接口读取。
    old_detail = client.get(f"/api/production-orders/{old_order['id']}")
    assert old_detail.status_code == 200, old_detail.text
    assert old_detail.json()["order_no"] == old_order["order_no"]

    new_reads_old = client.get(f"/api/production-center/orders/{old_order['id']}")
    assert new_reads_old.status_code == 200, new_reads_old.text
    assert new_reads_old.json()["order_no"] == old_order["order_no"]
    assert new_reads_old.json()["product_id"] == api.product_id

    old_reads_new = client.get(f"/api/production-orders/{new_order['id']}")
    assert old_reads_new.status_code == 200, old_reads_new.text
    assert old_reads_new.json()["order_no"] == new_order["order_no"]
    assert old_reads_new.json()["quantity"] == 3

    # 两个列表都能命中同一工单，排序/过滤不影响跨入口存在性。
    old_list = client.get(
        "/api/production-orders",
        params={"keyword": new_order["order_no"], "page_size": 10},
    )
    assert old_list.status_code == 200, old_list.text
    assert any(item["id"] == new_order["id"] for item in old_list.json()["items"])

    new_list = client.get(
        "/api/production-center/orders",
        params={"keyword": old_order["order_no"], "page_size": 10},
    )
    assert new_list.status_code == 200, new_list.text
    assert any(item["id"] == old_order["id"] for item in new_list.json()["items"])

    db = api.session()
    try:
        ids = {
            row.id
            for row in db.query(ProductionOrder).filter(
                ProductionOrder.id.in_([old_order["id"], new_order["id"]])
            )
        }
        assert ids == {old_order["id"], new_order["id"]}
    finally:
        db.close()


def test_legacy_production_api_declares_compatibility_and_new_location(api):
    response = api.client.get("/api/production-orders")
    assert response.status_code == 200, response.text
    assert "production-orders" in response.headers["X-AI-ERP-Deprecated"]
    assert "/api/production-center/orders" in response.headers["X-AI-ERP-Deprecated"]
