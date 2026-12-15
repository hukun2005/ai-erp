"""PR-02 采购闭环：应付按已确认入库金额入账、超收拦截、入库行税率与生产日期。"""
from __future__ import annotations


def _create_po(client, api, quantity: int = 10, price: float = 38.5) -> dict:
    response = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _approve(client, order_id: int) -> None:
    for action in ("submit", "approve"):
        step = client.post(f"/api/purchase-orders/{order_id}/status", json={"action": action})
        assert step.status_code == 200, step.text


def _create_inbound(client, api, order_id: int, quantity: int, **item_overrides) -> dict:
    item = {"product_id": api.material_id, "quantity": quantity, "unit_price": 38.5}
    item.update(item_overrides)
    response = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "purchase_order_id": order_id,
            "items": [item],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(client, inbound_id: int):
    return client.post(f"/api/inbounds/{inbound_id}/status", json={"action": "confirm"})


def _set_policy(client, policy: str) -> None:
    response = client.put(
        "/api/settings", json={"cost_method": "moving_average", "over_receipt_policy": policy}
    )
    assert response.status_code == 200, response.text
    assert response.json()["over_receipt_policy"] == policy


def _payable_rows(client, supplier_id: int) -> list:
    payload = client.get("/api/payables").json()
    assert payload["total"] == round(sum(row["balance"] for row in payload["items"]), 2)
    return [row for row in payload["items"] if row["supplier_id"] == supplier_id]


def test_payable_uses_confirmed_inbound_amount(api):
    """部分入库只按实际入库金额形成应付，未入库部分不计应付。"""
    client = api.client
    order = _create_po(client, api, 10)
    _approve(client, order["id"])
    _confirm(client, _create_inbound(client, api, order["id"], 4)["id"])
    _confirm(client, _create_inbound(client, api, order["id"], 3)["id"])

    rows = _payable_rows(client, api.supplier_id)
    assert len(rows) == 1
    assert rows[0]["total"] == 269.5  # 4×38.5 + 3×38.5，订单金额 385 不参与
    assert rows[0]["orders"] == 1

    open_orders = client.get(f"/api/payables/{api.supplier_id}/orders").json()
    assert [row["total_amount"] for row in open_orders] == [269.5]
    assert [row["balance"] for row in open_orders] == [269.5]


def test_draft_inbound_does_not_accrue_and_cancel_rolls_back(api):
    """草稿入库不计应付；确认后才计提；取消已确认入库后应付回退。"""
    client = api.client
    order = _create_po(client, api, 10)
    _approve(client, order["id"])
    inbound = _create_inbound(client, api, order["id"], 10)

    assert _payable_rows(client, api.supplier_id) == []

    assert _confirm(client, inbound["id"]).status_code == 200
    rows = _payable_rows(client, api.supplier_id)
    assert rows and rows[0]["total"] == 385.0

    cancelled = client.post(f"/api/inbounds/{inbound['id']}/status", json={"action": "cancel"})
    assert cancelled.status_code == 200, cancelled.text
    assert _payable_rows(client, api.supplier_id) == []


def test_reconfirm_does_not_double_accrue(api):
    """同一入库单重复确认被拒绝，应付不会被计提两次。"""
    client = api.client
    order = _create_po(client, api, 10)
    _approve(client, order["id"])
    inbound = _create_inbound(client, api, order["id"], 10)
    assert _confirm(client, inbound["id"]).status_code == 200

    again = _confirm(client, inbound["id"])
    assert again.status_code == 400
    rows = _payable_rows(client, api.supplier_id)
    assert rows and rows[0]["total"] == 385.0


def test_over_receipt_blocked_by_policy(api):
    """超收策略为 block 时，确认入库被拒绝且不产生库存。"""
    client = api.client
    order = _create_po(client, api, 10)
    _approve(client, order["id"])
    inbound = _create_inbound(client, api, order["id"], 12)

    _set_policy(client, "block")
    blocked = _confirm(client, inbound["id"])
    assert blocked.status_code == 400, blocked.text
    assert "超收被拒绝" in blocked.json()["detail"]
    assert "12 超过未入数量 10" in blocked.json()["detail"]

    detail = client.get(f"/api/inbounds/{inbound['id']}").json()
    assert detail["status"] == "draft"
    stock = client.get(f"/api/inventory/stock/{api.material_id}").json()
    assert stock["basic"]["stock_qty"] == 0
    assert _payable_rows(client, api.supplier_id) == []

    # 改回 warn 后同一条入库单可以确认，保持旧行为
    _set_policy(client, "warn")
    assert _confirm(client, inbound["id"]).status_code == 200


def test_over_receipt_warn_is_default(api):
    """默认策略为 warn：允许超收，返回的超额提示仍保留。"""
    client = api.client
    assert client.get("/api/settings").json()["over_receipt_policy"] == "warn"
    order = _create_po(client, api, 5)
    _approve(client, order["id"])
    inbound = _create_inbound(client, api, order["id"], 8)
    confirmed = _confirm(client, inbound["id"])
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["purchase_receipt"]["over_qty"] == 3


def test_inbound_item_tax_rate_and_production_date_persisted(api):
    """入库行可保存进项税率与生产日期，并在详情中回显。"""
    client = api.client
    order = _create_po(client, api, 10)
    _approve(client, order["id"])
    inbound = _create_inbound(
        client,
        api,
        order["id"],
        4,
        tax_rate=13,
        production_date="2026-01-05T00:00:00",
        batch_no="B-PR02-01",
    )
    detail = client.get(f"/api/inbounds/{inbound['id']}").json()
    item = detail["items"][0]
    assert item["tax_rate"] == 13
    assert str(item["production_date"]).startswith("2026-01-05")
    assert item["batch_no"] == "B-PR02-01"


def test_payable_requires_permission(api):
    """无 payable:view 的角色不能直接调用应付接口。"""
    denied = api.client.get("/api/payables", headers={"Authorization": f"Bearer {api.sales_token}"})
    assert denied.status_code == 403
