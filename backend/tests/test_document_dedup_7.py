"""智能重复单据识别 7.0 测试集：文件级 / 内容级 / 业务级 / 并发幂等 / 权限隔离。"""
from __future__ import annotations

import io
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from docx import Document
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.database import ensure_schema
from app.main import app
from app.models import (
    DocumentImportRow,
    DocumentImportTask,
    InboundOrder,
    Product,
    PurchaseOrder,
    SalesOrder,
    StockLog,
    User,
    UserPermissionGrant,
)
from app.security import create_access_token
from app.services.doc_import import dedup, parsers, security, tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED", "DUPLICATE")
SUPPLIER = "上海精工机械有限公司"
CUSTOMER = "杭州远航机电有限公司"


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


# ---------------------------------------------------------------------------
# 测试数据构造
# ---------------------------------------------------------------------------
def xlsx_bytes(rows: list, title: str = "Sheet1") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def po_rows(order_no: str = "PO-7-001", qty: float = 10, price: float = 38.5, sku: str = "RM-2001",
            supplier: str = SUPPLIER, date: str = "2026-12-01") -> list:
    return [
        ["采购单号:", order_no, "供应商:", supplier, "订单日期:", date],
        ["商品编码", "商品名称", "数量", "单价", "金额"],
        [sku, "不锈钢法兰", qty, price, round(qty * price, 2)],
    ]


def so_rows(order_no: str = "SO-7-001", qty: float = 1, price: float = 150,
            customer: str = CUSTOMER, date: str = "2026-12-20",
            product_name: str = "冲击钻", sku: str = "SKU-1001") -> list:
    return [
        ["客户:", customer, "销售单号:", order_no, "订单日期:", date],
        ["商品编码", "商品名称", "数量", "单价", "金额"],
        [sku, product_name, qty, price, round(qty * price, 2)],
    ]


def resave_xlsx(content: bytes, *, width: float = 0, color: str = "", blank_rows: int = 0,
                font_name: str = "", extra_empty_sheet: bool = False) -> bytes:
    """重新保存 Excel，并可调整列宽/字体颜色/空白行，模拟“格式变化但内容相同”。"""
    workbook = load_workbook(io.BytesIO(content))
    sheet = workbook.worksheets[0]
    if width:
        sheet.column_dimensions["A"].width = width
        sheet.row_dimensions[1].height = 28
    if color:
        for cell in sheet[1]:
            cell.font = Font(name=font_name or "宋体", color=color, bold=True)
            cell.fill = PatternFill("solid", fgColor="FFF2CC")
    if blank_rows:
        sheet.insert_rows(1, amount=blank_rows)
    if extra_empty_sheet:
        workbook.create_sheet("空白页")
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def docx_po_bytes(lines: list, table_rows: list, *, styled: bool = False) -> bytes:
    document = Document()
    for line in lines:
        paragraph = document.add_paragraph()
        run = paragraph.add_run(line)
        if styled:
            run.font.name = "微软雅黑"
            run.font.size = Pt(14)
            run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
            paragraph.paragraph_format.space_after = Pt(12)
        else:
            run.font.size = Pt(11)
    table = document.add_table(rows=len(table_rows), cols=len(table_rows[0]))
    for row_index, row in enumerate(table_rows):
        for col_index, value in enumerate(row):
            cell = table.cell(row_index, col_index)
            cell.text = str(value)
            if styled:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.name = "微软雅黑"
                        run.font.size = Pt(12)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_user(api, username: str, role: str = "sales", grants: list | None = None) -> tuple[int, dict]:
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
                    reason="重复单据识别测试",
                    granted_by="admin",
                )
            )
        db.commit()
        return user.id, {"Authorization": "Bearer %s" % create_access_token(user.id, user.username)}


def upload_files(client, files: list, headers: dict | None = None, module: str = "",
                 allow_duplicate: bool = False):
    data = {}
    if module:
        data["module"] = module
    if allow_duplicate:
        data["allow_duplicate"] = "true"
    return client.post(
        "/api/document-import/upload",
        files=[("files", (name, content, "application/octet-stream")) for name, content in files],
        data=data or None,
        headers=headers or {},
    )


def upload(client, name: str, content: bytes, headers: dict | None = None, module: str = "",
           allow_duplicate: bool = False):
    return upload_files(client, [(name, content)], headers=headers, module=module, allow_duplicate=allow_duplicate)


def wait_task(client, task_id: int, headers: dict | None = None, timeout: float = 20.0) -> dict:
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


def wait_batch(client, batch_no: str, headers: dict | None = None, timeout: float = 20.0) -> list:
    deadline = time.time() + timeout
    items = []
    while time.time() < deadline:
        response = client.get("/api/document-import/tasks?batch_no=%s" % batch_no, headers=headers or {})
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        if items and all(item["status"] in TERMINAL for item in items):
            return items
        time.sleep(0.05)
    raise AssertionError("批次 %s 未在 %.1f 秒内完成：%s" % (batch_no, timeout, items))


