"""阶段三：字段级权限与审批安全。

覆盖：商品成本字段按角色脱敏、字段权限配置可进一步收紧销售价、
导出权限判定，以及「申请人不能审批自己单据」（存在其他可审批人时）。
"""
from __future__ import annotations

from app.models import User
from app.security import hash_password


def _first_product(client, headers=None) -> dict:
    response = client.get("/api/products", params={"page_size": 1}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"][0]


def test_field_level_permission_masks_cost_and_sale_price(api):
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    admin_product = _first_product(api.client)
    assert admin_product["cost_price"] > 0
    assert admin_product["sale_price"] > 0

    sales_product = _first_product(api.client, sales_headers)
    # 成本类字段基线不允许销售查看
    assert sales_product["cost_price"] == 0.0
    # 销售价默认可见
    assert sales_product["sale_price"] > 0

    # 字段权限配置进一步收紧销售价（角色级）
    saved = api.client.put(
        "/api/field-registry/permissions",
        json={
            "module_key": "product",
            "field_key": "sale_price",
            "subject_type": "role",
            "subject": "sales",
            "can_view": False,
            "can_export": False,
        },
    )
    assert saved.status_code == 200, saved.text

    tightened = _first_product(api.client, sales_headers)
    assert tightened["sale_price"] == 0.0
    # 管理员不受业务配置影响
    assert _first_product(api.client)["sale_price"] > 0

    # 销售也不能通过扫码接口获取成本价
    scanned = api.client.get(
        "/api/products/scan",
        params={"code": admin_product["sku"]},
        headers=sales_headers,
    )
    assert scanned.status_code == 200
    assert scanned.json()["cost_price"] == 0.0


def test_applicant_cannot_approve_own_order_when_other_approver_exists(api):
    client = api.client
    db = api.session()
    try:
        if not db.query(User).filter(User.username == "buyer01").first():
            db.add(
                User(
                    username="buyer01",
                    hashed_password=hash_password("Buyer@12345"),
                    role="admin",
                    is_active=True,
                )
            )
            db.commit()
    finally:
        db.close()

    order = client.post(
        "/api/purchase-orders",
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 5, "unit_price": 20}],
        },
    )
    assert order.status_code == 200, order.text
    order_id = order.json()["id"]
    submitted = client.post(f"/api/purchase-orders/{order_id}/status", json={"action": "submit"})
    assert submitted.status_code == 200, submitted.text

    # admin 是制单人，且系统里还有另一个可审批人 → 禁止自审
    blocked = client.post(f"/api/purchase-orders/{order_id}/status", json={"action": "approve"})
    assert blocked.status_code == 403
    assert "自己" in blocked.json()["detail"]
