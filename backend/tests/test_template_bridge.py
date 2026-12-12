"""模板中心桥接测试：两套模板统一查看、迁移草案、转换与租户隔离。

约束：
- 旧模板（DocumentTemplate）不删除、不改写；
- 迁移草案只按字段标签匹配，匹配不上就进 unmatched，不补造字段；
- 打印模板仍按租户与层级可见性过滤。
"""
from __future__ import annotations

from app.models import BusinessPrintTemplate, DocumentTemplate, User
from app.security import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _legacy_template(db, doc_type="sales_order", name="销售订单原始模板"):
    row = DocumentTemplate(
        doc_type=doc_type,
        name=name,
        title=name,
        enabled=True,
        analysis={
            "fields": [
                {"label": "订单编号"},
                {"label": "客户名称"},
                {"label": "旧系统专用字段"},
            ]
        },
    )
    db.add(row)
    db.commit()
    return row


def test_unified_templates_include_both_sources(api):
    db = api.session()
    try:
        legacy = _legacy_template(db)
        legacy_id = legacy.id
    finally:
        db.close()

    created = api.client.post(
        "/api/print-center/templates",
        json={
            "module_key": "sales_order",
            "level_type": "personal",
            "name": "销售订单字段版",
            "fields": {"header": ["order_no"], "items": []},
        },
    )
    assert created.status_code == 200, created.text

    data = api.client.get("/api/template-center/templates?module_key=sales_order").json()
    sources = {item["source"] for item in data["items"]}
    assert {"document_center", "print_center"} <= sources
    assert data["summary"]["document_center"] >= 1
    assert data["summary"]["print_center"] >= 1
    legacy_item = next(item for item in data["items"] if item["source"] == "document_center")
    assert legacy_item["id"] == legacy_id
    assert legacy_item["module_key"] == "sales_order"
    assert legacy_item["print_ready"] is True
    assert legacy_item["tenant_scope"] == "shared"


def test_migration_draft_matches_registered_fields_and_reports_unmatched(api):
    db = api.session()
    try:
        legacy = _legacy_template(db)
        legacy_id = legacy.id
    finally:
        db.close()

    response = api.client.get(f"/api/template-center/migration/draft?template_id={legacy_id}")
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["module_key"] == "sales_order"
    assert "order_no" in draft["header"]
    assert "旧系统专用字段" in draft["unmatched"]
    assert draft["notes"]


def test_migration_convert_keeps_legacy_and_creates_print_template(api):
    db = api.session()
    try:
        legacy = _legacy_template(db)
        legacy_id = legacy.id
    finally:
        db.close()

    response = api.client.post(
        "/api/template-center/migration/convert",
        json={
            "template_id": legacy_id,
            "name": "销售订单（迁移）",
            "header": ["order_no"],
            "level_type": "personal",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["template"]["name"] == "销售订单（迁移）"
    assert result["template"]["options"]["legacy_template_id"] == legacy_id
    assert result["source"]["id"] == legacy_id

    db = api.session()
    try:
        # 旧模板仍在，转换只新增字段级模板
        assert db.get(DocumentTemplate, legacy_id) is not None
        rows = db.query(BusinessPrintTemplate).filter_by(name="销售订单（迁移）").all()
        assert len(rows) == 1
    finally:
        db.close()


def test_unmapped_legacy_doc_type_cannot_convert(api):
    db = api.session()
    try:
        legacy = _legacy_template(db, doc_type="quotation", name="销售报价单")
        legacy_id = legacy.id
    finally:
        db.close()

    draft = api.client.get(f"/api/template-center/migration/draft?template_id={legacy_id}")
    assert draft.status_code == 400

    convert = api.client.post(
        "/api/template-center/migration/convert",
        json={"template_id": legacy_id, "header": ["order_no"]},
    )
    assert convert.status_code == 400


def test_unified_list_does_not_leak_other_tenant_print_templates(api):
    db = api.session()
    try:
        other = User(
            username="tpl-other",
            hashed_password="x",
            full_name="其他租户",
            role="admin",
            tenant_id="tenant-b",
            is_active=True,
        )
        db.add(other)
        db.flush()
        db.add(
            BusinessPrintTemplate(
                tenant_id="tenant-b",
                module_key="sales_order",
                name="租户B专属模板",
                level_type="enterprise",
                fields_json={"header": ["order_no"], "items": []},
            )
        )
        db.commit()
        other_token = create_access_token(other.id, other.username)
    finally:
        db.close()

    default_items = api.client.get("/api/template-center/templates").json()["items"]
    assert all(item.get("name") != "租户B专属模板" for item in default_items)

    other_items = api.client.get(
        "/api/template-center/templates", headers=_auth(other_token)
    ).json()["items"]
    assert any(item.get("name") == "租户B专属模板" for item in other_items)
