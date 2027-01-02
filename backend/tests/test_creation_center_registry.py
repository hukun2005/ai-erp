"""统一业务创建中心：注册表权限、仓库入库权限一致性与用户级 deny/多角色即时生效。"""
from __future__ import annotations

from fastapi.routing import APIRoute

from app.main import app
from app.services import access_control, creation_center
from app.services import creation_center as service_module
from app.services.doc_import import registry as doc_import_registry


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _login(client, username: str, password: str = "123456") -> str:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _create_user(api, username: str, role: str) -> int:
    response = api.client.post(
        "/api/users",
        json={"username": username, "password": "123456", "full_name": username, "role": role},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _set_grants(api, user_id: int, grants: list[dict]) -> dict:
    response = api.client.put(f"/api/access/users/{user_id}/grants", json={"grants": grants})
    assert response.status_code == 200, response.text
    return response.json()


def _registry(client, token: str) -> dict:
    response = client.get("/api/creation-center/actions", headers=_headers(token))
    assert response.status_code == 200, response.text
    return response.json()


def _action(registry: dict, key: str) -> dict:
    return next((row for row in registry["actions"] if row["key"] == key), None)


def _route(path: str, method: str) -> APIRoute:
    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
                continue
            included = getattr(route, "original_router", None)
            if included is not None:
                yield from walk(included.routes)
                continue
            nested = getattr(route, "routes", None)
            if nested is not None:
                yield from walk(nested)

    for route in walk(app.routes):
        if route.path == path and method in route.methods:
            return route
    raise AssertionError(f"route not found: {method} {path}")


def _route_required_perms(route: APIRoute) -> set[str]:
    found: set[str] = set()

    def walk(dependant):
        call = getattr(dependant, "call", None)
        for perm in getattr(call, "required_perms", ()) or ():
            found.add(perm)
        for child in getattr(dependant, "dependencies", []) or []:
            walk(child)

    walk(route.dependant)
    return found


def _inbound_payload(api) -> dict:
    return {
        "supplier_id": api.supplier_id,
        "warehouse_id": api.warehouse_id,
        "location_id": api.location_id,
        "remark": "创建中心测试入库",
        "items": [
            {"product_id": api.material_id, "quantity": 2, "unit_price": 10.0},
        ],
    }


def test_registry_returns_only_allowed_real_actions_with_required_fields(api):
    data = _registry(api.client, api.admin_token)
    assert data["actions"], "admin should see allowed creation actions"
    keys = {row["key"] for row in data["actions"]}
    assert {"sales_order", "quotation", "sales_return", "purchase_order", "purchase_return", "requisition",
            "inquiry", "inbound", "outbound", "transfer", "stocktake", "stock_adjustment",
            "production_order", "bom", "product", "customer", "supplier", "invoice",
            "payable_payment", "receivable_payment", "voucher", "inventory_import"} <= keys
    # 登记收款已接入 ?new=1（弹窗内支持独立选择客户）；所有真实动作均可手动或导入创建
    assert keys == {action["key"] for action in creation_center.ACTIONS}
    receivable = _action(data, "receivable_payment")
    assert receivable["manual_allowed"] is True
    assert receivable["manualRoute"] == "/receivables"
    assert receivable["query"] == {"new": "1"}

    required = {
        "key", "label", "icon", "center", "group", "manualRoute", "query",
        "manualPermission", "importSupported", "importModuleDocType", "importPermission",
        "draftSupported", "requiresApproval", "requiresConfirm", "quickCreate",
        "allowed", "denied_reason", "manual_allowed", "import_allowed",
    }
    for row in data["actions"]:
        assert required <= set(row), (row["key"], required - set(row))
        assert row["allowed"] is True
        assert row["denied_reason"] == ""
        assert row["manual_allowed"] or row["import_allowed"]

    # 已接入 ?new=1 的页面现在全部可用；报价手动表单接入后手动+导入都返回
    assert "transfer" in keys
    assert "stock_adjustment" in keys
    assert "production_order" in keys
    quotation = _action(data, "quotation")
    assert quotation["manual_allowed"] is True
    assert quotation["import_allowed"] is True
    assert quotation["manual_denied_reason"] == ""
    purchase_return = _action(data, "purchase_return")
    assert purchase_return["manual_allowed"] is True
    assert purchase_return["query"] == {"new": "1", "kind": "purchase"}
    inventory_import = _action(data, "inventory_import")
    assert inventory_import["manual_allowed"] is False
    assert inventory_import["import_allowed"] is True
    # 入库动作的导入支持情况与 doc_import registry 实时值一致（inbound 由导入通道提供方决定）
    inbound = _action(data, "inbound")
    assert inbound["manual_allowed"] is True
    assert inbound["manualRoute"] == "/inbounds"
    assert inbound["query"] == {"new": "1"}
    assert inbound["importSupported"] is bool(doc_import_registry.module_meta("inbound").get("supported"))


def test_registry_hides_everything_for_staff_and_never_leaks_unauthorized_types(api):
    staff_id = _create_user(api, "cc_staff", "staff")
    token = _login(api.client, "cc_staff")
    data = _registry(api.client, token)
    assert data["actions"] == []
    # 直接调用后端创建接口仍按原权限拒绝
    denied = api.client.post("/api/inbounds", json=_inbound_payload(api), headers=_headers(token))
    assert denied.status_code == 403

    # 用户级 grant 立即生效（无需重新登录）：销售查看 + 销售新建 + 文档导入
    updated = _set_grants(
        api,
        staff_id,
        [
            {"permission": "sales:view", "effect": "allow", "reason": "e2e"},
            {"permission": "sales:manage", "effect": "allow", "reason": "e2e"},
            {"permission": "document:import", "effect": "allow", "reason": "e2e"},
        ],
    )
    assert "sales:manage" in updated["permissions"]
    after = _registry(api.client, token)
    keys = {row["key"] for row in after["actions"]}
    assert "sales_order" in keys
    assert "inbound" not in keys
    order = _action(after, "sales_order")
    assert order["manual_allowed"] is True
    assert order["import_allowed"] is True
    assert order["denied_reason"] == ""

    # 用户级 deny 优先于用户级 allow：sales:manage 被收回后动作立即消失
    _set_grants(
        api,
        staff_id,
        [
            {"permission": "sales:view", "effect": "allow"},
            {"permission": "document:import", "effect": "allow"},
            {"permission": "sales:manage", "effect": "deny", "reason": "revoked"},
        ],
    )
    after_deny = _registry(api.client, token)
    assert "sales_order" not in {row["key"] for row in after_deny["actions"]}
    blocked = api.client.post(
        "/api/sales-orders",
        json={"customer_id": api.customer_id, "items": [{"product_id": api.product_id, "quantity": 1, "unit_price": 10}]},
        headers=_headers(token),
    )
    assert blocked.status_code == 403


def test_warehouse_roles_match_inbound_router_and_can_create_inbound(api):
    # 路由声明与页面按钮一致：读 inbound:view，写/确认/删除均 inbound:manage
    assert _route_required_perms(_route("/api/inbounds", "POST")) == {"inbound:manage"}
    assert _route_required_perms(_route("/api/inbounds/{inbound_id}/status", "POST")) == {"inbound:manage"}
    assert _route_required_perms(_route("/api/inbounds", "GET")) == {"inbound:view"}

    templates = access_control.DEFAULT_ROLE_TEMPLATES
    for role_key in ("warehouse", "warehouse_manager"):
        perms = set(templates[role_key]["permissions"])
        assert {"inbound:view", "inbound:manage"} <= perms, role_key
    # 采购人员不得因本次审计/修复获得入库新建或采购管理之外的权限
    purchaser_perms = set(templates["purchaser"]["permissions"])
    assert "inbound:view" in purchaser_perms
    assert "inbound:manage" not in purchaser_perms
    assert "purchase:receive" not in purchaser_perms
    assert "purchase:approve" not in purchaser_perms

    warehouse_id = _create_user(api, "cc_wh", "warehouse")
    manager_id = _create_user(api, "cc_whm", "warehouse_manager")
    assert warehouse_id and manager_id
    wh_token = _login(api.client, "cc_wh")
    whm_token = _login(api.client, "cc_whm")

    for token, role_key in ((wh_token, "warehouse"), (whm_token, "warehouse_manager")):
        data = _registry(api.client, token)
        inbound = _action(data, "inbound")
        assert inbound is not None, role_key
        assert inbound["manual_allowed"] is True
        assert inbound["manualPermission"] == "inbound:manage"
        assert inbound["query"].get("new") == "1"
        # 智能导入是独立权限：仓库操作员模板没有 document:import，只显示手动 + 原因
        has_doc_import = role_key == "warehouse_manager"
        assert inbound["import_allowed"] is has_doc_import
        if not has_doc_import:
            assert "document:import" in inbound["import_denied_reason"]
        else:
            assert inbound["import_allowed"] is bool(inbound["importSupported"])

    # 有权限的仓库账号真实调用入库新建接口成功（不再出现「有入口无权限」）
    for token in (wh_token, whm_token):
        created = api.client.post("/api/inbounds", json=_inbound_payload(api), headers=_headers(token))
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["status"] == "draft"
        assert body["items"] and body["total_amount"] > 0

    # 用户级 deny inbound:manage 后，入口立即消失且 API 拒绝；allow 后恢复
    _set_grants(api, manager_id, [{"permission": "inbound:manage", "effect": "deny", "reason": "revoked"}])
    denied_registry = _registry(api.client, whm_token)
    assert "inbound" not in {row["key"] for row in denied_registry["actions"]}
    denied = api.client.post("/api/inbounds", json=_inbound_payload(api), headers=_headers(whm_token))
    assert denied.status_code == 403
    _set_grants(api, manager_id, [{"permission": "inbound:manage", "effect": "allow", "reason": "restored"}])
    restored = _registry(api.client, whm_token)
    assert _action(restored, "inbound")["manual_allowed"] is True
    created_again = api.client.post("/api/inbounds", json=_inbound_payload(api), headers=_headers(whm_token))
    assert created_again.status_code == 200, created_again.text


def test_create_approve_and_post_are_independent_permissions(api):
    # 采购人员有 purchase:manage 但没有 purchase:approve / purchase:receive
    _create_user(api, "cc_buyer", "purchaser")
    buyer_token = _login(api.client, "cc_buyer")
    created = api.client.post(
        "/api/purchase-orders",
        headers=_headers(buyer_token),
        json={
            "supplier_id": api.supplier_id,
            "items": [{"product_id": api.material_id, "quantity": 2, "unit_price": 20.0}],
        },
    )
    assert created.status_code == 200, created.text
    order_id = created.json()["id"]
    submitted = api.client.post(
        f"/api/purchase-orders/{order_id}/status", json={"action": "submit"}, headers=_headers(buyer_token)
    )
    assert submitted.status_code == 200, submitted.text
    # 无审批权限不能审批（即使有创建/提交权限）
    approve = api.client.post(
        f"/api/purchase-orders/{order_id}/status", json={"action": "approve"}, headers=_headers(buyer_token)
    )
    assert approve.status_code == 403, approve.text

    # 无过账权限不能过账：质检角色只有 inventory:view，没有 inventory:adjust
    admin_created = api.client.post(
        "/api/stock-adjustments",
        json={
            "adjust_type": "gain",
            "warehouse_id": api.warehouse_id,
            "reason": "测试过账权限",
            "items": [{"product_id": api.product_id, "quantity": 1, "unit_cost": 100.0}],
        },
    )
    assert admin_created.status_code == 200, admin_created.text
    adjustment_id = admin_created.json()["id"]
    _create_user(api, "cc_quality", "quality")
    quality_token = _login(api.client, "cc_quality")
    post = api.client.post(
        f"/api/stock-adjustments/{adjustment_id}/status", json={"action": "post"}, headers=_headers(quality_token)
    )
    assert post.status_code == 403, post.text


def test_multi_role_union_takes_effect_and_deny_beats_wildcard(api):
    multi_id = _create_user(api, "cc_multi", "quality")
    bound = api.client.put(
        f"/api/access/users/{multi_id}/roles", json={"role_keys": ["warehouse"]}
    )
    assert bound.status_code == 200, bound.text
    token = _login(api.client, "cc_multi")
    registry = _registry(api.client, token)
    keys = {row["key"] for row in registry["actions"]}
    assert "inbound" in keys
    inbound = _action(registry, "inbound")
    assert inbound["manual_allowed"] is True
    assert inbound["import_allowed"] is False  # 两个角色都没有 document:import
    assert "document:import" in inbound["import_denied_reason"]
    # quality 只给了 sales:view（不能新建销售订单）
    assert "sales_order" not in keys

    # 通配管理员账号被用户级 deny 收回 inbound:manage：动作消失且入库 API 403
    super_id = _create_user(api, "cc_admin2", "admin")
    super_token = _login(api.client, "cc_admin2")
    assert "inbound" in {row["key"] for row in _registry(api.client, super_token)["actions"]}
    _set_grants(api, super_id, [{"permission": "inbound:manage", "effect": "deny", "reason": "scope"}])
    after = _registry(api.client, super_token)
    assert "inbound" not in {row["key"] for row in after["actions"]}
    denied = api.client.post("/api/inbounds", json=_inbound_payload(api), headers=_headers(super_token))
    assert denied.status_code == 403
    # 其他权限仍在（deny 只精确收回被拒绝的权限键）
    assert "sales_order" in {row["key"] for row in after["actions"]}


def test_import_supported_and_reason_come_from_doc_import_registry(api, monkeypatch):
    meta = doc_import_registry.MODULES["inbound"]
    monkeypatch.setitem(meta, "supported", False)
    monkeypatch.setitem(meta, "reason", "入库导入临时关闭（测试）")
    data = _registry(api.client, api.admin_token)
    inbound = _action(data, "inbound")
    # 手动通道仍独立可用；导入通道按 registry 实时关闭并展示原因
    assert inbound["manual_allowed"] is True
    assert inbound["importSupported"] is False
    assert inbound["import_allowed"] is False
    assert inbound["import_denied_reason"] == "入库导入临时关闭（测试）"

    monkeypatch.setitem(meta, "supported", True)
    monkeypatch.delitem(meta, "reason", raising=False)
    reopened = _action(_registry(api.client, api.admin_token), "inbound")
    assert reopened["importSupported"] is True
    assert reopened["import_allowed"] is True
    assert reopened["import_denied_reason"] == ""


def test_matrix_generator_uses_live_effective_permissions(api):
    markdown = service_module.build_matrix_markdown(api.session())
    assert "# 统一业务创建中心" in markdown
    assert "仓库管理员 warehouse_manager" in markdown
    assert "多角色：质检人员 quality + 仓库操作员 warehouse" in markdown
    assert "用户级 grant" in markdown
    assert "用户级 deny" in markdown
    # 管理员、仓库管理员、销售等关键行的数据由函数计算而非手写
    admin_rows = [line for line in markdown.splitlines() if line.startswith("| 管理员 admin |")]
    assert admin_rows
    assert "入库单" in admin_rows[0]
