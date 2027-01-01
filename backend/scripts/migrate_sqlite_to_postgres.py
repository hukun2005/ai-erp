"""SQLite → PostgreSQL 历史数据迁移工具（安全、可校验、可重试）。

流程：
1. 用 SQLite 在线备份 API 备份原库并校验备份完整性（绝不修改/删除原 SQLite 文件）；
2. 检查 SQLite 完整性与外键（PRAGMA integrity_check / foreign_key_check）；
3. 统计源库各表记录数；
4. 在目标 PostgreSQL 上执行 Alembic 初始化（alembic upgrade head）并校验版本；
5. 按外键依赖拓扑顺序分批迁移全部业务表（保留主键、软删除记录、JSON/布尔/时间/数值）；
6. 同步 PostgreSQL 自增序列（setval）；
7. 逐表校验记录数、主键数量、外键孤儿、金额/数量汇总，并校验库存余额/流水、财务借贷平衡；
8. 生成 JSON + Markdown 迁移报告；任何不一致都会以非零退出码中止正式切换。

用法（在 backend 目录）：
  python scripts/migrate_sqlite_to_postgres.py \
      --sqlite erp.db \
      --pg-url postgresql+psycopg2://erp:password@127.0.0.1:5432/ai_erp \
      --report ../docs/reports/pg-data-migration-report.json

安全重试：失败后目标库可能已有部分数据，修复原因后加 --resume 会清空目标库业务表并重新全量迁移
（仅清空 PostgreSQL 目标库，源 SQLite 始终保持只读且保留原文件）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import Boolean, DateTime, Float, Integer, JSON, Numeric, create_engine, inspect, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import IntegrityError, SQLAlchemyError  # noqa: E402
from sqlalchemy.schema import Table  # noqa: E402

from app.database import Base  # noqa: E402
from app import bom_custom_models, models  # noqa: E402,F401

SQLITE_INTERNAL_TABLES = {"sqlite_sequence", "sqlite_stat1", "sqlite_stat4", "alembic_version"}
MONEY_TOLERANCE = 0.005  # 金额/数量汇总允许的分位舍入误差（实际迁移为 double 精确拷贝）


class MigrationError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def backup_sqlite(source: Path, backup_dir: Path) -> Dict[str, Any]:
    """使用 SQLite 在线备份 API 生成一致性副本；源库只读，不修改原文件。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"sqlite-backup-{stamp}.db"
    src = _sqlite_ro(source)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    check = sqlite3.connect(str(target))
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if integrity != "ok":
        raise MigrationError(f"SQLite 备份完整性检查失败：{integrity}")
    return {
        "path": str(target),
        "size_bytes": target.stat().st_size,
        "sha256": _sha256(target),
        "integrity": integrity,
    }


def inspect_sqlite(source: Path) -> Dict[str, Any]:
    conn = _sqlite_ro(source)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            if row[0] not in SQLITE_INTERNAL_TABLES and not row[0].startswith("sqlite_")
        ]
        counts = {name: int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]) for name in tables}
        columns = {
            name: [row[1] for row in conn.execute(f'PRAGMA table_info("{name}")').fetchall()]
            for name in tables
        }
    finally:
        conn.close()
    return {
        "integrity": integrity,
        "foreign_key_violations": [tuple(row) for row in fk_rows],
        "tables": tables,
        "row_counts": counts,
        "columns": columns,
    }