def commit_task(client, task_id: int, options: dict | None = None, headers: dict | None = None):
    return client.post(
        "/api/document-import/tasks/%d/commit" % task_id,
        json={"options": options or {}},
        headers=headers or {},
    )


def upload_and_wait(api, name: str, content: bytes, headers: dict | None = None, module: str = "",
                    allow_duplicate: bool = False) -> dict:
    response = upload(api.client, name, content, headers=headers, module=module, allow_duplicate=allow_duplicate)
    assert response.status_code == 200, response.text
    task = response.json()["tasks"][0]
    return wait_task(api.client, task["id"], headers=headers)


def row_count(api, task_id: int) -> int:
    with api.session() as db:
        return db.scalar(
            select(func.count()).select_from(DocumentImportRow).where(DocumentImportRow.task_id == task_id)
        )


# ---------------------------------------------------------------------------
# 第一层：文件级重复识别
# ---------------------------------------------------------------------------
def test_file_level_same_file_same_and_different_name_and_cross_employee(api):
    content = xlsx_bytes(po_rows(order_no="PO-FILE-001"))
    first = upload_and_wait(api, "采购订单.xlsx", content)
    assert first["status"] == "PREVIEW_READY"
    assert first["tenant_id"] == "default"
    assert first["file_sha256"] == security.sha256_hex(content)

    # 同一员工、不同文件名，内容字节一致 → 确定重复
    same_again = upload(api.client, "改名后的采购订单.xlsx", content)
    body = same_again.json()
    assert same_again.status_code == 200
    assert body["tasks"] == []
    assert len(body["duplicates"]) == 1
    duplicate = body["duplicates"][0]
    assert duplicate["level"] == "duplicate"
    assert duplicate["match_type"] == "sha256"
    assert duplicate["id"] == first["id"]
    assert duplicate["task_no"] == first["task_no"]
    assert duplicate["filename"] == "采购订单.xlsx"
    assert duplicate["username"] == "admin"
    assert duplicate["created_at"]
    assert duplicate["status"] == "PREVIEW_READY"
    assert duplicate["has_formal_document"] is False
    assert duplicate["restricted"] is False
    assert "timings" in body and "sha256_ms" in body["timings"]

    # 不同员工（无 document:manage）上传同一文件：企业内识别，但看不到敏感详情
    _, emp_headers = make_user(api, "emp_b", "sales")
    emp_dup = upload(api.client, "员工B上传.xlsx", content, headers=emp_headers)
    emp_body = emp_dup.json()
    assert emp_dup.status_code == 200, emp_dup.text
    assert emp_body["tasks"] == []
    assert len(emp_body["duplicates"]) == 1
    masked = emp_body["duplicates"][0]
    assert masked["level"] == "duplicate"
    assert masked["match_type"] == "sha256"
    assert masked["restricted"] is True
    assert "请联系有权限人员核对" in masked["message"]
    assert masked["task_no"] == "" and masked["filename"] == ""
    assert masked["id"] is None
    assert masked["historical"] == {"restricted": True, "message": dedup.RESTRICTED_MESSAGE}

    # 数据权限不能被绕过：员工 B 不能查看管理员的任务详情
    forbidden = api.client.get("/api/document-import/tasks/%d" % first["id"], headers=emp_headers)
    assert forbidden.status_code in (403, 404)
    masked_query = api.client.get(
        "/api/document-import/duplicates", params={"sha256": first["file_sha256"]}, headers=emp_headers
    )
    assert masked_query.status_code == 200
    assert masked_query.json()["check"]["restricted"] is True
    assert masked_query.json()["duplicate"]["task_no"] == ""

    # 有 document:manage 权限的管理人员可以查看完整重复信息
    _, manager_headers = make_user(api, "doc_manager", "sales", [("document:manage", "allow")])
    mgr_dup = upload(api.client, "管理员上传.xlsx", content, headers=manager_headers)
    mgr_entry = mgr_dup.json()["duplicates"][0]
    assert mgr_entry["restricted"] is False
    assert mgr_entry["task_no"] == first["task_no"]
    allowed = api.client.get("/api/document-import/tasks/%d" % first["id"], headers=manager_headers)
    assert allowed.status_code == 200

    # 文件内容真实变化（修改数量）→ 不判定为文件级完全重复
    changed = xlsx_bytes(po_rows(order_no="PO-FILE-001", qty=11))
    changed_resp = upload(api.client, "采购订单-修改.xlsx", changed)
    assert changed_resp.json()["duplicates"] == []
    changed_task = wait_task(api.client, changed_resp.json()["tasks"][0]["id"])
    assert changed_task["status"] == "PREVIEW_READY"
    assert changed_task["dedup"]["match_type"] != "sha256"


