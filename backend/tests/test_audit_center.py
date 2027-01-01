"""阶段二：经营审计中心。

覆盖：改前改后留痕、敏感字段脱敏、按模块/单据/日期筛选、CSV 导出、
哈希链校验，以及数据库层禁止修改审计日志。
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.audit import record_change
from app.database import _ensure_audit_triggers


def _write_sample():
    record_change(
        username="admin",
        role="admin",
        module="sales",
        action="修改销售订单",
        action_type="update",
        doc_type="sales_order",
        doc_id=1,
        doc_no="SO-AUDIT-01",
        before={"total_amount": 100, "phone": "13800000000"},
        after={"total_amount": 120},
        reason="客户改单",
    )


def test_change_log_with_masking_and_filters(api):
    _write_sample()
    client = api.client
    listing = client.get("/api/audit-logs", params={"module": "sales"}).json()
    assert listing["total"] >= 1
    row = listing["items"][0]
    assert row["doc_no"] == "SO-AUDIT-01"
    assert row["action_type"] == "update"
    assert row["reason"] == "客户改单"
    assert row["before"]["total_amount"] == 100
    # 手机号写审计前已脱敏
    assert row["before"]["phone"] == "13***00"
    assert row["hash"]

    by_doc = client.get("/api/audit-logs", params={"doc_no": "SO-AUDIT-01"}).json()
    assert by_doc["total"] == 1

    empty = client.get(
        "/api/audit-logs", params={"start_date": "2000-01-01", "end_date": "2000-01-02"}
    ).json()
    assert empty["total"] == 0

    invalid = client.get("/api/audit-logs", params={"start_date": "不是日期"})
    assert invalid.status_code == 400

    verify = client.get("/api/audit-logs/verify").json()
    assert verify["ok"] is True, verify


def test_export_csv_is_audited(api):
    _write_sample()
    response = api.client.get("/api/audit-logs/export", params={"module": "sales"})
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    body = response.content.decode("utf-8-sig")
    assert "SO-AUDIT-01" in body
    listing = api.client.get(
        "/api/audit-logs", params={"action": "导出审计报告"}
    ).json()
    assert listing["total"] == 1


def test_audit_logs_are_append_only(api):
    _write_sample()
    db = api.session()
    try:
        conn = db.get_bind()
        with conn.begin() as connection:
            _ensure_audit_triggers(connection, {"audit_logs"}, conn.dialect.name)
        with pytest.raises(Exception):
            db.execute(text("UPDATE audit_logs SET action = 'hacked'"))
            db.commit()
        db.rollback()
        with pytest.raises(Exception):
            db.execute(text("DELETE FROM audit_logs"))
            db.commit()
    finally:
        db.rollback()
        db.close()


def test_audit_record_succeeds_after_append_only_triggers_are_enabled(api):
    """生产启动会安装追加保护触发器；之后写日志仍必须一次成功且哈希链有效。"""
    db = api.session()
    try:
        with db.get_bind().begin() as connection:
            _ensure_audit_triggers(connection, {"audit_logs"}, connection.dialect.name)
    finally:
        db.close()

    _write_sample()

    listing = api.client.get("/api/audit-logs", params={"doc_no": "SO-AUDIT-01"}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["hash"]
    verify = api.client.get("/api/audit-logs/verify").json()
    assert verify["ok"] is True, verify
