"""PR-B 权限与数据安全回归。

覆盖：未登录访问、字段权限（库存成本）、导出字段裁剪、客户/库存数据范围、
跨负责人访问、配置校验与 AI 工具字段裁剪。
"""
from __future__ import annotations

from datetime import datetime

from openpyxl import load_workbook
from sqlalchemy import select

from app.models import Customer, DataScopeRule, SalesOrder, User, Warehouse
from app.security import create_access_token
from app.services import exchange


def _create_user(session, username: str, role: str):
    user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user, create_access_token(user.id, user.username)


def test_unauthenticated_request_rejected(api):
    response = api.client.get("/api/sales-orders", headers={"Authorization": ""})
    assert response.status_code in (401, 403)


def test_warehouse_role_cannot_see_stock_cost(api):
    session = api.session()
    _, token = _create_user(session, "wh1", "warehouse")
    response = api.client.get(
        "/api/inventory/stock", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert items
    assert all(item["cost_price"] == 0.0 and item["stock_value"] == 0.0 for item in items)

    # 管理员按基线可见成本，证明遮罩是权限差异而非数据为空
    admin_items = api.client.get("/api/inventory/stock").json()["items"]
    assert any(item["cost_price"] > 0 for item in admin_items)


def test_export_trims_sensitive_columns(api):
    session = api.session()
    sales_user = session.scalar(select(User).where(User.username == "sales"))

    path = exchange.build_export(
        session, datetime(2000, 1, 1), datetime(2100, 1, 1), user=sales_user
    )
    try:
        workbook = load_workbook(path)
        product_headers = [cell.value for cell in workbook["商品主数据"][1]]
        customer_headers = [cell.value for cell in workbook["客户主数据"][1]]
    finally:
        workbook.close()
    # 销售角色看不到成本价，但能看到售价与客户电话
    assert "成本价" not in product_headers
    assert "售价" in product_headers
    assert "电话" in customer_headers

    _, warehouse_token = _create_user(session, "wh2", "warehouse")
    warehouse_user = session.scalar(select(User).where(User.username == "wh2"))
    path = exchange.build_export(
        session, datetime(2000, 1, 1), datetime(2100, 1, 1), user=warehouse_user
    )
    try:
        workbook = load_workbook(path)
        product_headers = [cell.value for cell in workbook["商品主数据"][1]]
        customer_headers = [cell.value for cell in workbook["客户主数据"][1]]
    finally:
        workbook.close()
    assert "成本价" not in product_headers and "售价" not in product_headers
    assert "电话" not in customer_headers and "信用额度" not in customer_headers


def test_customer_scope_restricts_list(api):
    session = api.session()
    _, token = _create_user(session, "sales2", "sales")
    other = Customer(name="宁波其他客户", contact="李四", phone="13700000000", level="B", owner="someone")
    session.add(other)
    session.commit()

    # 默认 own 范围：看不到他人负责的客户
    response = api.client.get("/api/customers", headers={"Authorization": f"Bearer {token}"})
    names = [item["name"] for item in response.json()["items"]]
    assert "宁波其他客户" not in names

    session.add(
        DataScopeRule(
            tenant_id="default", subject_type="role", subject="sales",
            resource="customer", scope_type="customer", customer_ids=str(api.customer_id),
        )
    )
    session.commit()
    response = api.client.get("/api/customers", headers={"Authorization": f"Bearer {token}"})
    names = [item["name"] for item in response.json()["items"]]
    assert names == ["杭州远航机电有限公司"]


def test_sales_order_cross_owner_forbidden(api):
    session = api.session()
    order = SalesOrder(
        order_no="SO-PRIV-1", customer_id=api.customer_id, status="confirmed",
        order_date=datetime.now(), total_amount=100.0, created_by="someone",
    )
    session.add(order)
    session.commit()
    session.refresh(order)

    response = api.client.get(
        f"/api/sales-orders/{order.id}", headers={"Authorization": f"Bearer {api.sales_token}"}
    )
    assert response.status_code == 403
    assert api.client.get(f"/api/sales-orders/{order.id}").status_code == 200


def test_inventory_warehouse_scope(api):
    session = api.session()
    _, token = _create_user(session, "wh3", "warehouse")
    other_warehouse = Warehouse(code="B2", name="二号仓", is_active=True)
    session.add(other_warehouse)
    session.commit()
    session.refresh(other_warehouse)
    session.add(
        DataScopeRule(
            tenant_id="default", subject_type="user", subject="wh3",
            resource="inventory", scope_type="warehouse", warehouse_ids=str(other_warehouse.id),
        )
    )
    session.commit()

    headers = {"Authorization": f"Bearer {token}"}
    response = api.client.get("/api/inventory/stock", headers=headers)
    assert response.status_code == 200
    assert response.json()["total"] == 0

    response = api.client.get(
        f"/api/inventory/distribution?warehouse_id={api.warehouse_id}", headers=headers
    )
    assert response.status_code == 403


def test_invalid_scope_config_rejected(api):
    response = api.client.put(
        "/api/data-scope/rules",
        json={
            "subject_type": "role",
            "subject": "sales",
            "reason": "测试非法范围",
            "items": [{"resource": "sales", "scope_type": "warehouse"}],
        },
    )
    assert response.status_code == 400


def test_save_scope_and_effective(api):
    response = api.client.put(
        "/api/data-scope/rules",
        json={
            "subject_type": "role",
            "subject": "sales",
            "reason": "限定指定客户",
            "items": [{
                "resource": "customer",
                "scope_type": "customer",
                "customer_ids": [api.customer_id],
            }],
        },
    )
    assert response.status_code == 200
    assert response.json()["changed"] == ["customer"]

    session = api.session()
    _, token = _create_user(session, "sales3", "sales")
    effective = api.client.get(
        "/api/data-scope/effective", headers={"Authorization": f"Bearer {token}"}
    ).json()
    item = next(i for i in effective["items"] if i["resource"] == "customer")
    assert item["scope_type"] == "customer"
    assert item["source"] == "role"

    logs = api.client.get("/api/data-scope/logs?subject_type=role&subject=sales").json()["items"]
    assert logs and logs[0]["reason"] == "限定指定客户"


def test_ai_tool_does_not_leak_cost(api):
    response = api.client.post(
        "/api/ai/tools/run",
        json={"name": "search_products", "arguments": {"keyword": "冲击钻"}},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    rows = payload["data"]["rows"]
    assert rows
    assert all("cost_price" not in row for row in rows)
