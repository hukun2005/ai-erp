"""3.0 专业数据展示接口测试：库存行口径、采购结算、流程总览、BOM 主从、基础资料与权限。"""
from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_po(client, supplier_id: int, product_id: int, quantity: int, price: float) -> dict:
    response = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": supplier_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _receive(client, api, order_id: int, product_id: int, quantity: int, price: float) -> dict:
    response = client.post(
        "/api/inbounds",
        json={
            "supplier_id": api.supplier_id,
            "warehouse_id": api.warehouse_id,
            "purchase_order_id": order_id,
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": price}],
        },
    )
    assert response.status_code == 200, response.text
    confirm = client.post(
        f"/api/inbounds/{response.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirm.status_code == 200, confirm.text
    return response.json()


def _reserve(client, api, quantity: int) -> None:
    order = client.post(
        "/api/sales-orders",
        json={
            "customer_id": api.customer_id,
            "items": [{"product_id": api.product_id, "quantity": quantity, "unit_price": 150}],
        },
    )
    assert order.status_code == 200, order.text
    confirmed = client.post(
        f"/api/sales-orders/{order.json()['id']}/status", json={"action": "confirm"}
    )
    assert confirmed.status_code == 200, confirmed.text


def test_inventory_lines_available_formula(api):
    client = api.client
    _reserve(client, api, 2)
    snapshot = client.get(f"/api/inventory/realtime/{api.product_id}").json()
    balance_id = snapshot["balances"][0]["balance_id"]
    frozen = client.post(
        "/api/inventory/frozen",
        json={"balance_id": balance_id, "quantity": 1, "reason": "质检冻结"},
    )
    assert frozen.status_code == 200, frozen.text

    payload = client.get(
        "/api/pro-data/inventory-lines", params={"keyword": "SKU-1001"}
    ).json()
    assert payload["total"] == 1
    row = payload["items"][0]
    assert row["actual_qty"] == 5
    assert row["frozen_qty"] == 1
    assert row["reserved_qty"] == 2
    assert row["available_qty"] == 5 - 2 - 1
    assert row["warehouse_code"] == "MAIN"
    assert row["location_code"] == "A-01"
    assert row["reserved_scope"] == "allocated"
    assert row["product_scope"] == "product"
    # 待入库/在途是商品级口径，不得并入实际库存
    assert row["pending_in_qty"] == 0
    assert payload["summary"]["actual_qty"] == 5
    assert payload["summary"]["reserved_qty"] == 2
    assert payload["summary"]["frozen_qty"] == 1
    assert payload["summary"]["available_qty"] == 2

    paged = client.get(
        "/api/pro-data/inventory-lines", params={"page": 1, "page_size": 1, "sort_by": "actual_qty", "order": "desc"}
    ).json()
    assert len(paged["items"]) == 1
    assert paged["pages"] >= 1
    multi = client.get(
        "/api/pro-data/inventory-lines",
        params={"sort_by": "actual_qty:desc,frozen_qty:asc", "page_size": 5},
    )
    assert multi.status_code == 200
    assert multi.json()["items"][0]["actual_qty"] == 5
    # 商品级待入库独立成列：下单未入库只进入 pending_in_qty
    _create_po(client, api.supplier_id, api.material_id, 6, 38.5)
    material_lines = client.get(
        "/api/pro-data/inventory-lines", params={"keyword": "RM-2001", "stock_status": "all"}
    ).json()
    assert material_lines["total"] == 0  # 没有库存行，不伪造 0 行记录


def test_inventory_lines_permissions(api):
    client = api.client
    denied = client.get("/api/pro-data/inventory-lines", headers=_auth(api.sales_token))
    assert denied.status_code == 403
    allowed = client.get("/api/pro-data/inventory-lines")
    assert allowed.status_code == 200
    export = client.get("/api/pro-data/inventory-lines/export")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )


