"""PR-03 销售闭环：应收按已出库金额确认，未出库订单保持原有确认即应收口径。"""
from __future__ import annotations


def _customer(client, name: str = "销售收入客户", credit_limit: float = 0) -> int:
    response = client.post(
        "/api/customers", json={"name": name, "level": "B", "credit_limit": credit_limit}
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _confirmed_order(client, api, customer_id: int, quantity: int = 4, price: float = 100) -> dict:
    created = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [{"product_id": api.product_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert created.status_code == 200, created.text
    order = created.json()
    confirmed = client.post(
        f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text
    return client.get(f"/api/sales-orders/{order['id']}").json()


def _ship(client, api, order: dict, quantity: int) -> dict:
    item = order["items"][0]
    created = client.post(
        "/api/outbounds",
        json={
            "sales_order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "items": [{"order_item_id": item["id"], "quantity": quantity}],
        },
    )
    assert created.status_code == 200, created.text
    outbound = created.json()
    shipped = client.post(f"/api/outbounds/{outbound['id']}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text
    return shipped.json()


def _receivable_row(client, customer_id: int) -> dict:
    payload = client.get("/api/receivables").json()
    rows = [row for row in payload["items"] if row["customer_id"] == customer_id]
    assert rows, payload
    return rows[0]


def test_receivable_uses_shipped_amount_after_partial_shipment(api):
    """订单 4×100=400，先出库 2 件后应收应降为 200，未出库部分不计应收。"""
    client = api.client
    customer_id = _customer(client)
    order = _confirmed_order(client, api, customer_id, 4, 100)

    # 未出库时保持旧口径：确认订单即形成应收 400
    assert _receivable_row(client, customer_id)["total"] == 400.0

    _ship(client, api, order, 2)
    row = _receivable_row(client, customer_id)
    assert row["total"] == 200.0
    assert row["balance"] == 200.0

    open_orders = client.get(f"/api/receivables/{customer_id}/orders").json()
    assert [item["total_amount"] for item in open_orders] == [200.0]


def test_unshipped_order_keeps_order_basis(api):
    """没有任何出库记录的已确认订单，仍按订单金额确认应收（兼容既有链路）。"""
    client = api.client
    customer_id = _customer(client, "未出库客户")
    _confirmed_order(client, api, customer_id, 3, 100)
    row = _receivable_row(client, customer_id)
    assert row["total"] == 300.0
    assert row["orders"] == 1


def test_cancel_shipped_outbound_restores_order_basis(api):
    """取消已出库单后，应收回退到订单金额口径。"""
    client = api.client
    customer_id = _customer(client, "取消出库客户")
    order = _confirmed_order(client, api, customer_id, 4, 100)
    outbound = _ship(client, api, order, 2)
    assert _receivable_row(client, customer_id)["total"] == 200.0

    cancelled = client.post(f"/api/outbounds/{outbound['id']}/status", json={"action": "cancel"})
    assert cancelled.status_code == 200, cancelled.text
    assert _receivable_row(client, customer_id)["total"] == 400.0


def test_allocation_capped_by_shipped_amount(api):
    """收款核销不能超过已出库形成的应收余额。"""
    client = api.client
    customer_id = _customer(client, "核销上限客户")
    order = _confirmed_order(client, api, customer_id, 4, 100)
    _ship(client, api, order, 2)

    too_much = client.post(
        "/api/payments",
        json={
            "customer_id": customer_id,
            "amount": 400,
            "allocations": [{"order_id": order["id"], "amount": 400}],
        },
    )
    assert too_much.status_code == 400, too_much.text
    assert "未结余额" in too_much.text

    ok = client.post(
        "/api/payments",
        json={
            "customer_id": customer_id,
            "amount": 200,
            "allocations": [{"order_id": order["id"], "amount": 200}],
        },
    )
    assert ok.status_code == 200, ok.text
    assert client.get(f"/api/receivables/{customer_id}/orders").json() == []