def test_same_batch_duplicate_only_creates_one_parsing_task(api):
    content = xlsx_bytes(po_rows(order_no="PO-BATCH-001"))
    other = xlsx_bytes(po_rows(order_no="PO-BATCH-002", qty=5))
    response = upload_files(
        api.client,
        [("批次1-采购.xlsx", content), ("批次2-重复采购.xlsx", content), ("批次3-其他.xlsx", other)],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    tasks = body["tasks"]
    assert len(tasks) == 3
    assert len(body["batch_duplicates"]) == 1
    batch_dup = body["batch_duplicates"][0]
    assert batch_dup["filename"] == "批次2-重复采购.xlsx"
    assert batch_dup["primary_filename"] == "批次1-采购.xlsx"
    primary = next(item for item in tasks if item["filename"] == "批次1-采购.xlsx")
    linked = next(item for item in tasks if item["filename"] == "批次2-重复采购.xlsx")
    assert linked["status"] == "DUPLICATE"
    assert linked["duplicate_of"] == primary["id"]
    assert batch_dup["primary_task_no"] == primary["task_no"]
    assert linked["dedup"]["level"] == "duplicate"
    assert linked["dedup"]["match_type"] == "sha256"

    items = wait_batch(api.client, body["batch_no"])
    by_name = {item["filename"]: item for item in items}
    assert by_name["批次1-采购.xlsx"]["status"] == "PREVIEW_READY"
    assert by_name["批次2-重复采购.xlsx"]["status"] == "DUPLICATE"
    assert by_name["批次3-其他.xlsx"]["status"] == "PREVIEW_READY"
    assert row_count(api, linked["id"]) == 0
    assert row_count(api, primary["id"]) > 0
    with api.session() as db:
        same_sha = db.scalars(
            select(DocumentImportTask).where(DocumentImportTask.file_sha256 == primary["file_sha256"])
        ).all()
        assert len(same_sha) == 2  # 主任务 + 关联的审计重复记录，但只有一个有效解析任务
        assert sum(1 for item in same_sha if item.status != "DUPLICATE") == 1
        assert sum(1 for item in same_sha if item.dedup_lock_key) == 1


def test_batch_with_history_duplicate_and_allow_reimport(api):
    content = xlsx_bytes(po_rows(order_no="PO-BATCH-HIST"))
    first = upload_and_wait(api, "历史采购.xlsx", content)
    other = xlsx_bytes(po_rows(order_no="PO-BATCH-HIST-2", qty=3))

    # 不带 allow_duplicate：命中历史重复，整批不创建任务
    blocked = upload_files(
        api.client, [("再次采购1.xlsx", content), ("再次采购2.xlsx", content), ("新采购.xlsx", other)]
    )
    body = blocked.json()
    assert body["tasks"] == []
    assert len(body["duplicates"]) == 1
    assert body["duplicates"][0]["task_no"] == first["task_no"]

    # 明确允许重复导入：第一份关联历史主任务，第二份成为同批次重复审计记录，第三份正常解析
    allowed = upload_files(
        api.client,
        [("再次采购1.xlsx", content), ("再次采购2.xlsx", content), ("新采购.xlsx", other)],
        allow_duplicate=True,
    )
    assert allowed.status_code == 200, allowed.text
    allowed_body = allowed.json()
    assert len(allowed_body["tasks"]) == 3
    assert len(allowed_body["batch_duplicates"]) == 1
    linked_first = next(t for t in allowed_body["tasks"] if t["filename"] == "再次采购1.xlsx")
    linked_second = next(t for t in allowed_body["tasks"] if t["filename"] == "再次采购2.xlsx")
    new_task = next(t for t in allowed_body["tasks"] if t["filename"] == "新采购.xlsx")
    assert linked_first["duplicate_of"] == first["id"]
    assert linked_first["allow_reimport"] is True
    assert linked_second["status"] == "DUPLICATE"
    assert linked_second["duplicate_of"] == linked_first["id"]
    items = wait_batch(api.client, allowed_body["batch_no"])
    assert next(i for i in items if i["id"] == linked_first["id"])["status"] == "PREVIEW_READY"
    assert next(i for i in items if i["id"] == new_task["id"])["status"] == "PREVIEW_READY"


# ---------------------------------------------------------------------------
# 第二层：内容指纹
# ---------------------------------------------------------------------------
def test_excel_resave_and_format_changes_detected_as_content_duplicate(api):
    original = xlsx_bytes(po_rows(order_no="PO-CONTENT-001"))
    first = upload_and_wait(api, "原始采购.xlsx", original)
    assert first["content_fingerprint"]
    assert first["content_fp_version"] == dedup.CONTENT_FP_VERSION
    assert first["extract_method"] == "structured_parse"
    assert first["extract_confidence"] >= 0.8

    # 仅调整列宽、行高、字体颜色、填充、插入空白行、增加空白工作表 → 内容指纹一致
    formatted = resave_xlsx(original, width=32, color="FF0000", blank_rows=2, font_name="黑体", extra_empty_sheet=True)
    assert security.sha256_hex(formatted) != first["file_sha256"]
    second = upload(api.client, "重新整理格式后的采购.xlsx", formatted)
    assert second.status_code == 200, second.text
    assert second.json()["duplicates"] == []  # SHA-256 不同，不走文件级
    task2 = wait_task(api.client, second.json()["tasks"][0]["id"])
    assert task2["status"] == "DUPLICATE"
    assert task2["duplicate_of"] == first["id"]
    assert task2["dedup"]["level"] == "duplicate"
    assert task2["dedup"]["match_type"] == "content_fingerprint"
    assert task2["dedup"]["historical"]["id"] == first["id"]
    assert task2["content_fingerprint"] == first["content_fingerprint"]
    assert row_count(api, task2["id"]) == 0  # 不重复生成相同预览结果


def test_excel_real_content_changes_are_not_deterministic_duplicates(api):
    original = xlsx_bytes(po_rows(order_no="PO-CHANGE-001"))
    first = upload_and_wait(api, "原始采购.xlsx", original)

    # 修改数量：不能判定为完全重复（同单号不同明细 → 疑似，展示差异）
    qty_changed = xlsx_bytes(po_rows(order_no="PO-CHANGE-001", qty=12))
    resp = upload(api.client, "数量变化.xlsx", qty_changed)
    task = wait_task(api.client, resp.json()["tasks"][0]["id"])
    assert task["status"] == "PREVIEW_READY"
    assert task["dedup"]["level"] == "suspected"
    assert task["dedup"]["match_type"] == "business_key"
    assert task["content_fingerprint"] != first["content_fingerprint"]
    diff_fields = {item["field"] for item in task["dedup"]["diff_fields"]}
    assert "quantity_total" in diff_fields and "total_amount" in diff_fields

    # 修改商品编码与单号：业务差异明确 → 正常新单据
    sku_changed = xlsx_bytes(po_rows(order_no="PO-CHANGE-002", sku="RM-2002"))
    resp2 = upload(api.client, "编码变化.xlsx", sku_changed)
    task2 = wait_task(api.client, resp2.json()["tasks"][0]["id"])
    assert task2["content_fingerprint"] != first["content_fingerprint"]
    assert task2["dedup"]["level"] in ("new", "suspected")
    assert task2["dedup"]["match_type"] != "sha256"


def test_word_layout_change_detected_as_same_content(api):
    lines = ["供应商：上海精工机械有限公司", "订单日期：2026-12-01", "采购单号：PO-WORD-001"]
    table = [["商品名称", "数量", "单价"], ["不锈钢法兰", 10, 38.5], ["合计", "", ""]]
    original = docx_po_bytes(lines, table, styled=False)
    first = upload_and_wait(api, "采购订单.docx", original)
    assert first["module"] == "purchase_order"
    assert first["content_fingerprint"]

    styled = docx_po_bytes(lines, table, styled=True)
    assert security.sha256_hex(styled) != first["file_sha256"]
    resp = upload(api.client, "采购订单-改排版.docx", styled)
    task = wait_task(api.client, resp.json()["tasks"][0]["id"])
    assert task["status"] == "DUPLICATE"
    assert task["duplicate_of"] == first["id"]
    assert task["dedup"]["match_type"] == "content_fingerprint"
    assert task["content_fingerprint"] == first["content_fingerprint"]
    assert row_count(api, task["id"]) == 0


def test_content_fingerprint_normalizes_dates_numbers_and_ignores_empty_rows():
    doc_a = {
        "kind": "excel",
        "segments": [
            {
                "kind": "table",
                "source": "Sheet1",
                "headers": ["日期", "金额", "数量", ""],
                "rows": [["2026/12/1", "1,200.00", "10.0", ""], ["", "", "", ""]],
                "context": {"供应商": "上海精工"},
            }
        ],
    }
    doc_b = {
        "kind": "excel",
        "segments": [
            {
                "kind": "table",
                "source": "Sheet1",
                "headers": ["日期", "金额", "数量"],
                "rows": [["2026-12-01", "1200", "10"], ["  ", "", ""]],
                "context": {"供应商": "  上海精工 "},
            }
        ],
    }
    fp_a = dedup.compute_content_fingerprint(doc_a, "xlsx")
    fp_b = dedup.compute_content_fingerprint(doc_b, "xlsx")
    assert fp_a["fingerprint"] and fp_a["fingerprint"] == fp_b["fingerprint"]
    assert fp_a["version"] == dedup.CONTENT_FP_VERSION

    doc_c = {
        "kind": "excel",
        "segments": [
            {
                "kind": "table",
                "source": "Sheet1",
                "headers": ["日期", "金额", "数量"],
                "rows": [["2026-12-01", "1200", "11"]],
                "context": {"供应商": "上海精工"},
            }
        ],
    }
    fp_c = dedup.compute_content_fingerprint(doc_c, "xlsx")
    assert fp_c["fingerprint"] != fp_a["fingerprint"]

    # 空文档不会伪造内容指纹，明确回退到文件级识别
    empty = dedup.compute_content_fingerprint({"kind": "pdf", "segments": []}, "pdf")
    assert empty["fingerprint"] == ""
    assert empty["method"] == "none"
    assert empty["confidence"] == 0.0


def test_pdf_and_image_not_falsely_supported_by_smart_document_import(api):
    # 智能单据导入当前仅支持 Word/Excel/CSV；PDF/图片由打印模板中心 / 智能单据中心独立处理
    pdf_resp = upload(api.client, "采购订单.pdf", b"%PDF-1.4 fake")
    assert pdf_resp.status_code == 400
    assert "仅支持" in pdf_resp.json()["detail"]
    png_resp = upload(api.client, "采购订单.png", b"\x89PNG\r\n\x1a\nfake")
    assert png_resp.status_code == 400
    with pytest.raises(security.DocumentRejected):
        security.detect_type("扫描件.jpg", b"\xff\xd8\xff\xe0")


# ---------------------------------------------------------------------------
# 第三层：业务级识别
# ---------------------------------------------------------------------------
def test_cross_format_excel_and_word_same_purchase_order_is_duplicate(api):
    excel_content = xlsx_bytes(po_rows(order_no="PO-CROSS-001"))
    excel_task = upload_and_wait(api, "采购订单.xlsx", excel_content)
    assert excel_task["module"] == "purchase_order"

    word_content = docx_po_bytes(
        ["供应商：上海精工机械有限公司", "订单日期：2026-12-01", "采购单号：PO-CROSS-001"],
        [["商品编码", "商品名称", "数量", "单价", "金额"], ["RM-2001", "不锈钢法兰", 10, 38.5, 385]],
    )
    word_resp = upload(api.client, "采购订单.docx", word_content)
    word_task = wait_task(api.client, word_resp.json()["tasks"][0]["id"])
    assert word_task["module"] == "purchase_order"
    assert word_task["content_fingerprint"] != excel_task["content_fingerprint"]
    assert word_task["dedup"]["level"] == "duplicate"
    assert word_task["dedup"]["match_type"] == "business_fingerprint"
    assert word_task["dedup"]["historical"]["id"] == excel_task["id"]
    assert word_task["dedup"]["comparison"]
    assert all(not item["different"] for item in word_task["dedup"]["comparison"])

    # 提交第一张：成功；提交跨格式重复的第二张：被阻止且不创建第二张正式采购单
    first_commit = commit_task(api.client, excel_task["id"])
    assert first_commit.status_code == 200 and first_commit.json()["imported"] == 1
    second_commit = commit_task(api.client, word_task["id"])
    assert second_commit.status_code == 200, second_commit.text
    body = second_commit.json()
    assert body["imported"] == 0 and body["failed"] == 1
    assert "已存在" in body["failures"][0]["reason"]
    assert body["duplicate_check"]["level"] == "duplicate"
    with api.session() as db:
        orders = db.scalars(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-CROSS-001")).all()
        assert len(orders) == 1


def test_same_doc_no_with_changed_amount_shows_diff_and_requires_confirmation(api):
    first = upload_and_wait(api, "采购订单.xlsx", xlsx_bytes(po_rows(order_no="PO-DIFF-001")))
    first_commit = commit_task(api.client, first["id"])
    assert first_commit.json()["imported"] == 1

    modified = upload_and_wait(
        api, "采购订单-金额变化.xlsx", xlsx_bytes(po_rows(order_no="PO-DIFF-001", qty=12))
    )
    decision = modified["dedup"]
    assert decision["level"] == "suspected"
    assert decision["match_type"] == "business_key"
    comparison = {item["field"]: item for item in decision["comparison"]}
    assert comparison["doc_no"]["different"] is False
    assert comparison["quantity_total"]["different"] is True
    assert comparison["total_amount"]["different"] is True
    assert comparison["total_amount"]["current"] == "462.00"
    assert comparison["total_amount"]["historical"] == "385.00"
    assert decision["historical"]["task_no"] == first["task_no"]
    assert decision["historical"]["has_formal_document"] is True

    # 未确认：不自动导入，返回对比结果并保持预览状态
    pending = commit_task(api.client, modified["id"])
    assert pending.status_code == 200, pending.text
    body = pending.json()
    assert body.get("requires_confirmation") is True
    assert body["imported"] == 0 and body["failed"] == 0
    assert body["duplicate_check"]["comparison"]
    assert wait_task(api.client, modified["id"])["status"] == "PREVIEW_READY"
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1

    # 管理员勾选确认继续也不能绕过正式业务唯一约束（同单号已存在）
    confirmed = commit_task(api.client, modified["id"], {"confirm_duplicate": True})
    assert confirmed.status_code == 200, confirmed.text
    confirmed_body = confirmed.json()
    assert confirmed_body["imported"] == 0 and confirmed_body["failed"] == 1
    assert "已存在" in confirmed_body["failures"][0]["reason"]
    with api.session() as db:
        orders = db.scalars(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-DIFF-001")).all()
        assert len(orders) == 1
        assert orders[0].items[0].quantity == 10


def test_same_supplier_different_order_no_allowed_or_confirmed(api):
    first = upload_and_wait(api, "采购订单1.xlsx", xlsx_bytes(po_rows(order_no="PO-NO-001")))
    assert commit_task(api.client, first["id"]).json()["imported"] == 1

    # 同供应商、不同单号、不同明细 → 正常新单据，直接允许
    different = upload_and_wait(
        api, "采购订单2.xlsx", xlsx_bytes(po_rows(order_no="PO-NO-002", qty=6, sku="RM-2002"))
    )
    assert different["dedup"]["level"] == "new"
    second_commit = commit_task(api.client, different["id"])
    assert second_commit.status_code == 200 and second_commit.json()["imported"] == 1

    # 同供应商、不同单号、但商品明细与金额完全相同 → 疑似，不盲目阻止，确认后允许
    similar = upload_and_wait(api, "采购订单3.xlsx", xlsx_bytes(po_rows(order_no="PO-NO-003")))
    assert similar["dedup"]["level"] == "suspected"
    assert similar["dedup"]["match_type"] == "business_similarity"
    diff = {item["field"]: item for item in similar["dedup"]["comparison"]}
    assert diff["doc_no"]["different"] is True
    assert diff["doc_no"]["current"] == "PO-NO-003"
    assert diff["doc_no"]["historical"] == "PO-NO-001"

    pending = commit_task(api.client, similar["id"])
    assert pending.json().get("requires_confirmation") is True
    assert pending.json()["imported"] == 0
    confirmed = commit_task(api.client, similar["id"], {"confirm_duplicate": True})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["imported"] == 1
    with api.session() as db:
        order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-NO-003"))
        assert order is not None
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 3


def test_sales_order_same_customer_same_day_orders_allowed_and_same_order_blocked(api):
    day1 = upload_and_wait(api, "销售订单1.xlsx", xlsx_bytes(so_rows(order_no="SO-DAY-001")))
    assert day1["module"] == "sales_order"
    assert commit_task(api.client, day1["id"]).json()["imported"] == 1

    # 同一客户、同一天、不同订单（明细不同）→ 正常允许
    day2 = upload_and_wait(
        api, "销售订单2.xlsx", xlsx_bytes(so_rows(order_no="SO-DAY-002", qty=2))
    )
    assert day2["dedup"]["level"] == "new"
    assert commit_task(api.client, day2["id"]).json()["imported"] == 1

    # 同一客户、同一天、明细完全相同但单号不同 → 疑似，需销售确认，不能只凭客户+日期阻止
    day3 = upload_and_wait(api, "销售订单3.xlsx", xlsx_bytes(so_rows(order_no="SO-DAY-003")))
    assert day3["dedup"]["level"] == "suspected"
    assert commit_task(api.client, day3["id"]).json().get("requires_confirmation") is True
    confirmed = commit_task(api.client, day3["id"], {"confirm_duplicate": True})
    assert confirmed.status_code == 200 and confirmed.json()["imported"] == 1

    # 同一单号重新保存后上传 → 内容指纹确定重复；即使允许重复导入，提交也被正式唯一约束阻止
    resaved = upload(
        api.client,
        "销售订单1-重存.xlsx",
        resave_xlsx(xlsx_bytes(so_rows(order_no="SO-DAY-001")), width=25, color="00B050"),
    )
    resaved_task = wait_task(api.client, resaved.json()["tasks"][0]["id"])
    assert resaved_task["status"] == "DUPLICATE"
    assert resaved_task["dedup"]["match_type"] == "content_fingerprint"

    again = upload_and_wait(
        api,
        "销售订单1-再次导入.xlsx",
        xlsx_bytes(so_rows(order_no="SO-DAY-001")),
        allow_duplicate=True,
    )
    blocked = commit_task(api.client, again["id"])
    assert blocked.status_code == 200
    assert blocked.json()["imported"] == 0 and blocked.json()["failed"] == 1
    assert "已存在" in blocked.json()["failures"][0]["reason"]
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(SalesOrder)) == 3


def test_duplicate_decision_endpoint_and_audit_trail(api):
    first = upload_and_wait(api, "采购订单A.xlsx", xlsx_bytes(po_rows(order_no="PO-DEC-001")))
    assert commit_task(api.client, first["id"]).json()["imported"] == 1
    similar = upload_and_wait(api, "采购订单B.xlsx", xlsx_bytes(po_rows(order_no="PO-DEC-002")))
    assert similar["dedup"]["level"] == "suspected"

    invalid = api.client.post(
        "/api/document-import/tasks/%d/duplicate-decision" % similar["id"],
        json={"decision": "force_import"},
    )
    assert invalid.status_code == 400

    marked = api.client.post(
        "/api/document-import/tasks/%d/duplicate-decision" % similar["id"],
        json={"decision": "mark_different", "reason": "客户另行下达的第二张订单"},
    )
    assert marked.status_code == 200, marked.text
    marked_task = marked.json()["task"]
    assert marked_task["dedup_state"] == "confirmed_new"
    assert any(item["action"] == "duplicate_decision" for item in marked_task["audit_log"])
    assert any("客户另行下达的第二张订单" in item["detail"] for item in marked_task["audit_log"])

    # 已记录“标记为不同单据”后提交：不再重复要求确认，正常导入
    committed = commit_task(api.client, similar["id"])
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 1
    with api.session() as db:
        assert db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-DEC-002")) is not None


# ---------------------------------------------------------------------------
# 并发与幂等
# ---------------------------------------------------------------------------
def test_concurrent_upload_same_file_creates_only_one_primary_task(api):
    content = xlsx_bytes(po_rows(order_no="PO-CONC-001"))
    sha = security.sha256_hex(content)
    headers = {"Authorization": "Bearer %s" % api.admin_token}

    def _upload_once(_index: int):
        client = TestClient(app)
        response = client.post(
            "/api/document-import/upload",
            files=[("files", ("并发采购.xlsx", content, "application/octet-stream"))],
            headers=headers,
        )
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_upload_once, range(4)))

    created_tasks = []
    duplicate_entries = []
    for status_code, body in results:
        assert status_code == 200, body
        created_tasks.extend(body.get("tasks") or [])
        duplicate_entries.extend(body.get("duplicates") or [])
    assert len(created_tasks) == 1
    assert len(duplicate_entries) == 3
    assert all(item["level"] == "duplicate" and item["match_type"] == "sha256" for item in duplicate_entries)

    primary = wait_task(api.client, created_tasks[0]["id"])
    assert primary["status"] == "PREVIEW_READY"
    with api.session() as db:
        tasks = db.scalars(select(DocumentImportTask).where(DocumentImportTask.file_sha256 == sha)).all()
        assert len(tasks) == 1
        assert tasks[0].dedup_lock_key == "default:%s" % sha


