"""金额字段审计的分类回归：金额/数量/比率/语义不明确不能混淆。"""
from __future__ import annotations

from app.services.finance_field_audit import (
    classify_float_column,
    scan_float_columns,
    summarize,
)


def test_money_field_audit_classifies_float_columns():
    rows = scan_float_columns()
    summary = summarize(rows)

    # PR #81 新增 production_step_reports.std_hours / actual_hours 两列（工时测量值）。
    # 已核对模型列类型和工序报工业务含义，归入 rate_or_measurement，不是金额。
    # 智能重复单据识别 7.0 新增 document_import_tasks.extract_confidence（内容提取置信度 0~1），
    # 属于比率/测量值，不是金额字段。
    # 质量治理 8.0 新增 sales_return_items.unit_cost / cost_amount（销售退货成本回冲），属于金额字段。
    # 企业初始化与数据迁移中心新增 opening_account_balances.debit / credit（期初余额金额，属于金额字段）
    # 以及 enterprise_onboarding.tax_rate（默认税率，属于比率字段）。
    assert summary["total"] == 259
    assert summary["counts"] == {
        "money": 112,
        "quantity": 82,
        "rate_or_measurement": 61,
        "ambiguous": 4,
        "other_float": 0,
    }


def test_money_field_classification_keeps_rate_and_quantity_separate():
    assert classify_float_column("invoices", "tax_rate") == "rate_or_measurement"
    assert classify_float_column("invoices", "tax_amount") == "money"
    assert classify_float_column("stock_balances", "unit_cost") == "money"
    assert classify_float_column("production_orders", "reported_qty") == "quantity"
    assert classify_float_column("production_policies", "reorder_point") == "quantity"
    assert classify_float_column("voucher_lines", "debit") == "money"
    assert classify_float_column("production_sales_profit", "margin") == "rate_or_measurement"
    assert classify_float_column("prediction_snapshots", "predicted") == "ambiguous"
    assert classify_float_column("decision_records", "accuracy") == "rate_or_measurement"
    assert classify_float_column("production_step_reports", "std_hours") == "rate_or_measurement"
    assert classify_float_column("production_step_reports", "actual_hours") == "rate_or_measurement"
