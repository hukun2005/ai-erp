"""金额精度审计：统计金额列的小数位分布、尾差与合计口径。

用途：
1. 给出「当前数据库里哪些金额列存在超过 2 位小数的历史值」的可复现证据；
2. 提供保守的历史数据规整能力：默认 dry-run，只有显式确认才按分四舍五入，
   并且只改「分位尾差」不重算业务金额（任务书 §5.3：不能静默修改历史金额）；
3. 供前端/运维在升级前做一次体检，避免带着尾差进入新版本。
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session

from .money_guard import CENT, money_columns

# 浮点比较容差：小于 1e-6 视为「已经是分」的等价值，避免 0.1+0.2 这类表示误差被误报
EPSILON = 1e-6


def _rows(db: Session, sql: str, params: dict | None = None):
    return db.execute(text(sql), params or {}).all()


def column_stats(db: Session, table: str, column: str) -> Dict:
    """统计单个金额列：行数、非零行、超 2 位小数行、合计（按分）。"""
    rows = _rows(
        db,
        f"SELECT COUNT(*), "
        f"COALESCE(SUM(CASE WHEN {column} IS NOT NULL AND {column} != 0 THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM({column}), 0) "
        f"FROM {table}",
    )
    total_rows, nonzero_rows, total = rows[0][0], rows[0][1], rows[0][2]
    drift_rows = _rows(
        db,
        f"SELECT COUNT(*) FROM {table} "
        # PostgreSQL 的 round(double precision, int) 未定义，需先转 numeric 再舍入；SQLite 同样支持
        f"WHERE {column} IS NOT NULL AND ABS({column} - ROUND(CAST({column} AS numeric), 2)) > :eps",
        {"eps": EPSILON},
    )[0][0]
    return {
        "table": table,
        "column": column,
        "rows": int(total_rows or 0),
        "nonzero_rows": int(nonzero_rows or 0),
        "over_scale_rows": int(drift_rows or 0),
        "total": round(float(total or 0), 4),
    }


def audit(db: Session, only_issues: bool = False, limit: int = 0) -> Dict:
    """全量金额列体检；`only_issues=True` 只返回有超分位值的列。"""
    stats: List[Dict] = []
    for table, column in money_columns():
        try:
            item = column_stats(db, table, column)
        except Exception as exc:  # pragma: no cover - 老库缺表时跳过而不是整段失败
            stats.append({"table": table, "column": column, "error": str(exc)[:200]})
            continue
        stats.append(item)
    issues = [item for item in stats if item.get("over_scale_rows")]
    payload = {
        "money_columns": len(stats),
        "columns_with_drift": len(issues),
        "drift_rows": sum(item.get("over_scale_rows", 0) for item in issues),
        "normalized": not issues,
        "items": sorted(issues, key=lambda i: i.get("over_scale_rows", 0), reverse=True)
        if only_issues
        else stats,
    }
    if limit and not only_issues:
        payload["items"] = payload["items"][:limit]
    return payload


def normalize(db: Session, dry_run: bool = True) -> Dict:
    """把超分位的金额列四舍五入到分；默认 dry-run，只返回将受影响的行数。"""
    changes: List[Dict] = []
    for table, column in money_columns():
        try:
            affected = _rows(
                db,
                f"SELECT COUNT(*) FROM {table} "
                # PostgreSQL 的 round(double precision, int) 未定义，需先转 numeric 再舍入；SQLite 同样支持
        f"WHERE {column} IS NOT NULL AND ABS({column} - ROUND(CAST({column} AS numeric), 2)) > :eps",
                {"eps": EPSILON},
            )[0][0]
        except Exception as exc:  # pragma: no cover
            changes.append({"table": table, "column": column, "error": str(exc)[:200]})
            continue
        if not affected:
            continue
        if not dry_run:
            db.execute(text(
                f"UPDATE {table} SET {column} = ROUND(CAST({column} AS numeric), 2) "
                f"WHERE {column} IS NOT NULL"
            ))
        changes.append({"table": table, "column": column, "rows": int(affected)})
    if not dry_run:
        db.commit()
    return {
        "dry_run": dry_run,
        "columns": len(changes),
        "rows": sum(item.get("rows", 0) for item in changes),
        "items": changes,
    }


def sum_money(db: Session, table: str, column: str, where: str = "") -> Decimal:
    """按分累加某金额列（SQL 端求和后统一舍入），供对拍使用。"""
    clause = f" WHERE {where}" if where else ""
    total = _rows(db, f"SELECT COALESCE(SUM({column}), 0) FROM {table}{clause}")[0][0]
    return Decimal(str(total or 0)).quantize(CENT, rounding=ROUND_HALF_UP)
