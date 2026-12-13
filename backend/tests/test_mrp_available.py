"""3.0 MRP 库存口径：可用量、冻结、待入库与可解释采购建议。

所有用例都走真实 API 与业务服务，不直接改库存、预留或 BOM 行。
"""
from __future__ import annotations


def _make_bom(client, product_id: int, material_id: int, qty: float = 2):
    created = client.post(
        "/api/boms",
        json={
            "product_id": product_id,
            "name": "MRP 口径测试 BOM",
            "items": [{"product_id": material_id, "quantity": qty}],
        },
    )
    assert created.status_code == 200, created.text
    bom = created.json()
    assert client.post(f"/api/boms/{bom['id']}/audit", json={"action": "submit"}).status_code == 200
    approved = client.post(f"/api/boms/{bom['id']}/audit", json={"action": "approve"})
    assert approved.status_code == 200, approved.text
    return bom


def _inbound(client, api, quantity, purchase_order_id=None):
    payload = {
        "supplier_id": api.supplier_id,
        "warehouse_id": api.warehouse_id,
        "items": [{"product_id": api.material_id, "quantity": quantity, "unit_price": 38.5}],
    }
    if purchase_order_id:
        payload["purchase_order_id"] = purchase_order_id
    created = client.post("/api/inbounds", json=payload)
    assert created.status_code == 200, created.text
    confirmed = client.post(
        f"/api/inbounds/{created.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _confirm_sales(client, api, product_id: int, quantity: int):
    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": 100}],
        },
    )
    assert order.status_code == 200, order.text
    confirmed = client.post(
        f"/api/sales-orders/{order.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _balance_id(client, product_id: int) -> int:
    detail = client.get(f"/api/inventory/stock/{product_id}").json()
    return detail["distribution"][0]["balance_id"]


def _freeze(client, balance_id: int, quantity: int):
    response = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": quantity, "reason": "测试冻结"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_product_mrp_uses_available_after_freeze(api):
    client = api.client
    _make_bom(client, api.product_id, api.material_id, 2)
    _inbound(client, api, 4)

    # 4 件原料、无冻结：2 台成品需 4 件，刚好齐套
    covered = client.get(
        "/api/production-center/mrp", params={"product_id": api.product_id, "quantity": 2}
    ).json()
    item = covered["readiness"]["items"][0]
    assert item["stock_on_hand"] == 4
    assert item["available_qty"] == 4
    assert item["shortage"] == 0

    # 冻结 1 件后可用 3，缺口 1（旧口径只看实际库存会误判齐套）
    _freeze(client, _balance_id(client, api.material_id), 1)
    short = client.get(
        "/api/production-center/mrp", params={"product_id": api.product_id, "quantity": 2}
    ).json()
    item = short["readiness"]["items"][0]
    assert item["stock_on_hand"] == 4
    assert item["available_qty"] == 3
    assert item["shortage"] == 1


def test_work_order_readiness_explain_and_purchase_suggestion(api):
    client = api.client
    _make_bom(client, api.product_id, api.material_id, 2)
    _inbound(client, api, 4)
    _freeze(client, _balance_id(client, api.material_id), 2)

    order = client.post(
        "/api/production-center/orders",
        json={
            "product_id": api.product_id,
            "quantity": 2,
            "warehouse_id": api.warehouse_id,
        },
    )
    assert order.status_code == 200, order.text
    order_id = order.json()["id"]
    released = client.post(f"/api/production-center/orders/{order_id}/release")
    assert released.status_code == 200, released.text

    readiness = client.get(f"/api/production-center/orders/{order_id}/readiness").json()
    row = readiness["items"][0]
    assert row["required_qty"] == 4
    assert row["actual_qty"] == 4
    assert row["frozen_qty"] == 2
    assert row["available_qty"] == 2
    assert row["shortage"] == 2
    assert row["demand_source"] == f"生产工单 {readiness['order_no']}"
    assert "可用" in row["explain"]

    suggestions = client.get("/api/production-center/purchase-suggestions").json()["items"]
    target = next(item for item in suggestions if item["product_id"] == api.material_id)
    assert target["shortage"] == 2
    assert target["actual_qty"] == 4
    assert target["frozen_qty"] == 2
    assert target["available_qty"] == 2
    assert "未抵扣净需求" in target["explain"]
    # 没有已确认到货记录时必须如实标注数据不足，不虚构提前期
    assert target["lead_days"] is None
    assert "数据不足" in target["lead_time"]


def test_pending_in_is_reference_not_available(api):
    client = api.client
    _make_bom(client, api.product_id, api.material_id, 2)
    purchase = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 10, "unit_price": 38.5}],
        },
    )
    assert purchase.status_code == 200, purchase.text
    _inbound(client, api, 2, purchase_order_id=purchase.json()["id"])

    order = client.post(
        "/api/production-center/orders",
        json={"product_id": api.product_id, "quantity": 5, "warehouse_id": api.warehouse_id},
    )
    assert order.status_code == 200, order.text
    released = client.post(f"/api/production-center/orders/{order.json()['id']}/release")
    assert released.status_code == 200, released.text

    readiness = client.get(
        f"/api/production-center/orders/{order.json()['id']}/readiness"
    ).json()
    row = readiness["items"][0]
    assert row["actual_qty"] == 2
    assert row["available_qty"] == 2
    # 待入库 8 件只作为参考，不抵扣当前缺口
    assert row["pending_in_qty"] == 8
    assert row["shortage"] == 8

    suggestions = client.get("/api/production-center/purchase-suggestions").json()["items"]
    target = next(item for item in suggestions if item["product_id"] == api.material_id)
    assert target["pending_in_qty"] == 8
    # 采购待入库与调拨在途是两个口径，本用例没有调拨
    assert target["in_transit_qty"] == 0
    # 有真实到货记录后，提前期来自下单到确认入库的实际天数
    assert target["lead_days"] is not None
    assert "历史实际平均" in target["lead_time"]


