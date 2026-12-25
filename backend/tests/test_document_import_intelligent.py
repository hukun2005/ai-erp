"""智能单据中心：表头表尾元数据、模板记忆、商品别名、往来单位匹配与草稿保护。"""
from __future__ import annotations

import datetime as dt
import io
import time

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.models import (
    Customer,
    DocumentImportTemplate,
    Product,
    PurchaseOrder,
)
from app.services.doc_import import tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def _save(workbook: Workbook) -> bytes:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_purchase_workbook(
    supplier: str = "上海精工机械有限公司",
    order_no: str = "PO-META-001",
    item_name: str = "不锈钢法兰",
    sku: str = "RM-2001",
    spec: str = "DN50",
    qty=2,
    price=10,
    footer: bool = True,
    extra_column: str = "",
    supplier_code: str = "",
) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "采购订单"
    sheet.append(["采购订单"])
    sheet.append(["供应商名称:", supplier, "单据编号:", order_no, "单据日期:", dt.date(2024, 5, 6)])
    headers = ["商品编码", "商品名称", "规格型号", "单位", "数量", "单价", "税率", "金额"]
    if extra_column:
        headers.append(extra_column)
    if supplier_code:
        headers.append("供应商商品编码")
    sheet.append(headers)
    try:
        amount = round(float(qty) * float(price), 2)
    except (TypeError, ValueError):
        amount = 0
    row = [sku, item_name, spec, "个", qty, price, 13, amount]
    if extra_column:
        row.append("扩展列值")
    if supplier_code:
        row.append(supplier_code)
    sheet.append(row)
    if footer:
        sheet.append(
            [
                "建立人员:",
                "田冲",
                "建立日期:",
                "2024-05-01",
                "审核人员:",
                "曾伟杰",
                "审核日期:",
                "2024-05-02",
            ]
        )
        sheet.append(
            [
                "最后更新人员:",
                "曾伟杰",
                "最后更新日期:",
                "2024-05-03",
                "合计数量:",
                str(qty),
                "合计金额:",
                str(amount),
            ]
        )
    return _save(workbook)


def upload(client, name: str, content: bytes, allow_duplicate: bool = False):
    data = {"allow_duplicate": "true"} if allow_duplicate else {}
    return client.post(
        "/api/document-import/upload",
        files=[("files", (name, content, "application/octet-stream"))],
        data=data,
    )


