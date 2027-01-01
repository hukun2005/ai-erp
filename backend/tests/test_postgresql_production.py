"""PostgreSQL 正式数据库专项验收（仅在 TEST_DATABASE_URL 指向 PostgreSQL 时执行）。

覆盖：
- 生产环境强制 PostgreSQL：配置缺失或为 SQLite 时拒绝启动，绝不静默回退；
- Alembic 全新 PostgreSQL 数据库初始化、版本检查、未迁移库拒绝自动建表；
- SQLite → PostgreSQL 数据迁移工具端到端：备份、完整性、依赖顺序、JSON/布尔/时间/金额、
  序列同步、记录数/主键/外键/汇总/库存与财务一致性校验、失败重试保护；
- PostgreSQL 备份恢复演练：pg_dump → 校验 → 模拟损坏 → pg_restore → 业务与附件恢复 → 继续写入。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
TEST_DATABASE_URL = (os.getenv("TEST_DATABASE_URL", "") or "").strip()
pg_only = pytest.mark.skipif(
    not TEST_DATABASE_URL.startswith("postgresql"),
    reason="需要 TEST_DATABASE_URL 指向 PostgreSQL 才执行 PostgreSQL 专项验收",
)


def _normalize(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


def _url_for(database: str) -> str:
    return make_url(_normalize(TEST_DATABASE_URL)).set(database=database).render_as_string(
        hide_password=False
    )


def _admin_engine():
    return create_engine(
        make_url(_normalize(TEST_DATABASE_URL)).set(database="postgres").render_as_string(
            hide_password=False
        ),
        isolation_level="AUTOCOMMIT",
    )


def _create_temp_db(prefix: str = "ai_erp_pgtest_") -> str:
    name = f"{prefix}{uuid.uuid4().hex[:10]}"
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        admin.dispose()
    return name


def _drop_temp_db(name: str) -> None:
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def _alembic_upgrade(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    previous = os.environ.get("ALEMBIC_DATABASE_URL")
    os.environ["ALEMBIC_DATABASE_URL"] = url
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("ALEMBIC_DATABASE_URL", None)
        else:
            os.environ["ALEMBIC_DATABASE_URL"] = previous


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@pg_only
def test_production_environment_requires_postgresql_and_never_falls_back(tmp_path):
    base_env = dict(os.environ)
    base_env["PYTHONPATH"] = str(BACKEND_DIR)

    def run(code: str, **env_overrides):
        env = dict(base_env, **env_overrides)
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    sqlite_fallback = run(
        "import app.database; print('should not import')",
        APP_ENV="production",
        DATABASE_URL=f"sqlite:///{(tmp_path / 'fallback.db').as_posix()}",
    )
    assert sqlite_fallback.returncode != 0
    assert "禁止在生产环境静默回退 SQLite" in sqlite_fallback.stderr
    assert not (tmp_path / "fallback.db").exists()

    missing = run("import app.database", APP_ENV="production", DATABASE_URL="")
    assert missing.returncode != 0
    assert "必须显式配置 PostgreSQL" in missing.stderr

    ok = run(
        "import app.database as d; print(d.engine.dialect.name)",
        APP_ENV="production",
        DATABASE_URL=_url_for("postgres"),
    )
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout.strip().splitlines()[-1] == "postgresql"


@pg_only
def test_alembic_initializes_fresh_postgres_database_and_rejects_unmigrated():
    from app.database import Base, alembic_head_revision, ensure_schema, verify_postgres_schema
    from app import bom_custom_models, models  # noqa: F401

    migrated_db = _create_temp_db("ai_erp_alembic_ok_")
    unmigrated_db = _create_temp_db("ai_erp_alembic_empty_")
    try:
        migrated_url = _url_for(migrated_db)
        _alembic_upgrade(migrated_url)
        engine = create_engine(migrated_url)
        try:
            assert verify_postgres_schema(engine) == alembic_head_revision()
            ensure_schema(engine)  # 版本一致时允许启动
            with engine.connect() as conn:
                tables = set(inspect(conn).get_table_names())
                assert len(tables) == len(Base.metadata.tables) + 1  # + alembic_version
                assert "alembic_version" in tables
                # PostgreSQL 审计追加保护触发器由 Alembic 迁移创建
                triggers = conn.execute(
                    text(
                        "SELECT tgname FROM pg_trigger WHERE tgrelid = 'audit_logs'::regclass "
                        "AND NOT tgisinternal"
                    )
                ).scalars().all()
                assert "trg_audit_logs_append_only_update" in triggers
                assert "trg_audit_logs_append_only_delete" in triggers
        finally:
            engine.dispose()

        empty_engine = create_engine(_url_for(unmigrated_db))
        try:
            with pytest.raises(RuntimeError, match="尚未执行 Alembic 初始化迁移"):
                ensure_schema(empty_engine)
            with empty_engine.connect() as conn:
                assert inspect(conn).get_table_names() == []
        finally:
            empty_engine.dispose()
    finally:
        _drop_temp_db(migrated_db)
        _drop_temp_db(unmigrated_db)


def _seed_sqlite_source(sqlite_path: Path) -> None:
    from app.database import Base
    from app.models import (
        Customer,
        Product,
        PurchaseOrder,
        PurchaseOrderItem,
        RoleTemplate,
        SalesOrder,
        SalesOrderItem,
        StockBalance,
        StockLog,
        StorageLocation,
        Supplier,
        User,
        Voucher,
        VoucherLine,
        Warehouse,
    )
    from app import bom_custom_models, models  # noqa: F401

    engine = create_engine(f"sqlite:///{sqlite_path.as_posix()}")
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        db.add_all(
            [
                User(username="admin", hashed_password="x", full_name="管理员", role="admin", is_active=True),
                User(username="sales", hashed_password="x", full_name="销售", role="sales", is_active=False),
                RoleTemplate(role_key="sales", name="销售", permissions=["sales:view", "sales:manage"]),
                Supplier(name="迁移测试供应商"),
                Customer(name="迁移测试客户", level="A"),
                Product(sku="SKU-PG-1", name="迁移测试商品", unit="件", cost_price=10.0, sale_price=20.0, stock_qty=6),
                Warehouse(code="WH-PG", name="迁移仓", is_default=True),
            ]
        )
        db.flush()
        product = db.scalar(select(Product).where(Product.sku == "SKU-PG-1"))
        customer = db.scalar(select(Customer).where(Customer.name == "迁移测试客户"))
        supplier = db.scalar(select(Supplier).where(Supplier.name == "迁移测试供应商"))
        warehouse = db.scalar(select(Warehouse).where(Warehouse.code == "WH-PG"))
        location = StorageLocation(warehouse_id=warehouse.id, code="PG-A", name="A 区")
        db.add(location)
        db.flush()
        db.add(StockBalance(product_id=product.id, warehouse_id=warehouse.id, location_id=location.id, quantity=6))
        db.add_all(
            [
                StockLog(product_id=product.id, warehouse_id=warehouse.id, location_id=location.id,
                         change_type="in", biz_type="采购入库", ref_no="IN-PG-1",
                         change_qty=10, stock_before=0, stock_after=10, created_by="admin"),
                StockLog(product_id=product.id, warehouse_id=warehouse.id, location_id=location.id,
                         change_type="out", biz_type="销售出库", ref_no="OUT-PG-1",
                         change_qty=-4, stock_before=10, stock_after=6, created_by="admin"),
            ]
        )
        order = SalesOrder(order_no="SO-PG-1", customer_id=customer.id, status="confirmed",
                           order_date=dt.datetime(2026, 12, 1, 9, 30, 0), total_amount=200.0, created_by="sales")
        purchase = PurchaseOrder(order_no="PO-PG-1", supplier_id=supplier.id, status="ordered",
                                 order_date=dt.datetime(2026, 12, 1, 10, 0, 0), total_amount=100.0, created_by="admin")
        db.add_all([order, purchase])
        db.flush()
        db.add_all(
            [
                SalesOrderItem(order_id=order.id, product_id=product.id, quantity=10, unit_price=20.0, amount=200.0),
                PurchaseOrderItem(order_id=purchase.id, product_id=product.id, quantity=10, unit_price=10.0, amount=100.0),
            ]
        )
        voucher = Voucher(voucher_no="V-PG-1", period="2026-12", summary="迁移凭证",
                          total_debit=200.0, total_credit=200.0, status="posted",
                          source_type="sales", source_no="SO-PG-1", created_by="admin")
        db.add(voucher)
        db.flush()
        db.add_all(
            [
                VoucherLine(voucher_id=voucher.id, account_code="1122", account_name="应收账款", debit=200.0, credit=0.0),
                VoucherLine(voucher_id=voucher.id, account_code="6001", account_name="主营业务收入", debit=0.0, credit=200.0),
            ]
        )
        db.commit()
    finally:
        db.close()
        engine.dispose()


@pg_only
def test_sqlite_to_postgres_migration_tool_end_to_end(tmp_path):
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))
    import migrate_sqlite_to_postgres as migrator

    sqlite_path = tmp_path / "source.db"
    _seed_sqlite_source(sqlite_path)
    source_hash = _sha256(sqlite_path)
    target_db = _create_temp_db("ai_erp_migrate_")
    try:
        target_url = _url_for(target_db)
        args = SimpleNamespace(
            sqlite=str(sqlite_path),
            pg_url=target_url,
            backup_dir=str(tmp_path / "backups"),
            batch_size=2,
            report="",
            report_md="",
            resume=False,
            verify_only=False,
        )
        report = migrator.run_migration(args)
        assert report["passed"] is True, report["verification"]["problems"]
        assert report["backup"]["integrity"] == "ok"
        assert Path(report["backup"]["path"]).exists()
        # 源 SQLite 文件未被修改或删除
        assert _sha256(sqlite_path) == source_hash
        verification = report["verification"]
        assert verification["foreign_key_orphans"] == []
        assert verification["business_checks"]["stock_balance_total"]["match"] is True
        assert verification["business_checks"]["voucher_totals"]["match"] is True

        engine = create_engine(target_url)
        try:
            with engine.connect() as conn:
                assert conn.execute(text("SELECT COUNT(*) FROM customers")).scalar() == 1
                assert conn.execute(
                    text("SELECT is_active FROM users WHERE username='sales'")
                ).scalar() is False
                assert conn.execute(text("SELECT COUNT(*) FROM sales_order_items")).scalar() == 1
                assert conn.execute(
                    text("SELECT order_date FROM sales_orders WHERE order_no='SO-PG-1'")
                ).scalar() == dt.datetime(2026, 12, 1, 9, 30, 0)
                assert conn.execute(
                    text("SELECT permissions FROM role_templates WHERE role_key='sales'")
                ).scalar() == ["sales:view", "sales:manage"]
                assert conn.execute(text("SELECT SUM(quantity) FROM stock_balances")).scalar() == 6
                assert conn.execute(text("SELECT SUM(change_qty) FROM stock_logs")).scalar() == 6
                assert conn.execute(text("SELECT SUM(debit) FROM voucher_lines")).scalar() == 200
                # 自增序列已同步到当前最大主键之后，新插入不会冲突
                next_id = conn.execute(
                    text("SELECT nextval(pg_get_serial_sequence('sales_orders','id'))")
                ).scalar()
                max_id = conn.execute(text("SELECT MAX(id) FROM sales_orders")).scalar()
                assert next_id > max_id
        finally:
            engine.dispose()

        # 目标库已有数据且未显式 --resume 时必须拒绝覆盖
        with pytest.raises(migrator.MigrationError, match="目标 PostgreSQL 已有数据"):
            migrator.run_migration(args)
        # --resume 允许清空目标库安全重试（源 SQLite 仍保持不变）
        args.resume = True
        retry_report = migrator.run_migration(args)
        assert retry_report["passed"] is True
        assert _sha256(sqlite_path) == source_hash
    finally:
        _drop_temp_db(target_db)


@pg_only
def test_postgresql_backup_restore_drill(tmp_path, monkeypatch):
    from app.config import settings
    from app.models import (
        Customer,
        Product,
        StockBalance,
        StockLog,
        StorageLocation,
        Supplier,
        Voucher,
        VoucherLine,
        Warehouse,
    )
    from app.services import pg_backup
    from app import bom_custom_models, models  # noqa: F401
    from app.database import Base

    try:
        pg_backup._tool("pg_dump")
        pg_backup._tool("pg_restore")
    except pg_backup.PgBackupError as exc:
        pytest.skip(f"当前环境缺少 PostgreSQL 客户端工具：{exc}")

    db_name = _create_temp_db("ai_erp_pgbackup_")
    db_url = _url_for(db_name)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    attachment = uploads / "onboarding" / "t1" / "202612" / "contract.txt"
    attachment.parent.mkdir(parents=True, exist_ok=True)
    attachment.write_text("PostgreSQL 灾备演练附件", encoding="utf-8")
    try:
        _alembic_upgrade(db_url)
        engine = create_engine(db_url)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = Session()
        try:
            supplier = Supplier(name="PG 灾备供应商")
            customer = Customer(name="PG 灾备客户", level="A")
            product = Product(sku="SKU-PG-BAK", name="PG 灾备商品", unit="件", stock_qty=120)
            warehouse = Warehouse(code="WH-BAK", name="灾备仓", is_default=True)
            db.add_all([supplier, customer, product, warehouse])
            db.flush()
            location = StorageLocation(warehouse_id=warehouse.id, code="BAK-A", name="A 区")
            db.add(location)
            db.flush()
            db.add(
                StockBalance(
                    product_id=product.id,
                    warehouse_id=warehouse.id,
                    location_id=location.id,
                    quantity=120,
                )
            )
            db.add_all(
                [
                    StockLog(product_id=product.id, warehouse_id=warehouse.id, location_id=location.id,
                             change_type="in", biz_type="采购入库", ref_no="IN-BAK",
                             change_qty=150, stock_before=0, stock_after=150),
                    StockLog(product_id=product.id, warehouse_id=warehouse.id, location_id=location.id,
                             change_type="out", biz_type="销售出库", ref_no="OUT-BAK",
                             change_qty=-30, stock_before=150, stock_after=120),
                ]
            )
            voucher = Voucher(voucher_no="V-BAK-1", period="2026-12", summary="灾备凭证",
                              total_debit=200.0, total_credit=200.0, status="posted",
                              source_type="sales", source_no="SO-BAK", created_by="admin")
            db.add(voucher)
            db.flush()
            db.add_all(
                [
                    VoucherLine(voucher_id=voucher.id, account_code="1122", account_name="应收账款", debit=200.0, credit=0.0),
                    VoucherLine(voucher_id=voucher.id, account_code="6001", account_name="主营业务收入", debit=0.0, credit=200.0),
                ]
            )
            db.commit()
        finally:
            db.close()
            engine.dispose()

        monkeypatch.setattr(settings, "DATABASE_URL", db_url)
        monkeypatch.setattr(settings, "UPLOAD_DIR", uploads)
        monkeypatch.setattr(settings, "BACKUP_DIR", tmp_path / "backups")
        monkeypatch.setattr(settings, "BACKUP_MIRROR_DIR", str(tmp_path / "mirror"))
        monkeypatch.setattr(settings, "PG_BACKUP_KEEP_DAYS", 30)

        manifest = pg_backup.create_pg_backup(note="演练")
        verified = pg_backup.verify_pg_backup(manifest["name"])
        assert verified["verified"] is True, verified["problems"]
        assert (tmp_path / "mirror" / "pg" / manifest["dump"]["name"]).exists()
        assert manifest["uploads"]["file_count"] == 1

        # 模拟数据损坏/附件丢失：清空业务表并删除附件
        engine = create_engine(db_url)
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE voucher_lines, vouchers, stock_logs, stock_balances, storage_locations, warehouses, products, customers, suppliers RESTART IDENTITY CASCADE"))
        engine.dispose()
        attachment.unlink()

        result = pg_backup.restore_pg_backup(manifest["name"], with_uploads=True, create_safety_backup=True)
        assert result["verified"] is True
        assert result["uploads_restored"] == 1
        assert attachment.read_text(encoding="utf-8") == "PostgreSQL 灾备演练附件"

        engine = create_engine(db_url)
        Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        db = Session()
        try:
            assert db.scalar(select(func.count()).select_from(Customer)) == 1
            assert db.scalar(select(func.count()).select_from(Product)) == 1
            assert db.scalar(select(func.coalesce(func.sum(StockBalance.quantity), 0))) == 120
            assert db.scalar(select(func.coalesce(func.sum(StockLog.change_qty), 0))) == 120
            voucher = db.scalar(select(Voucher).where(Voucher.voucher_no == "V-BAK-1"))
            lines = db.scalars(select(VoucherLine).where(VoucherLine.voucher_id == voucher.id)).all()
            assert sum(line.debit for line in lines) == sum(line.credit for line in lines) == 200
            # 恢复后继续写入新业务
            db.add(Customer(name="恢复后新增客户", level="B"))
            db.commit()
            assert db.scalar(select(func.count()).select_from(Customer)) == 2
        finally:
            db.close()
            engine.dispose()
        assert pg_backup.list_pg_backups()
        assert pg_backup.pg_backup_status()["count"] >= 1
    finally:
        _drop_temp_db(db_name)


@pg_only
def test_separate_enterprise_databases_are_isolated():
    """单企业独立库部署模式：两个企业库结构与数据完全隔离，互不可见。"""
    from app.models import Customer, Product, User

    db_a = _create_temp_db("ai_erp_ent_a_")
    db_b = _create_temp_db("ai_erp_ent_b_")
    engines = []
    try:
        url_a, url_b = _url_for(db_a), _url_for(db_b)
        _alembic_upgrade(url_a)
        _alembic_upgrade(url_b)
        engine_a, engine_b = create_engine(url_a), create_engine(url_b)
        engines.extend([engine_a, engine_b])
        SessionA = sessionmaker(bind=engine_a, autoflush=False, autocommit=False)
        SessionB = sessionmaker(bind=engine_b, autoflush=False, autocommit=False)
        sa, sb = SessionA(), SessionB()
        try:
            sa.add_all([
                User(username="admin_a", hashed_password="x", full_name="企业A管理员", role="admin", is_active=True),
                Customer(name="企业A客户", level="A"),
                Product(sku="ENT-A-001", name="企业A商品", cost_price=10.0, sale_price=20.0, stock_qty=0),
            ])
            sa.commit()
            # 企业B 库为空，看不到企业A 的任何数据
            assert sb.scalar(select(func.count()).select_from(User)) == 0
            assert sb.scalar(select(func.count()).select_from(Customer)) == 0
            assert sb.scalar(select(func.count()).select_from(Product)) == 0
            sb.add_all([
                Customer(name="企业B客户", level="B"),
                Product(sku="ENT-B-001", name="企业B商品", cost_price=30.0, sale_price=40.0, stock_qty=0),
            ])
            sb.commit()
            assert sa.scalars(select(Customer.name)).all() == ["企业A客户"]
            assert sb.scalars(select(Customer.name)).all() == ["企业B客户"]
            assert sa.scalars(select(Product.sku)).all() == ["ENT-A-001"]
            assert sb.scalars(select(Product.sku)).all() == ["ENT-B-001"]
        finally:
            sa.close()
            sb.close()
    finally:
        for engine in engines:
            engine.dispose()
        _drop_temp_db(db_a)
        _drop_temp_db(db_b)