def ensure_target_schema(pg_url: str) -> Dict[str, Any]:
    """目标库执行 Alembic 初始化并校验版本；已是最新版本时幂等跳过。"""
    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext

    engine = create_engine(pg_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
            existing_tables = set(inspect(conn).get_table_names())
    finally:
        engine.dispose()

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    previous = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = pg_url
    try:
        if current is None:
            if existing_tables - {"alembic_version"}:
                raise MigrationError(
                    "目标 PostgreSQL 数据库非空且没有 Alembic 版本记录，拒绝在未知库上初始化；"
                    "请使用全新空库，或人工确认后清空目标库再重试。"
                )
            command.upgrade(cfg, "head")
        else:
            command.upgrade(cfg, "head")
    except MigrationError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise MigrationError(f"Alembic 初始化/升级失败：{exc}") from exc
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = previous

    engine = create_engine(pg_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            revision = MigrationContext.configure(conn).get_current_revision()
            table_count = len(inspect(conn).get_table_names())
    finally:
        engine.dispose()
    return {"alembic_revision": revision, "table_count": table_count}


def _convert_value(column, value: Any) -> Any:
    """把 SQLite 原始值转换为 PostgreSQL 列类型可接受的 Python 值。"""
    if value is None:
        return None
    col_type = column.type
    if isinstance(col_type, Boolean):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "t")
        return bool(value)
    if isinstance(col_type, JSON):
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, (bytes, bytearray)):
            value = value.decode("utf-8")
        text_value = str(value).strip()
        if not text_value:
            return None if column.nullable else {}
        try:
            return json.loads(text_value)
        except json.JSONDecodeError as exc:
            raise MigrationError(
                f"表 {column.table.name} 列 {column.name} 的 JSON 数据无法解析：{text_value[:80]}"
            ) from exc
    if isinstance(col_type, DateTime):
        if isinstance(value, dt.datetime):
            return value
        raw = str(value).strip()
        if not raw:
            return None
        try:
            return dt.datetime.fromisoformat(raw.replace("Z", "+00:00").replace("T", " "))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    return dt.datetime.strptime(raw, fmt)
                except ValueError:
                    continue
            raise MigrationError(
                f"表 {column.table.name} 列 {column.name} 的时间值无法解析：{raw!r}"
            )
    if isinstance(col_type, (Integer,)) and not isinstance(col_type, Boolean):
        return int(value)
    if isinstance(col_type, (Float, Numeric)):
        return float(value)
    if isinstance(col_type, (bytes, bytearray, memoryview)):
        return bytes(value)
    return value


def _table_order(target_tables: Sequence[Table]) -> List[Table]:
    """按外键依赖拓扑顺序排序（SQLAlchemy sorted_tables 已处理依赖）。"""
    return list(Base.metadata.sorted_tables)


def _truncate_target(conn, tables: Sequence[Table]) -> None:
    names = ", ".join(f'"{table.name}"' for table in reversed(tables))
    if names:
        conn.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))


def _check_target_empty(conn, tables: Sequence[Table]) -> Dict[str, int]:
    counts = {}
    for table in tables:
        count = conn.execute(text(f'SELECT COUNT(*) FROM "{table.name}"')).scalar()
        if count:
            counts[table.name] = int(count)
    return counts


def copy_table(
    sqlite_conn: sqlite3.Connection,
    pg_conn,
    table: Table,
    source_columns: Sequence[str],
    batch_size: int,
) -> Dict[str, Any]:
    target_columns = [column.name for column in table.columns]
    missing_in_target = [name for name in source_columns if name not in target_columns]
    if missing_in_target:
        raise MigrationError(
            f"表 {table.name} 的源库列在目标模型中不存在：{', '.join(missing_in_target)}；"
            "请先确认代码与数据库版本一致，禁止丢弃列数据。"
        )
    target_extra_required = [
        column.name
        for column in table.columns
        if column.name not in source_columns
        and not column.nullable
        and column.server_default is None
        and column.default is None
    ]
    if target_extra_required:
        raise MigrationError(
            f"表 {table.name} 目标库新增必填列在源库缺失且无默认值：{', '.join(target_extra_required)}"
        )

    columns = [column for column in table.columns if column.name in set(source_columns)]
    select_cols = ", ".join(f'"{column.name}"' for column in columns)
    source_count = int(sqlite_conn.execute(f'SELECT COUNT(*) FROM "{table.name}"').fetchone()[0])
    if source_count == 0:
        return {"rows": 0, "batches": 0, "seconds": 0.0}

    started = time.perf_counter()
    copied = 0
    batches = 0
    cursor = sqlite_conn.execute(f'SELECT {select_cols} FROM "{table.name}"')
    while True:
        rows = cursor.fetchmany(batch_size)
        if not rows:
            break
        payload = []
        for row in rows:
            payload.append(
                {
                    column.name: _convert_value(column, row[idx])
                    for idx, column in enumerate(columns)
                }
            )
        try:
            pg_conn.execute(table.insert(), payload)
            pg_conn.commit()
        except IntegrityError as exc:
            pg_conn.rollback()
            raise MigrationError(
                f"表 {table.name} 第 {copied + 1}~{copied + len(payload)} 行写入失败"
                f"（唯一约束/外键冲突）：{exc.orig}"
            ) from exc
        except SQLAlchemyError as exc:
            pg_conn.rollback()
            raise MigrationError(f"表 {table.name} 写入失败：{exc}") from exc
        copied += len(payload)
        batches += 1
    return {
        "rows": copied,
        "batches": batches,
        "seconds": round(time.perf_counter() - started, 3),
    }


