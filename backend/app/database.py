from __future__ import annotations
import datetime as dt
import sqlite3
from pathlib import Path
from typing import Set, Tuple

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import RESOURCE_DIR, is_postgres_url, is_sqlite_url, settings, validate_database_config

validate_database_config()

_is_sqlite = is_sqlite_url()
_is_postgres = is_postgres_url()

if _is_sqlite:
    connect_args = {"check_same_thread": False}
    _engine_kwargs = {"connect_args": connect_args, "future": True}
    # 文件数据库使用连接池；内存 SQLite 的 SingletonThreadPool 不接受 pool_size 参数。
    if ":memory:" not in settings.DATABASE_URL:
        _engine_kwargs.update(
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_timeout=settings.DB_POOL_TIMEOUT,
        )
elif _is_postgres:
    # PostgreSQL 连接池：限制上限、连接健康检查、空闲回收、连接超时，避免连接泄漏与失效连接
    connect_args = {"connect_timeout": settings.DB_CONNECT_TIMEOUT}
    _engine_kwargs = {
        "connect_args": connect_args,
        "future": True,
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_timeout": settings.DB_POOL_TIMEOUT,
        "pool_recycle": settings.DB_POOL_RECYCLE,
        "pool_pre_ping": settings.DB_POOL_PRE_PING,
    }
else:
    connect_args = {}
    _engine_kwargs = {
        "connect_args": connect_args,
        "future": True,
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_timeout": settings.DB_POOL_TIMEOUT,
    }
engine = create_engine(settings.DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

# 审计日志使用独立会话、独立连接池：审计写入不参与业务事务（业务回滚日志仍保留），
# 若与业务请求共用连接池，每个请求会同时占用 2 个连接，高并发时放大连接池等待甚至超时。
# PostgreSQL 下为审计分配独立小连接池，避免审计写入挤占业务连接；SQLite 单写者共用即可。
if _is_postgres:
    _audit_engine_kwargs = dict(_engine_kwargs)
    _audit_engine_kwargs["pool_size"] = 5
    _audit_engine_kwargs["max_overflow"] = 5
    audit_engine = create_engine(settings.DATABASE_URL, **_audit_engine_kwargs)
    AuditSessionLocal = sessionmaker(bind=audit_engine, autoflush=False, autocommit=False, future=True)
else:
    audit_engine = engine
    AuditSessionLocal = SessionLocal

# SQLite 并发写入：桌面端 scheduler 后台线程 + HTTP 请求会同时读写，默认配置容易报
# "database is locked"。开启 WAL 允许读写并发，busy_timeout 让写锁冲突时短暂等待而不是直接失败。
if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

# 台账与报表高频过滤的列。老库升级时 create_all 不会补索引，这里显式补，
# 名称与 SQLAlchemy 的默认约定一致，新库已有同名索引时不会重复创建。
LEDGER_INDEXES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("sales_orders", ("status", "customer_id", "order_date", "created_by", "created_at")),
    ("purchase_orders", ("status", "supplier_id", "order_date", "created_by", "created_at")),
    ("sales_order_items", ("order_id", "product_id")),
    ("purchase_order_items", ("order_id", "product_id")),
    ("stock_logs", ("created_at",)),
    ("payments", ("created_at",)),
    ("supplier_payments", ("created_at",)),
    ("audit_logs", ("created_at",)),
    # 审批 / 盘点明细高频过滤：老库补单列索引避免全表扫描
    ("approval_logs", ("order_type", "order_id")),
    ("stocktake_items", ("stocktake_id",)),
    ("stocktake_orders", ("created_at",)),
    ("stock_balances", ("expiry_date",)),
    # 阶段二：统一单据关联的追溯查询按两端 + 时间过滤
    (
        "document_links",
        (
            "source_type",
            "source_id",
            "target_type",
            "target_id",
            "relation_type",
            "status",
            "created_at",
        ),
    ),
)


# 复合索引（质量提升 10.0）：高频「状态 + 时间」筛选与库存/预留聚合。
# PostgreSQL 由 Alembic 迁移 9f1c2d3e4a5b 创建同名索引；SQLite 老库升级在此补齐。
COMPOSITE_INDEXES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("sales_orders", ("status", "order_date")),
    ("purchase_orders", ("status", "order_date")),
    ("outbound_orders", ("status", "created_at")),
    ("inbound_orders", ("status", "created_at")),
    ("production_orders", ("status", "created_at")),
    ("stock_logs", ("product_id", "created_at")),
    ("stock_logs", ("warehouse_id", "created_at")),
    ("stock_balances", ("product_id", "warehouse_id")),
    ("stock_reservations", ("product_id", "status")),
    ("stock_reservations", ("order_type", "order_id")),
    ("audit_logs", ("username", "created_at")),
    ("payments", ("status", "created_at")),
    ("supplier_payments", ("status", "created_at")),
)


class Base(DeclarativeBase):
    pass


def _ensure_ledger_indexes(conn) -> None:
    """给台账类表补单列与复合索引；表不存在时跳过（新库由 create_all 建齐）。"""
    tables = set(inspect(conn).get_table_names())
    for table, columns in LEDGER_INDEXES:
        if table not in tables:
            continue
        existing = {column["name"] for column in inspect(conn).get_columns(table)}
        for column in columns:
            if column not in existing:
                continue
            conn.execute(
                text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{column} ON {table} ({column})")
            )
    for table, columns in COMPOSITE_INDEXES:
        if table not in tables:
            continue
        existing = {column["name"] for column in inspect(conn).get_columns(table)}
        if not set(columns).issubset(existing):
            continue
        name = f"ix_{table}_{'_'.join(columns)}"
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({', '.join(columns)})"))


