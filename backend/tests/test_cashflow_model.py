"""现金流预测 v2 口径测试：A/B/C 分层、单据级防重复、客户回款模型、三情景、快照误差。

全部数据写入临时 SQLite 业务表（订单、收款核销、付款核销、总账凭证），
不使用 Mock 出来的金额。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import (
    Customer,
    Payment,
    PaymentAllocation,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    SalesOrder,
    SalesOrderItem,
    Supplier,
    SupplierPayment,
    SupplierPaymentAllocation,
    Voucher,
    VoucherLine,
)
from app.services import cashflow

TODAY = date(2026, 12, 11)


def _dt(days_ago: int) -> datetime:
    return datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time())


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'cashflow.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)
    session = Session()

    # A 类：总账现金 10000
    voucher = Voucher(
        voucher_no="V-0001", period="2026-12", voucher_date=_dt(0), summary="期初资金",
        total_debit=10000.0, total_credit=10000.0, status="posted",
    )
    session.add(voucher)
    session.flush()
    session.add(
        VoucherLine(voucher_id=voucher.id, account_code="1001", account_name="库存现金",
                   summary="期初", debit=10000.0, credit=0.0)
    )

    c1 = Customer(name="客户一", owner="sales1")
    c2 = Customer(name="客户二", owner="sales2")
    s1 = Supplier(name="供应商一")
    p1 = Product(sku="P1", name="商品一", unit="件", cost_price=1, sale_price=2,
                 stock_qty=0, safety_stock=0)
    session.add_all([c1, c2, s1, p1])
    session.flush()

    # 历史回款：客户一 5 天回款、客户二 70 天回款（用于客户级回款模型）
    paid1 = SalesOrder(order_no="SO-H1", customer_id=c1.id, status="completed",
                       order_date=_dt(20), total_amount=100.0, created_by="sales1")
    paid2 = SalesOrder(order_no="SO-H2", customer_id=c2.id, status="completed",
                       order_date=_dt(90), total_amount=100.0, created_by="sales2")
    session.add_all([paid1, paid2])
    session.flush()
    pay1 = Payment(payment_no="PAY-H1", customer_id=c1.id, amount=100.0,
                   pay_date=_dt(15), status="posted", created_by="sales1")
    pay2 = Payment(payment_no="PAY-H2", customer_id=c2.id, amount=100.0,
                   pay_date=_dt(20), status="posted", created_by="sales2")
    session.add_all([pay1, pay2])
    session.flush()
    session.add_all([
        PaymentAllocation(payment_id=pay1.id, order_id=paid1.id, amount=100.0),
        PaymentAllocation(payment_id=pay2.id, order_id=paid2.id, amount=100.0),
    ])

    # 未结应收：客户一 10 天前 500，客户二 5 天前 900
    open1 = SalesOrder(order_no="SO-O1", customer_id=c1.id, status="confirmed",
                       order_date=_dt(10), total_amount=500.0, created_by="sales1")
    open2 = SalesOrder(order_no="SO-O2", customer_id=c2.id, status="confirmed",
                       order_date=_dt(5), total_amount=900.0, created_by="sales2")
    session.add_all([open1, open2])
    session.flush()
    session.add_all([
        SalesOrderItem(order_id=open1.id, product_id=p1.id, quantity=5, unit_price=100, amount=500),
        SalesOrderItem(order_id=open2.id, product_id=p1.id, quantity=9, unit_price=100, amount=900),
    ])

    # 供应商历史付款 10 天，未结应付 400
    hist_po = PurchaseOrder(order_no="PO-H1", supplier_id=s1.id, status="received",
                            order_date=_dt(120), total_amount=100.0, created_by="buyer1")
    session.add(hist_po)
    session.flush()
    sp = SupplierPayment(payment_no="SP-H1", supplier_id=s1.id, amount=100.0,
                         pay_date=_dt(110), status="posted", created_by="buyer1")
    session.add(sp)
    session.flush()
    session.add(SupplierPaymentAllocation(payment_id=sp.id, order_id=hist_po.id, amount=100.0))
    open_po = PurchaseOrder(order_no="PO-O1", supplier_id=s1.id, status="received",
                            order_date=_dt(30), total_amount=400.0, created_by="buyer1")
    session.add(open_po)
    session.flush()
    session.add(
        PurchaseOrderItem(order_id=open_po.id, product_id=p1.id, quantity=4, unit_price=100, amount=400)
    )
    session.commit()

    yield session

    session.close()


def test_a_b_c_layers(db):
    data = cashflow.forecast(db, 30, TODAY)
    certainty = data["certainty"]
    assert certainty["A"]["inflow"] == 10000.0
    assert certainty["B"]["inflow"] == 1400.0
    assert certainty["B"]["outflow"] == 400.0
    # 近 90 天销售额 1500（含已结历史单 100）→ 日均 16.67 × 30 天
    assert certainty["C"]["inflow"] == 500.0
    assert certainty["C"]["outflow"] == pytest.approx(133.33, abs=0.01)
    assert data["model"] == cashflow.MODEL_VERSION


def test_orders_are_counted_once(db):
    data = cashflow.forecast(db, 30, TODAY)
    b_in = [item for item in data["inflows"] if item["class"] == "B"]
    assert sorted(item["order_no"] for item in b_in) == ["SO-O1", "SO-O2"]
    assert sum(item["amount"] for item in b_in) == 1400.0
    # 已结清的历史订单不能再进入预测
    assert all(item["order_no"].startswith("SO-O") for item in b_in)


def test_customer_specific_due_dates(db):
    data = cashflow.forecast(db, 30, TODAY)
    by_order = {item["order_no"]: item for item in data["inflows"] if item["class"] == "B"}
    # 客户一回款中位 5 天，账龄 10 天 → 今天到期
    assert by_order["SO-O1"]["due_date"] == TODAY.isoformat()
    # 客户二回款中位 70 天，账龄 5 天 → 65 天后
    assert by_order["SO-O2"]["due_date"] == (TODAY + timedelta(days=65)).isoformat()
    assert by_order["SO-O2"]["confidence"] >= 0.15


def test_horizon_only_contains_due_items(db):
    data = cashflow.forecast(db, 30, TODAY)
    # 客户二的 900 在 30 天之外，不进入本区间汇总（分桶四舍五入允许 0.1 误差）
    assert data["summary"]["expected_inflow"] == pytest.approx(1000.0, abs=0.1)
    assert data["summary"]["expected_outflow"] == pytest.approx(533.33, abs=0.1)
    assert data["summary"]["closing_balance"] == pytest.approx(10466.67, abs=0.2)

    week = cashflow.forecast(db, 7, TODAY)
    assert len(week["buckets"]) == 7
    quarter = cashflow.forecast(db, 90, TODAY)
    assert len(quarter["buckets"]) == 6


def test_three_scenarios_are_ordered(db):
    data = cashflow.forecast(db, 30, TODAY)
    closing = {key: value["summary"]["closing_balance"] for key, value in data["scenarios"].items()}
    assert closing["conservative"] < closing["base"] < closing["optimistic"]
    assert set(closing) == {"conservative", "base", "optimistic"}
    for value in data["scenarios"].values():
        assert value["assumption"]


def test_snapshot_error_is_backfilled_only_after_period_end(db):
    closed = cashflow.record_forecast(db, 30, TODAY - timedelta(days=40))
    assert closed.kind == "cashflow"
    opened = cashflow.record_forecast(db, 30, TODAY)

    result = cashflow.evaluate_forecasts(db, TODAY)
    assert result["samples"] == 1
    assert result["accuracy"] is not None
    db.refresh(closed)
    db.refresh(opened)
    assert closed.actual == 10000.0
    assert closed.error is not None
    # 未结束的周期不能被当成错误预测
    assert opened.actual is None


def test_risks_cover_7_30_90_gaps(db):
    # 追加一笔 2 万应付，制造缺口
    from app.models import PurchaseOrder as PO

    supplier = db.query(Supplier).first()
    product = db.query(Product).first()
    big = PO(order_no="PO-BIG", supplier_id=supplier.id, status="received",
             order_date=_dt(30), total_amount=20000.0, created_by="buyer1")
    db.add(big)
    db.flush()
    db.add(PurchaseOrderItem(order_id=big.id, product_id=product.id, quantity=200,
                             unit_price=100, amount=20000))
    db.commit()

    items = cashflow.risks(db, TODAY)
    types = {item["type"] for item in items}
    assert {"cash_gap_7d", "cash_gap_30d", "cash_gap_90d"} <= types
    gap = next(item for item in items if item["type"] == "cash_gap_30d")
    assert gap["amount"] > 0
    assert gap["documents"] and gap["source"]


def test_owner_scope_hides_balance_and_other_customers(db):
    data = cashflow.forecast(db, 30, TODAY, owner="sales1")
    assert data["balance_source"] == "restricted"
    assert data["opening_balance"] == 0.0
    assert {item["partner"] for item in data["inflows"] if item["class"] == "B"} == {"客户一"}
    assert [item["partner"] for item in data["outflows"] if item["class"] == "B"] == []


def test_owner_scoped_snapshot_is_not_evaluated_with_company_balance(db):
    cashflow.record_forecast(db, 30, TODAY - timedelta(days=40), owner="sales1")
    result = cashflow.evaluate_forecasts(db, TODAY)
    assert result["samples"] == 0
    assert result["skipped_scope_limited"] == 1
