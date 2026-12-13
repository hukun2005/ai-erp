"""阶段二：统一单据关联与业务追溯。

覆盖：出库自动关联、采购入库自动关联、追溯链、执行汇总、重复关联拦截与撤销留痕。
"""
from __future__ import annotations


def _sales_order(client, customer_id: int, product_id: int, quantity: int = 3):
    response = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": 150}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _confirm_order(client, order_id: int):
    response = client.post(f"/api/sales-orders/{order_id}/status", json={"action": "confirm"})
    assert response.status_code == 200, response.text
    return response.json()


def _manual_link(client, **overrides):
    payload = {
        "source_type": "sales_order",
        "source_id": 1,
        "source_no": "SO-TEST-1",
        "target_type": "invoice",
        "target_id": 1,
        "target_no": "INV-TEST-1",
        "relation_type": "invoice",
        "quantity": 1,
        "amount": 100,
    }
    payload.update(overrides)
    return client.post("/api/doc-links", json=payload)


def test_sales_shipment_creates_link_and_trace(api):
    client = api.client
    order = _sales_order(client, api.customer_id, api.product_id, quantity=3)
    _confirm_order(client, order["id"])

    outbound = client.post("/api/outbounds", json={"sales_order_id": order["id"]})
    assert outbound.status_code == 200, outbound.text
    outbound_data = outbound.json()
    shipped = client.post(f"/api/outbounds/{outbound_data['id']}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text

    detail = client.get(f"/api/doc-links/document/sales_order/{order['id']}").json()
    assert detail["document"]["doc_no"] == order["order_no"]
    assert len(detail["downstream"]) == 1
    link = detail["downstream"][0]
    assert link["relation_type"] == "shipment"
    assert link["status"] == "active"
    assert link["counterpart"]["doc_no"] == outbound_data["outbound_no"]
    assert link["quantity"] == 3
    # 执行汇总：已发 3 件，金额 450
    progress = detail["progress"][0]
    assert progress["quantity"] == 3
    assert progress["amount"] == 450

    # 出库单侧看到上游销售订单
    upstream = client.get(f"/api/doc-links/document/outbound/{outbound_data['id']}").json()
    assert upstream["upstream"][0]["counterpart"]["doc_no"] == order["order_no"]

    # 完整追溯链：两个节点一条边
    trace = client.get(
        "/api/doc-links/trace", params={"doc_type": "sales_order", "doc_id": order["id"]}
    ).json()
    assert {(node["doc_type"], node["doc_id"]) for node in trace["nodes"]} == {
        ("sales_order", order["id"]),
        ("outbound", outbound_data["id"]),
    }
    assert len(trace["edges"]) == 1

    # 时间线包含关联与审批留痕
    timeline = client.get(f"/api/doc-links/timeline/sales_order/{order['id']}").json()
    assert any(item["type"] == "link" for item in timeline["items"])


def test_purchase_receipt_auto_link_and_cancel_reverses(api):
    client = api.client
    order = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 10, "unit_price": 20}],
        },
    )
    assert order.status_code == 200, order.text
    po = order.json()

    inbound = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "purchase_order_id": po["id"],
            "items": [{"product_id": api.material_id, "quantity": 4, "unit_price": 20}],
        },
    )
    assert inbound.status_code == 200, inbound.text
    inbound_data = inbound.json()
    confirmed = client.post(
        f"/api/inbounds/{inbound_data['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text

    detail = client.get(f"/api/doc-links/document/purchase_order/{po['id']}").json()
    assert len(detail["downstream"]) == 1
    assert detail["downstream"][0]["relation_type"] == "receipt"
    assert detail["downstream"][0]["quantity"] == 4

    cancelled = client.post(
        f"/api/inbounds/{inbound_data['id']}/status", json={"action": "cancel", "remark": "录错"}
    )
    assert cancelled.status_code == 200, cancelled.text
    after = client.get(f"/api/doc-links/document/purchase_order/{po['id']}").json()
    link = after["downstream"][0]
    assert link["status"] == "reversed"
    assert link["reverse_reason"]


def test_manual_link_idempotent_conflict_and_reverse(api):
    client = api.client
    first = _manual_link(client)
    assert first.status_code == 200, first.text
    link_id = first.json()["id"]

    # 同一关系重复建立：幂等返回同一条，不产生重复记录
    again = _manual_link(client)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == link_id

    # 数量被改动：拒绝静默覆盖历史
    conflict = _manual_link(client, quantity=2)
    assert conflict.status_code == 400
    assert "数量" in conflict.json()["detail"]

    # 撤销必须填写原因
    missing_reason = client.post(f"/api/doc-links/{link_id}/reverse", json={"reason": ""})
    assert missing_reason.status_code == 422

    reversed_link = client.post(
        f"/api/doc-links/{link_id}/reverse", json={"reason": "开票错误，重新开票"}
    )
    assert reversed_link.status_code == 200, reversed_link.text
    assert reversed_link.json()["status"] == "reversed"

    # 已撤销的关系不能重复启用，必须新建反向关联
    blocked = _manual_link(client)
    assert blocked.status_code == 400
    assert "已撤销" in blocked.json()["detail"]


def test_link_search_and_permission(api):
    client = api.client
    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 150}],
        },
    ).json()
    found = client.get("/api/doc-links/search", params={"keyword": order["order_no"]}).json()
    assert [item["doc_no"] for item in found["items"]] == [order["order_no"]]

    # 销售员可读追溯但不能手工建立关联
    readable = client.get(
        "/api/doc-links/document/sales_order/{}".format(order["id"]),
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert readable.status_code == 200
    denied = client.post(
        "/api/doc-links",
        json={
            "source_type": "sales_order",
            "source_id": order["id"],
            "target_type": "invoice",
            "target_id": 9,
            "relation_type": "invoice",
        },
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403
