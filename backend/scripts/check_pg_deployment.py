"""PostgreSQL 生产部署前检查脚本。

检查项：
1. 生产环境必须显式配置 PostgreSQL（禁止静默回退 SQLite）；
2. 数据库连接可用与版本信息；
3. Alembic 迁移版本等于代码 head；
4. 核心表与关键唯一索引存在；
5. 应用数据库账号对核心表具备读写权限；
6. 备份目录可写、pg_dump/pg_restore 可用、最近备份时间（可要求必须存在备份）。

用法（在 backend 目录下）：
    python scripts/check_pg_deployment.py [--require-backup] [--verify-latest-backup]
退出码 0 表示全部通过，1 表示存在阻断项。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from sqlalchemy import create_engine, text  # noqa: E402

from app.config import is_postgres_url, settings, validate_database_config  # noqa: E402
from app.database import alembic_head_revision  # noqa: E402
from app.services import pg_backup  # noqa: E402

REQUIRED_TABLES = [
    "alembic_version", "users", "products", "customers", "suppliers",
    "sales_orders", "sales_order_items", "purchase_orders", "purchase_order_items",
    "outbound_orders", "outbound_items", "stock_balances", "stock_logs",
    "vouchers", "voucher_lines", "audit_logs",
]
REQUIRED_UNIQUE_INDEXES = {
    "users": ["username"],
    "products": ["sku"],
    "sales_orders": ["order_no"],
    "purchase_orders": ["order_no"],
    "outbound_orders": ["outbound_no"],
    "vouchers": ["voucher_no"],
    "stock_balances": ["product_id", "warehouse_id", "location_id", "batch_no"],
}


def main() -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL 生产部署检查")
    parser.add_argument("--require-backup", action="store_true", help="要求已存在备份且未超过保留期")
    parser.add_argument("--verify-latest-backup", action="store_true", help="校验最近一次备份 SHA-256 与可解析性")
    args = parser.parse_args()

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "", blocking: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "blocking": blocking})

    try:
        validate_database_config()
        add("生产数据库配置", is_postgres_url(), f"APP_ENV={settings.APP_ENV}, DATABASE_URL={'PostgreSQL' if is_postgres_url() else '非 PostgreSQL'}")
    except Exception as exc:  # noqa: BLE001
        add("生产数据库配置", False, str(exc))
        print(json.dumps({"passed": False, "checks": checks}, ensure_ascii=False, indent=2))
        return 1

    engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version()")).scalar()
            add("数据库连接", True, str(version))

            head = alembic_head_revision()
            try:
                current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            except Exception as exc:  # noqa: BLE001
                current = None
                add("Alembic 迁移版本", False, f"未找到 alembic_version 表：{exc}")
            else:
                add("Alembic 迁移版本", current == head, f"current={current}, head={head}")

            tables = set(conn.execute(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )).scalars().all())
            missing_tables = [t for t in REQUIRED_TABLES if t not in tables]
            add("核心表存在", not missing_tables, f"缺失：{missing_tables}" if missing_tables else f"已检查 {len(REQUIRED_TABLES)} 张表")

            indexes = conn.execute(text(
                "SELECT tablename, indexdef FROM pg_indexes WHERE schemaname = 'public'"
            )).all()
            unique_cols: dict[str, list[str]] = {}
            for table_name, indexdef in indexes:
                if "UNIQUE INDEX" not in indexdef.upper():
                    continue
                cols_part = indexdef.rsplit("(", 1)[-1].split(")", 1)[0]
                unique_cols.setdefault(table_name, []).append(cols_part)
            missing_indexes = []
            for table_name, required_cols in REQUIRED_UNIQUE_INDEXES.items():
                found = False
                for cols in unique_cols.get(table_name, []):
                    if all(col in cols for col in required_cols):
                        found = True
                        break
                if not found:
                    missing_indexes.append(f"{table_name}({','.join(required_cols)})")
            add("关键唯一索引", not missing_indexes, f"缺失：{missing_indexes}" if missing_indexes else "全部存在")

            no_perm = []
            for table_name in ("products", "sales_orders", "purchase_orders", "outbound_orders",
                               "stock_balances", "stock_logs", "vouchers", "audit_logs"):
                if table_name not in tables:
                    continue
                for priv in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    ok = conn.execute(
                        text("SELECT has_table_privilege(current_user, :t, :p)"),
                        {"t": f"public.{table_name}", "p": priv},
                    ).scalar()
                    if not ok:
                        no_perm.append(f"{table_name}:{priv}")
            add("数据库账号权限", not no_perm, f"缺少权限：{no_perm}" if no_perm else "核心表读写权限完整")
    finally:
        engine.dispose()

    backup_dir = Path(settings.BACKUP_DIR).expanduser()
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        probe = backup_dir / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        add("备份目录可写", True, str(backup_dir))
    except Exception as exc:  # noqa: BLE001
        add("备份目录可写", False, str(exc))

    try:
        pg_backup._tool("pg_dump")
        pg_backup._tool("pg_restore")
        add("PostgreSQL 备份工具", True, "pg_dump / pg_restore 可用")
    except Exception as exc:  # noqa: BLE001
        add("PostgreSQL 备份工具", False, str(exc))

    status = pg_backup.pg_backup_status()
    latest = status.get("latest")
    if latest:
        last_at = pg_backup.last_pg_backup_at()
        age_days = None
        if last_at is not None:
            import datetime as dt

            age_days = round((dt.datetime.now() - last_at).total_seconds() / 86400, 2)
        fresh = age_days is not None and age_days <= max(1, int(settings.PG_BACKUP_KEEP_DAYS))
        add("最近备份时间", fresh, f"最近备份 {latest.get('name')}，距今 {age_days} 天",
            blocking=args.require_backup)
        if args.verify_latest_backup:
            try:
                result = pg_backup.verify_pg_backup(latest["name"])
                add("最近备份校验", result["verified"], "; ".join(result["problems"]) or "SHA-256 与目录解析通过")
            except Exception as exc:  # noqa: BLE001
                add("最近备份校验", False, str(exc))
    else:
        add("最近备份时间", False, "尚无 PostgreSQL 备份", blocking=args.require_backup)

    failed = [c for c in checks if not c["ok"] and c["blocking"]]
    passed = not failed
    print(json.dumps({"passed": passed, "checks": checks}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
