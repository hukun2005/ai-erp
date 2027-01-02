"""PostgreSQL 性能优化回归测试（质量提升 10.0 · P1）。

锁定三件事：
1. 经营驾驶舱库存价值改为 SQL 聚合后，结果与原 Python 逐条累加口径完全一致；
2. 低库存计数与 low_stock_products 同口径，且两者都只做单条 SQL（不再实例化 ORM 对象）；
3. overview 的环比与健康评分复用快照后，数值与独立计算保持一致；复合索引与迁移链就位。
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import event, select, text

from app import database
from app.models import Product, StockBalance
from app.services import analytics, decision_center


def _reference_inventory_value(db) -> float:
    """优化前的 Python 逐条累加实现，用作等价性基准。"""
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    balances = db.scalars(select(StockBalance)).all()
    value = 0.0
    covered: set[int] = set()
    for balance in balances:
        product = products.get(balance.product_id)
        if product is None:
            continue
        covered.add(product.id)
        unit_cost = float(balance.unit_cost or 0)
        if unit_cost <= 0:
            unit_cost = float(product.avg_cost or 0) or float(product.cost_price or 0)
        value += int(balance.quantity or 0) * unit_cost
    for product in products.values():
        if product.id in covered:
            continue
        unit_cost = float(product.avg_cost or 0) or float(product.cost_price or 0)
        value += int(product.stock_qty or 0) * unit_cost
    return round(value, 2)


def _count_queries(engine, fn):
    statements: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", listener)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return statements


def test_inventory_value_sql_matches_reference_and_uses_single_query(api):
    db = api.session()
    try:
        products = db.scalars(select(Product).order_by(Product.id)).all()
        assert len(products) >= 2
        p1, p2 = products[0], products[1]
        # 场景覆盖：余额成本层 >0、余额成本层为 0 回退移动均价、回退参考成本、无余额行兜底
        p1.avg_cost = 12.5
        p1.cost_price = 9.9
        p1.stock_qty = 7
        p2.avg_cost = 0.0
        p2.cost_price = 3.33
        p2.stock_qty = 11
        db.commit()

        engine = api.session.kw["bind"]
        statements = _count_queries(engine, lambda: analytics.inventory_value(db))
        assert len(statements) == 1, f"inventory_value 应只发 1 条 SQL，实际 {len(statements)} 条"
        assert analytics.inventory_value(db) == _reference_inventory_value(db)
    finally:
        db.close()


def test_low_stock_count_matches_products_and_uses_single_query(api):
    db = api.session()
    try:
        db.scalars(select(Product)).all()
        engine = api.session.kw["bind"]
        statements = _count_queries(engine, lambda: analytics.low_stock_count(db))
        assert len(statements) == 1
        assert analytics.low_stock_count(db) == len(analytics.low_stock_products(db))
    finally:
        db.close()


def test_overview_reuses_snapshot_and_matches_standalone_calculations(api):
    db = api.session()
    try:
        overview = decision_center.overview(db, range_key="30d", include_finance=True)
        standalone_health = decision_center.health_score(db, None, True)

        today = date.today()
        last30 = (today - timedelta(days=29), today)
        prev = decision_center._shift(*last30)
        prev_revenue, _ = decision_center._sales(db, prev[0], prev[1], None)
        prev_purchase, _ = decision_center._purchases(db, prev[0], prev[1], None)
        comparison = overview["metrics"]["comparison"]
        assert comparison["sales_revenue"] == prev_revenue
        assert comparison["purchase_amount"] == prev_purchase

        # 健康评分必须与独立计算一致（快照复用不得改变口径）
        assert overview["health"]["overall"] == standalone_health["overall"]
        assert overview["health"]["grade"] == standalone_health["grade"]
        assert overview["health"]["coverage"] == standalone_health["coverage"]
        dims_overview = {d["key"]: d["score"] for d in overview["health"]["dimensions"]}
        dims_standalone = {d["key"]: d["score"] for d in standalone_health["dimensions"]}
        assert dims_overview == dims_standalone
    finally:
        db.close()


def test_overview_query_count_budget(api):
    """经营驾驶舱总览 SQL 条数回归保护：优化后应显著低于优化前（基准库 108 条 → 52 条）。"""
    db = api.session()
    try:
        decision_center.overview(db, range_key="30d", include_finance=True)
        engine = api.session.kw["bind"]
        statements = _count_queries(engine, lambda: decision_center.overview(db, range_key="30d", include_finance=True))
        assert len(statements) <= 80, f"overview 查询数回升到 {len(statements)} 条，疑似重新引入重复计算"
    finally:
        db.close()


def test_composite_indexes_created_for_sqlite_and_alembic_head(api):
    db = api.session()
    try:
        if db.get_bind().dialect.name == "sqlite":
            rows = db.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'ix_%'")
            ).all()
        else:
            rows = db.execute(
                text(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND indexname LIKE 'ix_%'"
                )
            ).all()
        names = {row[0] for row in rows}
        for expected in (
            "ix_sales_orders_status_order_date",
            "ix_stock_balances_product_id_warehouse_id",
            "ix_stock_logs_product_id_created_at",
            "ix_stock_reservations_product_id_status",
            "ix_audit_logs_username_created_at",
        ):
            assert expected in names, f"缺少复合索引 {expected}"
    finally:
        db.close()
    assert database.alembic_head_revision() == "9f1c2d3e4a5b"
