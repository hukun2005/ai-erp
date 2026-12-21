"""P0 业务操作权限 → 业务中心 / 菜单 / 标签自动联动。

真实 FastAPI 路由 + 临时 SQLite（同 conftest.api 夹具），不模拟前端菜单。覆盖：

- 统一映射覆盖全部现有权限，无遗漏、无未知权限、无重复映射项；
- 测试 A：无任何采购业务权限 → 不显示采购中心，后端 API 拒绝；
- 测试 B：仅有采购入库确认（purchase:receive）→ 采购中心自动显示，仅开放对应页面与操作；
- 测试 C：完整采购业务权限 → 完整显示授权范围；
- 测试 D：撤销最后一项采购权限 → 业务中心与菜单自动隐藏，接口立即拒绝；
- 测试 E：多角色权限并集合并，互不覆盖；
- 测试 F：临时授权到期后自动失效并重新计算；
- 测试 H：权限边界（创建 ≠ 审核、入库 ≠ 出库、只读所需信息 ≠ 修改/审核）。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app import nav, nav_mapping
from app.models import PurchaseOrder, User
from app.permissions import ALL_PERMISSIONS
from app.security import create_access_token

PURCHASE_CENTER = "purchase-center"


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(api, username: str, role: str = "guest") -> tuple[int, str]:
    db = api.session()
    try:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, create_access_token(user.id, user.username)
    finally:
        db.close()


def _set_grants(api, uid: int, grants: list[dict]):
    resp = api.client.put(f"/api/access/users/{uid}/grants", json={"grants": grants})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _allow(permission: str, expires_at: str | None = None, reason: str = "") -> dict:
    return {"permission": permission, "effect": "allow", "expires_at": expires_at, "reason": reason}


def _menus(api, token: str) -> dict:
    resp = api.client.get("/api/auth/menus", headers=_headers(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _pages(payload: dict) -> set[str]:
    return {page["name"] for group in payload["menu"] for page in group["pages"]}


def _page(payload: dict, name: str) -> dict:
    for group in payload["menu"]:
        for page in group["pages"]:
            if page["name"] == name:
                return page
    raise AssertionError(f"菜单未返回页面 {name}")


def _centers(payload: dict) -> dict[str, dict]:
    return {unit["center_key"]: unit for unit in payload.get("centers", [])}


def _visible_business_centers(payload: dict) -> set[str]:
    return {
        unit["center_key"]
        for unit in payload.get("centers", [])
        if unit.get("kind") == "center" and unit.get("visible")
    }


def _tabs(center: dict) -> dict[str, dict]:
    return {tab["tab_key"]: tab for tab in center.get("tabs", [])}


def _create_purchase_order(api, token: str | None = None) -> int:
    headers = _headers(token) if token else None
    resp = api.client.post(
        "/api/purchase-orders",
        headers=headers,
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 2, "unit_price": 10.0}],
        },
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def test_permission_center_mapping_covers_all_permissions():
    audit = nav_mapping.audit_mapping(ALL_PERMISSIONS)
    assert audit["unmapped_permissions"] == []
    assert audit["unknown_permissions"] == []
    assert audit["duplicate_entries"] == []
    assert audit["total_permissions"] == audit["mapped_permissions"] == len(set(ALL_PERMISSIONS))
    assert audit["center_count"] >= 10
    # 现有权限全部有中文标签，管理员配置页可读
    missing_labels = set(ALL_PERMISSIONS) - set(nav.PERMISSION_LABELS)
    assert not missing_labels, f"缺少中文标签：{sorted(missing_labels)}"
    # 每个业务中心至少映射一项现有权限（无权限页面除外）
    for unit in nav_mapping.centers_catalog():
        if unit["kind"] == "center":
            assert unit["permissions"], f"业务中心 {unit['center_key']} 没有任何映射权限"
        for perm in unit["permissions"]:
            assert perm in ALL_PERMISSIONS, f"{unit['center_key']} 映射了不存在的权限 {perm}"


def test_a_no_purchase_permission_hides_center_and_rejects_api(api):
    _uid, token = _create_user(api, "auto_none", "guest")
    payload = _menus(api, token)
    pages = _pages(payload)
    assert PURCHASE_CENTER not in pages
    centers = _centers(payload)
    purchase = centers["purchase"]
    assert purchase["visible"] is False
    assert purchase["trigger_permissions"] == []
    assert purchase["granted_count"] == 0
    assert "purchase" not in _visible_business_centers(payload)
    # 直接调用采购接口必须被后端拒绝
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 403
    assert (
        api.client.post(
            "/api/purchase-orders",
            headers=_headers(token),
            json={"supplier_id": api.supplier_id, "items": [{"product_id": api.material_id, "quantity": 1, "unit_price": 1}]},
        ).status_code
        == 403
    )


def test_b_partial_permission_auto_shows_center_and_only_granted_pages(api):
    uid, token = _create_user(api, "auto_partial", "guest")
    _set_grants(api, uid, [_allow("purchase:receive")])
    payload = _menus(api, token)
    pages = _pages(payload)
    # 管理员未配置任何标签权限，仅授予采购入库确认，采购中心自动显示
    assert PURCHASE_CENTER in pages
    page = _page(payload, PURCHASE_CENTER)
    assert "purchase:receive" in page["perms_any"]
    assert page["trigger_permissions"] == ["purchase:receive"]
    assert page["auto_visible"] is True
    centers = _centers(payload)
    purchase = centers["purchase"]
    assert purchase["visible"] is True
    assert purchase["trigger_permissions"] == ["purchase:receive"]
    assert purchase["granted_count"] == 1
    assert purchase["ungranted_operations"] and "purchase:approve" in purchase["ungranted_operations"]
    tabs = _tabs(purchase)
    assert tabs["orders"]["visible"] is True
    assert tabs["inquiries"]["visible"] is False
    assert tabs["requisitions"]["visible"] is False
    assert tabs["settlement"]["visible"] is False
    # 无权的其它业务中心不显示
    visible = _visible_business_centers(payload)
    assert {"sales", "finance", "system", "warehouse", "inventory"} & visible == set()
    # 允许读取完成入库确认所必需的采购单信息
    orders = api.client.get("/api/purchase-orders", headers=_headers(token))
    assert orders.status_code == 200, orders.text
    # 创建 / 编辑 / 删除采购订单必须被拒绝
    assert (
        api.client.post(
            "/api/purchase-orders",
            headers=_headers(token),
            json={"supplier_id": api.supplier_id, "items": [{"product_id": api.material_id, "quantity": 1, "unit_price": 1}]},
        ).status_code
        == 403
    )
    order_id = _create_purchase_order(api)
    assert api.client.put(f"/api/purchase-orders/{order_id}", headers=_headers(token), json={}).status_code == 403
    assert api.client.delete(f"/api/purchase-orders/{order_id}", headers=_headers(token)).status_code == 403
    assert (
        api.client.post(
            f"/api/purchase-orders/{order_id}/status",
            headers=_headers(token),
            json={"action": "approve"},
        ).status_code
        == 403
    )
    # 将订单准备为本人负责的已下单状态：采购入库确认允许执行
    db = api.session()
    try:
        order = db.get(PurchaseOrder, order_id)
        order.created_by = "auto_partial"
        order.status = "ordered"
        db.commit()
    finally:
        db.close()
    received = api.client.post(
        f"/api/purchase-orders/{order_id}/status",
        headers=_headers(token),
        json={"action": "receive"},
    )
    assert received.status_code == 200, received.text
    assert received.json()["status"] == "received"


def test_c_full_purchase_permissions_show_complete_authorized_scope(api):
    uid, token = _create_user(api, "auto_full_purchase", "guest")
    grants = [
        _allow("purchase:view"),
        _allow("purchase:manage"),
        _allow("purchase:approve"),
        _allow("purchase:receive"),
        _allow("requisition:view"),
        _allow("requisition:manage"),
        _allow("requisition:approve"),
        _allow("inbound:view"),
    ]
    _set_grants(api, uid, grants)
    payload = _menus(api, token)
    centers = _centers(payload)
    purchase = centers["purchase"]
    assert purchase["visible"] is True
    assert set(purchase["trigger_permissions"]) == {
        "purchase:view",
        "purchase:manage",
        "purchase:approve",
        "purchase:receive",
        "requisition:view",
        "requisition:manage",
        "requisition:approve",
    }
    tabs = _tabs(purchase)
    assert all(tabs[key]["visible"] for key in ("requisitions", "inquiries", "orders", "settlement"))
    # 未授权的其它业务中心仍然不可见（inbound:view 触发仓储中心属正常映射）
    visible = _visible_business_centers(payload)
    assert "purchase" in visible and "warehouse" in visible
    assert {"sales", "finance", "system", "partner", "bom", "production", "quality", "inventory", "ai"} & visible == set()
    # 未授权的销售接口仍然拒绝
    assert api.client.get("/api/sales-orders", headers=_headers(token)).status_code == 403


def test_d_revoking_last_purchase_permission_hides_center_immediately(api):
    uid, token = _create_user(api, "auto_revoke", "guest")
    _set_grants(api, uid, [_allow("purchase:receive")])
    assert PURCHASE_CENTER in _pages(_menus(api, token))
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 200
    # 撤销最后一项采购权限
    _set_grants(api, uid, [])
    payload = _menus(api, token)
    assert PURCHASE_CENTER not in _pages(payload)
    purchase = _centers(payload)["purchase"]
    assert purchase["visible"] is False
    assert purchase["trigger_permissions"] == []
    assert all(not tab["visible"] for tab in purchase["tabs"])
    # 旧 token 继续调用采购接口立即 403，不依赖重新登录
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 403


def test_e_multi_role_permissions_are_merged_without_overwrite(api):
    uid, token = _create_user(api, "auto_multi", "warehouse")
    # 仓管主角色 + 附加采购协作角色：仓管角色缺少 purchase:view，采购角色补齐；
    # 采购角色缺少 inbound:manage，仓管角色补齐，最终有效权限为并集。
    resp = api.client.put(f"/api/access/users/{uid}/roles", json={"role_keys": ["purchaser"]})
    assert resp.status_code == 200, resp.text
    payload = _menus(api, token)
    perms = set(payload["permissions"])
    assert {"inbound:manage", "inventory:view"} <= perms
    assert {"purchase:view", "purchase:manage", "supplier:manage"} <= perms
    visible = _visible_business_centers(payload)
    assert {"purchase", "warehouse"} <= visible
    assert {"finance", "system"} & visible == set()
    purchase = _centers(payload)["purchase"]
    assert {"purchase:view", "purchase:manage"} <= set(purchase["trigger_permissions"])
    tabs = _tabs(purchase)
    assert tabs["orders"]["visible"] is True and tabs["inquiries"]["visible"] is True
    # 多角色并集不因单个角色缺少某项权限而丢失另一个角色已获得的授权
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 200


def test_f_temporary_grant_expires_and_recalculates(api):
    uid, token = _create_user(api, "auto_temp", "guest")
    future = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    _set_grants(api, uid, [_allow("purchase:receive", expires_at=future, reason="临时支援入库")])
    payload = _menus(api, token)
    assert PURCHASE_CENTER in _pages(payload)
    assert _centers(payload)["purchase"]["visible"] is True
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 200
    # 授权到期（以已过期时间模拟）：下一次请求自动重新计算并隐藏采购中心
    past = (datetime.now() - timedelta(seconds=5)).isoformat(timespec="seconds")
    _set_grants(api, uid, [_allow("purchase:receive", expires_at=past, reason="临时支援入库")])
    payload = _menus(api, token)
    assert PURCHASE_CENTER not in _pages(payload)
    assert _centers(payload)["purchase"]["visible"] is False
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 403


def test_h_permission_boundaries_stay_independent(api):
    # 仅采购入库确认：可读所需信息，不可审核 / 编辑 / 创建 / 删除
    uid_receive, token_receive = _create_user(api, "auto_h_receive", "guest")
    _set_grants(api, uid_receive, [_allow("purchase:receive")])
    order_id = _create_purchase_order(api)
    for action in ("approve", "reject"):
        resp = api.client.post(
            f"/api/purchase-orders/{order_id}/status",
            headers=_headers(token_receive),
            json={"action": action},
        )
        assert resp.status_code in (403, 404), f"purchase:receive 不应允许 {action}: {resp.text}"
    assert (
        api.client.post(
            f"/api/purchase-orders/{order_id}/status",
            headers=_headers(token_receive),
            json={"action": "cancel"},
        ).status_code
        in (403, 404)
    )

    # 仅创建/管理权限（purchase:manage）：可以创建，但审核（purchase:approve）仍必须拒绝
    uid_manage, token_manage = _create_user(api, "auto_h_manage", "guest")
    _set_grants(api, uid_manage, [_allow("purchase:manage")])
    manage_order_id = _create_purchase_order(api, token_manage)
    db = api.session()
    try:
        order = db.get(PurchaseOrder, manage_order_id)
        order.status = "pending"
        db.commit()
    finally:
        db.close()
    approve = api.client.post(
        f"/api/purchase-orders/{manage_order_id}/status",
        headers=_headers(token_manage),
        json={"action": "approve"},
    )
    assert approve.status_code == 403, approve.text

    # 仅审核权限（purchase:approve）：不能创建采购订单
    uid_approve, token_approve = _create_user(api, "auto_h_approve", "guest")
    _set_grants(api, uid_approve, [_allow("purchase:approve")])
    assert (
        api.client.post(
            "/api/purchase-orders",
            headers=_headers(token_approve),
            json={"supplier_id": api.supplier_id, "items": [{"product_id": api.material_id, "quantity": 1, "unit_price": 1}]},
        ).status_code
        == 403
    )

    # 入库权限不能代替出库权限
    uid_inbound, token_inbound = _create_user(api, "auto_h_inbound", "guest")
    _set_grants(api, uid_inbound, [_allow("inbound:manage")])
    assert api.client.get("/api/inbounds", headers=_headers(token_inbound)).status_code == 200
    assert api.client.get("/api/outbounds", headers=_headers(token_inbound)).status_code == 403
    assert api.client.post("/api/outbounds", headers=_headers(token_inbound), json={}).status_code == 403


def test_explicit_deny_of_view_is_not_bypassed_by_operation_read_extension(api):
    uid, token = _create_user(api, "auto_deny_view", "guest")
    _set_grants(
        api,
        uid,
        [
            _allow("purchase:receive"),
            {"permission": "purchase:view", "effect": "deny", "expires_at": None, "reason": "禁止查看采购单"},
        ],
    )
    assert api.client.get("/api/purchase-orders", headers=_headers(token)).status_code == 403
    payload = _menus(api, token)
    # 仍持有 purchase:receive，采购中心按操作权限自动显示
    purchase = _centers(payload)["purchase"]
    assert purchase["visible"] is True
    # 但 purchase:view 被显式收回后采购订单只读接口已 403，对应内部标签必须隐藏
    assert _tabs(purchase)["orders"]["visible"] is False