def test_background_task_and_commit_are_idempotent(api):
    content = xlsx_bytes(po_rows(order_no="PO-IDEM-001"))
    response = upload(api.client, "幂等采购.xlsx", content)
    task_id = response.json()["tasks"][0]["id"]
    task = wait_task(api.client, task_id)
    assert task["status"] == "PREVIEW_READY"
    rows_after_parse = row_count(api, task_id)
    assert rows_after_parse == 1

    # 后台任务被重复投递：状态已不是 UPLOADED，不会重复解析/生成预览行
    with api.session() as db:
        import_tasks.process_task_by_id(task_id)
        import_tasks.process_task_by_id(task_id)
    assert row_count(api, task_id) == rows_after_parse

    first_commit = commit_task(api.client, task_id)
    assert first_commit.status_code == 200 and first_commit.json()["imported"] == 1
    # 同一任务重复执行导入：被状态校验拦截，不重复生成正式业务数据
    second_commit = commit_task(api.client, task_id)
    assert second_commit.status_code in (400, 409), second_commit.text
    with api.session() as db:
        assert db.scalar(
            select(func.count()).select_from(PurchaseOrder).where(PurchaseOrder.order_no == "PO-IDEM-001")
        ) == 1


def test_atomic_claim_prevents_concurrent_double_processing(api):
    content = xlsx_bytes(po_rows(order_no="PO-CLAIM-001"))
    with api.session() as db:
        admin = db.scalar(select(User).where(User.username == "admin"))
        batch_no = import_tasks.gen_batch_no()
        task, _ = import_tasks.create_task(db, admin, "并发解析.xlsx", content, batch_no)
        db.commit()
        task_id = task.id

    def _process(_index: int):
        db = api.session()
        try:
            if db.get_bind().dialect.name == "sqlite":
                # SQLite 先读后写会触发读锁升级死锁（立即 SQLITE_BUSY），
                # 用 BEGIN IMMEDIATE 让并发抢占按写锁顺序串行，模拟生产 PG 行锁语义
                db.execute(text("BEGIN IMMEDIATE"))
            task = db.get(DocumentImportTask, task_id)
            try:
                import_tasks.process_uploaded_task(db, task)
                db.commit()
            except Exception:
                db.rollback()
                raise
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(_process, range(3)))

    task = wait_task(api.client, task_id)
    assert task["status"] == "PREVIEW_READY"
    # 只有一次解析生效：1 条有效明细行，不重复生成预览行
    assert row_count(api, task_id) == 1


