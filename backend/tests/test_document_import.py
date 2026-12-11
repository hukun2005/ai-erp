"""智能文档导入测试：解析、识别、映射、校验、导入、安全与幂等。"""
from __future__ import annotations

import io
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from docx import Document
from openpyxl import Workbook
from sqlalchemy import select

from app.models import (
    Customer,
    DocumentImportTask,
    Product,
    PurchaseOrder,
    Supplier,
    User,
)
from app.security import create_access_token
from app.services.doc_import import classifier, mapping, parsers, tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    """后台任务必须写测试库，同时关闭真实大模型调用。"""
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def xlsx_bytes(sheets: dict) -> bytes:
    workbook = Workbook()
    first = True
    for name, rows in sheets.items():
        sheet = workbook.active if first else workbook.create_sheet()
        sheet.title = name
        first = False
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def docx_bytes(paragraphs: list, table_rows: list) -> bytes:
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    table = document.add_table(rows=len(table_rows), cols=len(table_rows[0]))
    for row_index, row in enumerate(table_rows):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = str(value)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def upload(client, name: str, content: bytes, allow_duplicate: bool = False):
    data = {"allow_duplicate": "true"} if allow_duplicate else {}
    return client.post(
        "/api/document-import/upload",
        files=[("files", (name, content, "application/octet-stream"))],
        data=data,
    )


def wait_task(client, task_id: int, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get("/api/document-import/tasks/%d" % task_id)
        assert response.status_code == 200, response.text
        task = response.json()
        if task["status"] in TERMINAL:
            return task
        time.sleep(0.05)
    raise AssertionError("任务未在 %.1f 秒内完成：%s" % (timeout, task))


def wait_batch(client, batch_no: str, timeout: float = 10.0) -> list:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get("/api/document-import/tasks?batch_no=%s" % batch_no)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        if items and all(item["status"] in TERMINAL for item in items):
            return items
        time.sleep(0.05)
    raise AssertionError("批次 %s 未在 %.1f 秒内完成：%s" % (batch_no, timeout, items))


def tasks_of(response) -> list:
    assert response.status_code == 200, response.text
    return response.json()["tasks"]


def find_task(items: list, module: str) -> dict:
    for item in items:
        if item["module"] == module:
            return item
    raise AssertionError("未找到模块 %s 的任务：%s" % (module, [i["module"] for i in items]))


CUSTOMER_SHEET = [
    ["客户名称", "联系人", "联系电话", "客户等级"],
    ["测试客户A", "张经理", "13811112222", "A"],
]

PRODUCT_SHEET = [
    ["SKU", "商品名称", "单位", "规格", "售价", "期初库存"],
    ["000123", "测试商品", "件", "T-1", 12.5, 0],
]


def test_excel_multi_sheet_split_and_commit(api):
    content = xlsx_bytes(
        {
            "客户资料": CUSTOMER_SHEET,
            "商品资料": PRODUCT_SHEET,
            "库存盘点": [
                ["商品名称", "实盘数量", "仓库"],
                ["冲击钻", 8, "主仓"],
            ],
        }
    )
    response = upload(api.client, "多业务.xlsx", content)
    items = wait_batch(api.client, response.json()["batch_no"])
    assert {item["module"] for item in items} == {"customer", "product", "inventory"}

    customer_task = find_task(items, "customer")
    assert customer_task["status"] == "PREVIEW_READY", customer_task.get("error_message")
    customer_task = wait_task(api.client, customer_task["id"])
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % customer_task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 1

    with api.session() as db:
        created = db.scalar(select(Customer).where(Customer.name == "测试客户A"))
        assert created is not None and created.phone == "13811112222"

    product_task = find_task(items, "product")
    product_task = wait_task(api.client, product_task["id"])
    preview = api.client.get(
        "/api/document-import/tasks/%d/preview" % product_task["id"]
    ).json()
    assert preview["items"][0]["normalized"]["sku"] == "000123"  # 前导零不能被吃掉
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % product_task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    with api.session() as db:
        product = db.scalar(select(Product).where(Product.sku == "000123"))
        assert product is not None and product.name == "测试商品"

    inventory_task = find_task(items, "inventory")
    inventory_task = wait_task(api.client, inventory_task["id"])
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % inventory_task["id"],
        json={"options": {"inventory_mode": "stocktake"}},
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 1
    with api.session() as db:
        product = db.get(Product, api.product_id)
        db.refresh(product)
        assert product.stock_qty == 8


def test_word_purchase_order_and_duplicate_upload(api):
    content = docx_bytes(
        ["供应商：上海精工机械有限公司", "订单日期：2026-12-01", "采购单号：PO-TEST-001"],
        [
            ["商品名称", "数量", "单价"],
            ["不锈钢法兰", 10, 38.5],
            ["合计", "", ""],
        ],
    )
    first = upload(api.client, "采购订单.docx", content)
    items = tasks_of(first)
    assert len(items) == 1
    task = wait_task(api.client, items[0]["id"])
    assert task["module"] == "purchase_order"
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    assert preview["counts"]["excluded"] == 1  # 合计行被排除
    assert preview["items"][0]["normalized"]["item.quantity"] == 10

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 1
    with api.session() as db:
        order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-TEST-001"))
        assert order is not None and order.status == "draft"
        assert len(order.items) == 1 and order.items[0].quantity == 10

    # 同一文件重复上传：先提示历史任务，不创建新任务
    duplicated = upload(api.client, "采购订单.docx", content)
    body = duplicated.json()
    assert duplicated.status_code == 200
    assert body["tasks"] == [] and len(body["duplicates"]) == 1
    assert body["duplicates"][0]["task_no"] == task["task_no"]

    # 明确允许重复后可以再建任务，但重复单号会在导入时被拦截
    again = upload(api.client, "采购订单.docx", content, allow_duplicate=True)
    again_task = tasks_of(again)[0]
    again_task = wait_task(api.client, again_task["id"])
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % again_task["id"], json={"options": {}}
    )
    assert commit.status_code == 200
    assert commit.json()["imported"] == 0 and commit.json()["failed"] == 1
    assert "已存在" in commit.json()["failures"][0]["reason"]


