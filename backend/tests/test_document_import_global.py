"""智能文档导入全局入口：最终有效权限、入口预选类型、原文件下载。"""
from __future__ import annotations

import hashlib
import io
import time

import pytest
from openpyxl import Workbook

from app.models import User, UserPermissionGrant
from app.security import create_access_token
from app.services.doc_import import tasks as import_tasks

TERMINAL = ("PREVIEW_READY", "FAILED", "COMPLETED", "PARTIALLY_COMPLETED", "CANCELLED")

CUSTOMER_SHEET = [
    ["客户名称", "联系人", "联系电话", "客户等级"],
    ["全局入口客户", "周经理", "13812345678", "A"],
]

SALES_ORDER_SHEET = [
    ["客户", "销售单号", "订单日期", "商品名称", "数量", "单价"],
    ["杭州远航机电有限公司", "SO-GLOBAL-001", "2026-12-19", "冲击钻", 1, 150],
]


@pytest.fixture(autouse=True)
def doc_import_env(api, monkeypatch):
    monkeypatch.setattr(import_tasks, "SessionLocal", api.session)
    monkeypatch.setattr("app.config.settings.LLM_API_KEY", "", raising=False)
    return api


def xlsx_bytes(rows: list) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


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
                    reason="文档导入全局入口测试",
                    granted_by="admin",
                )
            )
        db.commit()
        return user.id, {"Authorization": "Bearer %s" % create_access_token(user.id, user.username)}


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


def wait_task(client, task_id: int, headers: dict | None = None, timeout: float = 10.0) -> dict:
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


def status_modules(client, headers: dict) -> dict:
    response = client.get("/api/document-import/status", headers=headers)
    assert response.status_code == 200, response.text
    return {item["key"]: item for item in response.json()["modules"]}


def test_status_uses_effective_permissions_and_target_module_is_validated(api):
    _, trimmed = make_user(api, "sales_trim", "sales", [("sales:manage", "deny")])
    _, no_import = make_user(api, "sales_no_import", "sales", [("document:import", "deny")])
    _, granted = make_user(api, "sales_bom_grant", "sales", [("bom:manage", "allow")])

    modules = status_modules(api.client, trimmed)
    assert modules["sales_order"]["allowed"] is False  # 用户级 deny 覆盖角色自带权限
    assert modules["customer"]["allowed"] is True
    assert modules["quotation"]["allowed"] is True
    assert modules["inventory"]["allowed"] is False

    # 用户级 allow 同样进入最终权限：销售账号被单独授予 BOM 导入权限
    assert status_modules(api.client, granted)["bom"]["allowed"] is True

    content = xlsx_bytes(SALES_ORDER_SHEET)
    denied = upload(api.client, "销售订单.xlsx", content, headers=trimmed, module="sales_order")
    assert denied.status_code == 403, denied.text
    assert "sales:manage" in denied.json()["detail"]

    # 入库单现已支持导入：但没有 inbound:manage 的销售账号指定 module=inbound 仍被最终有效权限拒绝
    no_inbound_permission = upload(api.client, "入库.xlsx", content, headers=trimmed, module="inbound")
    assert no_inbound_permission.status_code == 403
    assert "入库单" in no_inbound_permission.json()["detail"]
    assert "inbound:manage" in no_inbound_permission.json()["detail"]
    # 不存在的类型不能上传
    unknown = upload(api.client, "未知.xlsx", content, headers=trimmed, module="not_a_module")
    assert unknown.status_code == 400

    # 有权限的类型可以按入口上下文强制预选，即使文件自动识别会是另一种类型
    customer = xlsx_bytes(CUSTOMER_SHEET)
    forced = upload(api.client, "按报价导入.xlsx", customer, headers=trimmed, module="quotation")
    assert forced.status_code == 200, forced.text
    task = wait_task(api.client, forced.json()["tasks"][0]["id"], headers=trimmed)
    assert task["module"] == "quotation"
    assert task["detection_source"] == "manual"
    assert task["parse"]["classification"]["segments"][0]["module"] == "quotation"
    assert any("入口上下文" in item for item in task["parse"]["classification"]["warnings"])

    # 空 module 保持原有自动识别流程
    auto = upload(api.client, "客户资料.xlsx", customer, headers=trimmed, allow_duplicate=True)
    assert auto.status_code == 200, auto.text
    auto_task = wait_task(api.client, auto.json()["tasks"][0]["id"], headers=trimmed)
    assert auto_task["module"] == "customer"
    assert auto_task["detection_source"] != "manual"

    # 被回收 document:import 的账号不能上传
    no_import_resp = upload(api.client, "客户资料.xlsx", customer, headers=no_import)
    assert no_import_resp.status_code == 403


def test_effective_deny_blocks_commit_and_reclassify_requires_module_permission(api):
    _, trimmed = make_user(api, "sales_trim_commit", "sales", [("sales:manage", "deny")])
    content = xlsx_bytes(SALES_ORDER_SHEET)
    response = upload(api.client, "销售订单.xlsx", content, headers=trimmed)
    assert response.status_code == 200, response.text
    task = wait_task(api.client, response.json()["tasks"][0]["id"], headers=trimmed)
    assert task["module"] == "sales_order", task

    commit = api.client.post(
        "/api/document-import/tasks/%d/commit" % task["id"], json={"options": {}}, headers=trimmed
    )
    assert commit.status_code == 403, commit.text
    assert "sales:manage" in commit.json()["detail"]

    reclassify = api.client.post(
        "/api/document-import/tasks/%d/reclassify" % task["id"],
        json={"module": "purchase_order"},
        headers=trimmed,
    )
    assert reclassify.status_code == 403, reclassify.text
    assert "purchase:manage" in reclassify.json()["detail"]
    # 被拒绝的重新识别不改变任务原模块
    unchanged = api.client.get("/api/document-import/tasks/%d" % task["id"], headers=trimmed).json()
    assert unchanged["module"] == "sales_order"


def test_original_file_download_respects_ownership_and_document_view(api):
    id_a, headers_a = make_user(api, "doc_owner_a", "sales")
    id_b, headers_b = make_user(api, "doc_owner_b", "sales")
    _, no_view = make_user(api, "doc_no_view", "guest_role")
    content = "客户名称,联系人,电话\n原文件客户,孙经理,13700001111\n".encode("utf-8-sig")

    response = upload(api.client, "客户.csv", content, headers=headers_a)
    assert response.status_code == 200, response.text
    task_id = response.json()["tasks"][0]["id"]
    wait_task(api.client, task_id, headers=headers_a)

    own = api.client.get("/api/document-import/tasks/%d/file" % task_id, headers=headers_a)
    assert own.status_code == 200, own.text
    assert own.content == content
    assert hashlib.sha256(own.content).hexdigest() ==  hashlib.sha256(content).hexdigest()
    assert "inline" in own.headers.get("content-disposition", "")

    other = api.client.get("/api/document-import/tasks/%d/file" % task_id, headers=headers_b)
    assert other.status_code == 403
    anonymous_view = api.client.get("/api/document-import/tasks/%d/file" % task_id, headers=no_view)
    assert anonymous_view.status_code == 403
    # 管理员仍可按任务管理语义查看任一账号的原始文件
    admin_view = api.client.get("/api/document-import/tasks/%d/file" % task_id)
    assert admin_view.status_code == 200 and admin_view.content == content