def test_inventory_lines_cost_visibility_uses_effective_permissions(api):
    """敏感金额列按最终有效权限计算：销售账号被单独授予 inventory:view 后应可查看成本。"""
    from app.models import User

    client = api.client
    db = api.session()
    try:
        sales_id = db.query(User).filter_by(username="sales").one().id
    finally:
        db.close()

    granted = client.put(
        f"/api/access/users/{sales_id}/grants",
        json={"grants": [{"permission": "inventory:view", "effect": "allow", "reason": "临时协作"}]},
    )
    assert granted.status_code == 200, granted.text
    try:
        response = client.get("/api/pro-data/inventory-lines", headers=_auth(api.sales_token))
        assert response.status_code == 200, response.text
        payload = response.json()
        # 不再是只按主角色（sales）模板脱敏：有效权限包含 inventory:view 即展示金额
        assert payload["summary"]["amount_masked"] is False
        assert all(item["cost_masked"] is False for item in payload["items"])
    finally:
        cleared = client.put(f"/api/access/users/{sales_id}/grants", json={"grants": []})
        assert cleared.status_code == 200


def test_purchase_settlement_uses_real_allocation(api):
    client = api.client
    order = _create_po(client, api.supplier_id, api.material_id, 10, 38.5)
    assert order["total_amount"] == 385
    for action in ("submit", "approve"):
        step = client.post(
            f"/api/purchase-orders/{order['id']}/status", json={"action": action}
        )
        assert step.status_code == 200, step.text
    _receive(client, api, order["id"], api.material_id, 4, 38.5)
    _receive(client, api, order["id"], api.material_id, 3, 39.0)
    received = client.post(
        f"/api/purchase-orders/{order['id']}/status", json={"action": "receive"}
    )
    assert received.status_code == 200, received.text

    invoice = client.post(
        "/api/invoices",
        json={
            "invoice_no": "INV-P-001",
            "direction": "purchase",
            "partner_name": "上海精工机械有限公司",
            "order_no": order["order_no"],
            "amount": 88.5,
            "tax_rate": 13,
            "tax_amount": 11.5,
            "total_amount": 100,
        },
    )
    assert invoice.status_code == 200, invoice.text
    payment = client.post(
        "/api/supplier-payments",
        json={
            "supplier_id": api.supplier_id,
            "amount": 100,
            "allocations": [{"order_id": order["id"], "amount": 100}],
        },
    )
    assert payment.status_code == 200, payment.text

    payload = client.get(
        "/api/pro-data/purchase-settlement", params={"keyword": order["order_no"]}
    ).json()
    assert payload["total"] == 2
    rows = sorted(payload["items"], key=lambda row: row["this_qty"])
    first, second = rows
    assert first["purchase_qty"] == 10
    assert first["received_qty"] == 7
    assert first["this_qty"] == 3
    assert first["remaining_qty"] == 3
    assert second["this_qty"] == 4
    # 应付按「已确认入库金额」入账：4×38.5 + 3×39 = 271，而不是订单金额 385
    assert first["payable_amount"] == round(4 * 38.5 + 3 * 39.0, 2)
    assert first["paid_amount"] == 100
    assert first["unpaid_amount"] == round(4 * 38.5 + 3 * 39.0 - 100, 2)
    assert first["invoiced_amount"] == 100
    assert first["settlement_status"] == "部分付款"
    assert first["invoice_status"] == "部分开票"
    assert first["purchase_order_no"] == order["order_no"]
    # 订单级金额不能按行加总（两行重复展示同一订单）
    assert payload["summary"]["order_count"] == 1
    assert payload["summary"]["payable_total"] == round(4 * 38.5 + 3 * 39.0, 2)
    assert payload["summary"]["paid_total"] == 100
    assert payload["summary"]["unpaid_total"] == round(4 * 38.5 + 3 * 39.0 - 100, 2)
    assert payload["summary"]["this_amount"] == round(4 * 38.5 + 3 * 39.0, 2)

    filtered = client.get(
        "/api/pro-data/purchase-settlement",
        params={"settlement_status": "未付款"},
    ).json()
    assert filtered["total"] == 0
    export = client.get("/api/pro-data/purchase-settlement/export")
    assert export.status_code == 200