def wait_task(client, task_id: int, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    task = {}
    while time.time() < deadline:
        response = client.get("/api/document-import/tasks/%d" % task_id)
        assert response.status_code == 200, response.text
        task = response.json()
        if task["status"] in TERMINAL:
            return task
        time.sleep(0.05)
    raise AssertionError("任务未在 %.1f 秒内完成：%s" % (timeout, task))


def upload_and_wait(api, name: str, content: bytes, allow_duplicate: bool = False) -> dict:
    response = upload(api.client, name, content, allow_duplicate)
    assert response.status_code == 200, response.text
    task_id = response.json()["tasks"][0]["id"]
    task = wait_task(api.client, task_id)
    preview = api.client.get(
        "/api/document-import/tasks/%d/preview" % task_id, params={"page_size": 200}
    )
    assert preview.status_code == 200, preview.text
    task["rows"] = preview.json()["items"]
    return task


def metadata_map(task: dict) -> dict:
    payload = task.get("document_metadata") or {}
    return {item["key"]: item for item in payload.get("fields") or []}


def test_order_header_footer_metadata_and_draft_audit_protection(api):
    content = build_purchase_workbook()
    task = upload_and_wait(api, "purchase_meta.xlsx", content)
    assert task["status"] == "PREVIEW_READY", task
    assert task["module"] == "purchase_order"
    meta = metadata_map(task)
    assert meta["created_by"]["value"] == "田冲"
    assert meta["auditor"]["value"] == "曾伟杰"
    assert meta["audited_at"]["value"] == "2024-05-02"
    assert meta["updated_by"]["value"] == "曾伟杰"
    assert meta["updated_at"]["value"] == "2024-05-03"
    assert float(meta["total_quantity"]["value"]) == 2.0
    assert float(meta["total_amount"]["value"]) == 20.0
    # 表尾元数据行和合计行不能被当成商品明细
    rows = task["rows"]
    assert len(rows) == 1
    assert rows[0]["normalized"]["item.product_name"] == "不锈钢法兰"
    assert rows[0]["normalized"]["supplier_name"] == "上海精工机械有限公司"
    assert rows[0]["status"] == "ready", rows[0]

    response = api.client.post("/api/document-import/tasks/%d/commit" % task["id"], json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1 and body["failed"] == 0

    db = api.session()
    order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-META-001"))
    assert order is not None
    assert order.status == "draft"  # 导入不得绕过审核流程
    assert order.created_by == "admin"  # 当前 ERP 操作人，而不是历史人员
    assert "原单据审核人员：曾伟杰" in (order.ocr_raw or "")
    assert "原单据建立人员：田冲" in (order.ocr_raw or "")
    db.close()


def test_template_memory_reuse_change_detection_and_version(api):
    content = build_purchase_workbook(extra_column="货品代号X")
    first = upload_and_wait(api, "template_v1.xlsx", content)
    assert first["status"] == "PREVIEW_READY"
    segment = next(iter(first["mapping"]["segments"].values()))
    columns = {item["source"]: item["target"] for item in segment["columns"]}
    assert columns.get("货品代号X", "") == ""

    # 人工修正映射：把无法识别的列映射到商品编码，并学习模板版本 v1
    response = api.client.post(
        "/api/document-import/tasks/%d/remap" % first["id"],
        json={"overrides": {"采购订单": {"货品代号X": "item.sku"}}},
    )
    assert response.status_code == 200, response.text
    db = api.session()
    templates = db.scalars(select(DocumentImportTemplate)).all()
    assert len(templates) == 1
    template = templates[0]
    assert template.module == "purchase_order"
    assert template.version == 1
    assert template.partner_name == "上海精工机械有限公司"
    assert "item.sku" in template.columns_json
    layout = template.layout_json
    assert "header_row" in layout and "detail_start_row" in layout
    db.close()

    # 同供应商同格式再次上传：无需重新配置，自动套用模板
    second_content = build_purchase_workbook(
        order_no="PO-META-002", qty=3, extra_column="货品代号X"
    )
    second = upload_and_wait(api, "template_v2.xlsx", second_content)
    assert second["status"] == "PREVIEW_READY"
    segment = next(iter(second["mapping"]["segments"].values()))
    assert segment["template"]["status"] == "applied"
    assert segment["template"]["version"] == 1
    columns = {item["source"]: item for item in segment["columns"]}
    assert columns["货品代号X"]["target"] == "item.sku"
    assert columns["货品代号X"]["source_type"] == "template"
    assert second["rows"][0]["status"] == "ready", second["rows"][0]

    # 同供应商但表结构变化：不强行套用旧模板，提示人工确认
    changed_content = build_purchase_workbook(
        order_no="PO-META-003", extra_column="货品代号Y"
    )
    changed = upload_and_wait(api, "template_v3.xlsx", changed_content)
    assert changed["status"] == "PREVIEW_READY"
    segment = next(iter(changed["mapping"]["segments"].values()))
    assert segment["template"]["status"] == "changed"
    assert any("模板结构已变化" in warning for warning in segment["warnings"])
    columns = {item["source"]: item for item in segment["columns"]}
    assert columns["货品代号Y"]["target"] == ""

    # 人工修正后模板版本升级
    response = api.client.post(
        "/api/document-import/tasks/%d/remap" % changed["id"],
        json={"overrides": {"采购订单": {"货品代号Y": "item.sku"}}},
    )
    assert response.status_code == 200, response.text
    db = api.session()
    templates = db.scalars(
        select(DocumentImportTemplate).where(DocumentImportTemplate.module == "purchase_order")
    ).all()
    assert len(templates) == 2
    versions = sorted(item.version for item in templates)
    assert versions == [1, 1]
    # 再次上传变化后的结构，应命中新模板并应用
    fourth = upload_and_wait(
        api,
        "template_v4.xlsx",
        build_purchase_workbook(order_no="PO-META-004", extra_column="货品代号Y"),
    )
    segment = next(iter(fourth["mapping"]["segments"].values()))
    assert segment["template"]["status"] == "applied"

    listed = api.client.get("/api/document-import/templates").json()["items"]
    assert len(listed) == 2
    assert all(item["layout"].get("header_row") for item in listed)


def test_template_version_bumps_when_same_structure_remapped_differently(api):
    content = build_purchase_workbook(extra_column="货品代号X")
    first = upload_and_wait(api, "template_same.xlsx", content)
    response = api.client.post(
        "/api/document-import/tasks/%d/remap" % first["id"],
        json={"overrides": {"采购订单": {"货品代号X": "item.sku"}}},
    )
    assert response.status_code == 200, response.text
    second = upload_and_wait(
        api,
        "template_same2.xlsx",
        build_purchase_workbook(order_no="PO-META-010", extra_column="货品代号X"),
    )
    response = api.client.post(
        "/api/document-import/tasks/%d/remap" % second["id"],
        json={"overrides": {"采购订单": {"货品代号X": "item.product_name"}}},
    )
    assert response.status_code == 200, response.text
    db = api.session()
    template = db.scalar(
        select(DocumentImportTemplate).where(DocumentImportTemplate.module == "purchase_order")
    )
    assert template.version == 2
    assert '"item.product_name"' in template.columns_json
    db.close()


def test_supplier_scoped_product_alias_manual_correction_disable_and_conflict(api):
    db = api.session()
    silicone = Product(
        sku="HM-X1",
        name="HM-X1型硅胶",
        spec="100ml",
        unit="瓶",
        product_type="raw_material",
        category="原料",
    )
    other = Product(
        sku="HM-X2",
        name="HM-X2型硅胶",
        spec="200ml",
        unit="瓶",
        product_type="raw_material",
        category="原料",
    )
    db.add_all([silicone, other])
    db.commit()
    silicone_id, other_id = silicone.id, other.id
    db.close()

    content = build_purchase_workbook(
        order_no="PO-ALIAS-001", sku="", item_name="HM-X1硅胶", spec="100ml", price=5
    )
    first = upload_and_wait(api, "alias1.xlsx", content)
    row = first["rows"][0]
    assert row["match"]["product"]["status"] != "matched"
    # 人工纠正匹配并记住叫法（供应商独立别名）
    response = api.client.post(
        "/api/document-import/tasks/%d/rows/%d/match" % (first["id"], row["id"]),
        json={"target": "product", "entity_id": silicone_id, "learn_alias": True},
    )
    assert response.status_code == 200, response.text
    matched = response.json()["row"]
    assert matched["status"] in ("ready", "warning"), matched
    assert not any(issue["level"] == "error" for issue in matched["issues"])
    assert matched["match"]["product"]["method"] == "人工确认"

    aliases = api.client.get("/api/document-import/aliases").json()["items"]
    assert len(aliases) == 1
    alias = aliases[0]
    assert alias["alias"] == "HM-X1硅胶"
    assert alias["product_id"] == silicone_id
    assert alias["supplier_name"] == "上海精工机械有限公司"
    assert alias["alias_type"] == "name"

    # 再次上传同供应商同叫法：自动按已确认别名匹配
    second = upload_and_wait(api, "alias2.xlsx", content, allow_duplicate=True)
    row2 = second["rows"][0]
    assert row2["match"]["product"]["status"] == "matched"
    assert row2["match"]["product"]["entity_id"] == silicone_id
    assert "已确认别名" in row2["match"]["product"]["method"]
    assert row2["status"] in ("ready", "warning")

    # 冲突检测：同一别名指向其他商品且不允许覆盖时返回 conflict
    conflict = api.client.post(
        "/api/document-import/aliases",
        json={
            "product_id": other_id,
            "alias": "HM-X1硅胶",
            "alias_type": "name",
            "supplier_name": "上海精工机械有限公司",
            "overwrite": False,
        },
    )
    assert conflict.status_code == 200
    assert conflict.json()["status"] == "conflict"
    # 人工纠正覆盖
    corrected = api.client.post(
        "/api/document-import/aliases",
        json={
            "product_id": other_id,
            "alias": "HM-X1硅胶",
            "alias_type": "name",
            "supplier_name": "上海精工机械有限公司",
            "overwrite": True,
        },
    )
    assert corrected.json()["status"] == "conflict_corrected"
    # 恢复为正确商品
    api.client.post(
        "/api/document-import/aliases",
        json={
            "product_id": silicone_id,
            "alias": "HM-X1硅胶",
            "alias_type": "name",
            "supplier_name": "上海精工机械有限公司",
        },
    )

    # 停用规则后不再自动匹配
    alias_id = aliases[0]["id"]
    response = api.client.post(
        "/api/document-import/aliases/%d/status" % alias_id, json={"status": "disabled"}
    )
    assert response.status_code == 200
    third = upload_and_wait(api, "alias3.xlsx", content, allow_duplicate=True)
    assert third["rows"][0]["match"]["product"]["status"] != "matched"
    # 启用后恢复
    api.client.post("/api/document-import/aliases/%d/status" % alias_id, json={"status": "active"})
    fourth = upload_and_wait(api, "alias4.xlsx", content, allow_duplicate=True)
    assert fourth["rows"][0]["match"]["product"]["entity_id"] == silicone_id


def test_supplier_code_alias_matches_before_name(api):
    db = api.session()
    product = Product(
        sku="HM-X1", name="HM-X1型硅胶", spec="100ml", unit="瓶", product_type="raw_material"
    )
    db.add(product)
    db.commit()
    product_id = product.id
    db.close()
    response = api.client.post(
        "/api/document-import/aliases",
        json={
            "product_id": product_id,
            "alias": "SUP-9988",
            "alias_type": "supplier_code",
            "supplier_name": "上海精工机械有限公司",
        },
    )
    assert response.status_code == 200 and response.json()["status"] == "saved"
    content = build_purchase_workbook(
        order_no="PO-CODE-001",
        sku="",
        item_name="完全不同的叫法",
        spec="100ml",
        supplier_code="SUP-9988",
    )
    task = upload_and_wait(api, "supplier_code.xlsx", content)
    row = task["rows"][0]
    assert row["match"]["product"]["status"] == "matched"
    assert row["match"]["product"]["entity_id"] == product_id
    assert row["match"]["product"]["method"] == "供应商商品编码一致"


def test_same_name_different_spec_does_not_auto_merge(api):
    db = api.session()
    db.add_all(
        [
            Product(sku="S-1", name="硅胶套管", spec="5mm", unit="米", product_type="raw_material"),
            Product(sku="S-2", name="硅胶套管", spec="10mm", unit="米", product_type="raw_material"),
        ]
    )
    db.commit()
    db.close()
    content = build_purchase_workbook(
        order_no="PO-SPEC-001", sku="", item_name="硅胶套管", spec="8mm"
    )
    task = upload_and_wait(api, "same_name_spec.xlsx", content)
    row = task["rows"][0]
    assert row["match"]["product"]["status"] == "conflict"
    assert "同名不同规格" in row["match"]["product"]["method"]
    assert row["status"] == "error"


def test_customer_credit_code_match_and_quick_create_supplier_backfill(api):
    db = api.session()
    customer = db.get(Customer, api.customer_id)
    customer.credit_code = "91330100MA2XXXXX01"
    db.commit()
    db.close()
    csv_content = (
        "客户名称,统一社会信用代码,联系人,电话\n"
        "杭州远航机电,91330100MA2XXXXX01,周经理,13900000000\n"
    ).encode("utf-8-sig")
    task = upload_and_wait(api, "customers.csv", csv_content)
    assert task["module"] == "customer"
    row = task["rows"][0]
    assert row["match"]["status"] == "matched"
    assert row["match"]["method"] == "统一社会信用代码一致"
    assert row["match"]["entity_id"] == api.customer_id

    # 采购订单找不到供应商时：快速新建档案 → 回填当前单据 → 生成草稿
    order_content = build_purchase_workbook(
        supplier="全新供应商有限公司", order_no="PO-QUICK-001"
    )
    order_task = upload_and_wait(api, "quick_supplier.xlsx", order_content)
    order_row = order_task["rows"][0]
    assert order_row["match"]["partner"]["status"] == "none"
    assert order_row["status"] == "error"

    created = api.client.post(
        "/api/suppliers",
        json={"name": "全新供应商有限公司", "contact": "李经理", "phone": "13700000001"},
    )
    assert created.status_code == 200, created.text
    new_supplier_id = created.json()["id"]
    matched = api.client.post(
        "/api/document-import/tasks/%d/rows/%d/match" % (order_task["id"], order_row["id"]),
        json={"target": "partner", "entity_id": new_supplier_id, "learn_alias": True},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["row"]["status"] in ("ready", "warning")
    response = api.client.post("/api/document-import/tasks/%d/commit" % order_task["id"], json={})
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
    db = api.session()
    order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-QUICK-001"))
    assert order is not None and order.supplier_id == new_supplier_id
    assert order.status == "draft"
    db.close()


def test_batch_upload_creates_independent_tasks(api):
    files = [
        ("files", ("batch_a.xlsx", build_purchase_workbook(order_no="PO-BATCH-001"), "application/octet-stream")),
        ("files", ("batch_b.xlsx", build_purchase_workbook(order_no="PO-BATCH-002"), "application/octet-stream")),
    ]
    response = api.client.post("/api/document-import/upload", files=files)
    assert response.status_code == 200, response.text
    created = response.json()["tasks"]
    assert len(created) == 2
    assert created[0]["batch_no"] == created[1]["batch_no"]
    for item in created:
        task = wait_task(api.client, item["id"])
        assert task["status"] == "PREVIEW_READY"
        preview = api.client.get(
            "/api/document-import/tasks/%d/preview" % item["id"], params={"page_size": 50}
        ).json()
        assert len(preview["items"]) == 1
        assert preview["items"][0]["status"] == "ready"


def test_unsupported_business_document_is_recognized_with_reason(api):
    csv_content = (
        "销售退货单\n"
        "单据编号:,XT-001\n"
        "客户名称:,杭州远航机电有限公司\n"
        "商品编码,商品名称,数量,单价,金额\n"
        "SKU-1001,冲击钻,1,150,150\n"
    ).encode("utf-8-sig")
    task = upload_and_wait(api, "sales_return.csv", csv_content)
    assert task["module"] == "return"
    assert task["module_label"] == "退货管理"
    assert task["supported"] is False
    warnings = ((task.get("parse") or {}).get("classification") or {}).get("warnings") or []
    assert any("退货" in warning and "暂不支持直接导入" in warning for warning in warnings)


def test_validation_suggestions_and_import_history_audit(api):
    # 数量非法：应给出可操作的修正建议，并允许只修正错误字段
    content = build_purchase_workbook(order_no="PO-VALID-001", qty="abc")
    task = upload_and_wait(api, "invalid_qty.xlsx", content)
    row = task["rows"][0]
    assert row["status"] == "error"
    assert row["issues"] and any(issue.get("suggestion") for issue in row["issues"])

    fixed = api.client.post(
        "/api/document-import/tasks/%d/rows/%d" % (task["id"], row["id"]),
        json={"values": {"item.quantity": 4, "item.unit_price": 10, "item.amount": 40}},
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["status"] == "ready"
    # 人工修改记录进入导入历史
    detail = api.client.get("/api/document-import/tasks/%d" % task["id"]).json()
    assert any(log["action"] == "update_row" for log in detail.get("audit_log") or [])

    # 重复单据：相同文件指纹默认先提示历史任务，不悄悄重复导入
    duplicate = upload(api.client, "invalid_qty_again.xlsx", content)
    assert duplicate.status_code == 200
    body = duplicate.json()
    assert body["tasks"] == []
    assert body["duplicates"] and body["duplicates"][0]["id"] == task["id"]

    # 允许重复后生成新任务，可查看原始文件与最终单据对应关系
    allowed = upload(api.client, "invalid_qty_again.xlsx", content, allow_duplicate=True)
    assert allowed.status_code == 200
    assert allowed.json()["tasks"][0]["duplicate_of"] == task["id"]
    file_response = api.client.get("/api/document-import/tasks/%d/file" % task["id"])
    assert file_response.status_code == 200
    assert file_response.content == content
