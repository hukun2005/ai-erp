"""金额与库存精度治理回归测试（质量提升 10.0 · P1）。

验证项目既有精度方案的四个不变量（不重建表、不改历史数据）：
1. 金额语义列落库前统一 ROUND_HALF_UP 到分（money_guard），税率/比率等非金额列不受影响；
2. 订单合计（明细 → 折扣 → 价税分离）全部用 Decimal 计算，分位无浮点漂移；
3. 尾差分配总额守恒且不突破上限；价税分离 净额 + 税额 = 含税总额；
4. 可用库存 = 实际库存 − 活跃预留 − 冻结，冻结部分从可用量中扣除。
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Customer, Product, SalesOrder, StockBalance, StockReservation
from app.services import finance_calc as fc
from app.services import money_guard


def test_money_guard_rounds_money_columns_and_keeps_rates(api):
    db = api.session()
    try:
        customer = db.scalar(select(Customer).limit(1))
        if customer is None:
            customer = Customer(name="精度测试客户")
            db.add(customer)
            db.commit()
            db.refresh(customer)
        order = SalesOrder(
            order_no="PREC-0001",
            customer_id=customer.id,
            status="draft",
            total_amount=12.3456,
            discount_amount=0.005,
            tax_rate=0.135,
            created_by="admin",
        )
        db.add(order)
        db.commit()
        db.refresh(order)
        assert round(float(order.total_amount), 6) == 12.35
        assert round(float(order.discount_amount), 6) == 0.01
        # 税率不是金额列：不得被按分舍入成 0.14/0.13
        assert round(float(order.tax_rate), 6) == 0.135
        assert money_guard.is_money_name("total_amount") is True
        assert money_guard.is_money_name("tax_rate") is False
        assert money_guard.is_money_name("loss_rate") is False
        assert money_guard.is_money_name("transaction_qty") is False
    finally:
        db.close()


def test_order_totals_decimal_rounding_is_deterministic():
    # 0.1 + 0.2 类浮点误差在分位上不得出现
    totals = fc.order_totals(
        [{"quantity": 3, "unit_price": 0.1}, {"quantity": 1, "unit_price": 0.2}],
        tax_rate=13,
        discount=0.01,
    )
    assert totals == {"subtotal": 0.43, "tax": 0.06, "total": 0.49, "discount": 0.01}
    assert round(totals["subtotal"] + totals["tax"], 2) == totals["total"]

    # 折扣不得超过小计
    capped = fc.order_totals([{"quantity": 1, "unit_price": 10}], tax_rate=0, discount=999)
    assert capped["discount"] == 10.0
    assert capped["total"] == 0.0


def test_split_tax_and_allocation_preserve_total():
    net, tax = fc.split_tax(113, 13)
    assert (net, tax) == (100.0, 13.0)
    assert round(net + tax, 2) == 113.0

    # 上限足够时总额守恒；上限不足时不超过各自上限（不会被强行凑满）
    allocated = fc.allocate_amounts(100, [30, 30, 50])
    assert round(sum(allocated), 2) == 100.0
    assert all(value <= cap for value, cap in zip(allocated, [30, 30, 50]))
    capped_allocated = fc.allocate_amounts(100, [30, 30, 30])
    assert round(sum(capped_allocated), 2) == 90.0

    # 逐笔求和用 Decimal，避免 float 累加尾差
    assert fc.sum_amounts([0.1, 0.2, 0.3, 0.4]) == 1.0


def test_available_qty_equals_stock_minus_reserved_minus_frozen(api):
    db = api.session()
    try:
        product = db.scalar(select(Product).where(Product.is_active == True))  # noqa: E712
        assert product is not None
        product.stock_qty = 10
        db.commit()

        balance = db.scalar(select(StockBalance).where(StockBalance.product_id == product.id).limit(1))
        if balance is None:
            from app.models import StorageLocation, Warehouse

            warehouse = db.scalar(select(Warehouse).limit(1))
            location = db.scalar(select(StorageLocation).where(StorageLocation.warehouse_id == warehouse.id).limit(1))
            balance = StockBalance(
                product_id=product.id,
                warehouse_id=warehouse.id,
                location_id=location.id,
                batch_no="",
            )
            db.add(balance)
        balance.quantity = 10
        balance.frozen_qty = 3
        balance.unit_cost = 5.0
        db.add(
            StockReservation(
                product_id=product.id,
                order_type="sales",
                order_id=999001,
                order_no="PREC-RSV",
                quantity=2,
                status="active",
                created_by="admin",
            )
        )
        db.commit()

        detail = api.client.get(f"/api/inventory/stock/{product.id}")
        assert detail.status_code == 200, detail.text
        basic = detail.json()["basic"]
        assert basic["stock_qty"] == 10
        assert basic["reserved_qty"] == 2
        assert basic["frozen_qty"] == 3
        assert basic["available_qty"] == 10 - 2 - 3 == 5
        assert basic["available_qty"] == basic["stock_qty"] - basic["reserved_qty"] - basic["frozen_qty"]
    finally:
        db.close()
