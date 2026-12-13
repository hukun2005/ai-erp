"""采购订单多次入库累计 2.2：部分到货、全部到货、超额提示与取消回滚。"""
from __future__ import annotations


def _create_po(client, api, quantity: int = 10):
    response = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": quantity, "unit_price": 38.5}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_inbound(client, api, order_id: int, quantity: int, product_id: int = None):
    return client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "purchase_order_id": order_id,
            "items": [
                {
                    "product_id": product_id or api.material_id,
                    "quantity": quantity,
                    "unit_price": 38.5,
                }
            ],
        },
    )


def test_partial_then_full_receipt(api):
    client = api.client
    order = _create_po(client, api, 10)

    first = _create_inbound(client, api, order["id"], 4)
    assert first.status_code == 200, first.text
    confirmed = client.post(f"/api/inbounds/{first.json()['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    receipt = confirmed.json()["purchase_receipt"]
    assert receipt["received_qty"] == 4
    assert receipt["remaining_qty"] == 6
    assert receipt["receipt_status"] == "partial"
    assert receipt["items"][0]["receipt_count"] == 1

    summary = client.get(f"/api/purchase-orders/{order['id']}/receipts").json()
    assert summary["received_amount"] == round(4 * 38.5, 2)
    assert summary["remaining_amount"] == round(6 * 38.5, 2)

    second = _create_inbound(client, api, order["id"], 6)
    done = client.post(f"/api/inbounds/{second.json()['id']}/status", json={"action": "confirm"})
    assert done.status_code == 200, done.text
    assert done.json()["purchase_receipt"]["receipt_status"] == "received"
    assert client.get(f"/api/purchase-orders/{order['id']}").json()["status"] == "received"


def test_over_receipt_is_reported(api):
    client = api.client
    order = _create_po(client, api, 10)
    inbound = _create_inbound(client, api, order["id"], 12)
    assert inbound.status_code == 200, inbound.text
    confirmed = client.post(f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    receipt = confirmed.json()["purchase_receipt"]
    assert receipt["over_qty"] == 2
    assert receipt["remaining_qty"] == 0
    assert receipt["warnings"] and "超额入库 2" in receipt["warnings"][0]


def test_inbound_product_must_belong_to_order(api):
    client = api.client
    order = _create_po(client, api, 10)
    inbound = _create_inbound(client, api, order["id"], 1, product_id=api.product_id)
    assert inbound.status_code == 400
    assert "不在采购订单" in inbound.json()["detail"]


def test_cancel_receipt_rolls_status_back(api):
    client = api.client
    order = _create_po(client, api, 10)
    inbound = _create_inbound(client, api, order["id"], 10)
    confirmed = client.post(f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    assert client.get(f"/api/purchase-orders/{order['id']}").json()["status"] == "received"

    cancelled = client.post(f"/api/inbounds/{inbound.json()['id']}/status", json={"action": "cancel"})
    assert cancelled.status_code == 200, cancelled.text
    summary = client.get(f"/api/purchase-orders/{order['id']}/receipts").json()
    assert summary["received_qty"] == 0
    assert summary["remaining_qty"] == 10
    assert client.get(f"/api/purchase-orders/{order['id']}").json()["status"] == "ordered"
