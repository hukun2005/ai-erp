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

    assert summary["total"] == 251
    assert summary["counts"] == {
        "money": 108,
        "quantity": 82,
        "rate_or_measurement": 57,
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