def _migrate_stock_balance_batches(conn) -> None:
    """把库存余额表升级到「批次维度」。

    唯一约束要从（商品,仓库,库位）改成加批次，SQLite 不支持直接改约束，
    只能重建表：改名旧表 → 建新表 → 拷数据（批次为空）→ 删旧表 → 补索引。
    """
    tables = set(inspect(conn).get_table_names())
    if "stock_balances" not in tables:
        return
    columns = {column["name"] for column in inspect(conn).get_columns("stock_balances")}
    if "batch_no" in columns:
        return
    conn.execute(text("ALTER TABLE stock_balances RENAME TO stock_balances_legacy"))
    conn.execute(
        text(
            """
            CREATE TABLE stock_balances (
                id INTEGER NOT NULL PRIMARY KEY,
                product_id INTEGER NOT NULL REFERENCES products (id),
                warehouse_id INTEGER NOT NULL REFERENCES warehouses (id),
                location_id INTEGER NOT NULL REFERENCES storage_locations (id),
                batch_no VARCHAR(60) NOT NULL DEFAULT '',
                expiry_date DATETIME,
                quantity INTEGER NOT NULL DEFAULT 0,
                updated_at DATETIME NOT NULL,
                CONSTRAINT uq_stock_balance UNIQUE (product_id, warehouse_id, location_id, batch_no)
            )
            """
        )
    )
    conn.execute(
        text(
            """
            INSERT INTO stock_balances
                (id, product_id, warehouse_id, location_id, batch_no, expiry_date, quantity, updated_at)
            SELECT id, product_id, warehouse_id, location_id, '', NULL, quantity, updated_at
            FROM stock_balances_legacy
            """
        )
    )
    # 旧表的索引名是全局的，先删旧表再建索引；否则 CREATE INDEX IF NOT EXISTS
    # 会命中 legacy 表上的同名索引并跳过，旧表一删新表就完全没有索引。
    conn.execute(text("DROP TABLE stock_balances_legacy"))
    for column in ("product_id", "warehouse_id", "location_id", "batch_no"):
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS ix_stock_balances_{column} "
                f"ON stock_balances ({column})"
            )
        )


def _ensure_inventory_columns(conn, tables: Set[str]) -> None:
    """批次效期与盘点审批新增的列，老库升级时补齐。"""
    if "inbound_items" in tables:
        columns = {column["name"] for column in inspect(conn).get_columns("inbound_items")}
        if "expiry_date" not in columns:
            conn.execute(text("ALTER TABLE inbound_items ADD COLUMN expiry_date DATETIME"))
    if "stock_logs" in tables:
        columns = {column["name"] for column in inspect(conn).get_columns("stock_logs")}
        if "batch_no" not in columns:
            conn.execute(text("ALTER TABLE stock_logs ADD COLUMN batch_no VARCHAR(60) DEFAULT ''"))
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_stock_logs_batch_no ON stock_logs (batch_no)")
        )
    if "stocktake_orders" in tables:
        columns = {column["name"] for column in inspect(conn).get_columns("stocktake_orders")}
        for name, ddl in (
            ("submitted_by", "VARCHAR(50) DEFAULT ''"),
            ("submitted_at", "DATETIME"),
            ("approved_by", "VARCHAR(50) DEFAULT ''"),
            ("approved_at", "DATETIME"),
            ("approve_comment", "VARCHAR(300) DEFAULT ''"),
        ):
            if name not in columns:
                conn.execute(text(f"ALTER TABLE stocktake_orders ADD COLUMN {name} {ddl}"))


def _columns(conn, tables: Set[str], table: str) -> Set[str]:
    """取列名；表不存在时返回空集合（老库可能缺表，不能让迁移整段崩掉）。"""
    if table not in tables:
        return set()
    return {column["name"] for column in inspect(conn).get_columns(table)}


def _ensure_autonomous_columns(conn, tables: Set[str]) -> None:
    """客户订单收件箱新增的溯源列，老库升级时补齐（新表由 create_all 负责）。"""
    if "sales_orders" not in tables:
        return
    columns = {column["name"] for column in inspect(conn).get_columns("sales_orders")}
    for name, ddl in (
        ("customer_order_no", "VARCHAR(60) DEFAULT ''"),
        ("source_intake_id", "INTEGER"),
        ("source_file_sha256", "VARCHAR(64) DEFAULT ''"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE sales_orders ADD COLUMN {name} {ddl}"))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_sales_orders_customer_order_no "
            "ON sales_orders (customer_order_no)"
        )
    )


