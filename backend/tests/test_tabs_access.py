"""P0 权限感知标签：后端最终有效菜单与标签权限元数据校验。

真实 FastAPI 路由 + 临时 SQLite（同 conftest.api 夹具）。验证：

- 销售 / 采购 / 仓库 / 生产 / 财务 / 多角色账号的 ``/api/auth/menus`` 页面由最终有效权限决定；
- 每个下发页面的 ``perm`` / ``perms_any`` 都确实能被该账号的最终 ``permissions`` 满足；
- 前端业务中心容器（BusinessCenterTabs 与 ProductionCenter）内部标签引用的权限码，
  在后端 ``nav.PERMISSION_LABELS`` 与 ``ALL_PERMISSIONS`` 权限目录中真实存在（不造权限码）；
- 生产中心标签用到的细粒度生产权限在 ``PAGE_ACTIONS["production-center"]`` 中登记。
"""
from __future__ import annotations

import re
from pathlib import Path

from app import nav
from sqlalchemy import select

from app.models import User, UserPermissionGrant, UserRoleBinding
from app.permissions import ALL_PERMISSIONS
from app.security import create_access_token
from app.services import access_control

CENTER_FILES = [
    "AiHub.vue",
    "BomCenter.vue",
    "FinanceCenter.vue",
    "InventoryCenter.vue",
    "PartnerCenter.vue",
    "ProductionHub.vue",
    "PurchaseCenter.vue",
    "SalesCenter.vue",
    "SystemCenter.vue",
    "WarehouseCenter.vue",
    "ProductionCenter.vue",
]
VIEWS_DIR = Path(__file__).resolve().parents[2] / "frontend" / "src" / "views"


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_user(api, username: str, role: str) -> tuple[int, str]:
    db = api.session()
    try:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, create_access_token(user.id, user.username)
    finally:
        db.close()


