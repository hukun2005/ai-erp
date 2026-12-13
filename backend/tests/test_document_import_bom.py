"""BOM 文档导入：表头信息区 + 明细列，自动建成品/子件，重复 BOM 号拦截。"""
from __future__ import annotations

import io
import time

import pytest
from openpyxl import Workbook
from sqlalchemy import select

from app.models import BillOfMaterials, Product
from app.services.doc_import import tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def xlsx_bytes(rows: list, title: str = "BOM单") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# 与真实导出模板一致：首行是「Col N」占位行，表头区是「标签: / 值」成对单元格
BOM_ROWS = [
    ["Col 1", "Col 2", "Col 3", "Col 4", "Col 5", "Col 6", "Col 7"],
    ["", "", "", "", "", "BOM单", ""],
    ["BOM单组别:", "S2剃须刀", "", "BOM单编号:", "BOM-TEST-001", "", ""],
    ["物料代码:", "A03.S2ZDZJ0001", "", "物料名称:", "S2剃须刀-裸机-陨石黑", "", ""],
    ["单    位:", "PCS", "", "数    量:", "1.0000", "", ""],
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


def test_bom_sheet_is_recognized_and_imported(api):
    response = upload(api.client, "S2裸机BOM.xlsx", xlsx_bytes(BOM_ROWS))
    tasks = response.json()["tasks"]
    assert len(tasks) == 1
    task = wait_task(api.client, tasks[0]["id"])
    assert task["module"] == "bom" and task["supported"] is True, task
    assert task["status"] == "PREVIEW_READY", task.get("error_message")

    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    assert preview["counts"]["total"] == 3
    assert preview["counts"]["error"] == 0, preview["items"]
    assert preview["counts"]["ready"] + preview["counts"]["warning"] == 3
    first = preview["items"][0]["normalized"]
    assert first["parent_sku"] == "A03.S2ZDZJ0001"
    assert first["bom_no"] == "BOM-TEST-001"
    assert first["sku"] == "A01.SJ.00046"
    assert first["quantity"] == 1.0
    # 胶水用量是 0.0005，不能被金额口径的两位小数舍入成 0
    assert preview["items"][2]["normalized"]["quantity"] == 0.0005
    # 发料仓库不存在时只提示，不阻断
    assert any("供应仓-众视达" in issue["message"] for issue in preview["items"][0]["issues"])

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["imported"] == 3, commit.json()

    with api.session() as db:
        bom = db.scalar(select(BillOfMaterials).where(BillOfMaterials.bom_no == "BOM-TEST-001"))
        assert bom is not None
        assert bom.bom_group == "S2剃须刀"
        assert bom.base_qty == 1.0
        assert bom.audit_status == "draft" and bom.status == "inactive"
        assert len(bom.items) == 3
        parent = db.get(Product, bom.product_id)
        assert parent.sku == "A03.S2ZDZJ0001" and parent.product_type == "finished_good"
        children = {item.product_id: item for item in bom.items}
        mother_board = db.scalar(select(Product).where(Product.sku == "A01.PCBA.00013"))
        assert mother_board.product_type == "raw_material"
        # 文件里损耗率是百分数 2.0000，模型存小数 0.02
        assert abs(children[mother_board.id].loss_rate - 0.02) < 1e-9
        assert children[mother_board.id].quantity == 2.0
        glue = db.scalar(select(Product).where(Product.sku == "A01.FL.000142"))
        assert abs(children[glue.id].quantity - 0.0005) < 1e-12

    # 再导入同一张 BOM：编号已存在必须拦截，不能覆盖已有 BOM
    again = upload(api.client, "S2裸机BOM.xlsx", xlsx_bytes(BOM_ROWS), allow_duplicate=True)
    again_task = wait_task(api.client, again.json()["tasks"][0]["id"])
    second = api.client.post(
        "/api/document-import/tasks/%d/commit" % again_task["id"], json={"options": {}}
    )
    assert second.status_code == 200, second.text
    assert second.json()["imported"] == 0 and second.json()["failed"] == 3
    assert "已存在" in second.json()["failures"][0]["reason"]


def test_bom_duplicate_child_row_is_blocked(api):
    rows = [list(row) for row in BOM_ROWS]
    rows.append([3, "A01.PCBA.00013", "S2主控板", "", "PCS", "1.0000", "0.0000", ""])
    task = wait_task(
        api.client, upload(api.client, "重复子件BOM.xlsx", xlsx_bytes(rows)).json()["tasks"][0]["id"]
    )
    preview = api.client.get("/api/document-import/tasks/%d/preview" % task["id"]).json()
    errors = [item for item in preview["items"] if item["status"] == "error"]
    assert len(errors) == 1
    messages = [
        issue.get("message") or issue.get("detail") or "" for issue in errors[0]["issues"]
    ]
    assert any("重复" in message for message in messages), messages