def _ensure_bom_columns(conn, tables: Set[str]) -> None:
    """2.2 BOM 单据主从字段：老库只补列，不重建表、不动历史用料。

    旧 BOM 没有审核概念，升级时统一视为「已审核」，避免老数据被新审核流挡住；
    只在 audit_status 列缺失时执行一次回填，后续新建 BOM 仍按草稿流程走。
    """
    bom_columns = _columns(conn, tables, "boms")
    if not bom_columns:
        return
    legacy = "audit_status" not in bom_columns
    for name, ddl in (
        ("bom_type", "VARCHAR(20) DEFAULT 'standard'"),
        ("bom_group", "VARCHAR(50) DEFAULT ''"),
        ("customer_id", "INTEGER"),
        ("order_no", "VARCHAR(40) DEFAULT ''"),
        ("effective_date", "DATETIME"),
        ("expiry_date", "DATETIME"),
        ("yield_rate", "FLOAT DEFAULT 100"),
        ("level_count", "INTEGER DEFAULT 1"),
        ("material_cost", "FLOAT DEFAULT 0"),
        ("labor_cost", "FLOAT DEFAULT 0"),
        ("energy_cost", "FLOAT DEFAULT 0"),
        ("manufacturing_cost", "FLOAT DEFAULT 0"),
        ("total_cost", "FLOAT DEFAULT 0"),
        ("cost_source", "VARCHAR(20) DEFAULT 'none'"),
        ("cost_calculated_at", "DATETIME"),
        ("audit_status", "VARCHAR(20) DEFAULT 'draft'"),
        ("auditor", "VARCHAR(50) DEFAULT ''"),
        ("audited_at", "DATETIME"),
        ("previous_bom_id", "INTEGER"),
        ("change_reason", "VARCHAR(300) DEFAULT ''"),
        ("updated_by", "VARCHAR(50) DEFAULT ''"),
    ):
        if name not in bom_columns:
            conn.execute(text(f"ALTER TABLE boms ADD COLUMN {name} {ddl}"))
    if legacy:
        conn.execute(
            text(
                "UPDATE boms SET audit_status = 'approved', "
                "auditor = COALESCE(NULLIF(created_by, ''), 'system'), "
                "audited_at = created_at, effective_date = created_at"
            )
        )
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_boms_audit_status ON boms (audit_status)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_boms_bom_group ON boms (bom_group)"))
    conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_boms_product_status ON boms (product_id, audit_status)")
    )

    item_columns = _columns(conn, tables, "bom_items")
    if not item_columns:
        return
    for name, ddl in (
        ("seq", "INTEGER DEFAULT 0"),
        ("unit", "VARCHAR(20) DEFAULT ''"),
        ("loss_rate", "FLOAT DEFAULT 0"),
        ("usage_ratio", "FLOAT DEFAULT 1"),
        ("is_customer_supplied", "BOOLEAN DEFAULT 0"),
        ("customer_product_code", "VARCHAR(60) DEFAULT ''"),
        ("customer_product_name", "VARCHAR(100) DEFAULT ''"),
        ("customer_product_spec", "VARCHAR(100) DEFAULT ''"),
        ("process_name", "VARCHAR(60) DEFAULT ''"),
        ("unit_price", "FLOAT DEFAULT 0"),
        ("amount", "FLOAT DEFAULT 0"),
        ("tax_rate", "FLOAT DEFAULT 0"),
        ("tax_price", "FLOAT DEFAULT 0"),
        ("tax_amount", "FLOAT DEFAULT 0"),
        ("work_amount", "FLOAT DEFAULT 0"),
    ):
        if name not in item_columns:
            conn.execute(text(f"ALTER TABLE bom_items ADD COLUMN {name} {ddl}"))


def _ensure_audit_columns(conn, tables: Set[str]) -> None:
    """经营审计中心扩展列：模块、动作类型、单据、改前改后、哈希链。

    老库只补列，不重建表、不动历史日志；历史日志没有 hash 时校验会提示，
    但不会被自动改写（改写历史日志本身就是被禁止的行为）。
    """
    columns = _columns(conn, tables, "audit_logs")
    if not columns:
        return
    for name, ddl in (
        ("module", "VARCHAR(30) DEFAULT ''"),
        ("action_type", "VARCHAR(20) DEFAULT ''"),
        ("doc_type", "VARCHAR(30) DEFAULT ''"),
        ("doc_id", "INTEGER DEFAULT 0"),
        ("doc_no", "VARCHAR(60) DEFAULT ''"),
        ("before_json", "TEXT DEFAULT ''"),
        ("after_json", "TEXT DEFAULT ''"),
        ("reason", "VARCHAR(300) DEFAULT ''"),
        ("request_id", "VARCHAR(60) DEFAULT ''"),
        ("prev_hash", "VARCHAR(64) DEFAULT ''"),
        ("hash", "VARCHAR(64) DEFAULT ''"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE audit_logs ADD COLUMN {name} {ddl}"))
    for column in (
        "module",
        "action_type",
        "doc_type",
        "doc_id",
        "doc_no",
        "request_id",
        "hash",
    ):
        conn.execute(
            text(f"CREATE INDEX IF NOT EXISTS ix_audit_logs_{column} ON audit_logs ({column})")
        )


def _ensure_audit_triggers(conn, tables: Set[str], dialect: str) -> None:
    """审计日志只允许追加：数据库层禁止 UPDATE / DELETE。"""
    if "audit_logs" not in tables:
        return
    if dialect == "sqlite":
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_logs_append_only_update "
                "BEFORE UPDATE ON audit_logs BEGIN "
                "SELECT RAISE(ABORT, '审计日志只允许追加，禁止修改'); END"
            )
        )
        conn.execute(
            text(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_logs_append_only_delete "
                "BEFORE DELETE ON audit_logs BEGIN "
                "SELECT RAISE(ABORT, '审计日志只允许追加，禁止删除'); END"
            )
        )
    elif dialect == "postgresql":
        # PostgreSQL 生产环境由 Alembic 迁移创建同样的追加保护触发器；此处支持测试/运行时校验
        conn.execute(
            text(
                "CREATE OR REPLACE FUNCTION audit_logs_append_only_guard() RETURNS trigger AS $$ "
                "BEGIN RAISE EXCEPTION '审计日志只允许追加，禁止修改或删除'; END; "
                "$$ LANGUAGE plpgsql"
            )
        )
        conn.execute(
            text("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_update ON audit_logs")
        )
        conn.execute(
            text(
                "CREATE TRIGGER trg_audit_logs_append_only_update "
                "BEFORE UPDATE ON audit_logs FOR EACH ROW "
                "EXECUTE FUNCTION audit_logs_append_only_guard()"
            )
        )
        conn.execute(
            text("DROP TRIGGER IF EXISTS trg_audit_logs_append_only_delete ON audit_logs")
        )
        conn.execute(
            text(
                "CREATE TRIGGER trg_audit_logs_append_only_delete "
                "BEFORE DELETE ON audit_logs FOR EACH ROW "
                "EXECUTE FUNCTION audit_logs_append_only_guard()"
            )
        )


