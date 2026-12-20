"""智能文档导入：入库单（解析 → 分类 inbound → 映射匹配 → 校验 → 创建草稿 → 库存不变 → 权限）。"""
from __future__ import annotations

import datetime as dt
import io
import time

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.models import (
    InboundItem,
    InboundOrder,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    StockBalance,
    StockLog,
    Supplier,
    User,
    UserPermissionGrant,
    Warehouse,
)
from app.security import create_access_token
from app.services.doc_import import classifier, dispatcher, registry, tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")
SUPPLIER = "上海精工机械有限公司"
WAREHOUSE = "主仓"
MATERIAL_SKU = "RM-2001"


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def xlsx_bytes(rows: list, title: str = "Sheet1") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def upload(client, name: str, content: bytes, headers: dict | None = None, module: str = "", allow_duplicate=False):
    data = {}
    if module:
        data["module"] = module
    if allow_duplicate:
        data["allow_duplicate"] = "true"
    return client.post(
        "/api/document-import/upload",
        files=[("files", (name, content, "application/octet-stream"))],
        data=data or None,
        headers=headers or {},
    )


def wait_task(client, task_id: int, headers: dict | None = None, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    task = {}
    while time.time() < deadline:
        response = client.get("/api/document-import/tasks/%d" % task_id, headers=headers or {})
        assert response.status_code == 200, response.text
        task = response.json()
        if task["status"] in TERMINAL:
            return task
        time.sleep(0.05)
    raise AssertionError("任务未在 %.1f 秒内完成：%s" % (timeout, task))


def preview_of(client, task_id: int, headers: dict | None = None) -> dict:
    response = client.get("/api/document-import/tasks/%d/preview" % task_id, headers=headers or {})
    assert response.status_code == 200, response.text
    return response.json()


def commit(client, task_id: int, headers: dict | None = None):
    return client.post(
        "/api/document-import/tasks/%d/commit" % task_id, json={"options": {}}, headers=headers or {}
    )


def make_user(api, username: str, role: str, grants: list | None = None) -> tuple[int, dict]:
    with api.session() as db:
        user = User(username=username, hashed_password="x", full_name=username, role=role, is_active=True)
        db.add(user)
        db.flush()
        for permission, effect in grants or []:
            db.add(
                UserPermissionGrant(
                    user_id=user.id,
                    permission=permission,
                    effect=effect,
                    reason="入库单文档导入测试",
                    granted_by="admin",
                )
            )
        db.commit()
        return user.id, {"Authorization": "Bearer %s" % create_access_token(user.id, user.username)}


def status_modules(client, headers: dict) -> dict:
    response = client.get("/api/document-import/status", headers=headers)
    assert response.status_code == 200, response.text
    return {item["key"]: item for item in response.json()["modules"]}


ITEM_HEADERS = ["商品编码", "商品名称", "规格", "单位", "数量", "单价", "批次号", "生产日期", "有效期", "备注"]


def inbound_xlsx(
    inbound_no: str,
    items: list | None = None,
    *,
    supplier: str = SUPPLIER,
    warehouse: str = WAREHOUSE,
    purchase_order_no: str = "",
    inbound_type: str = "采购入库",
    handler: str = "仓管员张三",
    receipt_date: str = "2026-12-20",
) -> bytes:
    """表头采用相邻单元格的「标签: 值」信息块（真实 Excel 模板的常见形态）。"""
    rows = [
        ["入库单号:", inbound_no, "入库日期:", receipt_date],
        ["供应商:", supplier, "入库仓库:", warehouse],
    ]
    meta = ["入库类型:", inbound_type, "经办人:", handler]
    if purchase_order_no:
        meta += ["关联采购订单:", purchase_order_no]
    rows.append(meta)
    rows.append(list(ITEM_HEADERS))
    for item in items or [
        [MATERIAL_SKU, "不锈钢法兰", "DN50", "个", 12, 38.5, "B-20261220", "2026-12-01", "2027-12-01", "首批到货"]
    ]:
        rows.append(list(item))
    return xlsx_bytes(rows, title="入库单")


def stock_snapshot(api, product_id: int) -> dict:
    with api.session() as db:
        balance = db.scalar(
            select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(StockBalance.product_id == product_id)
        )
        logs = db.scalar(select(func.count()).select_from(StockLog))
        product = db.get(Product, product_id)
        return {"balance": int(balance or 0), "logs": int(logs or 0), "stock_qty": int(product.stock_qty or 0)}


def test_inbound_classifier_matches_purchase_receipt_and_delivery_note_keywords():
    for title in ("入库单", "采购入库单", "送货单", "到货单"):
        segment = {
            "source": title,
            "headers": ["商品编码", "商品名称", "规格", "单位", "数量", "单价", "批次号"],
            "context": {"供应商": SUPPLIER, "入库仓库": WAREHOUSE},
            "rows": [[MATERIAL_SKU, "不锈钢法兰", "", "个", "5", "38.5", "B1"]],
            "lines": [],
        }
        classification = classifier.classify_document({"segments": [segment]})
        result = classification["segments"][0]
        assert result["module"] == "inbound", (title, result)
    assert "退货" not in registry.CLASSIFY_KEYWORDS["inbound"]
    assert "送货单" not in registry.CLASSIFY_KEYWORDS["outbound"]


def test_inbound_xlsx_auto_classify_preview_commit_draft_and_stock_unchanged(api):
    inbound_no = "RK-IMP-XLSX-001"
    content = inbound_xlsx(inbound_no)
    material_before = stock_snapshot(api, api.material_id)
    finished_before = stock_snapshot(api, api.product_id)
    with api.session() as db:
        order_count_before = db.scalar(select(func.count()).select_from(InboundOrder))
        inbound_item_count_before = db.scalar(select(func.count()).select_from(InboundItem))

    # 不指定 module：走自动分类，应识别为 inbound（不是 purchase_order）
    response = upload(api.client, "入库单.xlsx", content)
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"])
    assert task["module"] == "inbound", task
    assert task["module_label"] == "入库单"
    assert task["supported"] is True
    assert task["detection_source"] == "rule"
    assert task["status"] == "PREVIEW_READY", task

    preview = preview_of(api.client, task["id"])
    assert preview["counts"]["warning"] == 1 and preview["counts"]["error"] == 0, preview["counts"]
    row = preview["items"][0]
    normalized = row["normalized"]
    assert normalized["inbound_no"] == inbound_no
    assert normalized["inbound_type"] == "采购入库"
    assert normalized["supplier_name"] == SUPPLIER
    assert normalized["warehouse_name"] == WAREHOUSE
    assert normalized["receipt_date"] == "2026-12-20"
    assert normalized["handler"] == "仓管员张三"
    assert normalized["item.sku"] == MATERIAL_SKU
    assert normalized["item.product_name"] == "不锈钢法兰"
    assert normalized["item.spec"] == "DN50"
    assert normalized["item.unit"] == "个"
    assert float(normalized["item.quantity"]) == 12
    assert float(normalized["item.unit_price"]) == 38.5
    assert normalized["item.batch_no"] == "B-20261220"
    assert normalized["item.production_date"] == "2026-12-01"
    assert normalized["item.expiry_date"] == "2027-12-01"
    assert normalized["item.remark"] == "首批到货"
    match = row["match"]
    assert match["partner"]["status"] == "matched" and match["partner"]["entity_id"] == api.supplier_id
    assert match["product"]["status"] == "matched" and match["product"]["entity_id"] == api.material_id
    assert match["warehouse"]["entity_id"] == api.warehouse_id
    assert match["purchase_order"]["status"] == "none"
    # 表头映射列：入库单号/供应商/仓库等来自信息区
    columns = next(iter(task["mapping"]["segments"].values()))["columns"]
    mapped = {column["source"]: column["target"] for column in columns if column["target"]}
    assert mapped["商品编码"] == "item.sku"
    assert mapped["数量"] == "item.quantity"
    assert mapped["备注"] == "item.remark"
    assert any("入库类型" in item["message"] for item in row["issues"])

    committed = commit(api.client, task["id"])
    assert committed.status_code == 200, committed.text
    body = committed.json()
    assert body["imported"] == 1 and body["skipped"] == 0 and body["failed"] == 0, body
    assert body["status"] == "COMPLETED"
    assert body["results"][0]["entity_type"] == "InboundOrder"
    assert body["results"][0]["action"] == "create_draft"
    order_id = body["results"][0]["entity_id"]

    with api.session() as db:
        order = db.get(InboundOrder, order_id)
        assert order is not None
        assert order.inbound_no == inbound_no
        assert order.status == "draft"
        assert order.confirmed_at is None and order.cancelled_at is None
        assert order.supplier_id == api.supplier_id
        assert order.warehouse_id == api.warehouse_id
        assert order.location_id is None
        assert order.purchase_order_id is None
        assert order.receipt_date.strftime("%Y-%m-%d") == "2026-12-20"
        assert abs(float(order.total_amount) - 462.0) < 0.001
        assert order.created_by == "admin"
        assert "入库类型：采购入库" in order.ocr_raw and "经办人：仓管员张三" in order.ocr_raw
        assert task["task_no"] in order.ocr_raw
        assert len(order.items) == 1
        item = order.items[0]
        assert item.product_id == api.material_id
        assert item.quantity == 12 and item.transaction_qty == 12
        assert item.unit == "个" and item.unit_factor == 1
        assert abs(item.unit_price - 38.5) < 0.001 and abs(item.amount - 462.0) < 0.001
        assert item.batch_no == "B-20261220"
        assert item.production_date.strftime("%Y-%m-%d") == "2026-12-01"
        assert item.expiry_date.strftime("%Y-%m-%d") == "2027-12-01"
        assert item.remark == "首批到货"
        # 行与草稿关联
        from app.models import DocumentImportRow

        import_row = db.scalar(select(DocumentImportRow).where(DocumentImportRow.task_id == task["id"]))
        assert import_row.status == "imported"
        assert import_row.entity_type == "InboundOrder"
        assert import_row.entity_id == order.id
        assert import_row.entity_no == inbound_no
        assert db.scalar(select(func.count()).select_from(InboundOrder)) == int(order_count_before or 0) + 1

    # 只创建草稿：库存余额/商品总库存/库存流水都不应变化
    assert stock_snapshot(api, api.material_id) == material_before
    assert stock_snapshot(api, api.product_id) == finished_before

    # 入库单详情 API 可查（已入库；无需确认）
    detail = api.client.get("/api/inbounds/%d" % order_id)
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["inbound_no"] == inbound_no
    assert payload["status"] == "draft"
    assert payload["supplier_name"] == SUPPLIER
    assert payload["warehouse_name"] == WAREHOUSE
    assert payload["items"][0]["product_sku"] == MATERIAL_SKU
    assert payload["items"][0]["quantity"] == 12
    listing = api.client.get("/api/inbounds?keyword=%s" % inbound_no)
    assert listing.status_code == 200 and listing.json()["total"] == 1

    # 重复提交：任务已完成，必须拒绝，不能生成第二张草稿
    again = commit(api.client, task["id"])
    assert again.status_code == 400
    assert "已经导入完成" in again.json()["detail"]
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(InboundOrder)) == int(order_count_before or 0) + 1

    # 重复文件：沿用同一用户同 SHA256 的重复任务提示
    duplicate = upload(api.client, "入库单.xlsx", content)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["tasks"] == []
    assert duplicate.json()["duplicates"][0]["id"] == task["id"]

    # 人工确认仍然导入：预览会按已存在入库单号标错，提交被拦截，库存/草稿不变
    again_task = upload(api.client, "入库单.xlsx", content, allow_duplicate=True)
    assert again_task.status_code == 200, again_task.text
    second = wait_task(api.client, again_task.json()["tasks"][0]["id"])
    second_preview = preview_of(api.client, second["id"])
    assert second_preview["counts"]["error"] == 1
    assert any("入库单号 %s 已存在" % inbound_no in item["message"] for item in second_preview["items"][0]["issues"])
    second_commit = commit(api.client, second["id"])
    assert second_commit.status_code == 200, second_commit.text
    assert second_commit.json()["imported"] == 0 and second_commit.json()["failed"] == 1
    assert any("已存在" in failure["reason"] for failure in second_commit.json()["failures"])
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(InboundOrder)) == int(order_count_before or 0) + 1
        assert db.scalar(select(func.count()).select_from(InboundItem)) == int(inbound_item_count_before or 0) + 1
    assert stock_snapshot(api, api.material_id) == material_before

    # 原文件与报告沿用现有任务（原文件可按任务归属下载，报告包含结果）
    original = api.client.get("/api/document-import/tasks/%d/file" % task["id"])
    assert original.status_code == 200 and original.content == content
    report = api.client.get("/api/document-import/tasks/%d/report" % task["id"])
    assert report.status_code == 200
    assert report.json()["counts"]["imported"] == 1


