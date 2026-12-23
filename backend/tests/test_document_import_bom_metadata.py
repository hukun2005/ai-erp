"""BOM 智能导入：Excel 表头/表尾历史元数据识别、预览修正与持久化。"""
from __future__ import annotations

import datetime as dt
import io
import time

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.models import BillOfMaterials, Product
from app.services.doc_import import parsers, tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def build_bom_workbook(footer_rows: list, bom_no: str = "BOM-META-001") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "BOM单"
    rows = [
        ["Col 1", "Col 2", "Col 3", "Col 4", "Col 5", "Col 6", "Col 7", "Col 8"],
        ["", "", "", "", "", "BOM单", "", ""],
        ["BOM单组别:", "S2剃须刀", "", "BOM单编号:", bom_no, "", "", ""],
        ["物料代码:", "A03.S2ZDZJ0001", "", "物料名称:", "S2剃须刀-裸机-陨石黑", "", "", ""],
        ["单    位:", "PCS", "", "数    量:", "1.0000", "", "", ""],
        [
            "顺序号",
            "物料代码(*)",
            "物料名称",
            "规格型号",
            "单位(*)",
            "用量",
            "损耗率(%)",
            "发料仓库(*)",
        ],
        [1, "A01.SJ.00046", "S2刀网外壳", "", "PCS", "1.0000", "0.0000", "供应仓-众视达"],
        [2, "A01.PCBA.00013", "S2主控板", "", "PCS", "2.0000", "2.0000", ""],
        [3, "A01.FL.000142", "硅胶胶水_古乐居", "", "PCS", "0.0005", "0.0000", ""],
        ["合计", "", "", "", "", "3.0005", "", ""],
    ]
    for row in rows:
        sheet.append(row)
    for offset, row in enumerate(footer_rows, start=len(rows) + 1):
        for col, value in enumerate(row, start=1):
            if value is not None:
                sheet.cell(row=offset, column=col, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def main_footer_rows() -> list:
    # 横向多组相邻标签/值 + 合并单元格 + 日期对象/字符串 + 未知标签
    return [
        [
            "建立人员:",
            "田冲",
            "建立日期:",
            dt.date(2024, 1, 5),
            "审核人员:",
            "李四",
            "审核日期:",
            "2024/1/6",
        ],
        [
            "最后更新人员:",
            None,
            "王五",
            "最后更新日期:",
            dt.date(2024, 2, 1),
            "制表人:",
            "赵六",
        ],
    ]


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


def metadata_map(task_or_payload: dict) -> dict:
    payload = task_or_payload.get("document_metadata") or {}
    return {item["key"]: item for item in payload.get("fields") or []}


def test_bom_footer_metadata_is_recognized_and_persisted(api):
    content = build_bom_workbook(main_footer_rows())
    # 合并单元格：最后更新人员标签跨两列，值在 C 列
    from openpyxl import load_workbook

    loaded = load_workbook(io.BytesIO(content))
    sheet = loaded.active
    sheet.merge_cells(start_row=12, start_column=1, end_row=12, end_column=2)
    merged_buffer = io.BytesIO()
    loaded.save(merged_buffer)
    content = merged_buffer.getvalue()

    task = wait_task(
        api.client, upload(api.client, "S2裸机BOM-元数据.xlsx", content).json()["tasks"][0]["id"]
    )
    assert task["module"] == "bom" and task["supported"] is True, task
    assert task["status"] == "PREVIEW_READY", task.get("error_message")

    meta = metadata_map(task)
    assert meta["created_by"]["value"] == "田冲"
    assert meta["created_at"]["value"] == "2024-01-05"
    assert meta["auditor"]["value"] == "李四"
    assert meta["audited_at"]["value"] == "2024-01-06"
    assert meta["updated_by"]["value"] == "王五"
    assert meta["updated_at"]["value"] == "2024-02-01"
    # 未知标签必须提示，不能静默丢失，也不能错误映射到业务字段
    assert any("制表人" in warning for warning in task["document_metadata"]["warnings"])
    assert any(item["label"] == "制表人" for item in task["document_metadata"]["unrecognized"])

    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    # 明细数量不变：3 行明细 + 1 行合计被排除，表尾元数据不会变成明细或失败行
    assert preview["counts"]["total"] == 4
    assert preview["counts"]["ready"] + preview["counts"]["warning"] == 3
    assert preview["counts"]["excluded"] == 1
    assert preview["counts"]["error"] == 0
    for item in preview["items"]:
        assert "created_by" not in item["normalized"]
        assert "auditor" not in item["normalized"]
        assert "制表人" not in " ".join(str(value) for value in item["raw"].get("values", []))
    assert preview["items"][0]["normalized"]["quantity"] == 1.0
    assert preview["items"][2]["normalized"]["quantity"] == 0.0005

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 3, commit.json()

    with api.session() as db:
        bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == "BOM-META-001"))
        assert bom is not None
        # 历史审核信息只作为元数据保存，不触发审核流程，BOM 仍为草稿未激活
        assert bom.audit_status == "draft" and bom.status == "inactive"
        assert bom.created_by == "田冲"
        assert bom.created_at.strftime("%Y-%m-%d") == "2024-01-05"
        assert bom.auditor == "李四"
        assert bom.audited_at.strftime("%Y-%m-%d") == "2024-01-06"
        assert bom.updated_by == "王五"
        assert bom.updated_at.strftime("%Y-%m-%d") == "2024-02-01"
        assert len(bom.items) == 3
        children = {item.product_id: item for item in bom.items}
        mother_board = db.scalar(select(Product).where(Product.sku == "A01.PCBA.00013"))
        glue = db.scalar(select(Product).where(Product.sku == "A01.FL.000142"))
        assert abs(children[mother_board.id].loss_rate - 0.02) < 1e-9
        assert children[mother_board.id].quantity == 2.0
        assert abs(children[glue.id].quantity - 0.0005) < 1e-12
        bom_id = bom.id

    # BOM 详情与列表展示建立/审核/最后更新信息
    detail = api.client.get("/api/boms/%d" % bom_id)
    assert detail.status_code == 200, detail.text
    detail_data = detail.json()
    assert detail_data["created_by"] == "田冲"
    assert detail_data["created_at"].startswith("2024-01-05")
    assert detail_data["auditor"] == "李四"
    assert detail_data["audited_at"].startswith("2024-01-06")
    assert detail_data["updated_by"] == "王五"
    assert detail_data["updated_at"].startswith("2024-02-01")

    listing = api.client.get("/api/boms", params={"keyword": "BOM-META-001"}).json()
    row = next(item for item in listing["items"] if item["bom_no"] == "BOM-META-001")
    assert row["created_by"] == "田冲"
    assert row["auditor"] == "李四"
    assert row["updated_by"] == "王五"
    assert row["created_at"].startswith("2024-01-05")
    assert row["updated_at"].startswith("2024-02-01")

    # 重复 BOM 编号继续拦截；表尾元数据不会产生额外失败记录
    again = upload(api.client, "S2裸机BOM-元数据.xlsx", content, allow_duplicate=True)
    again_task = wait_task(api.client, again.json()["tasks"][0]["id"])
    second = api.client.post(
        "/api/document-import/tasks/%d/commit" % again_task["id"], json={"options": {}}
    )
    assert second.status_code == 200, second.text
    assert second.json()["imported"] == 0 and second.json()["failed"] == 3
    assert "已存在" in second.json()["failures"][0]["reason"]
    assert len(second.json()["failures"]) == 3