def _ensure_unit_columns(conn, tables: Set[str]) -> None:
    """3.0 多计量单位：商品单位字段与入库行换算快照，老库升级只补列。"""
    product_columns = _columns(conn, tables, "products")
    if product_columns:
        for name, ddl in (
            ("serial_managed", "BOOLEAN DEFAULT 0"),
            ("unit_group_id", "INTEGER"),
            ("purchase_unit", "VARCHAR(20) DEFAULT ''"),
            ("sale_unit", "VARCHAR(20) DEFAULT ''"),
            ("production_unit", "VARCHAR(20) DEFAULT ''"),
            ("min_purchase_qty", "FLOAT DEFAULT 0"),
            ("lead_time_days", "INTEGER DEFAULT 0"),
            ("default_supplier_id", "INTEGER"),
            ("image_path", "VARCHAR(300) DEFAULT ''"),
        ):
            if name not in product_columns:
                conn.execute(text(f"ALTER TABLE products ADD COLUMN {name} {ddl}"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_products_unit_group_id "
                "ON products (unit_group_id)"
            )
        )
    item_columns = _columns(conn, tables, "inbound_items")
    if item_columns:
        for name, ddl in (
            ("transaction_qty", "FLOAT DEFAULT 0"),
            ("unit", "VARCHAR(20) DEFAULT ''"),
            ("unit_factor", "FLOAT DEFAULT 1"),
            # 进项税率与生产日期：老库补列，历史行按 0 / 空值处理，不改变既有金额
            ("tax_rate", "FLOAT DEFAULT 0"),
            ("production_date", "DATETIME"),
        ):
            if name not in item_columns:
                conn.execute(text(f"ALTER TABLE inbound_items ADD COLUMN {name} {ddl}"))


def _ensure_partner_columns(conn, tables: Set[str]) -> None:
    """客户/供应商统一社会信用代码：老库升级补列，历史档案保持空值。"""
    for table in ("customers", "suppliers"):
        columns = _columns(conn, tables, table)
        if not columns:
            continue
        if "credit_code" not in columns:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN credit_code VARCHAR(30) DEFAULT ''"))
        conn.execute(
            text(f"CREATE INDEX IF NOT EXISTS ix_{table}_credit_code ON {table} (credit_code)")
        )


