"""只读扫描 SQLite 金额字段的分/厘尾差，为 Float → Decimal 迁移做前置评估。

不修改数据库：使用 SQLite URI ``mode=ro`` 打开，只执行 SELECT。
发现的是“需要人工确认的候选值”，不是自动迁移依据。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.services.finance_field_audit import (  # noqa: E402
    FloatColumn,
    scan_float_columns,
)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _present_tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def scan_sqlite(
    db_path: Path,
    columns: list[FloatColumn],
    *,
    threshold: float = 1e-9,
    sample_limit: int = 5,
) -> dict:
    """扫描给定列；缺表/缺列跳过并计入 skipped。"""
    uri = "file:" + db_path.resolve().as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        tables = _present_tables(conn)
        results = []
        skipped = []
        missing_tables = set()
        for column in columns:
            if column.table not in tables:
                missing_tables.add(column.table)
                skipped.append({"table": column.table, "column": column.column, "reason": "table_missing"})
                continue
            table_sql = _quote(column.table)
            col_sql = _quote(column.column)
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table_sql})")}
            if column.column not in existing:
                skipped.append({"table": column.table, "column": column.column, "reason": "column_missing"})
                continue
            tail_condition = f"{col_sql} IS NOT NULL AND ABS({col_sql} - ROUND({col_sql}, 2)) > ?"
            half_condition = (
                f"{col_sql} IS NOT NULL AND "
                f"ABS(ABS({col_sql} * 100) - ROUND(ABS({col_sql} * 100)) - 0.5) < 0.000001"
            )
            row_count, tail_values, max_tail, half_cent_values = conn.execute(
                f"SELECT COUNT(*), "
                f"COALESCE(SUM(CASE WHEN {tail_condition} THEN 1 ELSE 0 END), 0), "
                f"COALESCE(MAX(CASE WHEN {tail_condition} THEN ABS({col_sql} - ROUND({col_sql}, 2)) ELSE 0 END), 0), "
                f"COALESCE(SUM(CASE WHEN {half_condition} THEN 1 ELSE 0 END), 0) "
                f"FROM {table_sql}",
                (threshold, threshold),
            ).fetchone()
            samples = []
            if tail_values:
                try:
                    samples = [
                        {"rowid": row[0], "value": row[1]}
                        for row in conn.execute(
                            f"SELECT rowid, {col_sql} FROM {table_sql} "
                            f"WHERE {tail_condition} ORDER BY rowid LIMIT ?",
                            (threshold, sample_limit),
                        )
                    ]
                except sqlite3.OperationalError:
                    samples = [
                        {"value": row[0]}
                        for row in conn.execute(
                            f"SELECT {col_sql} FROM {table_sql} "
                            f"WHERE {tail_condition} LIMIT ?",
                            (threshold, sample_limit),
                        )
                    ]
            results.append(
                {
                    **asdict(column),
                    "rows": int(row_count or 0),
                    "tail_values": int(tail_values or 0),
                    "max_tail": float(max_tail or 0),
                    "half_cent_values": int(half_cent_values or 0),
                    "samples": samples,
                }
            )
        return {
            "db": str(db_path),
            "mode": "read-only",
            "threshold": threshold,
            "columns_scanned": len(results),
            "columns_skipped": len(skipped),
            "missing_tables": sorted(missing_tables),
            "columns_with_tail": sum(1 for row in results if row["tail_values"]),
            "columns_with_half_cent": sum(1 for row in results if row["half_cent_values"]),
            "tail_values": sum(row["tail_values"] for row in results),
            "half_cent_values": sum(row["half_cent_values"] for row in results),
            "columns": results,
            "skipped": skipped,
        }
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=BASE_DIR / "erp.db")
    parser.add_argument("--threshold", type=float, default=1e-9)
    parser.add_argument("--sample", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.db.exists():
        print(f"数据库文件不存在：{args.db}", file=sys.stderr)
        return 2
    columns = [row for row in scan_float_columns() if row.category == "money"]
    result = scan_sqlite(args.db, columns, threshold=args.threshold, sample_limit=args.sample)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"DB: {result['db']}（{result['mode']}）")
    print(f"扫描金额列: {result['columns_scanned']}，跳过: {result['columns_skipped']}")
    print(f"有尾差候选列: {result['columns_with_tail']}，尾差值: {result['tail_values']}")
    print(f"半厘边界候选列: {result['columns_with_half_cent']}，边界值: {result['half_cent_values']}")
    for row in result["columns"]:
        if row["tail_values"] or row["half_cent_values"]:
            print(
                f"- {row['table']}.{row['column']}: rows={row['rows']} "
                f"tail={row['tail_values']} half_cent={row['half_cent_values']} "
                f"max_tail={row['max_tail']} samples={row['samples']}"
            )
    if result["missing_tables"]:
        print("未在库中的表:", ", ".join(result["missing_tables"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