def test_inbound_csv_grouped_into_one_draft_and_undo_removes_draft(api):
    inbound_no = "RK-IMP-CSV-001"
    content = (
        "\n".join(
            [
                "入库单号：%s" % inbound_no,
                "供应商：%s" % SUPPLIER,
                "入库仓库：%s" % WAREHOUSE,
                "入库日期：2026-12-21",
                ",".join(ITEM_HEADERS),
                "%s,不锈钢法兰,,个,5,38.5,B01,2026-12-01,2027-12-01,第一批" % MATERIAL_SKU,
                "%s,不锈钢法兰,,个,3,38.5,B02,2026-12-05,2027-12-05,第二批" % MATERIAL_SKU,
            ]
        )
        + "\n"
    ).encode("utf-8-sig")
    material_before = stock_snapshot(api, api.material_id)

    response = upload(api.client, "入库单.csv", content)
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"])
    assert task["module"] == "inbound", task
    assert task["file_type"] == "csv"
    assert task["status"] == "PREVIEW_READY", task
    preview = preview_of(api.client, task["id"])
    assert preview["counts"]["ready"] == 2 and preview["counts"]["error"] == 0, preview["counts"]
    first = preview["items"][0]["normalized"]
    assert first["inbound_no"] == inbound_no
    assert first["supplier_name"] == SUPPLIER
    assert first["warehouse_name"] == WAREHOUSE
    assert first["receipt_date"] == "2026-12-21"
    assert preview["items"][1]["normalized"]["item.batch_no"] == "B02"

    committed = commit(api.client, task["id"])
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 2 and committed.json()["failed"] == 0
    results = committed.json()["results"]
    assert results[0]["entity_id"] == results[1]["entity_id"]
    order_id = results[0]["entity_id"]
    with api.session() as db:
        orders = db.scalars(select(InboundOrder).where(InboundOrder.inbound_no == inbound_no)).all()
        assert len(orders) == 1
        order = orders[0]
        assert order.status == "draft"
        assert abs(float(order.total_amount) - 308.0) < 0.001
        assert len(order.items) == 2
        assert {item.batch_no for item in order.items} == {"B01", "B02"}
        assert sum(int(item.quantity) for item in order.items) == 8
    assert stock_snapshot(api, api.material_id) == material_before

    undo = api.client.post("/api/document-import/tasks/%d/undo" % task["id"])
    assert undo.status_code == 200, undo.text
    assert undo.json()["undone"] == 2 and undo.json()["blocked"] == []
    with api.session() as db:
        assert db.get(InboundOrder, order_id) is None
        detail = db.query(import_tasks.DocumentImportTask).filter_by(id=task["id"]).first()
        assert detail.status == "CANCELLED"
        assert all(row.status == "skipped" for row in detail.rows)
    assert stock_snapshot(api, api.material_id) == material_before


