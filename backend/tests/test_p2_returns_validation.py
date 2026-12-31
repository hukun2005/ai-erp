"""P2 专项：退货原单关联与数量校验（服务端最终校验，不依赖前端列表范围）。"""
from __future__ import annotations


def _sales_order(client, api, quantity: int = 3) -> dict:
    response = client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": quantity, "unit_price": 150}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _ship_sales_order(client, order_id: int) -> dict:
    confirmed = client.post(f"/api/sales-orders/{order_id}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    outbound = client.post("/api/outbounds", json={"sales_order_id": order_id})
    assert outbound.status_code == 200, outbound.text
    shipped = client.post(f"/api/outbounds/{outbound.json()['id']}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text
    return shipped.json()


def test_sales_return_preset_endpoint_and_quantity_guard(api):
    client = api.client
    order = _sales_order(client, api, quantity=3)
    draft = client.get(f"/api/returns/sales/order/{order['id']}/items")
    assert draft.status_code == 200, draft.text
    assert draft.json()["returnable"] is False
    assert "已确认" in draft.json()["blocked_reason"]

    _ship_sales_order(client, order["id"])
    available = client.get(f"/api/returns/sales/order/{order['id']}/items")
    assert available.status_code == 200, available.text
    payload = available.json()
    assert payload["returnable"] is True
    assert payload["blocked_reason"] == ""
    assert payload["items"][0]["remaining_qty"] == 3

    too_many = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [{"product_id": api.product_id, "quantity": 4, "unit_price": 150}],
        },
    )
    assert too_many.status_code == 400
    assert "可退数量为 3" in too_many.json()["detail"]

    # 同一商品拆成多行也不得绕过剩余可退数量校验
    split_lines = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [
                {"product_id": api.product_id, "quantity": 2, "unit_price": 150},
                {"product_id": api.product_id, "quantity": 2, "unit_price": 150},
            ],
        },
    )
    assert split_lines.status_code == 400

    first = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [{"product_id": api.product_id, "quantity": 2, "unit_price": 150}],
        },
    )
    assert first.status_code == 200, first.text
    ret_id = first.json()["id"]
    confirmed = client.post(f"/api/returns/sales/{ret_id}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text

    remaining = client.get(f"/api/returns/sales/order/{order['id']}/items").json()
    assert remaining["items"][0]["remaining_qty"] == 1
    over_again = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [{"product_id": api.product_id, "quantity": 2, "unit_price": 150}],
        },
    )
    assert over_again.status_code == 400

    second = client.post(
        "/api/returns/sales",
        json={
            "order_id": order["id"],
            "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 150}],
        },
    )
    assert second.status_code == 200, second.text
    assert (
        client.post(f"/api/returns/sales/{second.json()['id']}/status", json={"action": "confirm"}).status_code
        == 200
    )
    none_left = client.get(f"/api/returns/sales/order/{order['id']}/items").json()
    assert none_left["returnable"] is False
    assert "没有可退数量" in none_left["blocked_reason"]


def test_purchase_return_preset_endpoint_and_quantity_guard(api):
    client = api.client
    po = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 5, "unit_price": 38.5}],
        },
    )
    assert po.status_code == 200, po.text
    order_id = po.json()["id"]
    for action in ("submit", "approve"):
        step = client.post(f"/api/purchase-orders/{order_id}/status", json={"action": action})
        assert step.status_code == 200, step.text
    inbound = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "purchase_order_id": order_id,
            "items": [{"product_id": api.material_id, "quantity": 5, "unit_price": 38.5}],
        },
    )
    assert inbound.status_code == 200, inbound.text
    confirmed = client.post(
        f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text

    available = client.get(f"/api/returns/purchase/order/{order_id}/items")
    assert available.status_code == 200, available.text
    payload = available.json()
    assert payload["returnable"] is True
    assert payload["items"][0]["remaining_qty"] == 5

    too_many = client.post(
        "/api/returns/purchase",
        json={
            "order_id": order_id,
            "items": [{"product_id": api.material_id, "quantity": 6, "unit_price": 38.5}],
        },
    )
    assert too_many.status_code == 400
    assert "可退数量为 5" in too_many.json()["detail"]

    created = client.post(
        "/api/returns/purchase",
        json={
            "order_id": order_id,
            "items": [{"product_id": api.material_id, "quantity": 3, "unit_price": 38.5}],
        },
    )
    assert created.status_code == 200, created.text
    confirm_ret = client.post(
        f"/api/returns/purchase/{created.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirm_ret.status_code == 200, confirm_ret.text
    remaining = client.get(f"/api/returns/purchase/order/{order_id}/items").json()
    assert remaining["items"][0]["remaining_qty"] == 2
    over_again = client.post(
        "/api/returns/purchase",
        json={
            "order_id": order_id,
            "items": [{"product_id": api.material_id, "quantity": 3, "unit_price": 38.5}],
        },
    )
    assert over_again.status_code == 400