def test_same_cell_blank_and_unknown_metadata_and_manual_fix(api):
    footer = [
        ["建立人员：张三", "建立日期：2024/3/5 09:30:00", "审核人员：", "审核日期："],
        ["最后更新人员:", "李四"],
        ["最后更新日期:", "2024年3月6日"],
        ["审批人:", "王五"],
    ]
    content = build_bom_workbook(footer, bom_no="BOM-META-002")
    task = wait_task(
        api.client, upload(api.client, "同格元数据BOM.xlsx", content).json()["tasks"][0]["id"]
    )
    assert task["status"] == "PREVIEW_READY", task.get("error_message")
    meta = metadata_map(task)
    assert meta["created_by"]["value"] == "张三"
    assert meta["created_at"]["value"] == "2024-03-05 09:30:00"
    assert meta["auditor"]["value"] == ""
    assert meta["audited_at"]["value"] == ""
    assert meta["updated_by"]["value"] == "李四"
    assert meta["updated_at"]["value"] == "2024-03-06"
    # 「审批人」不是审核人员别名，不能错误映射到 auditor
    assert any(item["label"] == "审批人" and item["value"] == "王五" for item in task["document_metadata"]["unrecognized"])

    # 人工修正空白/未识别字段
    fixed = api.client.post(
        "/api/document-import/tasks/%d/metadata" % task["id"],
        json={"values": {"auditor": "人工审核", "audited_at": "2024-03-07"}},
    )
    assert fixed.status_code == 200, fixed.text
    fixed_meta = metadata_map(fixed.json()["task"])
    assert fixed_meta["auditor"]["value"] == "人工审核"
    assert fixed_meta["auditor"]["source_type"] == "user"
    assert fixed_meta["audited_at"]["value"] == "2024-03-07"

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 3
    with api.session() as db:
        bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == "BOM-META-002"))
        assert bom is not None
        assert bom.created_by == "张三"
        assert bom.created_at.strftime("%Y-%m-%d %H:%M:%S") == "2024-03-05 09:30:00"
        assert bom.auditor == "人工审核"
        assert bom.audited_at.strftime("%Y-%m-%d") == "2024-03-07"
        assert bom.updated_by == "李四"
        assert bom.updated_at.strftime("%Y-%m-%d") == "2024-03-06"
        assert bom.audit_status == "draft" and bom.status == "inactive"