def test_inbound_unmatched_master_is_error_not_auto_created_and_can_retry_after_validate(api):
    inbound_no = "RK-IMP-MISS-001"
    content = inbound_xlsx(
        inbound_no,
        [
            ["NO-SUCH-SKU", "不存在的商品丙", "", "个", 2, 10, "", "", "", ""],
        ],
        supplier="不存在的供应商甲",
        warehouse="不存在的仓库乙",
        inbound_type="",
        handler="",
    )
    with api.session() as db:
        supplier_count = db.scalar(select(func.count()).select_from(Supplier))
        product_count = db.scalar(select(func.count()).select_from(Product))
        warehouse_count = db.scalar(select(func.count()).select_from(Warehouse))
        order_count = db.scalar(select(func.count()).select_from(InboundOrder))

    response = upload(api.client, "未匹配入库单.xlsx", content, module="inbound")
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"])
    assert task["module"] == "inbound"
    preview = preview_of(api.client, task["id"])
    assert preview["counts"]["error"] == 1
    messages = "；".join(
        str(item.get("message") or item.get("detail") or "") for item in preview["items"][0]["issues"]
    )
    assert "供应商在系统中不存在" in messages
    assert "商品在系统中不存在" in messages
    assert "入库仓库「不存在的仓库乙」在系统中不存在" in messages

    denied = commit(api.client, task["id"])
    assert denied.status_code == 200, denied.text
    assert denied.json()["imported"] == 0 and denied.json()["failed"] == 1
    assert "不存在" in denied.json()["failures"][0]["reason"]
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(Supplier)) == supplier_count
        assert db.scalar(select(func.count()).select_from(Product)) == product_count
        assert db.scalar(select(func.count()).select_from(Warehouse)) == warehouse_count
        assert db.scalar(select(func.count()).select_from(InboundOrder)) == order_count
        # 没有自动创建主数据
        assert db.scalar(select(Supplier.id).where(Supplier.name == "不存在的供应商甲")) is None
        assert db.scalar(select(Product.id).where(Product.sku == "NO-SUCH-SKU")) is None
        assert db.scalar(select(Warehouse.id).where(Warehouse.name == "不存在的仓库乙")) is None

    # 补齐主数据后重新校验 → 可提交为草稿（不会自动创建主数据的替代路径）
    with api.session() as db:
        db.add(Supplier(name="不存在的供应商甲"))
        db.add(Warehouse(code="WH-X", name="不存在的仓库乙", is_default=False, is_active=True))
        db.flush()
        db.add(Product(sku="NO-SUCH-SKU", name="不存在的商品丙", product_type="raw_material", unit="个"))
        db.commit()
    validated = api.client.post(
        "/api/document-import/tasks/%d/validate" % task["id"], json={"options": {}}
    )
    assert validated.status_code == 200, validated.text
    refreshed = preview_of(api.client, task["id"])
    assert refreshed["counts"]["error"] == 0, refreshed["items"][0]["issues"]
    committed = commit(api.client, task["id"])
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 1 and committed.json()["failed"] == 0
    with api.session() as db:
        order = db.scalar(select(InboundOrder).where(InboundOrder.inbound_no == inbound_no))
        assert order is not None and order.status == "draft"
        assert order.items[0].product.sku == "NO-SUCH-SKU"


