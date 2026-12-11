"""老库升级测试：不丢数据、补齐新列、重建批次库存索引。

这些用例直接构造上一个大版本的 SQLite 结构，再调用桌面端启动时使用的
`ensure_schema()`，覆盖用户真实升级路径，而不是只测“新库能建表”。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from app.database import ensure_schema


def _legacy_database(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                username VARCHAR(50) NOT NULL,
                password_hash VARCHAR(200) NOT NULL,
                is_active BOOLEAN DEFAULT 1
            );
            INSERT INTO users (username, password_hash) VALUES ('admin', 'legacy-hash');

            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                cost_price FLOAT DEFAULT 0
            );
            INSERT INTO products (name, cost_price) VALUES ('旧商品', 12.5);

            CREATE TABLE warehouses (id INTEGER PRIMARY KEY, name VARCHAR(100));
            INSERT INTO warehouses (name) VALUES ('主仓');

            CREATE TABLE storage_locations (
                id INTEGER PRIMARY KEY,
                warehouse_id INTEGER NOT NULL,
                name VARCHAR(100)
            );
            INSERT INTO storage_locations (warehouse_id, name) VALUES (1, 'A-01');

            CREATE TABLE stock_balances (
                id INTEGER PRIMARY KEY,
                product_id INTEGER NOT NULL,
                warehouse_id INTEGER NOT NULL,
                location_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 0,
                updated_at DATETIME NOT NULL,
                CONSTRAINT uq_stock_balance UNIQUE (product_id, warehouse_id, location_id)
            );
            INSERT INTO stock_balances
                (product_id, warehouse_id, location_id, quantity, updated_at)
            VALUES (1, 1, 1, 7, '2026-01-01 00:00:00');
            CREATE INDEX ix_stock_balances_product_id ON stock_balances (product_id);

            CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, order_no VARCHAR(40));
            INSERT INTO sales_orders (order_no) VALUES ('SO-LEGACY-1');
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_ensure_schema_upgrades_legacy_database_without_losing_data(tmp_path):
    db_path = tmp_path / "legacy.db"
    _legacy_database(db_path)
    engine = create_engine(f"sqlite:///{db_path}", future=True)

    ensure_schema(engine)

    with engine.begin() as conn:
        balance_columns = {
            row["name"] for row in inspect(conn).get_columns("stock_balances")
        }
        assert {"batch_no", "unit_cost", "quantity", "updated_at"} <= balance_columns
        balance = conn.execute(
            text(
                "SELECT product_id, warehouse_id, location_id, quantity, batch_no "
                "FROM stock_balances"
            )
        ).one()
        assert tuple(balance) == (1, 1, 1, 7, "")

        indexes = {
            row["name"] for row in inspect(conn).get_indexes("stock_balances")
        }
        assert "ix_stock_balances_product_id" in indexes
        assert "ix_stock_balances_batch_no" in indexes

        user_columns = {row["name"] for row in inspect(conn).get_columns("users")}
        assert "phone" in user_columns
        assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1

        product_columns = {
            row["name"] for row in inspect(conn).get_columns("products")
        }
        assert {"product_type", "avg_cost", "batch_managed", "barcode"} <= product_columns
        assert conn.execute(text("SELECT COUNT(*) FROM products")).scalar_one() == 1

        order_columns = {
            row["name"] for row in inspect(conn).get_columns("sales_orders")
        }
        assert {"approval_required", "approval_approved", "tax_rate"} <= order_columns
        assert conn.execute(text("SELECT COUNT(*) FROM sales_orders")).scalar_one() == 1


def test_ensure_schema_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    _legacy_database(db_path)
    engine = create_engine(f"sqlite:///{db_path}", future=True)

    ensure_schema(engine)
    ensure_schema(engine)

    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM stock_balances")).scalar_one() == 1
