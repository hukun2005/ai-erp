"""BOM 企业自定义字段：CRUD、核心字段保护、类型/必填校验、引用删除与权限过滤。"""
from __future__ import annotations

from sqlalchemy import select

from app.main import app
from app.models import AuditLog
from app.routers import bom_custom

if not any(getattr(route, "path", "").startswith("/api/bom-custom") for route in app.routes):
    app.include_router(bom_custom.router)


def _create_bom(client, product_id: int, material_id: int):
    response = client.post(
        "/api/boms",
        json={"product_id": product_id, "name": "自定义字段测试 BOM", "items": [{"product_id": material_id, "quantity": 2}]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_field(client, **overrides):
    payload = {"code": "vendor_code", "label": "供应商编码", "field_type": "text"}
    payload.update(overrides)
    return client.post("/api/bom-custom/fields", json=payload)


def test_field_crud_core_protection_and_audit(api):
    client = api.client
    created = _create_field(client, label="供应商编码", default_value="SUP-001", required=False)
    assert created.status_code == 200, created.text
    field = created.json()
    assert field["code"] == "vendor_code"
    assert field["column_key"] == "cf_vendor_code"
    assert field["default_value"] == "SUP-001"
    field_id = field["id"]

    # 核心字段与保留字禁止覆盖，重复 code 冲突
    for code in ("quantity", "product_sku", "remark", "cf_vendor_code", "cf_x", "Bad-Code", "1abc"):
        response = _create_field(client, code=code, label="非法覆盖")
        assert response.status_code in (400, 409), (code, response.text)
    duplicate = _create_field(client)
    assert duplicate.status_code == 409

    # 选择型选项与默认值类型校验
    bad_select = _create_field(client, code="bad_select", label="空选项", field_type="select", options=[])
    assert bad_select.status_code == 400
    bad_default = _create_field(client, code="bad_default", label="错默认", field_type="select", options=["A"], default_value="B")
    assert bad_default.status_code == 400
    bad_type = _create_field(client, code="bad_type", label="错类型", field_type="json")
    assert bad_type.status_code == 400

    grade_field = _create_field(
        client, code="grade", label="物料等级", field_type="select", options=["A", "B"], default_value="A", sort_order=5,
    )
    assert grade_field.status_code == 200, grade_field.text

    # 修改标签/属性并停用，产生更新与停用审计（before/after）
    updated = client.put(f"/api/bom-custom/fields/{field_id}", json={"label": "供应商代码", "visible_to_staff": False})
    assert updated.status_code == 200, updated.text
    assert updated.json()["label"] == "供应商代码"
    assert updated.json()["visible_to_staff"] is False
    disabled = client.put(f"/api/bom-custom/fields/{field_id}", json={"status": "disabled"})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["status"] == "disabled"
    # code 不可变
    immutable = client.put(f"/api/bom-custom/fields/{field_id}", json={"code": "changed_code"})
    assert immutable.status_code == 400

    # 普通字段列表默认隐藏停用字段；管理员 include_disabled 可看到
    listed = client.get("/api/bom-custom/fields").json()
    assert all(item["id"] != field_id for item in listed["items"])
    assert listed["can_manage"] is True
    admin_listed = client.get("/api/bom-custom/fields?include_disabled=1").json()
    assert any(item["id"] == field_id and item["status"] == "disabled" for item in admin_listed["items"])

    db = api.session()
    logs = db.scalars(
        select(AuditLog).where(AuditLog.doc_type == "bom_custom_field", AuditLog.doc_no == "vendor_code").order_by(AuditLog.id)
    ).all()
    actions = [log.action for log in logs]
    assert "新建 BOM 自定义字段" in actions
    assert "更新 BOM 自定义字段" in actions
    assert "停用 BOM 自定义字段" in actions
    assert any(log.action_type == "update" and log.before_json and log.after_json for log in logs)

    # 无引用可删除，并留下 delete 审计
    deleted = client.delete(f"/api/bom-custom/fields/{field_id}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    delete_logs = db.scalars(
        select(AuditLog).where(AuditLog.doc_type == "bom_custom_field", AuditLog.action_type == "delete")
    ).all()
    assert any(log.doc_no == "vendor_code" for log in delete_logs)
    db.close()


def test_non_admin_cannot_manage_fields(api):
    client = api.client
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    response = client.post(
        "/api/bom-custom/fields",
        json={"code": "sales_field", "label": "销售可建字段"},
        headers=sales_headers,
    )
    assert response.status_code == 403
    created = _create_field(client, code="admin_only", label="管理员字段")
    assert created.status_code == 200
    field_id = created.json()["id"]
    assert client.put(f"/api/bom-custom/fields/{field_id}", json={"label": "改名"}, headers=sales_headers).status_code == 403
    assert client.delete(f"/api/bom-custom/fields/{field_id}", headers=sales_headers).status_code == 403


def test_values_type_required_validation_and_visibility(api):
    client = api.client
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    bom = _create_bom(client, api.product_id, api.material_id)
    item_id = bom["items"][0]["id"]

    fields = [
        {"code": "moq", "label": "最小起订量", "field_type": "number", "required": True},
        {"code": "unit_weight", "label": "单重", "field_type": "decimal"},
        {"code": "valid_from", "label": "生效日期", "field_type": "date"},
        {"code": "grade", "label": "等级", "field_type": "select", "options": ["A", "B"]},
        {"code": "tags", "label": "标签", "field_type": "multiselect", "options": ["加急", "易碎", "出口"]},
        {"code": "is_rohs", "label": "RoHS", "field_type": "bool"},
        {"code": "secret_note", "label": "内部密保备注", "field_type": "textarea", "visible_to_staff": False},
        {"code": "buyer_note", "label": "采购备注", "field_type": "textarea", "editable": False},
    ]
    for payload in fields:
        response = _create_field(client, **payload)
        assert response.status_code == 200, response.text

    base_values = {
        "moq": 10, "unit_weight": "1.25", "valid_from": "2026-12-19", "grade": "A",
        "tags": ["加急", "出口"], "is_rohs": True, "secret_note": "仅管理员可见的值",
    }
    # 类型错误
    for code, bad in (
        ("moq", "abc"), ("moq", 1.5), ("unit_weight", "1.2.3"), ("valid_from", "2026/12/19"),
        ("grade", "C"), ("tags", ["不存在"]), ("is_rohs", "也许"),
    ):
        payload = {**base_values, code: bad}
        response = client.put(f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": item_id, "values": payload}]})
        assert response.status_code == 400, (code, bad, response.text)
    # 必填缺失
    missing_required = {key: value for key, value in base_values.items() if key != "moq"}
    response = client.put(f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": item_id, "values": missing_required}]})
    assert response.status_code == 400
    assert "必填" in response.json()["detail"]
    # 不存在的字段 / 不属于该 BOM 的行
    unknown = client.put(
        f"/api/bom-custom/values/{bom['id']}",
        json={"items": [{"item_id": item_id, "values": {**base_values, "not_a_field": 1}}]},
    )
    assert unknown.status_code == 400
    wrong_item = client.put(f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": 999999, "values": base_values}]})
    assert wrong_item.status_code == 400

    saved = client.put(f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": item_id, "values": base_values}]})
    assert saved.status_code == 200, saved.text
    data = client.get(f"/api/bom-custom/values/{bom['id']}").json()
    assert data["values"][str(item_id)]["moq"] == 10
    assert data["values"][str(item_id)]["unit_weight"] == 1.25
    assert data["values"][str(item_id)]["valid_from"] == "2026-12-19"
    assert data["values"][str(item_id)]["tags"] == ["加急", "出口"]
    assert data["values"][str(item_id)]["is_rohs"] is True
    assert data["values"][str(item_id)]["secret_note"] == "仅管理员可见的值"
    # 只读字段不能在保存时被修改
    readonly = client.put(
        f"/api/bom-custom/values/{bom['id']}",
        json={"items": [{"item_id": item_id, "values": {**base_values, "buyer_note": "试图写入"}}]},
    )
    assert readonly.status_code == 400

    # 普通员工（sales 有 bom:view、无 bom:manage）：字段定义和值都不含不可见字段
    staff_fields = client.get("/api/bom-custom/fields", headers=sales_headers)
    assert staff_fields.status_code == 200, staff_fields.text
    staff_codes = {item["code"] for item in staff_fields.json()["items"]}
    assert "moq" in staff_codes
    assert "secret_note" not in staff_codes
    assert staff_fields.json()["can_manage"] is False
    staff_values = client.get(f"/api/bom-custom/values/{bom['id']}", headers=sales_headers)
    assert staff_values.status_code == 200
    staff_map = staff_values.json()["values"][str(item_id)]
    assert "secret_note" not in staff_map
    assert "仅管理员可见的值" not in staff_values.text
    # 普通员工无 bom:manage，不能写值
    denied = client.put(
        f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": item_id, "values": base_values}]}, headers=sales_headers,
    )
    assert denied.status_code == 403

    # 已有值的字段不能删除；停用后不能保存新值
    field_id = next(item["id"] for item in client.get("/api/bom-custom/fields?include_disabled=1").json()["items"] if item["code"] == "moq")
    in_use = client.delete(f"/api/bom-custom/fields/{field_id}")
    assert in_use.status_code == 409
    assert "已有 1 条" in in_use.json()["detail"]
    disabled = client.put(f"/api/bom-custom/fields/{field_id}", json={"status": "disabled"})
    assert disabled.status_code == 200
    after_disable = client.put(f"/api/bom-custom/values/{bom['id']}", json={"items": [{"item_id": item_id, "values": base_values}]})
    assert after_disable.status_code == 400
    # 内置默认值会体现在字段定义中
    default_field = _create_field(client, code="packing", label="包装", default_value="纸箱")
    assert default_field.status_code == 200
    assert default_field.json()["default_value"] == "纸箱"