def test_inbound_purchase_order_link_validation(api):
    with api.session() as db:
        order = PurchaseOrder(
            order_no="PO-INB-001",
            supplier_id=api.supplier_id,
            status="draft",
            order_date=dt.datetime(2026, 12, 19),
            total_amount=0.0,
            created_by="admin",
        )
        order.items.append(
            PurchaseOrderItem(product_id=api.material_id, quantity=10, unit_price=38.5, amount=385.0)
        )
        cancelled = PurchaseOrder(
            order_no="PO-INB-CANCELLED",
            supplier_id=api.supplier_id,
            status="cancelled",
            order_date=dt.datetime(2026, 12, 19),
            total_amount=0.0,
            created_by="admin",
        )
        cancelled.items.append(
            PurchaseOrderItem(product_id=api.material_id, quantity=10, unit_price=38.5, amount=385.0)
        )
        other_supplier = Supplier(name="另一个供应商")
        other_material = Product(
            sku="RM-2002", name="碳钢弯头", product_type="raw_material", unit="个", stock_qty=0
        )
        db.add_all([order, cancelled, other_supplier, other_material])
        db.flush()
        order_id = order.id
        other_supplier_id = other_supplier.id
        other_material_id = other_material.id
        db.commit()

    material_before = stock_snapshot(api, api.material_id)
    response = upload(
        api.client,
        "关联采购入库单.xlsx",
        inbound_xlsx("RK-PO-001", purchase_order_no="PO-INB-001", inbound_type="", handler=""),
        module="inbound",
    )
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"])
    preview = preview_of(api.client, task["id"])
    assert preview["counts"]["error"] == 0, preview["items"][0]["issues"]
    assert preview["items"][0]["match"]["purchase_order"]["entity_id"] == order_id
    committed = commit(api.client, task["id"])
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 1
    with api.session() as db:
        inbound = db.scalar(select(InboundOrder).where(InboundOrder.inbound_no == "RK-PO-001"))
        assert inbound.purchase_order_id == order_id
        assert inbound.status == "draft"
        purchase_order = db.get(PurchaseOrder, order_id)
        assert purchase_order.status == "draft"  # 入库草稿不改变采购订单状态
        assert purchase_order.items[0].quantity == 10
    assert stock_snapshot(api, api.material_id) == material_before

    def preview_messages(content: bytes, label: str) -> str:
        res = upload(api.client, label, content, module="inbound")
        assert res.status_code == 200, res.text
        item_id = res.json()["tasks"][0]["id"]
        wait_task(api.client, item_id)
        preview = preview_of(api.client, item_id)
        assert preview["counts"]["error"] == 1, preview["counts"]
        return "%s || %s" % (
            preview["items"][0]["error"],
            "；".join(
                str(issue.get("message") or issue.get("detail") or "")
                for issue in preview["items"][0]["issues"]
            ),
        )

    missing_po = preview_messages(
        inbound_xlsx("RK-PO-MISS", purchase_order_no="PO-NOT-EXIST", inbound_type="", handler=""),
        "采购订单不存在.xlsx",
    )
    assert "关联采购订单「PO-NOT-EXIST」不存在" in missing_po

    cancelled_msg = preview_messages(
        inbound_xlsx("RK-PO-CANCEL", purchase_order_no="PO-INB-CANCELLED", inbound_type="", handler=""),
        "采购订单已取消.xlsx",
    )
    assert "已取消" in cancelled_msg

    mismatch_msg = preview_messages(
        inbound_xlsx(
            "RK-PO-SUPPLIER",
            purchase_order_no="PO-INB-001",
            inbound_type="",
            handler="",
            supplier="另一个供应商",
        ),
        "供应商不一致.xlsx",
    )
    assert "入库供应商与采购订单 PO-INB-001 的供应商不一致" in mismatch_msg

    wrong_product = preview_messages(
        inbound_xlsx(
            "RK-PO-PRODUCT",
            [[ "RM-2002", "碳钢弯头", "", "个", 2, 20, "", "", "", ""]],
            purchase_order_no="PO-INB-001",
            inbound_type="",
            handler="",
        ),
        "商品不在订单.xlsx",
    )
    assert "商品不在采购订单 PO-INB-001 的明细中" in wrong_product

    # 这些失败预览行没有生成任何单据
    with api.session() as db:
        for no in ("RK-PO-MISS", "RK-PO-CANCEL", "RK-PO-SUPPLIER", "RK-PO-PRODUCT"):
            assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == no)) is None