def _ensure_consistency_columns(conn, tables: Set[str]) -> None:
    """一致性异步任务进度列：老库升级只补列，历史检测记录进度按 100 处理。"""
    columns = _columns(conn, tables, "consistency_checks")
    if not columns:
        return
    for name, ddl in (
        ("progress", "INTEGER DEFAULT 0"),
        ("retry_count", "INTEGER DEFAULT 0"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE consistency_checks ADD COLUMN {name} {ddl}"))
    if "progress" not in columns:
        conn.execute(
            text(
                "UPDATE consistency_checks SET progress = 100 "
                "WHERE status IN ('completed','failed')"
            )
        )


def _ensure_open_api_columns(conn, tables: Set[str]) -> None:
    """开放 API 管理中心扩展列：有效期、IP 白名单、调用统计；老库只补列。"""
    columns = _columns(conn, tables, "api_clients")
    if not columns:
        return
    for name, ddl in (
        ("expires_at", "DATETIME"),
        ("ip_allowlist", "VARCHAR(300) DEFAULT ''"),
        ("call_count", "INTEGER DEFAULT 0"),
        ("error_count", "INTEGER DEFAULT 0"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE api_clients ADD COLUMN {name} {ddl}"))


def _ensure_system_setting_columns(conn, tables: Set[str]) -> None:
    """系统设置新增策略列：老库升级只补列，默认 off 保持与旧版本一致的出库行为。"""
    columns = _columns(conn, tables, "system_settings")
    if not columns:
        return
    if "oqc_enforce_mode" not in columns:
        conn.execute(
            text("ALTER TABLE system_settings ADD COLUMN oqc_enforce_mode VARCHAR(20) DEFAULT 'off'")
        )
    # 超收策略：老库默认 warn，保持「只提示不拦截」的旧行为
    if "over_receipt_policy" not in columns:
        conn.execute(
            text(
                "ALTER TABLE system_settings ADD COLUMN over_receipt_policy "
                "VARCHAR(20) DEFAULT 'warn'"
            )
        )
    # IQC 待检冻结：老库默认 off，待检库存照旧可用，升级不改变既有行为
    if "iqc_hold_mode" not in columns:
        conn.execute(
            text(
                "ALTER TABLE system_settings ADD COLUMN iqc_hold_mode "
                "VARCHAR(20) DEFAULT 'off'"
            )
        )


def _ensure_quality_columns(conn, tables: Set[str]) -> None:
    """质量检验标准快照列：老库升级只补列，历史检验单保持原值（版本 0）。"""
    columns = _columns(conn, tables, "quality_inspections")
    if not columns:
        return
    for name, ddl in (
        ("standard_id", "INTEGER"),
        ("standard_version", "INTEGER DEFAULT 0"),
        ("aql", "FLOAT DEFAULT 0"),
        ("sample_level", "VARCHAR(20) DEFAULT ''"),
        # 待检冻结数量：老库补列默认 0，历史检验单不持有冻结
        ("hold_qty", "INTEGER DEFAULT 0"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE quality_inspections ADD COLUMN {name} {ddl}"))


def _ensure_dynamic_view_columns(conn, tables: Set[str]) -> None:
    """动态视图四级配置依赖的归属列：租户、部门、岗位。

    系统目前是单租户部署，缺省统一为 default；部门/岗位用文本名作为配置键，
    不新建完整组织架构模块，避免与既有权限体系重复。
    """
    columns = _columns(conn, tables, "users")
    if not columns:
        return
    for name, ddl in (
        ("tenant_id", "VARCHAR(40) DEFAULT 'default'"),
        ("department", "VARCHAR(60) DEFAULT ''"),
        ("position", "VARCHAR(60) DEFAULT ''"),
    ):
        if name not in columns:
            conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_tenant_id ON users (tenant_id)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_department ON users (department)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_position ON users (position)"))
    _ensure_field_center_columns(conn, tables)


def _ensure_field_center_columns(conn, tables: Set[str]) -> None:
    """字段与标签配置中心的增量列：老库升级只补列，不重建表、不动已有数据。"""
    field_columns = _columns(conn, tables, "business_field_definitions")
    if field_columns:
        for name, ddl in (
            ("business_object", "VARCHAR(60) DEFAULT ''"),
            ("searchable", "BOOLEAN DEFAULT 0"),
            ("is_custom_field", "BOOLEAN DEFAULT 0"),
            ("is_required", "BOOLEAN DEFAULT 0"),
            ("permission_code", "VARCHAR(60) DEFAULT ''"),
            ("status", "VARCHAR(20) DEFAULT 'available'"),
            ("unavailable_reason", "VARCHAR(200) DEFAULT ''"),
        ):
            if name not in field_columns:
                conn.execute(
                    text(f"ALTER TABLE business_field_definitions ADD COLUMN {name} {ddl}")
                )
    if "business_print_templates" in tables:
        # 打印标题/分页等选项走 options_json，无需补列；保留占位以便后续扩展。
        pass


def _sqlite_db_path() -> Path | None:
    """取当前 SQLite 数据库文件路径；非 SQLite 或内存库返回 None。"""
    url = settings.DATABASE_URL
    if not url.startswith("sqlite"):
        return None
    raw = url.split("sqlite:///", 1)[-1]
    if not raw or raw == ":memory:":
        return None
    return Path(raw)


def backup_before_upgrade(version: str, data_dir: Path | None = None) -> Path | None:
    """程序版本变化后的首次启动：在结构迁移之前留一份旧库副本。

    桌面端升级安装只替换程序文件，数据库仍在 userData 目录；一旦新版迁移语句
    在老库上失败，需要能立刻回退。WAL 模式下直接复制文件可能拿到不一致状态，
    因此用 SQLite 在线备份 API。
    """
    db_path = _sqlite_db_path()
    if db_path is None or not db_path.exists():
        return None
    base = data_dir or db_path.parent
    marker = base / ".schema-version"
    try:
        if marker.read_text(encoding="utf-8").strip() == version:
            return None
    except OSError:
        pass

    target_dir = base / "backups"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = target_dir / f"erp-preupgrade-{version}-{stamp}.db"
    source = sqlite3.connect(str(db_path))
    try:
        dest = sqlite3.connect(str(target))
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    marker.write_text(version, encoding="utf-8")
    return target


def _ensure_hybrid_row_versions(conn, tables: Set[str]) -> None:
    """工作空间服务器草稿的乐观锁版本列：老库升级时补列，默认 1。"""
    for table in ("sales_orders", "purchase_orders", "inbound_orders", "stocktake_orders", "outbound_orders"):
        if table not in tables:
            continue
        if "row_version" not in _columns(conn, tables, table):
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN row_version INTEGER NOT NULL DEFAULT 1"))


def _ensure_document_import_dedup(conn, tables: Set[str]) -> None:
    """智能单据导入 7.0：补齐内容指纹 / 业务指纹 / 并发幂等列与索引。

    只给老库增量补列，不重新解析历史文件；历史记录的新指纹字段为空，
    系统仍可正常启动并按渐进式方式在后续访问时补齐业务指纹。
    """
    if "document_import_tasks" not in tables:
        return
    existing = _columns(conn, tables, "document_import_tasks")
    lock_added = "dedup_lock_key" not in existing
    for name, ddl in (
        ("tenant_id", "VARCHAR(40) DEFAULT 'default'"),
        ("content_fingerprint", "VARCHAR(64) DEFAULT ''"),
        ("content_fp_version", "VARCHAR(10) DEFAULT ''"),
        ("content_kind", "VARCHAR(20) DEFAULT ''"),
        ("extract_method", "VARCHAR(20) DEFAULT ''"),
        ("extract_confidence", "FLOAT DEFAULT 0"),
        ("fingerprint_at", "DATETIME"),
        ("fingerprint_summary", "TEXT DEFAULT '{}'"),
        ("business_fingerprint", "VARCHAR(64) DEFAULT ''"),
        ("business_fp_version", "VARCHAR(10) DEFAULT ''"),
        ("business_key", "VARCHAR(160) DEFAULT ''"),
        ("business_summary_json", "TEXT DEFAULT '{}'"),
        ("dedup_state", "VARCHAR(20) DEFAULT ''"),
        ("dedup_decision_json", "TEXT DEFAULT '{}'"),
        ("dedup_lock_key", "VARCHAR(120)"),
        ("commit_key", "VARCHAR(120)"),
    ):
        if name not in existing:
            conn.execute(text(f"ALTER TABLE document_import_tasks ADD COLUMN {name} {ddl}"))
    conn.execute(
        text(
            "UPDATE document_import_tasks SET tenant_id = 'default' "
            "WHERE tenant_id IS NULL OR tenant_id = ''"
        )
    )
    if lock_added:
        # 历史同租户同 SHA 的多条记录只保留最早的主任务持有锁键，其余置 NULL，
        # 既保留历史数据，又满足唯一索引，后续并发上传会命中同一主任务。
        rows = conn.execute(
            text(
                "SELECT id, tenant_id, file_sha256, duplicate_of FROM document_import_tasks "
                "ORDER BY id"
            )
        ).fetchall()
        groups = {}
        for row in rows:
            task_id, tenant, sha, duplicate_of = row[0], row[1], row[2], row[3]
            if not sha:
                continue
            groups.setdefault((tenant or "default", sha), []).append((task_id, duplicate_of))
        for (tenant, sha), items in groups.items():
            primary = next((item_id for item_id, dup in items if dup is None), items[0][0])
            conn.execute(
                text("UPDATE document_import_tasks SET dedup_lock_key = :key WHERE id = :id"),
                {"key": f"{tenant}:{sha}", "id": primary},
            )
    for column in (
        "tenant_id",
        "content_fingerprint",
        "business_fingerprint",
        "business_key",
        "dedup_state",
    ):
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS ix_document_import_tasks_{column} "
                f"ON document_import_tasks ({column})"
            )
        )
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_document_import_tasks_dedup_lock "
            "ON document_import_tasks (dedup_lock_key)"
        )
    )
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_document_import_tasks_commit_key "
            "ON document_import_tasks (commit_key)"
        )
    )