def test_invalid_date_metadata_warns_and_does_not_fail_rows(api):
    footer = [["建立人员:", "田冲", "建立日期:", "不是日期", "审核人员:", "李四"]]
    content = build_bom_workbook(footer, bom_no="BOM-META-003")
    task = wait_task(
        api.client, upload(api.client, "非法日期BOM.xlsx", content).json()["tasks"][0]["id"]
    )
    assert task["status"] == "PREVIEW_READY", task.get("error_message")
    meta = metadata_map(task)
    assert meta["created_at"]["status"] == "invalid"
    assert meta["created_at"]["value"] == ""
    assert any("建立日期" in warning for warning in task["document_metadata"]["warnings"])
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    assert preview["counts"]["error"] == 0
    assert preview["counts"]["ready"] + preview["counts"]["warning"] == 3

    # 非法日期不能保存，必须给出可读错误
    rejected = api.client.post(
        "/api/document-import/tasks/%d/metadata" % task["id"],
        json={"values": {"created_at": "2024-99-99"}},
    )
    assert rejected.status_code == 400, rejected.text
    corrected = api.client.post(
        "/api/document-import/tasks/%d/metadata" % task["id"],
        json={"values": {"created_at": "2024-04-01"}},
    )
    assert corrected.status_code == 200, corrected.text
    assert metadata_map(corrected.json()["task"])["created_at"]["value"] == "2024-04-01"

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    with api.session() as db:
        bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == "BOM-META-003"))
        assert bom is not None
        assert bom.created_at.strftime("%Y-%m-%d") == "2024-04-01"
        assert bom.created_by == "田冲"
        assert bom.auditor == "李四"
        assert bom.audit_status == "draft" and bom.status == "inactive"


def test_parse_xlsx_footer_metadata_not_treated_as_detail(api):
    content = build_bom_workbook(main_footer_rows())
    document = parsers.parse_xlsx(content)
    segment = document["segments"][0]
    # 3 行明细 + 1 行合计；表尾元数据已进入 metadata_context，不在 rows 中
    assert len(segment["rows"]) == 4
    assert segment["rows"][-1][0] == "合计"
    assert segment["metadata_context"]["建立人员"] == "田冲"
    assert segment["metadata_context"]["审核人员"] == "李四"
    assert segment["metadata_context"]["制表人"] == "赵六"
    assert all("制表人" not in " ".join(row) for row in segment["rows"])