def test_inbound_quantity_unit_batch_product_type_validation(api):
    with api.session() as db:
        material = db.get(Product, api.material_id)
        material.batch_managed = True
        db.commit()
    content = inbound_xlsx(
        "RK-VAL-001",
        [
            [MATERIAL_SKU, "不锈钢法兰", "", "个", 0, 10, "", "", "", "数量为0"],
            [MATERIAL_SKU, "不锈钢法兰", "", "个", 5, "", "", "", "", "缺单价"],
            ["SKU-1001", "冲击钻", "", "台", 1, 10, "", "", "", "成品不能入库"],
            [MATERIAL_SKU, "不锈钢法兰", "", "箱", 5, 10, "B1", "", "", "未配置单位组"],
            [MATERIAL_SKU, "不锈钢法兰", "", "个", 5, 10, "", "", "", "批次必填"],
            [MATERIAL_SKU, "不锈钢法兰", "", "个", 2.5, 10, "B2", "", "", "非整数基本数量"],
        ],
        inbound_type="",
        handler="",
    )
    response = upload(api.client, "校验用例入库单.xlsx", content, module="inbound")
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"])
    preview = preview_of(api.client, task["id"])
    assert preview["counts"]["error"] == 6, preview["counts"]

    def messages(row_index: int) -> str:
        row = preview["items"][row_index]
        assert row["status"] == "error"
        return "；".join(str(issue.get("message") or issue.get("detail") or "") for issue in row["issues"])

    assert "数量必须大于 0" in messages(0)
    assert "缺少必填字段：单价" in messages(1)
    assert "已启用批次管理，入库必须填写批次号" in messages(1)
    assert "入库单只能使用原料商品" in messages(2)
    assert "只能使用基本单位 个" in messages(3)
    assert "已启用批次管理，入库必须填写批次号" in messages(4)
    assert "库存以基本单位整数计量" in messages(5)

    # 校验错误行在直接提交时不会生成入库单
    committed = commit(api.client, task["id"])
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 0
    with api.session() as db:
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-VAL-001")) is None