def test_allow_reimport_does_not_duplicate_business_records(api):
    content = xlsx_bytes(po_rows(order_no="PO-REIMPORT-001"))
    first = upload_and_wait(api, "采购订单.xlsx", content)
    assert commit_task(api.client, first["id"]).json()["imported"] == 1

    # 明确允许重复导入：可以创建审计任务并预览，但提交时被确定重复守卫阻止
    again = upload_and_wait(api, "采购订单-再次.xlsx", content, allow_duplicate=True)
    assert again["duplicate_of"] == first["id"]
    assert again["dedup"]["level"] == "duplicate"
    blocked = commit_task(api.client, again["id"])
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["imported"] == 0 and body["failed"] == 1
    assert "已存在" in body["failures"][0]["reason"]
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1
        order = db.scalar(select(PurchaseOrder).where(PurchaseOrder.order_no == "PO-REIMPORT-001"))
        assert len(order.items) == 1


def test_inventory_duplicate_reimport_does_not_duplicate_stock_logs(api):
    rows = [
        ["商品名称", "实盘数量", "仓库"],
        ["冲击钻", 8, "主仓"],
    ]
    content = xlsx_bytes(rows, title="库存盘点")
    first = upload_and_wait(api, "库存盘点.xlsx", content)
    assert first["module"] == "inventory"
    first_commit = commit_task(api.client, first["id"], {"inventory_mode": "stocktake"})
    assert first_commit.status_code == 200, first_commit.text
    assert first_commit.json()["imported"] == 1
    with api.session() as db:
        logs_before = db.scalar(select(func.count()).select_from(StockLog))
        product = db.get(Product, api.product_id)
        assert product.stock_qty == 8

    again = upload_and_wait(api, "库存盘点-再次.xlsx", content, allow_duplicate=True)
    blocked = commit_task(api.client, again["id"], {"inventory_mode": "stocktake"})
    assert blocked.status_code == 200, blocked.text
    body = blocked.json()
    assert body["imported"] == 0 and body["failed"] == 1
    assert body.get("blocked_by_duplicate") is True
    with api.session() as db:
        assert db.scalar(select(func.count()).select_from(StockLog)) == logs_before
        product = db.get(Product, api.product_id)
        assert product.stock_qty == 8