def test_unknown_type_reclassify_and_remap(api):
    content = xlsx_bytes({"Sheet1": [["神秘列一", "神秘列二"], ["李四", "13600001111"]]})
    response = upload(api.client, "陌生模板.xlsx", content)
    task = tasks_of(response)[0]
    assert task["module"] == ""
    task = wait_task(api.client, task["id"])
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    assert preview["items"][0]["status"] == "error"

    reclassify = api.client.post(
        "/api/document-import/tasks/%d/reclassify" % task["id"], json={"module": "customer"}
    )
    assert reclassify.status_code == 200, reclassify.text
    assert reclassify.json()["task"]["module"] == "customer"

    source = next(iter(reclassify.json()["task"]["mapping"]["segments"].keys()))
    remap = api.client.post(
        "/api/document-import/tasks/%d/remap" % task["id"],
        json={"overrides": {source: {"神秘列一": "name", "神秘列二": "phone"}}},
    )
    assert remap.status_code == 200, remap.text
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    assert preview["items"][0]["status"] == "ready", preview["items"][0]["issues"]
    assert preview["items"][0]["normalized"]["name"] == "李四"

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    with api.session() as db:
        assert db.scalar(select(Customer).where(Customer.name == "李四")) is not None


def test_row_edit_exclude_and_undo(api):
    content = xlsx_bytes(
        {
            "客户": [
                ["客户名称", "联系人", "客户等级", "电话"],
                ["编辑客户", "王五", "Z", "13800002222"],
                ["排除客户", "赵六", "B", "13800003333"],
            ]
        }
    )
    task = wait_task(api.client, tasks_of(upload(api.client, "客户.xlsx", content))[0]["id"])
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    bad_row = next(item for item in preview["items"] if item["status"] == "error")
    update = api.client.post(
        "/api/document-import/tasks/%d/rows/%d" % (task["id"], bad_row["id"]),
        json={"values": {"level": "A"}},
    )
    assert update.status_code == 200, update.text
    assert update.json()["status"] == "ready"

    other = next(item for item in preview["items"] if item["id"] != bad_row["id"])
    exclude = api.client.post(
        "/api/document-import/tasks/%d/rows/%d" % (task["id"], other["id"]),
        json={"excluded": True},
    )
    assert exclude.status_code == 200 and exclude.json()["status"] == "excluded"

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 1
    with api.session() as db:
        assert db.scalar(select(Customer).where(Customer.name == "编辑客户")) is not None
        assert db.scalar(select(Customer).where(Customer.name == "排除客户")) is None

    undo = api.client.post("/api/document-import/tasks/%d/undo" % task["id"])
    assert undo.status_code == 200, undo.text
    assert undo.json()["undone"] == 1
    with api.session() as db:
        assert db.scalar(select(Customer).where(Customer.name == "编辑客户")) is None