def test_inbound_repeat_submit_of_same_inbound_no_then_retry_after_deleting_first_draft(api):
    inbound_no = "RK-RETRY-001"
    content = inbound_xlsx(inbound_no, inbound_type="", handler="")
    first_resp = upload(api.client, "入库重试A.xlsx", content, module="inbound")
    other_content = inbound_xlsx(
        inbound_no,
        [[MATERIAL_SKU, "不锈钢法兰", "DN50", "个", 12, 38.5, "B-20261220", "2026-12-01", "2027-12-01", "第二次上传"]],
        inbound_type="",
        handler="",
    )
    second_resp = upload(api.client, "入库重试B.xlsx", other_content, module="inbound")
    assert first_resp.status_code == 200 and second_resp.status_code == 200
    first = wait_task(api.client, first_resp.json()["tasks"][0]["id"])
    second = wait_task(api.client, second_resp.json()["tasks"][0]["id"])
    assert preview_of(api.client, second["id"])["counts"]["error"] == 0  # 预览时还无重复单号

    first_commit = commit(api.client, first["id"])
    assert first_commit.status_code == 200 and first_commit.json()["imported"] == 1
    order_id = first_commit.json()["results"][0]["entity_id"]

    second_commit = commit(api.client, second["id"])
    assert second_commit.status_code == 200, second_commit.text
    assert second_commit.json()["imported"] == 0 and second_commit.json()["failed"] == 1
    assert "入库单号 %s 已存在" % inbound_no in second_commit.json()["failures"][0]["reason"]
    assert second_commit.json()["status"] == "FAILED"

    # 删除第一张草稿（真实草稿删除 API）后重试失败行：重新校验 → 成功创建草稿
    deleted = api.client.delete("/api/inbounds/%d" % order_id)
    assert deleted.status_code == 200, deleted.text
    retry = api.client.post(
        "/api/document-import/tasks/%d/retry" % second["id"], json={"options": {}}
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["imported"] == 1 and retry.json()["failed"] == 0
    assert retry.json()["status"] == "COMPLETED"
    with api.session() as db:
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == inbound_no)) is not None