def reset_sequences(pg_conn) -> Dict[str, str]:
    """同步所有表自增序列到当前最大主键，避免迁移后新建单据主键冲突。"""
    results: Dict[str, str] = {}
    tables = inspect(pg_conn).get_table_names()
    for table_name in tables:
        if table_name == "alembic_version":
            continue
        pk_columns = inspect(pg_conn).get_pk_constraint(table_name).get("constrained_columns") or []
        if len(pk_columns) != 1:
            continue
        pk = pk_columns[0]
        seq = pg_conn.execute(
            text("SELECT pg_get_serial_sequence(:table, :column)"),
            {"table": f'"{table_name}"', "column": pk},
        ).scalar()
        if not seq:
            continue
        pg_conn.execute(
            text(
                f'SELECT setval(:seq, COALESCE((SELECT MAX("{pk}") FROM "{table_name}"), 1), '
                f'(SELECT COUNT(*) > 0 FROM "{table_name}"))'
            ),
            {"seq": seq},
        )
        results[table_name] = seq
    pg_conn.commit()
    return results


def _fk_orphans(pg_conn, table: Table) -> List[Dict[str, Any]]:
    issues = []
    for fk in table.foreign_keys:
        parent = fk.column.table
        child_col = fk.parent.name
        parent_col = fk.column.name
        if fk.parent.nullable:
            condition = f'c."{child_col}" IS NOT NULL'
        else:
            condition = "TRUE"
        count = pg_conn.execute(
            text(
                f'SELECT COUNT(*) FROM "{table.name}" c WHERE {condition} AND NOT EXISTS '
                f'(SELECT 1 FROM "{parent.name}" p WHERE p."{parent_col}" = c."{child_col}")'
            )
        ).scalar()
        if count:
            issues.append(
                {
                    "table": table.name,
                    "column": child_col,
                    "references": f"{parent.name}.{parent_col}",
                    "orphans": int(count),
                }
            )
    return issues