def _ensure_quality_governance_8_columns(conn, tables: Set[str]) -> None:
    """8.0 质量治理：退货成本回冲列与 Webhook 幂等唯一索引（老库增量补齐）。"""
    columns = _columns(conn, tables, "sales_return_items")
    if columns:
        for name, ddl in (
            ("unit_cost", "FLOAT DEFAULT 0"),
            ("cost_amount", "FLOAT DEFAULT 0"),
        ):
            if name not in columns:
                conn.execute(text(f"ALTER TABLE sales_return_items ADD COLUMN {name} {ddl}"))
    if "webhook_deliveries" in tables:
        # 同一订阅端同一业务去重键只允许一条投递记录；空 dedupe_key 不参与唯一约束。
        # SQLite / PostgreSQL 均支持部分唯一索引，历史重复数据存在时先清理索引创建失败风险：
        # 仅当不存在重复时才创建，重复历史由数据治理人工核对，不在迁移中删除任何记录。
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_webhook_deliveries_dedupe "
                "ON webhook_deliveries (endpoint_id, dedupe_key) "
                "WHERE dedupe_key IS NOT NULL AND dedupe_key <> ''"
            )
        )


def alembic_head_revision() -> str | None:
    """读取 Alembic 迁移脚本目录中的最新版本号；脚本目录不存在时返回 None。"""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        migrations_dir = RESOURCE_DIR / "migrations"
        if not migrations_dir.exists():
            return None
        cfg = Config()
        cfg.set_main_option("script_location", str(migrations_dir))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:  # noqa: BLE001
        return None


def verify_postgres_schema(target_engine=None) -> str:
    """PostgreSQL 生产/测试环境启动时校验 Alembic 版本，禁止自动建表替代正式迁移。"""
    target = target_engine or engine
    with target.connect() as conn:
        tables = set(inspect(conn).get_table_names())
        if "alembic_version" not in tables:
            raise RuntimeError(
                "PostgreSQL 数据库尚未执行 Alembic 初始化迁移。请在 backend 目录执行："
                "alembic upgrade head（需先配置 DATABASE_URL）。系统不会在生产库上自动建表。"
            )
        current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    head = alembic_head_revision()
    if head and current != head:
        raise RuntimeError(
            f"PostgreSQL 数据库迁移版本 {current or '未知'} 与代码要求版本 {head} 不一致，"
            "请先在 backend 目录执行：alembic upgrade head。"
        )
    return str(current or "")