def test_inbound_permission_final_effective_and_reclassify_and_commit_denied(api):
    # 仓管角色本身有 inbound:manage + document:import
    _, wh = make_user(api, "wh_inbound", "warehouse")
    modules = status_modules(api.client, wh)
    assert modules["inbound"]["supported"] is True
    assert modules["inbound"]["allowed"] is True
    assert modules["inbound"]["permission"] == "inbound:manage"
    assert [field["key"] for field in modules["inbound"]["fields"]][:2] == ["inbound_no", "inbound_type"]

    wh_material_before = stock_snapshot(api, api.material_id)
    wh_resp = upload(
        api.client,
        "仓管入库.xlsx",
        inbound_xlsx("RK-PERM-WH", inbound_type="", handler=""),
        headers=wh,
        module="inbound",
    )
    assert wh_resp.status_code == 200, wh_resp.text
    wh_task = wait_task(api.client, wh_resp.json()["tasks"][0]["id"], headers=wh)
    assert wh_task["module"] == "inbound" and wh_task["detection_source"] == "manual"
    wh_commit = commit(api.client, wh_task["id"], headers=wh)
    assert wh_commit.status_code == 200, wh_commit.text
    assert wh_commit.json()["imported"] == 1
    with api.session() as db:
        order = db.scalar(select(InboundOrder).where(InboundOrder.inbound_no == "RK-PERM-WH"))
        assert order is not None and order.created_by == "wh_inbound"
    assert stock_snapshot(api, api.material_id) == wh_material_before

    # 销售角色：有 document:import，但没有 inbound:manage
    _, sales = make_user(api, "sales_no_inbound", "sales")
    sales_modules = status_modules(api.client, sales)
    assert sales_modules["inbound"]["allowed"] is False
    denied = upload(
        api.client,
        "销售越权入库.xlsx",
        inbound_xlsx("RK-PERM-DENY", inbound_type="", handler=""),
        headers=sales,
        module="inbound",
    )
    assert denied.status_code == 403, denied.text
    assert "inbound:manage" in denied.json()["detail"]

    # 不指定 module 也绕不过：自动识别为 inbound 后提交仍由 dispatcher 最终权限拒绝
    auto_resp = upload(
        api.client,
        "自动识别越权.xlsx",
        inbound_xlsx("RK-PERM-AUTO", inbound_type="", handler=""),
        headers=sales,
    )
    assert auto_resp.status_code == 200, auto_resp.text
    auto_task = wait_task(api.client, auto_resp.json()["tasks"][0]["id"], headers=sales)
    assert auto_task["module"] == "inbound"
    auto_commit = commit(api.client, auto_task["id"], headers=sales)
    assert auto_commit.status_code == 403, auto_commit.text
    assert "inbound:manage" in auto_commit.json()["detail"]

    # 人工把客户任务重新识别为 inbound 也必须校验最终权限
    customer = xlsx_bytes(
        [["客户名称", "联系人", "联系电话", "客户等级"], ["权限测试客户", "王五", "13700001234", "A"]]
    )
    customer_resp = upload(api.client, "权限客户.xlsx", customer, headers=sales)
    assert customer_resp.status_code == 200, customer_resp.text
    customer_task = wait_task(api.client, customer_resp.json()["tasks"][0]["id"], headers=sales)
    reclassify = api.client.post(
        "/api/document-import/tasks/%d/reclassify" % customer_task["id"],
        json={"module": "inbound"},
        headers=sales,
    )
    assert reclassify.status_code == 403, reclassify.text
    assert "inbound:manage" in reclassify.json()["detail"]
    unchanged = api.client.get("/api/document-import/tasks/%d" % customer_task["id"], headers=sales).json()
    assert unchanged["module"] == "customer"

    # 用户级 allow 可单独授予 inbound:manage（最终有效权限）
    _, granted = make_user(api, "sales_inbound_grant", "sales", [("inbound:manage", "allow")])
    assert status_modules(api.client, granted)["inbound"]["allowed"] is True
    granted_resp = upload(
        api.client,
        "授权入库.xlsx",
        inbound_xlsx("RK-PERM-GRANT", inbound_type="", handler=""),
        headers=granted,
        module="inbound",
    )
    assert granted_resp.status_code == 200, granted_resp.text

    # 先上传成功，再被用户级 deny inbound:manage：提交必须被拒绝且不创建草稿
    deny_uid, deny_headers = make_user(api, "wh_commit_deny", "warehouse")
    pending_resp = upload(
        api.client,
        "提交前回收权限.xlsx",
        inbound_xlsx("RK-PERM-REVOKE", inbound_type="", handler=""),
        headers=deny_headers,
        module="inbound",
    )
    assert pending_resp.status_code == 200, pending_resp.text
    pending = wait_task(api.client, pending_resp.json()["tasks"][0]["id"], headers=deny_headers)
    assert pending["status"] == "PREVIEW_READY"
    with api.session() as db:
        db.add(
            UserPermissionGrant(
                user_id=deny_uid,
                permission="inbound:manage",
                effect="deny",
                reason="提交前回收 inbound:manage",
                granted_by="admin",
            )
        )
        db.commit()
    assert status_modules(api.client, deny_headers)["inbound"]["allowed"] is False
    denied_commit = commit(api.client, pending["id"], headers=deny_headers)
    assert denied_commit.status_code == 403, denied_commit.text
    assert "inbound:manage" in denied_commit.json()["detail"]
    with api.session() as db:
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-PERM-REVOKE")) is None

    # 用户级 deny document:import：上传入口直接 403
    _, no_import = make_user(api, "wh_no_import", "warehouse", [("document:import", "deny")])
    no_import_resp = upload(
        api.client,
        "无导入权限.xlsx",
        inbound_xlsx("RK-PERM-NOIMPORT", inbound_type="", handler=""),
        headers=no_import,
        module="inbound",
    )
    assert no_import_resp.status_code == 403
    assert "document:import" in no_import_resp.json()["detail"]

    # 全部拒绝场景后 stock 与草稿数量保持（只有 wh 成功的一张）
    assert stock_snapshot(api, api.material_id) == wh_material_before
    with api.session() as db:
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-PERM-REVOKE")) is None
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-PERM-DENY")) is None
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-PERM-AUTO")) is None
        assert db.scalar(select(InboundOrder.id).where(InboundOrder.inbound_no == "RK-PERM-NOIMPORT")) is None