# ---------------------------------------------------------------------------
# 数据迁移与历史兼容
# ---------------------------------------------------------------------------
LEGACY_DOC_IMPORT_DDL = """
CREATE TABLE document_import_tasks (
    id INTEGER PRIMARY KEY,
    task_no VARCHAR(40) NOT NULL,
    batch_no VARCHAR(40) DEFAULT '',
    username VARCHAR(50) DEFAULT '',
    role VARCHAR(20) DEFAULT '',
    filename VARCHAR(180) DEFAULT '',
    stored_path VARCHAR(300) DEFAULT '',
    file_sha256 VARCHAR(64) DEFAULT '',
    file_size INTEGER DEFAULT 0,
    file_type VARCHAR(10) DEFAULT '',
    status VARCHAR(20) DEFAULT '',
    source_label VARCHAR(120) DEFAULT '',
    module VARCHAR(30) DEFAULT '',
    module_label VARCHAR(40) DEFAULT '',
    confidence FLOAT DEFAULT 0,
    detection_source VARCHAR(20) DEFAULT '',
    row_total INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    duplicate_of INTEGER,
    error_message VARCHAR(500) DEFAULT '',
    options_json TEXT DEFAULT '',
    result_json TEXT DEFAULT '',
    mapping_json TEXT DEFAULT '',
    created_at DATETIME,
    updated_at DATETIME,
    started_at DATETIME,
    finished_at DATETIME
);
INSERT INTO document_import_tasks
    (task_no, username, filename, file_sha256, status, created_at, updated_at)
VALUES
    ('T-LEGACY-1', 'admin', 'a.xlsx', 'sha-same', 'COMPLETED', '2026-01-01 00:00:00', '2026-01-01 00:00:00'),
    ('T-LEGACY-2', 'sales', 'b.xlsx', 'sha-same', 'PREVIEW_READY', '2026-01-02 00:00:00', '2026-01-02 00:00:00'),
    ('T-LEGACY-3', 'admin', 'c.xlsx', 'sha-other', 'COMPLETED', '2026-01-03 00:00:00', '2026-01-03 00:00:00');
UPDATE document_import_tasks SET duplicate_of = 1 WHERE task_no = 'T-LEGACY-2';
"""