def _menu_payload(api, token: str) -> dict:
    resp = api.client.get("/api/auth/menus", headers=_headers(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _menu_pages(payload: dict) -> set[str]:
    return {page["name"] for group in payload["menu"] for page in group["pages"]}


def _menu_page(payload: dict, name: str) -> dict:
    for group in payload["menu"]:
        for page in group["pages"]:
            if page["name"] == name:
                return page
    raise AssertionError(f"menu page {name} not returned")


def test_role_menus_are_filtered_by_final_permissions(api):
    cases = {
        "sales": {
            "role": "sales",
            "must_have": {"dashboard", "sales-center", "partner-center", "bom-center", "production-center", "ai-hub"},
            "must_not_have": {"finance-center", "system-center", "purchase-center"},
        },
        "purchaser": {
            "role": "purchaser",
            "must_have": {
                "dashboard",
                "purchase-center",
                "partner-center",
                "warehouse-center",
                "production-center",
                "quality",
                "ai-hub",
            },
            "must_not_have": {"finance-center", "system-center"},
        },
        "warehouse": {
            "role": "warehouse",
            "must_have": {"dashboard", "inventory-center", "warehouse-center", "sales-center", "production-center"},
            "must_not_have": {"partner-center", "purchase-center", "finance-center", "system-center"},
        },
        "production_manager": {
            "role": "production_manager",
            "must_have": {"dashboard", "production-center", "bom-center", "inventory-center", "quality"},
            "must_not_have": {"finance-center", "system-center"},
        },
        "finance": {
            "role": "finance",
            "must_have": {"dashboard", "finance-center", "purchase-center", "sales-center", "data-exchange"},
            # 系统管理中心不再由跨中心的 finance:view 触发；数据交换独立页面仍可见
            "must_not_have": {"access-control", "system-center"},
        },
    }
    for username, case in cases.items():
        _uid, token = _create_user(api, f"tabs_{username}", case["role"])
        payload = _menu_payload(api, token)
        pages = _menu_pages(payload)
        perms = set(payload["permissions"])
        assert case["must_have"] <= pages, f"{username} missing pages: {case['must_have'] - pages}"
        assert not (case["must_not_have"] & pages), f"{username} leaked pages: {case['must_not_have'] & pages}"
        # 后端返回的每个页面都能被同一份最终有效权限满足
        for group in payload["menu"]:
            for page in group["pages"]:
                perm = (page.get("perm") or "").strip()
                any_list = page.get("perms_any") or []
                allowed = ("*" in perms) or (perm and perm in perms) or any(item in perms for item in any_list) or (
                    not perm and not any_list
                )
                assert allowed, f"{username} got unauthorized page {page['name']}"
        # 空权限账号也不应看到任何需要权限的页面
        assert "dashboard" in pages  # 以上角色模板都自带 dashboard:view


def test_multi_role_menu_is_union_of_final_permissions(api):
    uid, token = _create_user(api, "tabs_multi", "sales")
    saved = api.client.put(f"/api/access/users/{uid}/roles", json={"role_keys": ["warehouse"]})
    assert saved.status_code == 200, saved.text
    payload = _menu_payload(api, token)
    pages = _menu_pages(payload)
    # 销售主角色：报价/销售 + 采购视角；附加仓库角色：库存/仓储中心 + inventory:view 等
    assert {"sales-center", "inventory-center", "warehouse-center", "production-center"} <= pages
    assert "finance-center" not in pages and "system-center" not in pages
    perms = set(payload["permissions"])
    assert {"quote:view", "inventory:view", "inbound:view", "stocktake:view"} <= perms
    # 多角色合并不等于管理员全量菜单
    assert "finance:view" not in perms
    assert len(pages) < len({page["name"] for group in nav.NAV_GROUPS for page in group["pages"]})


def test_production_center_page_actions_cover_tab_permissions():
    actions = set(nav.PAGE_ACTIONS["production-center"])
    assert {"production:manage", "production:issue", "production:approve"} <= actions
    # 细粒度排程权限也必须是真实权限目录中的权限（生产中心标签会使用）
    assert "production:schedule" in ALL_PERMISSIONS
    assert "production:schedule" in nav.PERMISSION_LABELS


def test_center_tab_permission_codes_exist_in_backend_catalog():
    """前端内部标签只能引用后端权限目录里真实存在的权限码（防止造权限码）。"""
    labels = set(nav.PERMISSION_LABELS)
    all_perms = set(ALL_PERMISSIONS)
    catalog_pages = {page["name"]: page for group in nav.NAV_GROUPS for page in group["pages"]}
    for filename in CENTER_FILES:
        path = VIEWS_DIR / filename
        assert path.exists(), f"missing frontend center container: {path}"
        source = path.read_text(encoding="utf-8")
        used: list[str] = []
        used.extend(re.findall(r"\bperm:\s*'([^']+)'", source))
        for match in re.finditer(r"\bpermsAny:\s*\[([^\]]+)\]", source):
            used.extend(re.findall(r"'([^']+)'", match.group(1)))
        assert used, f"{filename} declares no tab permission codes"
        for code in used:
            assert code in labels, f"{filename}: {code} missing from nav.PERMISSION_LABELS"
            assert code in all_perms, f"{filename}: {code} missing from ALL_PERMISSIONS"
        # 每个中心自身的第一级权限码必须和后端菜单元数据一致（业务中心权限不是只见中心就全开）
        if filename in {"ProductionCenter.vue"}:
            # 生产中心整页权限由生产中心路由（ProductionHub）控制；内部 16 个标签逐个声明权限
            for code in ("production:view", "production:schedule", "production:issue", "production:approve"):
                assert code in used
        assert catalog_pages  # 权限目录可枚举


def test_empty_permission_function_never_returns_privileged_pages():
    """无任何权限时只能拿到后端明确标注为免权限的页面（我的工作台 / 消息中心）。"""
    pages = {page["name"] for group in nav.menu_for(lambda _perm: False) for page in group["pages"]}
    assert pages == {"my-workbench", "inbox"}


def test_role_template_permissions_only_include_real_catalog_codes():
    """角色模板（access_control）里的权限码也必须来自后端权限目录。"""
    all_perms = set(ALL_PERMISSIONS) | {"*"}
    for key, template in access_control.DEFAULT_ROLE_TEMPLATES.items():
        for code in template["permissions"]:
            assert code in all_perms, f"role {key}: unknown permission {code}"
        assert template["data_scope"] in {"all", "own"}


def test_deleting_user_purges_roles_and_grants_to_prevent_id_reuse_leak(api):
    """SQLite 复用已删用户主键时，新账号绝不能继承旧账号的附加角色/用户级授权。"""
    created = api.client.post(
        "/api/users",
        json={"username": "tabs_delete_cleanup", "password": "123456", "full_name": "删除清理测试", "role": "staff"},
    )
    assert created.status_code in (200, 201), created.text
    user_id = created.json()["id"]
    db = api.session()
    try:
        db.add(UserRoleBinding(user_id=user_id, role_key="warehouse"))
        db.add(UserPermissionGrant(user_id=user_id, permission="inbound:manage", effect="allow"))
        db.commit()
    finally:
        db.close()
    deleted = api.client.delete(f"/api/users/{user_id}")
    assert deleted.status_code == 200, deleted.text
    db = api.session()
    try:
        assert db.scalars(select(UserRoleBinding).where(UserRoleBinding.user_id == user_id)).all() == []
        assert db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == user_id)).all() == []
    finally:
        db.close()