def test_inbound_commit_rejects_stale_second_submission_without_duplicate_draft(api):
    """并发/重复提交防重：第二个请求即使读到旧的 PREVIEW_READY，原子状态抢占也会拒绝。"""
    inbound_no = "RK-IDEMPOTENT-001"
    response = upload(
        api.client,
        "幂等入库单.xlsx",
        inbound_xlsx(inbound_no, inbound_type="", handler=""),
        module="inbound",
    )
    assert response.status_code == 200, response.text
    task_id = response.json()["tasks"][0]["id"]
    task = wait_task(api.client, task_id)
    assert task["status"] == "PREVIEW_READY"

    admin_session = api.session()
    admin = admin_session.scalar(select(User).where(User.username == "admin"))
    admin_session.expunge(admin)
    admin_session.close()

    # 第二个会话在第一个提交前已读到 PREVIEW_READY（脱离会话的旧对象），提交时不能再次创建草稿
    with api.session() as db2:
        stale = db2.get(import_tasks.DocumentImportTask, task_id)
        db2.expunge(stale)
        db2.rollback()

    with api.session() as db1:
        first_task = db1.get(import_tasks.DocumentImportTask, task_id)
        result = dispatcher.commit_task(db1, first_task, admin, {})
        db1.commit()
        assert result["imported"] == 1

    with api.session() as db2:
        with pytest.raises(dispatcher.DispatchError) as excinfo:
            dispatcher.commit_task(db2, stale, admin, {})
        assert "请勿重复提交" in str(excinfo.value)
        db2.rollback()

    with api.session() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(InboundOrder)
                .where(InboundOrder.inbound_no == inbound_no)
            )
            == 1
        )
