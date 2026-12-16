"""PR-14 权限收口：单据关联写接口、报表数据范围、单据价格字段脱敏。"""
from __future__ import annotations

from datetime import datetime

from app.models import PurchaseOrder, PurchaseOrderItem, SalesOrder, SalesOrderItem, User
from app.security import create_access_token


def _user_token(api, username: str, role: str) -> str:
    db = api.session()
    try:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        return create_access_token(user.id, user.username)
    finally:
        db.close()


def _seed_orders(api) -> None:
    db = api.session()
    try:
        purchase_own = PurchaseOrder(
            order_no="PO-PR14-OWN",
            supplier_id=api.supplier_id,
            order_date=datetime.now(),
            status="ordered",
            total_amount=1000.0,
            created_by="purchaser",
        )
        purchase_other = PurchaseOrder(
            order_no="PO-PR14-OTHER",
            supplier_id=api.supplier_id,
            order_date=datetime.now(),
            status="ordered",
            total_amount=2000.0,
            created_by="admin",
        )
        sales_own = SalesOrder(
            order_no="SO-PR14-OWN",
            customer_id=api.customer_id,
            order_date=datetime.now(),
            status="confirmed",
            total_amount=300.0,
            created_by="quality",
        )
        db.add_all([purchase_own, purchase_other, sales_own])
        db.flush()
        db.add_all(
            [
                PurchaseOrderItem(
                    order_id=purchase_own.id,
                    product_id=api.product_id,
                    quantity=10,
                    unit_price=100.0,
                    amount=1000.0,
                ),
                SalesOrderItem(
                    order_id=sales_own.id,
                    product_id=api.product_id,
                    quantity=2,
                    unit_price=150.0,
                    amount=300.0,
                ),
            ]
        )
        db.commit()
        api.pr14_ids = {"purchase_own": purchase_own.id, "sales_own": sales_own.id}
    finally:
        db.close()


def test_doc_links_write_requires_manage_permission(api):
    """单据关联写接口必须具备业务管理权限，登录态本身不够。"""
    resp = api.client.post(
        "/api/doc-links",
        json={"source_type": "sales", "source_id": 1, "target_type": "outbound", "target_id": 1},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert resp.status_code == 403, resp.text


def test_purchase_report_respects_own_scope(api):
    """own 范围角色直接调用报表接口也只能统计本人负责的采购单。"""
    _seed_orders(api)
    token = _user_token(api, "purchaser", "purchaser")
    resp = api.client.get(
        "/api/reports/purchase",
        params={"start": datetime.now().strftime("%Y-%m-%d"), "end": datetime.now().strftime("%Y-%m-%d")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    amounts = [row["amount"] for row in body["by_supplier"]]
    assert amounts == [1000.0], f"采购报表越权统计了他人单据：{amounts}"

    # 管理员（all 范围）看到两张单合计
    admin_resp = api.client.get(
        "/api/reports/purchase",
        params={"start": datetime.now().strftime("%Y-%m-%d"), "end": datetime.now().strftime("%Y-%m-%d")},
    )
    assert admin_resp.status_code == 200
    assert sum(row["amount"] for row in admin_resp.json()["by_supplier"]) == 3000.0


def test_purchase_order_price_masked_for_quality_role(api):
    """质检角色能看采购单（数量/状态），但看不到采购价与金额。"""
    _seed_orders(api)
    token = _user_token(api, "quality01", "quality")
    order_id = api.pr14_ids["purchase_own"]
    resp = api.client.get(
        f"/api/purchase-orders/{order_id}", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["price_masked"] is True
    assert body["total_amount"] == 0
    assert body["items"][0]["unit_price"] == 0
    assert body["items"][0]["quantity"] == 10, "脱敏不应隐藏数量"

    # 管理员保留原始价格
    admin_resp = api.client.get(f"/api/purchase-orders/{order_id}")
    assert admin_resp.status_code == 200
    assert admin_resp.json().get("price_masked") is not True
    assert admin_resp.json()["total_amount"] == 1000.0


def test_sales_order_price_masked_for_quality_role(api):
    """销售价同理：非销售/财务角色看不到成交单价。"""
    _seed_orders(api)
    token = _user_token(api, "quality02", "quality")
    order_id = api.pr14_ids["sales_own"]
    resp = api.client.get(
        f"/api/sales-orders/{order_id}", headers={"Authorization": f"Bearer {token}"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["price_masked"] is True
    assert body["items"][0]["unit_price"] == 0
    assert body["items"][0]["quantity"] == 2