def test_schema_migration_adds_dedup_columns_and_backfills_lock_keys(tmp_path):
    db_path = tmp_path / "legacy_doc_import.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(LEGACY_DOC_IMPORT_DDL)
    conn.commit()
    conn.close()

    engine = create_engine(f"sqlite:///{db_path}", future=True)
    ensure_schema(engine)
    ensure_schema(engine)  # 幂等

    with engine.begin() as conn:
        columns = {row["name"] for row in inspect(conn).get_columns("document_import_tasks")}
        assert {
            "tenant_id",
            "content_fingerprint",
            "content_fp_version",
            "business_fingerprint",
            "business_key",
            "dedup_state",
            "dedup_decision_json",
            "dedup_lock_key",
            "commit_key",
        } <= columns
        assert conn.execute(text("SELECT COUNT(*) FROM document_import_tasks")).scalar_one() == 3
        rows = {
            row["task_no"]: row
            for row in conn.execute(
                text("SELECT task_no, tenant_id, dedup_lock_key, content_fingerprint FROM document_import_tasks")
            ).mappings()
        }
        # 历史同 SHA 只有最早主任务持有锁键；历史指纹字段为空，不要求重新解析
        assert rows["T-LEGACY-1"]["dedup_lock_key"] == "default:sha-same"
        assert rows["T-LEGACY-2"]["dedup_lock_key"] is None
        assert rows["T-LEGACY-3"]["dedup_lock_key"] == "default:sha-other"
        assert all(row["tenant_id"] == "default" for row in rows.values())
        assert all(row["content_fingerprint"] == "" for row in rows.values())
        indexes = {row["name"] for row in inspect(conn).get_indexes("document_import_tasks")}
        assert "ux_document_import_tasks_dedup_lock" in indexes
        assert "ux_document_import_tasks_commit_key" in indexes

    # 唯一索引真正生效：重复锁键插入被数据库拒绝
    with engine.connect() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO document_import_tasks (task_no, file_sha256, dedup_lock_key, status) "
                    "VALUES ('T-DUP-LOCK', 'sha-same', 'default:sha-same', 'UPLOADED')"
                )
            )
            conn.commit()
        conn.rollback()
