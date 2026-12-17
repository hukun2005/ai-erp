"""金额尾差只读扫描：发现候选值且不修改数据库。"""
from __future__ import annotations

import sqlite3

from app.services.finance_field_audit import FloatColumn
from scripts.audit_money_tails import scan_sqlite


def test_money_tail_scan_is_read_only_and_reports_half_cent(tmp_path):
    db = tmp_path / "tail.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE vouchers (id INTEGER PRIMARY KEY, debit REAL, credit REAL, note REAL)"
    )
    conn.executemany(
        "INSERT INTO vouchers (debit, credit, note) VALUES (?, ?, ?)",
        [(1.005, 2.5, 3.333), (10.10, 0.0, None)],
    )
    conn.commit()
    conn.close()
    before = db.read_bytes()

    result = scan_sqlite(
        db,
        [
            FloatColumn("vouchers", "debit", "money"),
            FloatColumn("vouchers", "credit", "money"),
            FloatColumn("vouchers", "note", "money"),
            FloatColumn("missing", "amount", "money"),
        ],
        threshold=1e-9,
        sample_limit=5,
    )

    assert result["mode"] == "read-only"
    assert result["columns_scanned"] == 3
    assert result["columns_skipped"] == 1
    assert result["missing_tables"] == ["missing"]
    by_name = {row["column"]: row for row in result["columns"]}
    assert by_name["debit"]["tail_values"] == 1
    assert by_name["debit"]["half_cent_values"] == 1
    assert abs(by_name["debit"]["max_tail"] - 0.005) < 1e-9
    assert by_name["debit"]["samples"][0]["value"] == 1.005
    assert by_name["credit"]["tail_values"] == 0
    assert by_name["note"]["tail_values"] == 1
    assert db.read_bytes() == before