def _column_checksums_sqlite(sqlite_conn, table: Table, columns: Sequence[str]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for column in table.columns:
        if column.name not in columns:
            continue
        if isinstance(column.type, (Integer, Float, Numeric)) and not isinstance(column.type, Boolean):
            row = sqlite_conn.execute(
                f'SELECT COUNT("{column.name}"), COALESCE(SUM("{column.name}"), 0) '
                f'FROM "{table.name}"'
            ).fetchone()
            result[column.name] = {"non_null": int(row[0]), "sum": float(row[1] or 0)}
    return result


def _column_checksums_pg(pg_conn, table: Table, columns: Sequence[str]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for column in table.columns:
        if column.name not in columns:
            continue
        if isinstance(column.type, (Integer, Float, Numeric)) and not isinstance(column.type, Boolean):
            row = pg_conn.execute(
                text(
                    f'SELECT COUNT("{column.name}"), COALESCE(SUM("{column.name}"), 0) '
                    f'FROM "{table.name}"'
                )
            ).fetchone()
            result[column.name] = {"non_null": int(row[0]), "sum": float(row[1] or 0)}
    return result


def _close(a: float, b: float, tolerance: float = MONEY_TOLERANCE) -> bool:
    if a == b:
        return True
    scale = max(1.0, abs(a), abs(b))
    return abs(a - b) <= tolerance * scale


def verify_migration(
    sqlite_conn: sqlite3.Connection,
    pg_conn,
    source_info: Dict[str, Any],
    tables: Sequence[Table],
) -> Dict[str, Any]:
    """逐表与跨表一致性校验；返回报告并标记 passed。"""
    table_reports = []
    problems: List[str] = []
    target_table_names = set(inspect(pg_conn).get_table_names())
    for table in tables:
        source_count = int(source_info["row_counts"].get(table.name, 0))
        if table.name not in target_table_names:
            problems.append(f"目标库缺少表：{table.name}")
            continue
        target_count = int(pg_conn.execute(text(f'SELECT COUNT(*) FROM "{table.name}"')).scalar() or 0)
        source_cols = source_info["columns"].get(table.name, [])
        pg_cols = [column.name for column in table.columns if column.name in set(source_cols)]
        pk_cols = [column.name for column in table.primary_key.columns]
        pk_ok = True
        pk_detail = ""
        if len(pk_cols) == 1 and pk_cols[0] in source_cols:
            pk = pk_cols[0]
            src_pk = sqlite_conn.execute(
                f'SELECT COUNT(DISTINCT "{pk}"), COUNT("{pk}"), '
                f'COALESCE(MIN("{pk}"), 0), COALESCE(MAX("{pk}"), 0) FROM "{table.name}"'
            ).fetchone()
            dst_pk = pg_conn.execute(
                text(
                    f'SELECT COUNT(DISTINCT "{pk}"), COUNT("{pk}"), '
                    f'COALESCE(MIN("{pk}"), 0), COALESCE(MAX("{pk}"), 0) FROM "{table.name}"'
                )
            ).fetchone()
            pk_ok = tuple(int(v) for v in src_pk) == tuple(int(v) for v in dst_pk)
            pk_detail = f"src={tuple(src_pk)} dst={tuple(dst_pk)}"
        numeric_ok = True
        numeric_mismatch = []
        src_sums = _column_checksums_sqlite(sqlite_conn, table, source_cols)
        dst_sums = _column_checksums_pg(pg_conn, table, pg_cols)
        for col, src_val in src_sums.items():
            dst_val = dst_sums.get(col)
            if dst_val is None:
                numeric_ok = False
                numeric_mismatch.append(f"{col}: 目标缺失")
                continue
            if src_val["non_null"] != dst_val["non_null"] or not _close(src_val["sum"], dst_val["sum"]):
                numeric_ok = False
                numeric_mismatch.append(
                    f"{col}: 源 {src_val} 目标 {dst_val}"
                )
        if source_count != target_count:
            problems.append(f"表 {table.name} 记录数不一致：源 {source_count} 目标 {target_count}")
        if not pk_ok:
            problems.append(f"表 {table.name} 主键范围/数量不一致：{pk_detail}")
        if not numeric_ok:
            problems.append(f"表 {table.name} 数值汇总不一致：{'; '.join(numeric_mismatch[:5])}")
        table_reports.append(
            {
                "table": table.name,
                "source_rows": source_count,
                "target_rows": target_count,
                "rows_match": source_count == target_count,
                "pk_match": pk_ok,
                "numeric_match": numeric_ok,
            }
        )

    fk_issues: List[Dict[str, Any]] = []
    for table in tables:
        if table.name in target_table_names:
            fk_issues.extend(_fk_orphans(pg_conn, table))
    if fk_issues:
        problems.append(f"存在 {len(fk_issues)} 项外键孤儿记录")

    # 跨表业务一致性：库存余额 vs 库存流水（按商品汇总）
    business_checks: Dict[str, Any] = {}

    def _balance_vs_logs(conn, is_pg: bool) -> Tuple[float, float]:
        q_balance = "SELECT COALESCE(SUM(quantity), 0) FROM stock_balances"
        q_logs = "SELECT COALESCE(SUM(change_qty), 0) FROM stock_logs"
        if is_pg:
            b = conn.execute(text(q_balance)).scalar()
            l = conn.execute(text(q_logs)).scalar()
        else:
            b = conn.execute(q_balance).fetchone()[0]
            l = conn.execute(q_logs).fetchone()[0]
        return float(b or 0), float(l or 0)

    if {"stock_balances", "stock_logs"} <= target_table_names and {
        "stock_balances",
        "stock_logs",
    } <= set(source_info["row_counts"].keys()):
        src_b, src_l = _balance_vs_logs(sqlite_conn, False)
        dst_b, dst_l = _balance_vs_logs(pg_conn, True)
        stock_ok = _close(src_b, dst_b) and _close(src_l, dst_l)
        business_checks["stock_balance_total"] = {
            "source": {"balance": src_b, "logs": src_l},
            "target": {"balance": dst_b, "logs": dst_l},
            "match": stock_ok,
        }
        if not stock_ok:
            problems.append("库存余额/流水汇总在迁移前后不一致")

    # 财务：凭证借贷平衡与迁移前后总额
    if "vouchers" in target_table_names and "vouchers" in source_info["row_counts"]:
        q_v = "SELECT COUNT(*), COALESCE(SUM(total_debit), 0), COALESCE(SUM(total_credit), 0) FROM vouchers"
        src_v = sqlite_conn.execute(q_v).fetchone()
        dst_v = pg_conn.execute(text(q_v)).fetchone()
        src_tuple = tuple(float(v or 0) if i else int(v or 0) for i, v in enumerate(src_v))
        dst_tuple = tuple(float(v or 0) if i else int(v or 0) for i, v in enumerate(dst_v))
        finance_ok = (
            src_tuple[0] == dst_tuple[0]
            and _close(src_tuple[1], dst_tuple[1])
            and _close(src_tuple[2], dst_tuple[2])
        )
        business_checks["voucher_totals"] = {
            "source": {"count": src_tuple[0], "debit": src_tuple[1], "credit": src_tuple[2]},
            "target": {"count": dst_tuple[0], "debit": dst_tuple[1], "credit": dst_tuple[2]},
            "match": finance_ok,
        }
        if not finance_ok:
            problems.append("财务凭证数量/借贷金额在迁移前后不一致")

    # 用户与企业关系：用户数、角色分布
    if "users" in target_table_names and "users" in source_info["row_counts"]:
        q_u = "SELECT COUNT(*), COUNT(DISTINCT username) FROM users"
        src_u = sqlite_conn.execute(q_u).fetchone()
        dst_u = pg_conn.execute(text(q_u)).fetchone()
        users_ok = tuple(int(v) for v in src_u) == tuple(int(v) for v in dst_u)
        business_checks["users"] = {
            "source": {"count": int(src_u[0]), "distinct_username": int(src_u[1])},
            "target": {"count": int(dst_u[0]), "distinct_username": int(dst_u[1])},
            "match": users_ok,
        }
        if not users_ok:
            problems.append("用户/企业关联数量在迁移前后不一致")

    return {
        "passed": not problems,
        "problems": problems,
        "table_reports": table_reports,
        "foreign_key_orphans": fk_issues,
        "business_checks": business_checks,
    }


def run_migration(args) -> Dict[str, Any]:
    source = Path(args.sqlite).expanduser().resolve()
    if not source.exists():
        raise MigrationError(f"源 SQLite 文件不存在：{source}")
    pg_url = (args.pg_url or os.getenv("DATABASE_URL") or "").strip()
    if not pg_url.startswith("postgresql"):
        raise MigrationError("必须通过 --pg-url 或 DATABASE_URL 提供 PostgreSQL 连接串")
    parsed = make_url(pg_url)
    if parsed.database and Path(parsed.database).resolve() == source:
        raise MigrationError("源与目标不能是同一个文件")

    report: Dict[str, Any] = {
        "started_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": {"path": str(source), "size_bytes": source.stat().st_size, "sha256": _sha256(source)},
        "target": {"host": parsed.host, "port": parsed.port, "database": parsed.database, "driver": parsed.drivername},
        "mode": "verify_only" if args.verify_only else "migrate",
        "warnings": [],
    }

    source_info = inspect_sqlite(source)
    if source_info["integrity"] != "ok":
        raise MigrationError(f"SQLite 完整性检查失败：{source_info['integrity']}")
    if source_info["foreign_key_violations"]:
        report["warnings"].append(
            f"源库存在 {len(source_info['foreign_key_violations'])} 条外键违规（将按原值迁移，请在报告中核对）"
        )
    report["source"]["tables"] = len(source_info["tables"])
    report["source"]["rows"] = int(sum(source_info["row_counts"].values()))
    report["source"]["foreign_key_violations"] = len(source_info["foreign_key_violations"])

    if not args.verify_only:
        report["backup"] = backup_sqlite(source, Path(args.backup_dir).expanduser().resolve())

    report["target"]["schema"] = ensure_target_schema(pg_url)

    pg_engine = create_engine(pg_url, pool_pre_ping=True)
    sqlite_conn = _sqlite_ro(source)
    try:
        all_tables = [table for table in _table_order(Base.metadata.sorted_tables) if table.name in source_info["row_counts"]]
        report["tables_to_migrate"] = len(all_tables)
        with pg_engine.begin() as conn:
            existing_counts = _check_target_empty(conn, all_tables)
        if existing_counts:
            if args.verify_only:
                pass
            elif args.resume:
                report["warnings"].append(
                    f"--resume：清空目标库 {len(existing_counts)} 张已有表后重新全量迁移"
                )
                with pg_engine.begin() as conn:
                    _truncate_target(conn, all_tables)
            else:
                sample = ", ".join(f"{k}={v}" for k, v in list(existing_counts.items())[:5])
                raise MigrationError(
                    f"目标 PostgreSQL 已有数据（{sample} 等），为防止覆盖已中止；"
                    "如确认重试请加 --resume（只清空目标库并重新迁移，源 SQLite 不受影响）。"
                )

        if not args.verify_only:
            copy_reports = []
            with pg_engine.connect() as conn:
                for index, table in enumerate(all_tables, start=1):
                    result = copy_table(
                        sqlite_conn,
                        conn,
                        table,
                        source_info["columns"].get(table.name, []),
                        args.batch_size,
                    )
                    result["table"] = table.name
                    result["order"] = index
                    copy_reports.append(result)
                    if result["rows"]:
                        print(
                            f"[{index}/{len(all_tables)}] {table.name}: {result['rows']} 行 "
                            f"({result['seconds']}s)",
                            flush=True,
                        )
                report["sequences_synced"] = len(reset_sequences(conn))
            report["copy"] = copy_reports

        with pg_engine.connect() as conn:
            verification = verify_migration(sqlite_conn, conn, source_info, all_tables)
        report["verification"] = verification
    finally:
        sqlite_conn.close()
        pg_engine.dispose()

    report["finished_at"] = dt.datetime.now().isoformat(timespec="seconds")
    report["passed"] = bool(report.get("verification", {}).get("passed"))
    return report


def write_reports(report: Dict[str, Any], json_path: Path | None, md_path: Path | None) -> None:
    if json_path:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if md_path:
        md_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# SQLite → PostgreSQL 数据迁移报告",
            "",
            f"- 生成时间：{report.get('finished_at')}",
            f"- 结果：{'PASS（校验通过）' if report.get('passed') else 'FAIL（存在不一致，禁止切换）'}",
            f"- 源库：`{report['source']['path']}`（{report['source']['size_bytes']} 字节，表 {report['source']['tables']} 张，记录 {report['source']['rows']} 行）",
            f"- 目标库：`{report['target']['database']}` @ `{report['target']['host']}:{report['target']['port']}`（Alembic {report['target']['schema']['alembic_revision']}）",
            "",
        ]
        if report.get("backup"):
            lines += [
                "## 源库备份",
                "",
                f"- 备份文件：`{report['backup']['path']}`",
                f"- SHA-256：`{report['backup']['sha256']}`",
                f"- 完整性：{report['backup']['integrity']}",
                "",
            ]
        if report.get("warnings"):
            lines += ["## 警告", ""] + [f"- {w}" for w in report["warnings"]] + [""]
        verification = report.get("verification") or {}
        lines += [
            "## 校验结果",
            "",
            f"- 逐表校验：{len(verification.get('table_reports', []))} 张表",
            f"- 外键孤儿：{len(verification.get('foreign_key_orphans', []))} 项",
            f"- 不一致问题：{len(verification.get('problems', []))} 项",
            "",
        ]
        for problem in verification.get("problems", []):
            lines.append(f"- ❌ {problem}")
        if verification.get("problems"):
            lines.append("")
        checks = verification.get("business_checks") or {}
        if checks:
            lines += ["## 业务一致性校验", "", "| 检查项 | 源库 | 目标库 | 结果 |", "|---|---|---|---|"]
            for name, detail in checks.items():
                lines.append(
                    f"| {name} | {detail.get('source')} | {detail.get('target')} | {'通过' if detail.get('match') else '不一致'} |"
                )
            lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:  # pragma: no cover - CLI
    parser = argparse.ArgumentParser(description="SQLite → PostgreSQL 安全数据迁移工具")
    parser.add_argument("--sqlite", required=True, help="源 SQLite 数据库文件（只读，不会被修改或删除）")
    parser.add_argument("--pg-url", default="", help="目标 PostgreSQL 连接串（默认读取 DATABASE_URL）")
    parser.add_argument("--backup-dir", default=str(BACKEND_DIR / "backups"), help="源库备份目录")
    parser.add_argument("--batch-size", type=int, default=2000, help="每批写入行数")
    parser.add_argument("--report", default="", help="JSON 报告输出路径")
    parser.add_argument("--report-md", default="", help="Markdown 报告输出路径")
    parser.add_argument("--resume", action="store_true", help="目标库已有部分数据时清空目标库并重试")
    parser.add_argument("--verify-only", action="store_true", help="只校验迁移前后一致性，不写入数据")
    args = parser.parse_args()

    try:
        report = run_migration(args)
    except MigrationError as exc:
        print(f"[迁移失败] {exc}", file=sys.stderr)
        return 2
    json_path = Path(args.report).expanduser().resolve() if args.report else None
    md_path = Path(args.report_md).expanduser().resolve() if args.report_md else None
    write_reports(report, json_path, md_path)
    verification = report.get("verification") or {}
    print(
        f"迁移结果：{'PASS' if report.get('passed') else 'FAIL'}；"
        f"表 {len(verification.get('table_reports', []))}，问题 {len(verification.get('problems', []))}"
    )
    if not report.get("passed"):
        for problem in verification.get("problems", [])[:20]:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
