"""账号角色动态导航与细粒度权限：角色模板可编辑、菜单按权限下发、变更即时生效。"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models import User
from app.nav import catalog, menu_for


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _user_id(api, username):
    db = api.session()
    try:
        return db.query(User).filter_by(username=username).one().id
    finally:
        db.close()


def test_role_templates_are_editable_and_revocation_is_immediate(api):
    client = api.client
    roles = client.get("/api/access/roles").json()["items"]
    keys = {row["role_key"] for row in roles}
    # 15 类初始角色模板全部提供，且不是写死不可改
    assert {
        "admin", "owner", "sales_manager", "sales", "purchase_manager", "purchaser",
        "warehouse_manager", "warehouse", "production_manager", "production_staff",
        "quality_manager", "quality", "finance_manager", "finance", "staff",
    } <= keys
    sales_role = next(row for row in roles if row["role_key"] == "sales")
    assert sales_role["is_system"] is False

    # 销售角色原本可看销售订单
    assert client.get("/api/sales-orders", headers=_headers(api.sales_token)).status_code == 200

    # 撤销 sales:view 后：有效权限、菜单与接口在下一次请求立即变化
    response = client.put(
        "/api/access/roles/sales",
        json={"permissions": ["dashboard:view"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["affected_users"] >= 1

    me = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert "sales:view" not in me["permissions"]
    assert me["permissions"] == ["dashboard:view"]
    assert client.get("/api/sales-orders", headers=_headers(api.sales_token)).status_code == 403

    menus = client.get("/api/auth/menus", headers=_headers(api.sales_token)).json()
    page_names = {page["name"] for group in menus["menu"] for page in group["pages"]}
    assert "sales-center" not in page_names
    assert "dashboard" in page_names


def test_menu_is_returned_by_backend_per_role(api):
    client = api.client
    admin = client.get("/api/auth/menus").json()
    admin_groups = {group["name"] for group in admin["menu"]}
    assert {"系统设置", "财务管理", "BOM 与工程"} <= admin_groups

    sales = client.get("/api/auth/menus", headers=_headers(api.sales_token)).json()
    sales_groups = {group["name"] for group in sales["menu"]}
    assert "财务管理" not in sales_groups
    assert "系统设置" not in sales_groups
    sales_pages = {page["name"] for group in sales["menu"] for page in group["pages"]}
    assert "sales-center" in sales_pages

    # 未授权用户直接调用管理接口必须被服务端拒绝
    assert client.get("/api/access/roles", headers=_headers(api.sales_token)).status_code == 403
    assert client.get("/api/access/users/1", headers=_headers(api.sales_token)).status_code == 403


def test_consolidated_centers_keep_single_nav_entry_and_actions():
    """业务中心只保留一个入口；原页面行动权限仍挂在中心上。"""
    centers = {
        "sales-center",
        "purchase-center",
        "partner-center",
        "inventory-center",
        "warehouse-center",
        "bom-center",
        "production-center",
        "finance-center",
        "ai-hub",
        "system-center",
    }
    perms = {
        "quote:view", "sales:view", "outbound:view", "return:view",
        "requisition:view", "purchase:view", "inbound:view",
        "customer:view", "supplier:view", "inventory:view",
        "transfer:view", "stocktake:view", "warehouse:manage",
        "bom:view", "production:view", "finance:view",
        "payable:view", "invoice:view", "ledger:view", "bank:view",
        "ai:insight", "ai:assist", "autonomous:view",
        "ai:model:view", "dashboard:view", "automation:view", "document:view",
        "user:manage", "audit:view", "notify:manage", "approval:manage", "credit:manage",
    }
    groups = menu_for(lambda perm: perm in perms)
    pages = {page["name"]: page for group in groups for page in group["pages"]}

    assert centers <= set(pages)
    for old in (
        "quotations", "sales-orders", "returns", "customers", "suppliers",
        "requisitions", "inquiries", "purchase-orders", "purchase-settlement",
        "inventory", "pro-inventory", "alert-logs", "batch-trace",
        "inbounds", "outbounds", "transfers", "stock-adjustments", "stocktakes",
        "warehouses", "boms", "bom-workspace", "production",
        "finance", "receivables", "payables", "reconciliation", "invoices",
        "three-way-match", "ledger", "tax-report", "bank-reconciliation",
        "document-import", "ai-center", "ai-models", "ai-work-center",
        "ai", "risk-radar", "automations",
        "users", "access-control", "data-scope", "approval-settings", "audit-logs",
        "backup", "feishu", "system-settings", "setup-center",
    ):
        assert old not in pages

    assert "inventory:adjust" in {a["permission"] for a in pages["inventory-center"]["actions"]}
    assert "bom:manage" in {a["permission"] for a in pages["bom-center"]["actions"]}
    assert "production:issue" in {a["permission"] for a in pages["production-center"]["actions"]}
    assert "sales:manage" in {a["permission"] for a in pages["sales-center"]["actions"]}
    assert "purchase:receive" in {a["permission"] for a in pages["purchase-center"]["actions"]}
    assert "finance:manage" in {a["permission"] for a in pages["finance-center"]["actions"]}
    assert "customer:manage" in {a["permission"] for a in pages["partner-center"]["actions"]}
    assert "warehouse:manage" in {a["permission"] for a in pages["warehouse-center"]["actions"]}
    assert {"user:manage", "audit:view", "notify:manage", "automation:manage"} <= {
        a["permission"] for a in pages["system-center"]["actions"]
    }

    # 只有库存查看权限的角色仍看不到 BOM / 生产中心
    inventory_only = menu_for(lambda perm: perm == "inventory:view")
    inventory_pages = {page["name"] for group in inventory_only for page in group["pages"]}
    assert "inventory-center" in inventory_pages
    assert "bom-center" not in inventory_pages
    assert "production-center" not in inventory_pages

    catalog_pages = {page["name"] for group in catalog() for page in group["pages"]}
    assert {"inventory-center", "bom-center", "finance-center", "ai-hub"} <= catalog_pages
    assert "inventory" not in catalog_pages


def test_user_level_grants_and_temporary_expiry(api):
    client = api.client
    sales_id = _user_id(api, "sales")
    response = client.put(
        f"/api/access/users/{sales_id}/grants",
        json={
            "grants": [
                {"permission": "dashboard:view", "effect": "deny", "reason": "临时停用看板"},
                {"permission": "finance:view", "effect": "allow", "expires_at": (datetime.now() - timedelta(minutes=1)).isoformat(), "reason": "过期授权"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert "dashboard:view" not in data["permissions"]
    assert "finance:view" not in data["permissions"]  # 过期授权不生效
    assert client.get("/api/dashboard/summary", headers=_headers(api.sales_token)).status_code == 403

    # 清空用户级授权后恢复角色权限
    cleared = client.put(f"/api/access/users/{sales_id}/grants", json={"grants": []})
    assert cleared.status_code == 200
    assert "dashboard:view" in cleared.json()["permissions"]
    assert client.get("/api/dashboard/summary", headers=_headers(api.sales_token)).status_code == 200

    logs = client.get("/api/access/change-logs", params={"target": "sales"}).json()["items"]
    assert logs and logs[0]["change"] == "调整账号单独授权"


def test_multi_role_binding_extends_navigation(api):
    client = api.client
    sales_id = _user_id(api, "sales")
    response = client.put(
        f"/api/access/users/{sales_id}/roles",
        json={"role_keys": ["warehouse"]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert "warehouse" in data["role_keys"]
    assert "inbound:view" in data["permissions"]
    menus = client.get("/api/auth/menus", headers=_headers(api.sales_token)).json()
    pages = {page["name"] for group in menus["menu"] for page in group["pages"]}
    assert "warehouse-center" in pages
    # 主角色仍保留销售职责
    assert "sales-center" in pages


def test_admin_role_cannot_lock_itself_out(api):
    client = api.client
    response = client.put("/api/access/roles/admin", json={"permissions": ["dashboard:view"]})
    assert response.status_code == 400
    response = client.put("/api/access/roles/admin", json={"is_active": False})
    assert response.status_code == 400
    # 管理员仍拥有全部权限
    me = client.get("/api/auth/me").json()
    assert me["permissions"] == ["*"]


def test_custom_role_can_be_created_and_assigned(api):
    client = api.client
    created = client.post(
        "/api/access/roles",
        json={
            "role_key": "auditor",
            "name": "内审员",
            "description": "只读审计",
            "permissions": ["dashboard:view", "audit:view", "report:view"],
            "data_scope": "all",
        },
    )
    assert created.status_code == 200, created.text

    user = client.post(
        "/api/users",
        json={"username": "auditor01", "password": "pass123456", "full_name": "内审员", "role": "auditor"},
    )
    assert user.status_code == 200, user.text
    assert user.json()["role_name"] == "内审员"
    user_id = user.json()["id"]
    grants = client.get(f"/api/access/users/{user_id}").json()
    assert "audit:view" in grants["permissions"]

    # 使用中的自定义角色不能直接删除
    assert client.delete("/api/access/roles/auditor").status_code == 400