def test_unified_plan_from_sales_orders(api):
    client = api.client
    _make_bom(client, api.product_id, api.material_id, 2)
    _inbound(client, api, 4)
    # 成品库存 5，确认 5 台后可用为 0，需生产 5 台 → 原料需求 10
    sales = _confirm_sales(client, api, api.product_id, 5)

    plan = client.get(
        "/api/production-center/mrp/plan",
        params={"sales_order_ids": str(sales["id"]), "include_safety_stock": "false"},
    ).json()
    assert plan["summary"]["demand_count"] == 1
    material = next(item for item in plan["items"] if item["product_id"] == api.material_id)
    assert material["required_qty"] == 10
    assert material["actual_qty"] == 4
    assert material["available_qty"] == 4
    assert material["net_required"] == 6
    assert material["suggested_purchase_qty"] == 6
    assert any(src["type"] == "bom_explosion" for src in material["sources"])
    assert "净需求" in material["explain"]


def test_plan_nets_finished_goods_stock(api):
    client = api.client
    _make_bom(client, api.product_id, api.material_id, 2)
    _inbound(client, api, 4)
    # 成品实际 5，确认 3 台后被预留，可用 2 → 只需再生产 1 台 → 原料需求 2，无缺口
    sales = _confirm_sales(client, api, api.product_id, 3)

    plan = client.get(
        "/api/production-center/mrp/plan",
        params={"sales_order_ids": str(sales["id"]), "include_safety_stock": "false"},
    ).json()
    material = next(item for item in plan["items"] if item["product_id"] == api.material_id)
    assert material["required_qty"] == 2
    assert material["net_required"] == 0
    assert material["status"] == "covered"


def test_plan_includes_safety_stock_gap(api):
    client = api.client
    # 商品安全库存 2，实际库存 5，无冻结：可用 5 > 2，不产生安全库存需求
    plan = client.get(
        "/api/production-center/mrp/plan", params={"include_safety_stock": "true"}
    ).json()
    assert not [item for item in plan["items"] if item["product_id"] == api.product_id]

    # 成品全部冻结后可用为 0，应出现安全库存缺口需求
    _freeze(client, _balance_id(client, api.product_id), 5)
    plan = client.get(
        "/api/production-center/mrp/plan", params={"include_safety_stock": "true"}
    ).json()
    product_rows = [item for item in plan["items"] if item["product_id"] == api.product_id]
    assert product_rows, plan
    assert product_rows[0]["sources"][0]["type"] == "safety_stock"
    assert product_rows[0]["available_qty"] == 0
    assert product_rows[0]["net_required"] == 2
