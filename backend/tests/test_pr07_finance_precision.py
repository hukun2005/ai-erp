"""PR-07 财务闭环与精度：统一 Decimal 舍入、核销分摊与金额对拍。

覆盖：
1. finance_calc 金额工具（行金额 / 求和 / 分摊 / 价税分离）分位精确；
2. 销售订单、出库单、应收基数在 0.1/0.2 这类浮点敏感值上不再出现分位尾差；
3. 收款自动核销（FIFO）的分摊合计与收款金额严格一致，核销后订单余额归零。
"""
from __future__ import annotations

from app.services import finance_calc


def test_line_amount_and_sum_are_cent_exact():
    """0.1 + 0.2 这类浮点误差必须在金额边界被消除。"""
    assert finance_calc.line_amount(3, 0.1) == 0.3
    assert finance_calc.sum_amounts([0.1, 0.2]) == 0.3
    assert finance_calc.sum_amounts([0.1] * 10) == 1.0
    assert finance_calc.money(0.1 + 0.2) == 0.3


def test_allocate_amounts_keeps_total_exact():
    """分摊按分计算：合计恰好等于 min(金额, 额度合计)，不丢分、不超额度。"""
    parts = finance_calc.allocate_amounts(0.3, [0.1, 0.2])
    assert parts == [0.1, 0.2]
    assert finance_calc.sum_amounts(parts) == 0.3

    caps = [0.01, 0.01, 0.01]
    parts = finance_calc.allocate_amounts(0.03, caps)
    assert finance_calc.sum_amounts(parts) == 0.03
    assert all(part <= cap for part, cap in zip(parts, caps))

    # 金额超过额度合计时只分到额度上限，剩余部分留在未核销金额
    parts = finance_calc.allocate_amounts(1.0, [0.1, 0.2])
    assert parts == [0.1, 0.2]
    assert finance_calc.sum_amounts(parts) == 0.3


def test_split_tax_round_trip_is_exact():
    """价税分离后不含税 + 税额必须等于价税合计。"""
    net, tax = finance_calc.split_tax(100, 13)
    assert (net, tax) == (88.5, 11.5)
    assert finance_calc.sum_amounts([net, tax]) == 100.0

    net, tax = finance_calc.split_tax(0.03, 13)
    assert finance_calc.sum_amounts([net, tax]) == 0.03


def _customer(client, name: str) -> int:
    response = client.post("/api/customers", json={"name": name, "level": "B"})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _confirmed_order(client, api, customer_id: int, quantity: int, price: float) -> dict:
    created = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [{"product_id": api.product_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert created.status_code == 200, created.text
    order = created.json()
    confirmed = client.post(f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    return client.get(f"/api/sales-orders/{order['id']}").json()


def _receivable_row(client, customer_id: int) -> dict:
    payload = client.get("/api/receivables").json()
    rows = [row for row in payload["items"] if row["customer_id"] == customer_id]
    assert rows, payload
    return rows[0]


def test_order_outbound_and_receivable_stay_cent_aligned(api):
    """两行 3×0.1 + 1×0.2：订单、出库、应收三处金额必须都是 0.50 且分位一致。"""
    client = api.client
    customer_id = _customer(client, "精度对拍客户")
    created = client.post(
        "/api/sales-orders",
        json={
            "customer_id": customer_id,
            "items": [
                {"product_id": api.product_id, "quantity": 3, "unit_price": 0.1},
                {"product_id": api.product_id, "quantity": 1, "unit_price": 0.2},
            ],
        },
    )
    assert created.status_code == 200, created.text
    order = created.json()
    assert order["total_amount"] == 0.5
    assert finance_calc.sum_amounts([item["amount"] for item in order["items"]]) == 0.5

    confirmed = client.post(f"/api/sales-orders/{order['id']}/status", json={"action": "confirm"})
    assert confirmed.status_code == 200, confirmed.text
    detail = client.get(f"/api/sales-orders/{order['id']}").json()
    assert detail["total_amount"] == 0.5

    outbound = client.post(
        "/api/outbounds",
        json={
            "sales_order_id": order["id"],
            "warehouse_id": api.warehouse_id,
            "items": [
                {"order_item_id": detail["items"][0]["id"], "quantity": 3},
                {"order_item_id": detail["items"][1]["id"], "quantity": 1},
            ],
        },
    )
    assert outbound.status_code == 200, outbound.text
    shipped = client.post(f"/api/outbounds/{outbound.json()['id']}/status", json={"action": "ship"})
    assert shipped.status_code == 200, shipped.text
    assert shipped.json()["total_amount"] == 0.5

    row = _receivable_row(client, customer_id)
    assert row["total"] == 0.5
    assert row["balance"] == 0.5


def test_fifo_allocation_sums_to_payment_and_clears_orders(api):
    """自动 FIFO 核销：分摊合计必须等于收款金额，核销后两张订单全部结清。"""
    client = api.client
    customer_id = _customer(client, "FIFO 核销客户")
    first = _confirmed_order(client, api, customer_id, 1, 0.1)
    second = _confirmed_order(client, api, customer_id, 1, 0.2)
    assert _receivable_row(client, customer_id)["balance"] == 0.3

    payment = client.post(
        "/api/payments",
        json={"customer_id": customer_id, "amount": 0.3, "method": "银行转账"},
    )
    assert payment.status_code == 200, payment.text
    body = payment.json()
    amounts = [row["amount"] for row in body["allocations"]]
    assert [row["order_id"] for row in body["allocations"]] == [first["id"], second["id"]]
    assert finance_calc.sum_amounts(amounts) == 0.3
    assert all(round(amount, 2) == amount for amount in amounts)
    assert client.get(f"/api/receivables/{customer_id}/orders").json() == []


def test_over_allocation_by_one_cent_is_rejected(api):
    """核销金额超过订单未结余额 1 分也要拒绝（分位严格比较，不放过 0.005 容差）。"""
    client = api.client
    customer_id = _customer(client, "分位校验客户")
    order = _confirmed_order(client, api, customer_id, 1, 0.1)

    too_much = client.post(
        "/api/payments",
        json={
            "customer_id": customer_id,
            "amount": 0.11,
            "allocations": [{"order_id": order["id"], "amount": 0.11}],
        },
    )
    assert too_much.status_code == 400, too_much.text
    assert "未结余额" in too_much.text
