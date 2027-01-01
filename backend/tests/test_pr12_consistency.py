"""PR-12：一致性检测从 5 项扩展到 8 项（质量冻结 / 财务钩稽 / 重复过账）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import text

from app.models import (
    ConsistencyIssue,
    Payment,
    PaymentAllocation,
    QualityInspection,
    StockBalance,
    StockLog,
)
from app.services import consistency


def _run(api, module):
    db = api.session()
    try:
        result = consistency.run_check(db, scope_type="module", scope_key=module, username="admin")
        issues = (
            db.query(ConsistencyIssue)
            .filter(ConsistencyIssue.last_check_id == result["id"])
            .all()
        )
        return result, [(issue.issue_type, issue.module) for issue in issues]
    finally:
        db.close()


def test_checkers_cover_eight_modules():
    assert set(consistency.CHECKERS) == {
        "inventory",
        "purchase",
        "production",
        "finance",
        "document",
        "quality",
        "linkage",
        "idempotency",
    }
    assert set(consistency.MODULES) == set(consistency.CHECKERS)


def test_quality_hold_must_match_frozen_stock(api):
    """检验单持有待检数量，但库存没有对应冻结 → 高风险。"""
    db = api.session()
    try:
        db.add(
            QualityInspection(
                inspection_no="IQC-PR12-001",
                kind="iqc",
                product_id=api.product_id,
                batch_no="PR12-B1",
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                hold_qty=3,
                result="pending",
                release_status="held",
            )
        )
        db.add(
            StockBalance(
                product_id=api.product_id,
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                batch_no="PR12-B1",
                quantity=5,
                frozen_qty=0,
            )
        )
        db.commit()
    finally:
        db.close()

    result, issues = _run(api, "quality")
    assert result["issue_count"] >= 1
    assert ("quality_hold_not_frozen", "quality") in issues


def test_quality_frozen_more_than_hold_is_reported(api):
    """冻结数超过待检合计 → 中风险（可能漏解冻）。"""
    db = api.session()
    try:
        db.add(
            StockBalance(
                product_id=api.product_id,
                warehouse_id=api.warehouse_id,
                location_id=api.location_id,
                batch_no="PR12-B2",
                quantity=5,
                frozen_qty=4,
            )
        )
        db.commit()
    finally:
        db.close()

    result, issues = _run(api, "quality")
    assert result["issue_count"] >= 1
    assert ("frozen_over_quality_hold", "quality") in issues


def test_allocation_to_missing_order_is_reported(api):
    """核销明细指向不存在的销售订单 → 财务钩稽异常。"""
    db = api.session()
    bypass_fk = db.get_bind().dialect.name == "postgresql"
    try:
        if bypass_fk:
            # 模拟 SQLite 历史库遗留的孤儿核销数据（PostgreSQL 外键约束默认拒绝写入）
            db.execute(text("SET session_replication_role = replica"))
        payment = Payment(
            payment_no="PAY-PR12-001",
            customer_id=api.customer_id,
            amount=100.0,
            pay_date=datetime.now(),
            status="posted",
        )
        db.add(payment)
        db.flush()
        db.add(
            PaymentAllocation(
                payment_id=payment.id,
                order_id=999999,
                amount=100.0,
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if bypass_fk:
            db.execute(text("SET session_replication_role = origin"))
            db.commit()
        db.close()

    result, issues = _run(api, "linkage")
    assert result["issue_count"] >= 1
    assert ("ar_allocation_order_missing", "linkage") in issues


def test_duplicate_stock_posting_is_reported(api):
    """同一单号出现完全相同的库存流水 → 疑似重复过账。"""
    db = api.session()
    try:
        for _ in range(2):
            db.add(
                StockLog(
                    product_id=api.product_id,
                    warehouse_id=api.warehouse_id,
                    location_id=api.location_id,
                    batch_no="",
                    change_type="in",
                    biz_type="采购入库",
                    ref_no="IN-PR12-DUP",
                    change_qty=2,
                    stock_before=0,
                    stock_after=2,
                    created_by="admin",
                )
            )
        db.commit()
    finally:
        db.close()

    result, issues = _run(api, "idempotency")
    assert result["issue_count"] >= 1
    assert ("duplicate_stock_posting", "idempotency") in issues
