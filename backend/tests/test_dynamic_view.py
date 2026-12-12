"""动态业务视图与打印配置中心。

覆盖：字段注册与能力位、四级视图继承与锁定、字段权限（含敏感成本）、
动态列表/详情字段裁剪、独立打印字段选择、打印历史与快照、租户隔离、
AI 草稿在模型不可用时降级。
"""
from __future__ import annotations

from app.models import BusinessViewConfig, User
from app.security import create_access_token


def _token_for(api, username: str, role: str, department: str = "", position: str = "") -> str:
    db = api.session()
    try:
        user = User(
            username=username,
            hashed_password="x",
            full_name=username,
            role=role,
            is_active=True,
            department=department,
            position=position,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return create_access_token(user.id, user.username)
    finally:
        db.close()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_bom(client) -> dict:
    return client.post(
        "/api/boms",
        json={"product_id": 1, "name": "测试 BOM", "items": [{"product_id": 2, "quantity": 2}]},
    ).json()


def test_registry_sync_is_idempotent_and_fields_are_registered(api):
    client = api.client
    modules = client.get("/api/field-registry/modules").json()["modules"]
    assert any(item["key"] == "bom" for item in modules)

    first = client.post("/api/field-registry/sync")
    assert first.status_code == 200, first.text
    second = client.post("/api/field-registry/sync").json()
    assert second["created"] == 0
    assert second["unchanged"] >= 1

    payload = client.get("/api/field-registry/fields", params={"module_key": "bom"}).json()
    keys = {field["field_key"] for field in payload["fields"]}
    assert {"bom_no", "product_name", "item.quantity", "material_cost_total"} <= keys
    cost = next(field for field in payload["fields"] if field["field_key"] == "material_cost_total")
    assert cost["sensitive"] is True
    assert cost["source"].startswith("computed")


def test_cost_fields_not_visible_to_sales_role(api):
    client = api.client
    token = _token_for(api, "sales2", "sales")
    payload = client.get(
        "/api/field-registry/fields", params={"module_key": "bom"}, headers=_auth(token)
    ).json()
    keys = {field["field_key"] for field in payload["fields"]}
    assert "bom_no" in keys
    assert "material_cost_total" not in keys
    assert "item.cost_price" not in keys


def test_four_level_merge_and_locked_field(api):
    client = api.client
    sales_token = _token_for(api, "sales3", "sales", department="仓库部", position="仓管员")

    enterprise = client.post(
        "/api/view-config/views",
        json={
            "module_key": "bom",
            "level_type": "enterprise",
            "name": "企业标准",
            "columns": {"columns": ["bom_no", "product_name", "status"], "hidden": []},
            "locked_fields": ["bom_no"],
            "is_default": True,
        },
    )
    assert enterprise.status_code == 200, enterprise.text

    department = client.post(
        "/api/view-config/views",
        json={
            "module_key": "bom",
            "level_type": "department",
            "level_key": "仓库部",
            "name": "仓库视图",
            "columns": {"columns": ["bom_no", "product_name", "status", "item_count"], "hidden": []},
            "is_default": True,
        },
    )
    assert department.status_code == 200, department.text

    personal = client.post(
        "/api/view-config/views",
        json={
            "module_key": "bom",
            "level_type": "personal",
            "name": "我的视图",
            "columns": {"columns": ["bom_no"], "hidden": ["product_name", "bom_no"]},
            "is_default": True,
        },
        headers=_auth(sales_token),
    )
    assert personal.status_code == 200, personal.text

    effective = client.get(
        "/api/view-config/effective", params={"module_key": "bom"}, headers=_auth(sales_token)
    ).json()
    keys = [column["field_key"] for column in effective["columns"]]
    # 企业锁定的 BOM 编号不能被个人隐藏
    assert "bom_no" in keys
    # 个人隐藏的字段不再出现
    assert "product_name" not in keys
    # 部门新增的字段在企业默认之外，仍然继承下来
    assert "item_count" in keys
    levels = [layer["level_type"] for layer in effective["layers"]]
    assert levels == ["enterprise", "department", "personal"]


def test_switch_to_named_view_is_honored(api):
    client = api.client
    token = _token_for(api, "sales8", "sales")
    created = client.post(
        "/api/view-config/views",
        json={
            "module_key": "bom",
            "level_type": "personal",
            "name": "领料视图",
            "columns": {"columns": ["bom_no", "name"], "hidden": ["status", "item_count"]},
        },
        headers=_auth(token),
    )
    assert created.status_code == 200, created.text

    effective = client.get(
        "/api/view-config/effective",
        params={"module_key": "bom", "view_id": created.json()["id"]},
        headers=_auth(token),
    ).json()
    keys = [column["field_key"] for column in effective["columns"]]
    assert keys[:2] == ["bom_no", "name"]
    assert "status" not in keys and "item_count" not in keys
    assert effective["layers"][-1]["name"] == "领料视图"


def test_personal_cannot_manage_enterprise_view(api):
    client = api.client
    sales_token = _token_for(api, "sales4", "sales")
    response = client.post(
        "/api/view-config/views",
        json={"module_key": "bom", "level_type": "enterprise", "name": "越权"},
        headers=_auth(sales_token),
    )
    assert response.status_code == 403


def test_dynamic_list_and_detail_respect_field_permission(api):
    client = api.client
    bom = _make_bom(client)
    assert bom["id"]

    admin_rows = client.get("/api/dynamic-view/bom").json()
    assert admin_rows["total"] >= 1
    assert "material_cost_total" in admin_rows["rows"][0]["cells"]

    sales_token = _token_for(api, "sales5", "sales")
    sales_rows = client.get("/api/dynamic-view/bom", headers=_auth(sales_token)).json()
    assert sales_rows["total"] >= 1
    assert "material_cost_total" not in sales_rows["rows"][0]["cells"]
    assert "bom_no" in sales_rows["rows"][0]["cells"]

    detail = client.get(f"/api/dynamic-view/bom/{bom['id']}").json()
    group_keys = {group["key"] for group in detail["groups"]}
    assert "basic" in group_keys
    assert detail["items"]
    assert detail["item_columns"]

    # 原生 BOM 接口同样按字段权限裁剪：页面不展示 ≠ 接口可以返回
    admin_bom = client.get(f"/api/boms/{bom['id']}").json()
    assert admin_bom["items"][0]["cost_price"] is not None
    sales_bom = client.get(f"/api/boms/{bom['id']}", headers=_auth(sales_token)).json()
    assert "cost_price" not in sales_bom["items"][0]
    assert sales_bom["bom_no"] == admin_bom["bom_no"]


def test_print_field_selection_and_permission(api):
    client = api.client
    bom = _make_bom(client)
    finance_token = _token_for(api, "finance1", "finance")
    sales_token = _token_for(api, "sales6", "sales")

    payload = {
        "module_key": "bom",
        "biz_id": bom["id"],
        "fields": {
            "header": ["bom_no", "material_cost_total"],
            "items": ["item.product_sku", "item.quantity"],
        },
        "options": {"paper": "A4", "orientation": "portrait"},
    }
    ok = client.post("/api/print-center/pdf", json=payload, headers=_auth(finance_token))
    assert ok.status_code == 200, ok.text
    assert ok.content[:4] == b"%PDF"

    denied = client.post("/api/print-center/pdf", json=payload, headers=_auth(sales_token))
    assert denied.status_code == 403
    assert "material_cost_total" in denied.json()["detail"]

    history = client.get("/api/print-center/history").json()["items"]
    assert history
    detail = client.get(f"/api/print-center/history/{history[0]['id']}").json()
    assert detail["snapshot"]["header"]

    # 业务数据变化不影响已经归档的打印快照
    client.put(
        f"/api/boms/{bom['id']}",
        json={
            "product_id": bom["product_id"],
            "name": bom["name"],
            "version": "V2.0",
            "base_qty": 5,
            "status": "active",
            "items": [{"product_id": 2, "quantity": 9}],
        },
    )
    again = client.get(f"/api/print-center/history/{history[0]['id']}").json()
    assert again["snapshot"] == detail["snapshot"]


def test_print_template_versions_and_duplicate(api):
    client = api.client
    finance_token = _token_for(api, "finance2", "finance")
    created = client.post(
        "/api/print-center/templates",
        json={
            "module_key": "bom",
            "name": "BOM 成本版",
            "fields": {"header": ["bom_no", "material_cost_total"], "items": ["item.product_sku"]},
            "options": {"orientation": "landscape", "font_size": 10},
        },
        headers=_auth(finance_token),
    )
    assert created.status_code == 200, created.text
    template = created.json()
    assert template["level_type"] == "personal"
    assert template["options"]["orientation"] == "landscape"

    updated = client.put(
        f"/api/print-center/templates/{template['id']}",
        json={
            "module_key": "bom",
            "name": "BOM 成本版 v2",
            "fields": {"header": ["bom_no"], "items": ["item.product_sku", "item.quantity"]},
        },
        headers=_auth(finance_token),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2

    versions = client.get(
        f"/api/print-center/templates/{template['id']}/versions", headers=_auth(finance_token)
    ).json()["items"]
    assert len(versions) >= 2

    copy = client.post(
        f"/api/print-center/templates/{template['id']}/duplicate", json={}, headers=_auth(finance_token)
    )
    assert copy.status_code == 200, copy.text
    assert copy.json()["id"] != template["id"]

    removed = client.delete(
        f"/api/print-center/templates/{copy.json()['id']}", headers=_auth(finance_token)
    )
    assert removed.status_code == 200


def test_field_permission_can_restrict_role(api):
    client = api.client
    sales_token = _token_for(api, "sales7", "sales")
    saved = client.put(
        "/api/field-registry/permissions",
        json={
            "module_key": "bom",
            "field_key": "status",
            "subject_type": "role",
            "subject": "sales",
            "can_view": False,
            "can_print": False,
        },
    )
    assert saved.status_code == 200, saved.text

    effective = client.get(
        "/api/view-config/effective", params={"module_key": "bom"}, headers=_auth(sales_token)
    ).json()
    assert "columns" in effective, effective

    rows = client.get("/api/field-registry/permissions", params={"module_key": "bom"}).json()["items"]
    target = next(
        row for row in rows if row["field_key"] == "status" and row["subject"] == "sales"
    )
    assert client.delete(f"/api/field-registry/permissions/{target['id']}").status_code == 200

    restored = client.get(
        "/api/view-config/effective", params={"module_key": "bom"}, headers=_auth(sales_token)
    ).json()
    assert "status" in [column["field_key"] for column in restored["columns"]]


def test_tenant_isolation_for_view_config(api):
    db = api.session()
    try:
        db.add(
            BusinessViewConfig(
                tenant_id="other-tenant",
                module_key="bom",
                level_type="enterprise",
                level_key="",
                name="其他租户视图",
                columns_json={"columns": ["bom_no"]},
                is_default=True,
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()

    effective = api.client.get("/api/view-config/effective", params={"module_key": "bom"}).json()
    assert all(layer["name"] != "其他租户视图" for layer in effective["layers"])


def test_ai_draft_degrades_without_model(api):
    client = api.client
    response = client.post(
        "/api/view-config/ai/draft",
        json={"module_key": "bom", "kind": "view", "prompt": "仓库领料只看物料和数量"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["manual_fallback"] is True
    assert body["draft"] is None
