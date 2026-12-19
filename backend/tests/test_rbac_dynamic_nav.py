"""P0 RBAC 动态导航与权限隔离：最终有效权限、数据范围、字段权限与预览。

重点覆盖此前不一致/可绕过的路径：
- 通配角色（admin）遇用户级 deny 不再返回 ["*"]；
- 用户级允许/拒绝、有效期、多角色在 require_perm 与内联判断里同源；
- 数据范围：多角色并集、用户级规则覆盖、BOM 默认 all 与显式收紧、仓库范围 helper；
- 字段权限：narrow_record 遵循最终有效权限（多角色/用户级 deny/字段配置缓存即时失效）；
- 管理端只读预览接口：仅管理员可调用、不签发令牌、返回该用户最终菜单/动作；
- 伪造 created_by 等查询参数不能越权。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import (
    BillOfMaterials,
    BusinessFieldPermission,
    DataScopeRule,
    SalesOrder,
    User,
    Warehouse,
)
from app.permissions import user_has_permission
from app.scoping import scope_owner
from app.security import create_access_token
from app.services import access_control
from app.services import data_scope as data_scope_service
from app.services.field_registry import service as field_service


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _user_id(api, username):
    db = api.session()
    try:
        return db.query(User).filter_by(username=username).one().id
    finally:
        db.close()


def _create_user(api, username: str, role: str):
    db = api.session()
    try:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, create_access_token(user.id, user.username)
    finally:
        db.close()


def _menu_pages(payload):
    return {page["name"] for group in payload["menu"] for page in group["pages"]}


def test_wildcard_role_user_deny_overrides_wildcard(api):
    client = api.client
    admin_id = _user_id(api, "admin")
    assert client.get("/api/auth/me").json()["permissions"] == ["*"]
    assert client.get("/api/decision/cashflow?days=30").status_code == 200

    resp = client.put(
        f"/api/access/users/{admin_id}/grants",
        json={"grants": [{"permission": "finance:view", "effect": "deny", "reason": "临时收回财务"}]},
    )
    assert resp.status_code == 200, resp.text

    me = client.get("/api/auth/me").json()
    # 通配被用户级 deny 收回后必须枚举，而不是继续返回 ["*"] 绕过限制
    assert "*" not in me["permissions"]
    assert "finance:view" not in me["permissions"]
    assert "user:manage" in me["permissions"]
    menus = client.get("/api/auth/menus").json()
    assert "finance:view" not in menus["permissions"]
    # 经营驾驶舱只要求 finance:view；财务中心仍有 payable/invoice 等权限所以允许进入
    assert "decision-center" not in _menu_pages(menus)
    assert client.get("/api/decision/cashflow?days=30").status_code == 403
    # 管理接口在 admin 仍保留 user:manage 时可用
    assert client.get("/api/access/roles").status_code == 200

    cleared = client.put(f"/api/access/users/{admin_id}/grants", json={"grants": []})
    assert cleared.status_code == 200
    assert client.get("/api/auth/me").json()["permissions"] == ["*"]
    assert client.get("/api/decision/cashflow?days=30").status_code == 200


def test_user_allow_grant_and_expiry_are_immediate(api):
    client = api.client
    sales_id = _user_id(api, "sales")
    future = (datetime.now() + timedelta(hours=2)).isoformat()
    saved = client.put(
        f"/api/access/users/{sales_id}/grants",
        json={"grants": [{"permission": "finance:view", "effect": "allow", "expires_at": future}]},
    )
    assert saved.status_code == 200, saved.text
    me = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert "finance:view" in me["permissions"]
    menus = client.get("/api/auth/menus", headers=_headers(api.sales_token)).json()
    assert "finance-center" in _menu_pages(menus)
    assert menus["next_expiry"]
    assert client.get("/api/decision/cashflow?days=30", headers=_headers(api.sales_token)).status_code == 200

    # 模拟时间到期（直接改 expires_at），不重启/不重登，下一次请求即失效
    db = api.session()
    try:
        from app.models import UserPermissionGrant

        row = db.query(UserPermissionGrant).filter_by(user_id=sales_id, permission="finance:view").one()
        row.expires_at = datetime.now() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()

    me = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert "finance:view" not in me["permissions"]
    menus = client.get("/api/auth/menus", headers=_headers(api.sales_token)).json()
    assert "finance-center" not in _menu_pages(menus)
    assert client.get("/api/decision/cashflow?days=30", headers=_headers(api.sales_token)).status_code == 403


def test_inline_status_action_uses_effective_permissions(api):
    """销售订单状态机内联权限检查必须遵守用户级 deny 与多角色（不能绕过 require_perm）。"""
    db = api.session()
    try:
        order = SalesOrder(
            order_no="SO-RBAC-001",
            customer_id=api.customer_id,
            status="draft",
            order_date=datetime.now(),
            total_amount=100.0,
            created_by="sales",
        )
        db.add(order)
        db.commit()
        order_id = order.id
    finally:
        db.close()

    # 多角色：主角色 quality（有 sales:view 无 sales:manage）+ 附加 sales 角色 → 可以提交
    uid, token = _create_user(api, "rbac_multi", "quality")
    resp = api.client.put(f"/api/access/users/{uid}/roles", json={"role_keys": ["sales"]})
    assert resp.status_code == 200, resp.text
    assert "sales:manage" in resp.json()["permissions"]
    resp = api.client.post(
        f"/api/sales-orders/{order_id}/status",
        json={"action": "submit"},
        headers=_headers(token),
    )
    assert resp.status_code == 200, resp.text

    # 回到销售账号：用户级 deny sales:manage 后内联检查应拒绝
    sales_id = _user_id(api, "sales")
    denied = api.client.put(
        f"/api/access/users/{sales_id}/grants",
        json={"grants": [{"permission": "sales:manage", "effect": "deny", "reason": "测试"}]},
    )
    assert denied.status_code == 200, denied.text
    db = api.session()
    try:
        second = SalesOrder(
            order_no="SO-RBAC-002",
            customer_id=api.customer_id,
            status="draft",
            order_date=datetime.now(),
            total_amount=50.0,
            created_by="sales",
        )
        db.add(second)
        db.commit()
        second_id = second.id
    finally:
        db.close()
    resp = api.client.post(
        f"/api/sales-orders/{second_id}/status",
        json={"action": "submit"},
        headers=_headers(api.sales_token),
    )
    assert resp.status_code == 403, resp.text


def test_multi_role_scope_union_and_user_rule_tightening(api):
    client = api.client
    sales_id = _user_id(api, "sales")
    # 另一位销售的单据
    db = api.session()
    try:
        other = SalesOrder(
            order_no="SO-RBAC-OTHER",
            customer_id=api.customer_id,
            status="confirmed",
            order_date=datetime.now(),
            total_amount=888.0,
            created_by="other_sales",
        )
        db.add(other)
        db.commit()
        other_id = other.id
    finally:
        db.close()

    # 纯销售 own 范围：看不到别人的订单，即使伪造 created_by 参数
    listed = client.get(
        "/api/sales-orders",
        params={"created_by": "other_sales", "page_size": 100},
        headers=_headers(api.sales_token),
    )
    assert listed.status_code == 200, listed.text
    assert all(row["created_by"] != "other_sales" for row in listed.json()["items"])
    assert client.get(f"/api/sales-orders/{other_id}", headers=_headers(api.sales_token)).status_code == 403

    # 附加 warehouse 角色（data_scope=all）：多角色范围取并集 → all
    roles = client.put(f"/api/access/users/{sales_id}/roles", json={"role_keys": ["warehouse"]})
    assert roles.status_code == 200, roles.text
    assert roles.json()["data_scope"] == "all"
    me = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert me["data_scope"] == "all"
    assert "inbound:view" in me["permissions"]
    listed = client.get("/api/sales-orders", params={"page_size": 100}, headers=_headers(api.sales_token))
    assert listed.status_code == 200
    assert any(row["id"] == other_id for row in listed.json()["items"])
    assert client.get(f"/api/sales-orders/{other_id}", headers=_headers(api.sales_token)).status_code == 200

    # 用户级规则优先：显式 own 重新收紧，立即生效
    saved = client.put(
        "/api/data-scope/rules",
        json={
            "subject_type": "user",
            "subject": "sales",
            "reason": "RBAC 测试收紧",
            "items": [{"resource": "sales", "scope_type": "own"}],
        },
    )
    assert saved.status_code == 200, saved.text
    me = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert me["data_scope"] == "own"
    listed = client.get("/api/sales-orders", params={"page_size": 100}, headers=_headers(api.sales_token)).json()
    assert all(row["id"] != other_id for row in listed["items"])
    assert client.get(f"/api/sales-orders/{other_id}", headers=_headers(api.sales_token)).status_code == 403
    effective = client.get("/api/data-scope/effective", headers=_headers(api.sales_token)).json()
    sales_item = next(item for item in effective["items"] if item["resource"] == "sales")
    assert sales_item["scope_type"] == "own" and sales_item["source"] == "user"

    # 清理：清空附加角色 + 删除用户级规则
    client.put(f"/api/access/users/{sales_id}/roles", json={"role_keys": []})
    client.put(
        "/api/data-scope/rules",
        json={
            "subject_type": "user",
            "subject": "sales",
            "reason": "RBAC 测试清理",
            "items": [{"resource": "sales", "scope_type": ""}],
        },
    )


def test_bom_default_all_and_explicit_scope_helper(api):
    db = api.session()
    try:
        sales = db.query(User).filter_by(username="sales").one()
        # BOM 未显式配置：默认 all（销售/生产既有的 bom:view 不会回归）
        rule = data_scope_service.load_rule(db, sales, "bom")
        assert rule["scope_type"] == "all" and rule["source"] == "default"

        own_bom = BillOfMaterials(
            bom_no="BOM-RBAC-OWN", product_id=api.product_id, name="自己的", created_by="sales"
        )
        other_bom = BillOfMaterials(
            bom_no="BOM-RBAC-OTHER", product_id=api.product_id, name="别人的", created_by="other"
        )
        db.add_all([own_bom, other_bom])
        db.flush()
        # 显式用户级 own 规则：列表 SQL 过滤与详情 ensure 都只允许自己的 BOM
        db.add(
            DataScopeRule(
                tenant_id="default", subject_type="user", subject="sales",
                resource="bom", scope_type="own",
            )
        )
        db.commit()
        stmt = data_scope_service.apply(
            db, sales, "bom", select(BillOfMaterials), owner_col=BillOfMaterials.created_by
        )
        visible = db.scalars(stmt).all()
        assert {row.bom_no for row in visible} == {"BOM-RBAC-OWN"}
        data_scope_service.ensure(db, sales, "bom", action="查看", owner=own_bom.created_by)
        with pytest.raises(HTTPException) as exc:
            data_scope_service.ensure(db, sales, "bom", action="查看", owner=other_bom.created_by)
        assert exc.value.status_code == 403

        # 仓库范围 helper：配置了允许仓库后，无参/越权仓库都 403，命中才放行
        wh1 = Warehouse(code="RBAC-W1", name="RBAC 仓 1", is_active=True)
        wh2 = Warehouse(code="RBAC-W2", name="RBAC 仓 2", is_active=True)
        db.add_all([wh1, wh2])
        db.flush()
        db.add(
            DataScopeRule(
                tenant_id="default", subject_type="user", subject="rbac_wh",
                resource="inventory", scope_type="warehouse", warehouse_ids=str(wh1.id),
            )
        )
        db.commit()
        wh_user = User(
            username="rbac_wh", hashed_password="x", full_name="仓管", role="warehouse", is_active=True
        )
        db.add(wh_user)
        db.commit()
        assert data_scope_service.ensure_warehouse_access(db, wh_user, wh1.id) == wh1.id
        for bad in (None, wh2.id):
            with pytest.raises(HTTPException) as exc:
                data_scope_service.ensure_warehouse_access(db, wh_user, bad)
            assert exc.value.status_code == 403
        assert data_scope_service.ensure_warehouse_access(db, db.query(User).filter_by(username="admin").one(), None) is None
    finally:
        db.close()


def test_field_permissions_follow_effective_permissions_and_cache(api):
    db = api.session()
    try:
        sales = db.query(User).filter_by(username="sales").one()
        access_control.attach_effective_context(db, sales)
        assert not user_has_permission(sales, "finance:view")
        keys = {item["field_key"] for item in field_service.user_fields(db, sales, "bom")}
        assert "bom_no" in keys
        # 敏感成本字段：销售无 finance/purchase/inventory 权限 → 不可见
        assert "material_cost_total" not in keys
        record = {
            "id": 1,
            "bom_no": "BOM-RBAC-1",
            "name": "测试 BOM",
            "material_cost_total": 321.5,
            "item_count": 1,
            "items": [{"product_sku": "SKU-1001", "quantity": 2, "cost_price": 100.0, "amount": 200.0}],
        }
        narrowed = field_service.narrow_record(db, sales, "bom", dict(record))
        assert "material_cost_total" not in narrowed
        assert narrowed["items"][0].get("cost_price") is None
        assert narrowed["items"][0]["quantity"] == 2
    finally:
        db.close()

    # 管理员授予 sales 用户 finance:view（用户级 allow）→ 下一请求敏感成本字段立即可见
    sales_id = _user_id(api, "sales")
    saved = api.client.put(
        f"/api/access/users/{sales_id}/grants",
        json={"grants": [{"permission": "finance:view", "effect": "allow"}]},
    )
    assert saved.status_code == 200, saved.text
    db = api.session()
    try:
        sales = db.query(User).filter_by(username="sales").one()
        access_control.attach_effective_context(db, sales)
        keys = {item["field_key"] for item in field_service.user_fields(db, sales, "bom")}
        assert "material_cost_total" in keys
        narrowed = field_service.narrow_record(db, sales, "bom", {"bom_no": "X", "material_cost_total": 5.0, "items": [{"cost_price": 1.0, "quantity": 3}]})
        assert narrowed["material_cost_total"] == 5.0
    finally:
        db.close()

    # 字段配置收紧：管理员（运行期字段权限行）禁止 material_cost_total → 立即生效（缓存签名失效）
    db = api.session()
    try:
        admin = db.query(User).filter_by(username="admin").one()
        access_control.attach_effective_context(db, admin)
        before = {item["field_key"] for item in field_service.user_fields(db, admin, "bom")}
        assert "material_cost_total" in before
        row = BusinessFieldPermission(
            tenant_id="default", module_key="bom", field_key="material_cost_total",
            subject_type="user", subject="admin", can_view=False,
        )
        db.add(row)
        db.commit()
        after = {item["field_key"] for item in field_service.user_fields(db, admin, "bom")}
        assert "material_cost_total" not in after
        # 修改既有行同样立即使缓存失效（updated_at 签名变化）
        row.can_view = True
        row.updated_at = datetime.now() + timedelta(seconds=2)
        db.commit()
        reopened = {item["field_key"] for item in field_service.user_fields(db, admin, "bom")}
        assert "material_cost_total" in reopened
        db.delete(row)
        db.commit()
        field_service.invalidate_cache()
    finally:
        db.close()


def test_preview_endpoint_admin_only_and_readonly(api):
    client = api.client
    sales_id = _user_id(api, "sales")
    preview = client.get(f"/api/access/users/{sales_id}/preview")
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["preview"] is True and data["readonly"] is True and data["impersonation"] is False
    assert "access_token" not in data and "token" not in data
    live = client.get("/api/auth/me", headers=_headers(api.sales_token)).json()
    assert set(data["permissions"]) == set(live["permissions"])
    assert data["data_scope"] == live["data_scope"]
    live_menu = _menu_pages(client.get("/api/auth/menus", headers=_headers(api.sales_token)).json())
    assert _menu_pages(data) == live_menu
    assert "finance-center" not in live_menu
    # pages[].allowed_actions 只包含该用户真正拥有的动作权限
    perms = set(data["permissions"])
    for page in data["pages"]:
        for action in page["allowed_actions"]:
            assert action["permission"] in perms

    # 授予 finance:view 后预览立即反映（仍不需要用户重新登录）
    client.put(
        f"/api/access/users/{sales_id}/grants",
        json={"grants": [{"permission": "finance:view", "effect": "allow"}]},
    )
    refreshed = client.get(f"/api/access/users/{sales_id}/preview").json()
    assert "finance:view" in refreshed["permissions"]
    assert "finance-center" in _menu_pages(refreshed)
    client.put(f"/api/access/users/{sales_id}/grants", json={"grants": []})

    # 非管理员不能调用预览/管理接口
    assert client.get(
        f"/api/access/users/{sales_id}/preview", headers=_headers(api.sales_token)
    ).status_code == 403


def test_non_admin_role_cannot_be_granted_wildcard(api):
    """编辑角色同样不能把 "*" 通配权限赋给非系统管理员角色。"""
    client = api.client
    roles = client.get("/api/access/roles").json()["items"]
    assert any(row["role_key"] == "sales" for row in roles)
    rejected = client.put("/api/access/roles/sales", json={"permissions": ["*"]})
    assert rejected.status_code == 400, rejected.text
    sales_role = next(row for row in client.get("/api/access/roles").json()["items"] if row["role_key"] == "sales")
    assert "*" not in sales_role["permissions"]
    assert "sales:view" in sales_role["permissions"]