def test_unsupported_module_is_blocked(api):
    content = xlsx_bytes(
        {
            "银行流水": [
                ["交易日期", "对方户名", "借方金额", "贷方金额", "账户余额", "流水号"],
                ["2026-12-01", "某公司", 100, 0, 1000, "S001"],
            ]
        }
    )
    task = wait_task(api.client, tasks_of(upload(api.client, "流水.xlsx", content))[0]["id"])
    assert task["module"] == "bank_statement"
    assert task["supported"] is False
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 400
    assert "银行" in commit.json()["detail"]


def test_security_rejects_fake_excel_and_strips_path(api):
    fake = upload(api.client, "伪装.xlsx", b"not a real excel")
    assert fake.status_code == 400
    assert "不一致" in fake.json()["detail"] or "损坏" in fake.json()["detail"]

    content = xlsx_bytes({"客户资料": CUSTOMER_SHEET})
    traversal = upload(api.client, "../../evil.xlsx", content)
    assert traversal.status_code == 200, traversal.text
    task = tasks_of(traversal)[0]
    assert task["filename"] == "evil.xlsx"
    with api.session() as db:
        record = db.get(DocumentImportTask, task["id"])
        assert record.stored_path.startswith("document_import/")
        assert ".." not in record.stored_path


def test_legacy_doc_fails_with_actionable_message(api):
    content = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512
    response = upload(api.client, "旧版.doc", content)
    task = wait_task(api.client, tasks_of(response)[0]["id"])
    assert task["status"] == "FAILED"
    assert "docx" in task["error_message"] or "转换" in task["error_message"]


def test_parser_formula_merged_header_and_hidden(api):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "库存"
    sheet["A1"] = "商品"
    sheet.merge_cells("A1:A2")
    sheet["B1"] = "数量"
    sheet["C1"] = "金额"
    sheet["B2"] = "规格"
    sheet["C2"] = "单价"
    sheet["A3"] = "冲击钻"
    sheet["B3"] = 2
    sheet["C3"] = "=B3*2"
    sheet.row_dimensions[4].hidden = True
    sheet["A4"] = "隐藏行"
    sheet.column_dimensions["D"].hidden = True
    sheet["D3"] = "隐藏列"
    buffer = io.BytesIO()
    workbook.save(buffer)

    document = parsers.parse_xlsx(buffer.getvalue())
    segment = document["segments"][0]
    assert "商品" in segment["headers"][0] and "数量/规格" == segment["headers"][1]
    assert len(segment["rows"]) == 1
    joined = " ".join(document["warnings"] + segment["warnings"])
    assert "公式" in joined and "隐藏行" in joined and "隐藏列" in joined


def test_ai_invalid_json_falls_back_to_rules(api, monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "这不是 JSON"}}]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        classifier,
        "httpx",
        SimpleNamespace(Client=FakeClient, HTTPError=httpx.HTTPError, Timeout=httpx.Timeout),
    )
    monkeypatch.setattr(
        mapping,
        "httpx",
        SimpleNamespace(Client=FakeClient, HTTPError=httpx.HTTPError, Timeout=httpx.Timeout),
    )
    monkeypatch.setattr(classifier.settings, "LLM_API_KEY", "test-key", raising=False)

    content = xlsx_bytes({"客户资料": CUSTOMER_SHEET})
    task = wait_task(api.client, tasks_of(upload(api.client, "AI降级.xlsx", content))[0]["id"])
    assert task["module"] == "customer"
    warnings = task["parse"]["classification"]["warnings"]
    assert any("AI" in warning for warning in warnings)


