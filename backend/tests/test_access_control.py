"""账号角色动态导航与细粒度权限：角色模板可编辑、菜单按权限下发、变更即时生效。"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models import User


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
    assert "sales-orders" not in page_names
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
    assert "sales-orders" in sales_pages

    # 未授权用户直接调用管理接口必须被服务端拒绝
    assert client.get("/api/access/roles", headers=_headers(api.sales_token)).status_code == 403
    assert client.get("/api/access/users/1", headers=_headers(api.sales_token)).status_code == 403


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
    assert "inbounds" in pages
    # 主角色仍保留销售职责
    assert "sales-orders" in pages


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