def ensure_schema(target_engine=None) -> None:
    """SQLite 开发/测试环境：建表 + 给老库补齐新增字段与索引。

    PostgreSQL 环境禁止自动建表：只校验 Alembic 迁移版本，未迁移或版本落后直接报错。
    create_all 只会新建缺失的表，不会给已有表加列或索引；升级安装时旧库里
    users 表没有 phone 字段、sales_orders 除单号外没有任何索引，列表页和
    报表会退化成全表扫描，所以这里显式补齐。
    """
    target = target_engine or engine
    if target.dialect.name == "postgresql":
        verify_postgres_schema(target)
        return
    Base.metadata.create_all(bind=target)
    with target.begin() as conn:
        _migrate_stock_balance_batches(conn)
        _ensure_ledger_indexes(conn)
        tables = set(inspect(conn).get_table_names())
        _ensure_inventory_columns(conn, tables)
        _ensure_autonomous_columns(conn, tables)
        _ensure_dynamic_view_columns(conn, tables)
        _ensure_bom_columns(conn, tables)
        _ensure_audit_columns(conn, tables)
        _ensure_audit_triggers(conn, tables, target.dialect.name)
        _ensure_unit_columns(conn, tables)
        _ensure_partner_columns(conn, tables)
        _ensure_consistency_columns(conn, tables)
        _ensure_quality_columns(conn, tables)
        _ensure_system_setting_columns(conn, tables)
        _ensure_open_api_columns(conn, tables)
        _ensure_hybrid_row_versions(conn, tables)
        _ensure_document_import_dedup(conn, tables)
        _ensure_quality_governance_8_columns(conn, tables)
        if "users" not in tables:
            return
        columns = _columns(conn, tables, "users")
        if "phone" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN phone VARCHAR(30)"))
        # 权限版本：老库补列，默认 1；权限变更时自增，前端据此刷新菜单缓存
        if "perm_version" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN perm_version INTEGER DEFAULT 1"))
        # 商品新增物料类型：老库升级后默认全部视为成品
        product_columns = _columns(conn, tables, "products")
        if "product_type" not in product_columns:
            conn.execute(
                text(
                    "ALTER TABLE products ADD COLUMN product_type VARCHAR(20) "
                    "DEFAULT 'finished_good'"
                )
            )
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_products_product_type ON products (product_type)")
        )
        # 移动加权平均成本：老库升级补列，并按既有成本价一次性回填
        if "avg_cost" not in product_columns:
            conn.execute(text("ALTER TABLE products ADD COLUMN avg_cost FLOAT DEFAULT 0"))
            conn.execute(text("UPDATE products SET avg_cost = cost_price WHERE cost_price > 0"))
        if "batch_managed" not in product_columns:
            conn.execute(text("ALTER TABLE products ADD COLUMN batch_managed BOOLEAN DEFAULT 0"))
        # 3.0 专业库存明细：商品主数据补「产品型号 / 客户料号」
        for name in ("model", "customer_item_no"):
            if name not in product_columns:
                conn.execute(text(f"ALTER TABLE products ADD COLUMN {name} VARCHAR(100) DEFAULT ''"))
        # BOM 子件默认领料仓库/库位：老库升级补列，不改变历史明细
        bom_item_columns = _columns(conn, tables, "bom_items")
        if bom_item_columns:
            for name, ddl in (
                ("default_warehouse_id", "INTEGER"),
                ("default_location_id", "INTEGER"),
            ):
                if name not in bom_item_columns:
                    conn.execute(text(f"ALTER TABLE bom_items ADD COLUMN {name} {ddl}"))
        # 生产材料台账：替代料领用记录被替代主料商品 ID（老库升级补列）
        ledger_columns = _columns(conn, tables, "production_material_ledger")
        if ledger_columns and "substitute_for_product_id" not in ledger_columns:
            conn.execute(
                text(
                    "ALTER TABLE production_material_ledger "
                    "ADD COLUMN substitute_for_product_id INTEGER"
                )
            )
        # 批次成本层单价：FIFO 成本结转需要；老库升级补列
        balance_columns = _columns(conn, tables, "stock_balances")
        if balance_columns and "unit_cost" not in balance_columns:
            conn.execute(text("ALTER TABLE stock_balances ADD COLUMN unit_cost FLOAT DEFAULT 0"))
        # 2.2 冻结数量：老库补列，默认 0（不冻结）
        if balance_columns and "frozen_qty" not in balance_columns:
            conn.execute(text("ALTER TABLE stock_balances ADD COLUMN frozen_qty INTEGER DEFAULT 0"))
        # 出库成本结转（COGS）：移动平均 / FIFO 出库时写入
        outbound_item_columns = _columns(conn, tables, "outbound_items")
        if outbound_item_columns:
            for name in ("unit_cost", "cost_amount"):
                if name not in outbound_item_columns:
                    conn.execute(
                        text(f"ALTER TABLE outbound_items ADD COLUMN {name} FLOAT DEFAULT 0")
                    )
        # 效期预警规则：老库升级补列
        alert_rule_columns = _columns(conn, tables, "alert_rules")
        if alert_rule_columns:
            if "expiry_enabled" not in alert_rule_columns:
                conn.execute(
                    text("ALTER TABLE alert_rules ADD COLUMN expiry_enabled BOOLEAN DEFAULT 1")
                )
            if "expiry_warning_days" not in alert_rule_columns:
                conn.execute(
                    text("ALTER TABLE alert_rules ADD COLUMN expiry_warning_days INTEGER DEFAULT 30")
                )
        # SQLite 的 UNIQUE 索引允许多个 NULL，老账号不占用手机号
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_phone ON users (phone)"))
        # 单据模板新增 Word 模板文件字段：老库升级后也要能上传 .docx
        template_columns = _columns(conn, tables, "document_templates")
        for name in ("word_file", "word_filename"):
            if name not in template_columns and "document_templates" in tables:
                conn.execute(
                    text(f"ALTER TABLE document_templates ADD COLUMN {name} VARCHAR(200) DEFAULT ''")
                )
        # 智能单据中心：模板格式、范围、解析结果与版本；老库升级补齐
        if "document_templates" in tables:
            for name, ddl in (
                ("source_format", "VARCHAR(10) DEFAULT ''"),
                ("source_file", "VARCHAR(300) DEFAULT ''"),
                ("source_filename", "VARCHAR(200) DEFAULT ''"),
                ("file_hash", "VARCHAR(64) DEFAULT ''"),
                ("template_version", "INTEGER DEFAULT 1"),
                ("scope_type", "VARCHAR(20) DEFAULT 'global'"),
                ("scope_id", "INTEGER"),
                ("layout", "JSON DEFAULT '{}'"),
                ("analysis", "JSON DEFAULT '{}'"),
                ("usage_count", "INTEGER DEFAULT 0"),
                ("updated_by", "VARCHAR(50) DEFAULT ''"),
            ):
                if name not in template_columns:
                    conn.execute(
                        text(f"ALTER TABLE document_templates ADD COLUMN {name} {ddl}")
                    )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_document_templates_scope "
                    "ON document_templates (scope_type, scope_id)"
                )
            )
        # 发票新增审核标记：老库升级后默认未审核（缺表时跳过，create_all 会补表）
        invoice_columns = _columns(conn, tables, "invoices")
        for name, ddl in (
            ("reviewed", "BOOLEAN DEFAULT 0"),
            ("reviewed_by", "VARCHAR(50) DEFAULT ''"),
            ("reviewed_at", "DATETIME"),
        ):
            if "invoices" in tables and name not in invoice_columns:
                conn.execute(text(f"ALTER TABLE invoices ADD COLUMN {name} {ddl}"))
        # 多级审批：老库的订单/出库/退货/收付款/盘点表没有这两列，审批规则生效前先补上
        for table in (
            "sales_orders",
            "purchase_orders",
            "outbound_orders",
            "sales_returns",
            "purchase_returns",
            "payments",
            "supplier_payments",
            "stocktake_orders",
            "transfer_orders",
        ):
            order_columns = _columns(conn, tables, table)
            if not order_columns:
                continue
            if "approval_required" not in order_columns:
                conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN approval_required INTEGER DEFAULT 0")
                )
            if "approval_approved" not in order_columns:
                conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN approval_approved INTEGER DEFAULT 0")
                )
        # 采购申请接入多级审批：老库补齐这两列
        req_columns = _columns(conn, tables, "purchase_requisitions")
        if req_columns and "approval_required" not in req_columns:
            conn.execute(
                text("ALTER TABLE purchase_requisitions ADD COLUMN approval_required INTEGER DEFAULT 0")
            )
            conn.execute(
                text("ALTER TABLE purchase_requisitions ADD COLUMN approval_approved INTEGER DEFAULT 0")
            )
        # 审批日志记录级别，旧记录默认 0（单级流程）
        log_columns = _columns(conn, tables, "approval_logs")
        if log_columns and "level" not in log_columns:
            conn.execute(text("ALTER TABLE approval_logs ADD COLUMN level INTEGER DEFAULT 0"))
        if log_columns and "principal" not in log_columns:
            conn.execute(text("ALTER TABLE approval_logs ADD COLUMN principal VARCHAR(50) DEFAULT ''"))
        # 审批轨迹按 (单据类型, 单据ID) 翻日志，加组合索引加速明细查询
        if "approval_logs" in tables:
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_approval_logs_type_order "
                    "ON approval_logs (order_type, order_id)"
                )
            )
        # 审批规则新增会签/或签与指定审批人：老库升级默认单人审批
        rule_columns = _columns(conn, tables, "approval_rules")
        for name, ddl in (
            ("mode", "VARCHAR(10) DEFAULT 'single'"),
            ("approvers", "VARCHAR(300) DEFAULT ''"),
        ):
            if "approval_rules" in tables and name not in rule_columns:
                conn.execute(text(f"ALTER TABLE approval_rules ADD COLUMN {name} {ddl}"))
        # 照片识别：入库/采购/销售单都留原图与识别原文，老库补齐这些列
        ocr_columns = (
            ("photo_path", "VARCHAR(300) DEFAULT ''"),
            ("photo_name", "VARCHAR(200) DEFAULT ''"),
            ("photo_paths", "TEXT DEFAULT ''"),
            ("ocr_status", "VARCHAR(20) DEFAULT ''"),
            ("ocr_raw", "TEXT DEFAULT ''"),
        )
        for table in ("inbound_orders", "purchase_orders", "sales_orders"):
            order_columns = _columns(conn, tables, table)
            if not order_columns:
                continue
            for name, ddl in ocr_columns:
                if name not in order_columns:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        # 商品条码：老库升级补列，扫码录单用
        if "barcode" not in product_columns:
            conn.execute(text("ALTER TABLE products ADD COLUMN barcode VARCHAR(50) DEFAULT ''"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_products_barcode ON products (barcode)"))
        # 价税分离：订单新增税率，>0 时 total_amount 视为价税合计；老库默认 0（不含税，行为不变）
        for table in ("sales_orders", "purchase_orders"):
            order_columns = _columns(conn, tables, table)
            if order_columns and "tax_rate" not in order_columns:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN tax_rate FLOAT DEFAULT 0"))
        # 审批规则条件分支：老库升级默认无条件（仅按金额区间）
        if "approval_rules" in tables and "conditions" not in rule_columns:
            conn.execute(text("ALTER TABLE approval_rules ADD COLUMN conditions VARCHAR(500) DEFAULT ''"))
        # 盘点生成的调整单：补来源字段，用于追溯与去重
        if "stock_adjustments" in tables:
            adjust_columns = _columns(conn, tables, "stock_adjustments")
            if "source_type" not in adjust_columns:
                conn.execute(
                    text("ALTER TABLE stock_adjustments ADD COLUMN source_type VARCHAR(20) DEFAULT ''")
                )
            if "source_no" not in adjust_columns:
                conn.execute(
                    text("ALTER TABLE stock_adjustments ADD COLUMN source_no VARCHAR(40) DEFAULT ''")
                )
        # 审批超时两段式：老库/中间态补提醒、升级两列（空=不升级）
        if "approval_slas" in tables:
            sla_columns = _columns(conn, tables, "approval_slas")
            if "remind_hours" not in sla_columns:
                conn.execute(
                    text("ALTER TABLE approval_slas ADD COLUMN remind_hours INTEGER DEFAULT 24")
                )
            if "escalate_hours" not in sla_columns:
                conn.execute(
                    text("ALTER TABLE approval_slas ADD COLUMN escalate_hours INTEGER")
                )
        # 预测留痕新增数据范围与明细：老库升级后历史快照视为「全部数据」
        if "prediction_snapshots" in tables:
            snapshot_columns = _columns(conn, tables, "prediction_snapshots")
            if "owner" not in snapshot_columns:
                conn.execute(
                    text("ALTER TABLE prediction_snapshots ADD COLUMN owner VARCHAR(50) DEFAULT ''")
                )
            if "detail" not in snapshot_columns:
                conn.execute(
                    text("ALTER TABLE prediction_snapshots ADD COLUMN detail TEXT DEFAULT ''")
                )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_prediction_snapshots_owner "
                    "ON prediction_snapshots (owner)"
                )
            )
        # 智能生产协同中心：老库的生产订单 / 用料表补齐排程与执行结果字段
        order_columns = _columns(conn, tables, "production_orders")
        if order_columns:
            for name, ddl in (
                ("line_id", "INTEGER"),
                ("strategy", "VARCHAR(20) DEFAULT 'mto'"),
                ("priority", "INTEGER DEFAULT 5"),
                ("source_type", "VARCHAR(20) DEFAULT 'manual'"),
                ("source_no", "VARCHAR(40) DEFAULT ''"),
                ("started_at", "DATETIME"),
                ("frozen", "BOOLEAN DEFAULT 0"),
                ("bom_version", "VARCHAR(20) DEFAULT ''"),
                ("bom_snapshot", "TEXT DEFAULT ''"),
                ("plan_version", "INTEGER DEFAULT 0"),
                ("reported_qty", "FLOAT DEFAULT 0"),
                ("good_qty", "FLOAT DEFAULT 0"),
                ("defect_qty", "FLOAT DEFAULT 0"),
                ("rework_qty", "FLOAT DEFAULT 0"),
                ("scrap_qty", "FLOAT DEFAULT 0"),
                ("material_cost", "FLOAT DEFAULT 0"),
                ("ai_reason", "VARCHAR(300) DEFAULT ''"),
            ):
                if name not in order_columns:
                    conn.execute(text(f"ALTER TABLE production_orders ADD COLUMN {name} {ddl}"))
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_production_orders_line_id ON production_orders (line_id)")
            )
        material_columns = _columns(conn, tables, "production_materials")
        if material_columns:
            for name in (
                "allocated_qty",
                "overissue_issued_qty",
                "consumed_qty",
                "damaged_qty",
                "scrapped_qty",
                "returned_qty",
            ):
                if name not in material_columns:
                    conn.execute(
                        text(f"ALTER TABLE production_materials ADD COLUMN {name} FLOAT DEFAULT 0")
                    )
        # 生产协同高频查询索引
        for table, index_name, columns in (
            ("production_material_ledger", "ix_pml_production_product", "production_id, product_id"),
            ("production_material_allocations", "ix_pma_product_status", "product_id, status"),
            ("production_overissues", "ix_overissues_production", "production_id"),
            ("production_reports", "ix_preports_production", "production_id"),
            ("production_exceptions", "ix_pexceptions_fingerprint", "fingerprint"),
        ):
            if table in tables:
                conn.execute(
                    text(f"CREATE INDEX IF NOT EXISTS {index_name} ON {table} ({columns})")
                )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
