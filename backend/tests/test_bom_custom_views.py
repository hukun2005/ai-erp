"""BOM 列视图：个人/角色/企业公共范围、默认优先级、复制/重命名/删除与权限裁剪。"""
from __future__ import annotations

from sqlalchemy import select

from app.main import app
from app.models import AuditLog
from app.routers import bom_custom

if not any(getattr(route, "path", "").startswith("/api/bom-custom") for route in app.routes):
    app.include_router(bom_custom.router)


def _create_field(client, **overrides):
    payload = {"code": "visible_note", "label": "可见备注", "field_type": "text"}
    payload.update(overrides)
    response = client.post("/api/bom-custom/fields", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_view_scopes_sanitization_default_duplicate_and_audit(api):
    client = api.client
    sales_headers = {"Authorization": f"Bearer {api.sales_token}"}
    _create_field(client, code="visible_note", label="可见自定义")
    _create_field(client, code="secret_note", label="隐藏自定义", visible_to_staff=False)

    # 管理员个人视图（sales 不应看到）
    admin_personal = client.post(
        "/api/bom-custom/views",
        json={"name": "管理员个人", "scope": "personal", "state": {"order": ["product_sku", "quantity"], "hidden": ["remark"]}},
    )
    assert admin_personal.status_code == 200, admin_personal.text
    admin_personal_id = admin_personal.json()["id"]

    # 角色视图：包含受保护列、未知列、隐藏字段与超界宽度，读取时按 staff 权限裁剪
    role_state = {
        "order": ["quantity", "product_sku", "cf_secret_note", "remark", "unknown_column", "cf_visible_note"],
        "hidden": ["product_sku", "quantity", "remark", "cf_secret_note", "unknown_column"],
        "widths": {"remark": 9999, "cf_secret_note": 240, "unknown_column": 100, "product_sku": 12},
        "fixed": ["product_sku", "cf_secret_note", "unknown_column"],
    }
    role_view_resp = client.post(
        "/api/bom-custom/views",
        json={"name": "销售拣货视图", "scope": "role", "role_key": "sales", "state": role_state, "is_default": True},
    )
    assert role_view_resp.status_code == 200, role_view_resp.text
    role_view = role_view_resp.json()
    assert role_view["scope"] == "role" and role_view["role_key"] == "sales"
    assert "cf_secret_note" in role_view["state"]["order"]  # 管理员写入时仍保存
    role_view_id = role_view["id"]

    # 企业公共视图
    common_resp = client.post(
        "/api/bom-custom/views",
        json={
            "name": "企业公共视图", "scope": "common", "is_default": True,
            "state": {"order": ["product_sku", "quantity", "remark"], "hidden": ["remark"], "widths": {"remark": 210}, "fixed": ["product_sku"]},
        },
    )
    assert common_resp.status_code == 200, common_resp.text
    common_id = common_resp.json()["id"]

    # 普通员工读取：只能看到个人 + 本角色 + 公共；角色视图状态已按权限裁剪
    staff_list_resp = client.get("/api/bom-custom/views", headers=sales_headers)
    assert staff_list_resp.status_code == 200, staff_list_resp.text
    staff_list = staff_list_resp.json()
    staff_ids = [item["id"] for item in staff_list["items"]]
    assert admin_personal_id not in staff_ids
    assert role_view_id in staff_ids and common_id in staff_ids
    staff_role = next(item for item in staff_list["items"] if item["id"] == role_view_id)
    state = staff_role["state"]
    assert "cf_secret_note" not in state["order"]
    assert "unknown_column" not in state["order"]
    assert "cf_visible_note" in state["order"]
    assert state["hidden"] == ["remark"]
    assert state["widths"] == {"remark": 800, "product_sku": 40}
    assert state["fixed"] == ["product_sku"]
    assert staff_role["can_edit"] is False
    # 默认优先级：角色默认先于公共默认
    assert staff_list["default_view_id"] == role_view_id
    # 管理员读取自己视图包含全部字段（包括隐藏字段）
    admin_list = client.get("/api/bom-custom/views").json()
    admin_role = next(item for item in admin_list["items"] if item["id"] == role_view_id)
    assert "cf_secret_note" in admin_role["state"]["order"]
    assert "cf_secret_note" in admin_role["state"]["fixed"]

    # 普通员工不能发布角色/公共视图，不能改管理员发布的视图，也不能复制别人的个人视图
    forbidden_role = client.post(
        "/api/bom-custom/views", json={"name": "越权角色", "scope": "role", "role_key": "sales", "state": {}}, headers=sales_headers,
    )
    assert forbidden_role.status_code == 403
    forbidden_common = client.post(
        "/api/bom-custom/views", json={"name": "越权公共", "scope": "common", "state": {}}, headers=sales_headers,
    )
    assert forbidden_common.status_code == 403
    assert client.put(f"/api/bom-custom/views/{role_view_id}", json={"name": "被篡改"}, headers=sales_headers).status_code == 403
    assert client.delete(f"/api/bom-custom/views/{common_id}", headers=sales_headers).status_code == 403
    assert client.post(f"/api/bom-custom/views/{admin_personal_id}/duplicate", headers=sales_headers).status_code == 404
    assert client.put(f"/api/bom-custom/views/{admin_personal_id}", json={"name": "篡改个人"}, headers=sales_headers).status_code == 403

    # 普通员工新建个人视图：提交的隐藏字段被后端剔除
    personal_resp = client.post(
        "/api/bom-custom/views",
        json={
            "name": "我的工作视图", "scope": "personal",
            "state": {
                "order": ["product_sku", "quantity", "cf_secret_note", "cf_visible_note"],
                "hidden": ["remark", "cf_secret_note"], "widths": {"cf_secret_note": 180, "cf_visible_note": 160},
                "fixed": ["product_sku", "cf_secret_note"],
            },
        },
        headers=sales_headers,
    )
    assert personal_resp.status_code == 200, personal_resp.text
    personal = personal_resp.json()
    assert personal["owner_id"] is not None
    assert "cf_secret_note" not in personal["state"]["order"]
    assert "cf_secret_note" not in personal["state"]["hidden"]
    assert "cf_secret_note" not in personal["state"]["widths"]
    assert "cf_secret_note" not in personal["state"]["fixed"]
    assert "cf_visible_note" in personal["state"]["order"]
    personal_id = personal["id"]
    # 同名冲突
    same_name = client.post(
        "/api/bom-custom/views", json={"name": "我的工作视图", "scope": "personal", "state": {}}, headers=sales_headers,
    )
    assert same_name.status_code == 409

    # 复制角色视图到个人（再次过滤状态）并重命名
    duplicate = client.post(f"/api/bom-custom/views/{role_view_id}/duplicate", headers=sales_headers)
    assert duplicate.status_code == 200, duplicate.text
    dup = duplicate.json()
    assert dup["scope"] == "personal"
    assert dup["name"] == "销售拣货视图 副本"
    assert "cf_secret_note" not in dup["state"]["order"]
    renamed = client.put(f"/api/bom-custom/views/{dup['id']}", json={"name": "我的拣货视图"}, headers=sales_headers)
    assert renamed.status_code == 200 and renamed.json()["name"] == "我的拣货视图"

    # 默认：个人默认优先于角色默认；取消后回落到角色默认
    set_personal_default = client.post(f"/api/bom-custom/views/{personal_id}/default", headers=sales_headers)
    assert set_personal_default.status_code == 200 and set_personal_default.json()["is_default"] is True
    assert client.get("/api/bom-custom/views", headers=sales_headers).json()["default_view_id"] == personal_id
    unset_personal = client.put(f"/api/bom-custom/views/{personal_id}", json={"is_default": False}, headers=sales_headers)
    assert unset_personal.status_code == 200 and unset_personal.json()["is_default"] is False
    assert client.get("/api/bom-custom/views", headers=sales_headers).json()["default_view_id"] == role_view_id

    # 管理员复制公共视图为个人，设置公共默认不影响角色默认；取消角色默认后回落公共
    assert client.post(f"/api/bom-custom/views/{role_view_id}/default", json={"is_default": False}).status_code == 200
    assert client.get("/api/bom-custom/views", headers=sales_headers).json()["default_view_id"] == common_id
    # 同一范围的默认互斥：新建第二个公共默认会清掉第一个
    second_common = client.post(
        "/api/bom-custom/views", json={"name": "公共二", "scope": "common", "is_default": True, "state": {}},
    )
    assert second_common.status_code == 200, second_common.text
    commons_after = client.get("/api/bom-custom/views").json()["items"]
    defaults = [item["id"] for item in commons_after if item["scope"] == "common" and item["is_default"]]
    assert defaults == [second_common.json()["id"]]
    assert client.get("/api/bom-custom/views", headers=sales_headers).json()["default_view_id"] == second_common.json()["id"]

    # 普通员工删除自己的个人视图；默认视图不存在后安全回落
    deleted = client.delete(f"/api/bom-custom/views/{personal_id}", headers=sales_headers)
    assert deleted.status_code == 200, deleted.text
    remaining_ids = [item["id"] for item in client.get("/api/bom-custom/views", headers=sales_headers).json()["items"]]
    assert personal_id not in remaining_ids and dup["id"] in remaining_ids

    db = api.session()
    logs = db.scalars(select(AuditLog).where(AuditLog.doc_type == "bom_grid_view").order_by(AuditLog.id)).all()
    actions = {log.action for log in logs}
    assert "新建 BOM 列视图" in actions
    assert "复制 BOM 列视图" in actions
    assert "重命名 BOM 列视图" in actions
    assert "设置 BOM 列视图默认" in actions
    assert "删除 BOM 列视图" in actions
    assert any(log.doc_id == personal_id and log.action_type == "delete" for log in logs)
    db.close()
