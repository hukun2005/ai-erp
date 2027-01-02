"""PostgreSQL 性能优化：高频筛选/聚合复合索引（质量提升 10.0 · P1）

覆盖经营驾驶舱、库存/出入库/生产列表、待办与审计查询的复合过滤列。
全部使用 IF NOT EXISTS，可重复执行；只新增索引，不改表结构与历史数据。
"""
from typing import Sequence, Union

from alembic import op

revision: str = "9f1c2d3e4a5b"
down_revision: Union[str, None] = "5d2f8a1b7c9e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = (
    ("ix_sales_orders_status_order_date", "sales_orders", "status, order_date"),
    ("ix_purchase_orders_status_order_date", "purchase_orders", "status, order_date"),
    ("ix_outbound_orders_status_created_at", "outbound_orders", "status, created_at"),
    ("ix_inbound_orders_status_created_at", "inbound_orders", "status, created_at"),
    ("ix_production_orders_status_created_at", "production_orders", "status, created_at"),
    ("ix_stock_logs_product_id_created_at", "stock_logs", "product_id, created_at"),
    ("ix_stock_logs_warehouse_id_created_at", "stock_logs", "warehouse_id, created_at"),
    ("ix_stock_balances_product_id_warehouse_id", "stock_balances", "product_id, warehouse_id"),
    ("ix_stock_reservations_product_id_status", "stock_reservations", "product_id, status"),
    ("ix_stock_reservations_order_type_order_id", "stock_reservations", "order_type, order_id"),
    ("ix_audit_logs_username_created_at", "audit_logs", "username, created_at"),
    ("ix_payments_status_created_at", "payments", "status, created_at"),
    ("ix_supplier_payments_status_created_at", "supplier_payments", "status, created_at"),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    for name, _table, _columns in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