def test_document_permission_is_enforced(api):
    with api.session() as db:
        purchaser = User(
            username="purchaser", hashed_password="x", full_name="采购员", role="purchaser", is_active=True
        )
        db.add(purchaser)
        db.commit()
        token = create_access_token(purchaser.id, purchaser.username)
    headers = {"Authorization": "Bearer %s" % token}
    content = xlsx_bytes({"客户资料": CUSTOMER_SHEET})
    response = api.client.post(
        "/api/document-import/upload",
        files=[("files", ("客户.xlsx", content, "application/octet-stream"))],
        headers=headers,
    )
    assert response.status_code == 200, response.text
    task_id = response.json()["tasks"][0]["id"]
    wait_task(api.client, task_id)

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task_id, json={"options": {}}, headers=headers
    )
    assert commit.status_code == 403
    assert "权限" in commit.json()["detail"]


def test_retry_after_master_data_created(api):
    content = xlsx_bytes(
        {
            "采购": [
                ["供应商", "商品名称", "数量", "单价"],
                ["新供应商", "不锈钢法兰", 3, 20],
            ]
        }
    )
    task = wait_task(api.client, tasks_of(upload(api.client, "采购.xlsx", content))[0]["id"])
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200
    assert commit.json()["imported"] == 0

    with api.session() as db:
        db.add(Supplier(name="新供应商", contact="刘经理", phone="13500001111"))
        db.commit()

    retry = api.client.post(
        "/api/document-import/tasks/%d/retry" % task["id"], json={"options": {}}
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["imported"] == 1
    with api.session() as db:
        partner = db.scalar(select(Supplier).where(Supplier.name == "新供应商"))
        assert partner is not None
        assert db.scalar(select(PurchaseOrder).where(PurchaseOrder.supplier_id == partner.id)) is not None


def test_multi_file_upload_and_cancel(api):
    customer = xlsx_bytes({"客户资料": CUSTOMER_SHEET})
    product = xlsx_bytes({"商品资料": PRODUCT_SHEET})
    response = api.client.post(
        "/api/document-import/upload",
        files=[
            ("files", ("客户.xlsx", customer, "application/octet-stream")),
            ("files", ("商品.xlsx", product, "application/octet-stream")),
        ],
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["tasks"]) == 2
    items = wait_batch(api.client, response.json()["batch_no"])
    assert {item["module"] for item in items} == {"customer", "product"}

    customer_task = find_task(items, "customer")
    cancelled = api.client.post(
        "/api/document-import/tasks/%d/cancel" % customer_task["id"], json={"reason": "测试取消"}
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["task"]["status"] == "CANCELLED"
    detail = api.client.get("/api/document-import/tasks/%d" % customer_task["id"]).json()
    assert detail["status"] == "CANCELLED" and detail["error_message"] == "测试取消"
    with api.session() as db:
        assert db.scalar(select(Customer).where(Customer.name == "测试客户A")) is None


def test_csv_and_report(api):
    content = "客户名称,联系人,电话\nCSV客户,孙经理,13700001111\n".encode("utf-8-sig")
    task = wait_task(api.client, tasks_of(upload(api.client, "客户.csv", content))[0]["id"])
    assert task["module"] == "customer"
    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200 and commit.json()["imported"] == 1

    report = api.client.get("/api/document-import/tasks/%d/report" % task["id"])
    assert report.status_code == 200
    body = report.json()
    assert body["counts"]["imported"] == 1
    assert body["file_sha256"]

    excel = api.client.get("/api/document-import/tasks/%d/report.xlsx" % task["id"])
    assert excel.status_code == 200
    assert excel.content[:2] == b"PK"
    assert "spreadsheetml" in excel.headers["content-type"]

    mappings = api.client.get("/api/document-import/mappings?module=customer")
    assert mappings.status_code == 200
    assert mappings.json()["total"] >= 1