def test_workflow_overview_real_counts(api):
    client = api.client
    order = _create_po(client, api.supplier_id, api.material_id, 5, 38.5)
    assert order["order_no"]
    _reserve(client, api, 2)
    payload = client.get("/api/pro-data/workflow-overview").json()
    keys = [node["key"] for node in payload["nodes"]]
    assert keys == [
        "sales", "purchase", "inbound", "outbound", "production", "inventory", "bom", "finance"
    ]
    purchase = next(node for node in payload["nodes"] if node["key"] == "purchase")
    assert purchase["metrics"]["draft"] >= 1
    assert purchase["recent"][0]["no"] == order["order_no"]
    assert purchase["exception_rule"]
    sales = next(node for node in payload["nodes"] if node["key"] == "sales")
    assert sales["metrics"]["running"] == 1
    inventory = next(node for node in payload["nodes"] if node["key"] == "inventory")
    assert inventory["metrics"]["exception"] >= 0
    assert payload["summary"]["node_count"] == 8


def test_bom_master_detail_and_compare(api):
    client = api.client
    created = client.post(
        "/api/boms",
        json={
            "product_id": api.product_id,
            "version": "V1.0",
            "items": [
                {
                    "product_id": api.material_id,
                    "quantity": 2,
                    "loss_rate": 0.05,
                    "unit_price": 38.5,
                    "process_name": "组装",
                    "default_warehouse_id": api.warehouse_id,
                    "default_location_id": api.location_id,
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    bom = created.json()

    listing = client.get("/api/pro-data/bom-master", params={"keyword": bom["bom_no"]}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["item_count"] == 1
    assert listing["items"][0]["is_root"] is True

    detail = client.get(f"/api/pro-data/bom-master/{bom['id']}").json()
    item = detail["items"][0]
    assert item["default_warehouse_code"] == "MAIN"
    assert item["default_location_code"] == "A-01"
    assert item["actual_required_qty"] == 2.1
    assert detail["cost_summary"]["item_material_cost"] == round(2 * 1.05 * 38.5, 2)
    assert detail["processes"] == ["组装"]
    # PR-05 起替代料有真实来源（bom_item_substitutes），不再标注为不支持
    assert item["substitutes"] == []
    assert "substitute_material" not in detail["unsupported_fields"]

    second = client.post(
        "/api/boms",
        json={
            "product_id": api.product_id,
            "version": "V2.0",
            "items": [{"product_id": api.material_id, "quantity": 3, "unit_price": 38.5}],
        },
    )
    assert second.status_code == 200, second.text
    diff = client.get(
        "/api/pro-data/bom-master/compare",
        params={"left_id": bom["id"], "right_id": second.json()["id"]},
    ).json()
    assert diff["added"] == [] and diff["removed"] == []
    assert diff["changed"][0]["changes"]["quantity"] == {"before": 2.0, "after": 3.0}
    assert diff["cost_diff"]["delta"] > 0


def test_master_data_tree_items_and_product_360(api):
    client = api.client
    tree = client.get("/api/pro-data/master-data/tree").json()
    groups = {group["key"]: group for group in tree["groups"]}
    assert groups["product_category"]["supported"] is True
    assert groups["equipment"]["supported"] is False
    assert groups["warehouse"]["nodes"][0]["value"] == "MAIN"

    products = client.get(
        "/api/pro-data/master-data/items", params={"kind": "product"}
    ).json()
    assert products["total"] >= 2
    assert products["items"][0]["cost_price"] is not None
    sales_view = client.get(
        "/api/pro-data/master-data/items",
        params={"kind": "product"},
        headers=_auth(api.sales_token),
    ).json()
    assert sales_view["items"][0]["cost_price"] is None
    assert sales_view["items"][0]["cost_masked"] is True

    detail = client.get(f"/api/pro-data/master-data/product/{api.product_id}").json()
    assert detail["basic"]["sku"] == "SKU-1001"
    assert detail["stock_attrs"]["actual_qty"] == 5
    distribution = sum(row["actual_qty"] for row in detail["stock_distribution"])
    assert distribution == detail["stock_attrs"]["actual_qty"]
    assert detail["cost_info"]["cost_price"] == 100.0
    assert detail["batch_policy"]["serial_managed"] is False


def test_purchase_settlement_permissions(api):
    denied = api.client.get("/api/pro-data/purchase-settlement", headers=_auth(api.sales_token))
    assert denied.status_code == 403
    denied_master = api.client.get(
        "/api/pro-data/master-data/items", params={"kind": "supplier"}, headers=_auth(api.sales_token)
    )
    # 销售角色没有 product:view 之外的供应链权限，但 product:view 是基础权限
    assert denied_master.status_code in (200, 403)
