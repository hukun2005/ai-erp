"""数据权限矩阵测试：多角色、多负责人、跨范围数据。

覆盖三类验证：
1. API 返回内容——普通用户只看到自己负责的数据；
2. 底层服务——客户/供应商/需求预测/现金流/决策记录的聚合口径；
3. AI 工具——工具层越权拒绝、审计留痕与数据范围透传。

仓库当前没有部门（Department）模型，本用例用两组不同负责人模拟两个业务团队，
所有数据都是真实写入临时 SQLite 库的业务单据，不使用 Mock。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import audit
from app.database import Base, get_db
from app.main import app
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
    User,
)
from app.permissions import data_scope
from app.scoping import scope_owner
from app.security import create_access_token
from app.services import cashflow, customer_intel, decisions, demand_forecast, supplier_intel


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'perm.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(audit, "SessionLocal", SessionLocal)

    db = SessionLocal()
    users = {
        name: User(username=name, hashed_password="x", full_name=name, role=role, is_active=True)
        for name, role in (
            ("admin", "admin"),
            ("finance", "finance"),
            ("sales_a", "sales"),
            ("sales_b", "sales"),
            ("purchaser_a", "purchaser"),
            ("purchaser_b", "purchaser"),
        )
    }
    db.add_all(users.values())
    db.flush()

    # 两位销售各自负责一个客户（模拟两个团队/两个负责人）
    cust_a = Customer(name="客户A-华东", owner="sales_a", level="A")
    cust_b = Customer(name="客户B-华北", owner="sales_b", level="A")
    # 两个采购各自负责一个供应商
    sup_a = Supplier(name="供应商A")
    sup_b = Supplier(name="供应商B")
    # 两个商品：共享商品由两边都卖，独占商品只被 sales_b 卖过
    prod_shared = Product(
        sku="P-SHARED", name="共享商品", unit="件", cost_price=10, sale_price=20,
        stock_qty=0, safety_stock=5,
    )
    prod_b_only = Product(
        sku="P-BONLY", name="独占商品", unit="件", cost_price=10, sale_price=20,
        stock_qty=0, safety_stock=5,
    )
    db.add_all([cust_a, cust_b, sup_a, sup_b, prod_shared, prod_b_only])
    db.flush()

    now = datetime.now()
    recent = now - timedelta(days=3)
    # 销售订单：A 客户 1000 元，B 客户 5000 元
    so_a = SalesOrder(
        order_no="SO-A-001", customer_id=cust_a.id, status="confirmed", order_date=recent,
        total_amount=1000.0, created_by="sales_a",
    )
    so_b = SalesOrder(
        order_no="SO-B-001", customer_id=cust_b.id, status="confirmed", order_date=recent,
        total_amount=5000.0, created_by="sales_b",
    )
    # B 销售有一张停滞 40 天的待处理订单（异常检测不得泄露给 sales_a）
    so_b_stale = SalesOrder(
        order_no="SO-B-STALE", customer_id=cust_b.id, status="pending",
        order_date=now - timedelta(days=40), total_amount=777.0, created_by="sales_b",
    )
    db.add_all([so_a, so_b, so_b_stale])
    db.flush()
    db.add_all(
        [
            SalesOrderItem(order_id=so_a.id, product_id=prod_shared.id, quantity=10,
                           unit_price=100, amount=1000),
            SalesOrderItem(order_id=so_b.id, product_id=prod_shared.id, quantity=100,
                           unit_price=50, amount=5000),
            SalesOrderItem(order_id=so_b.id, product_id=prod_b_only.id, quantity=50,
                           unit_price=50, amount=2500),
        ]
    )
    # A 客户已回款 300
    pay = Payment(payment_no="PAY-A-001", customer_id=cust_a.id, amount=300.0,
                  pay_date=recent, status="posted", created_by="sales_a")
    db.add(pay)
    db.flush()
    db.add(PaymentAllocation(payment_id=pay.id, order_id=so_a.id, amount=300.0))

    # 采购订单：A 供应商 1000 元，B 供应商 9000 元
    po_a = PurchaseOrder(order_no="PO-A-001", supplier_id=sup_a.id, status="received",
                         order_date=recent, total_amount=1000.0, created_by="purchaser_a")
    po_b = PurchaseOrder(order_no="PO-B-001", supplier_id=sup_b.id, status="received",
                         order_date=recent, total_amount=9000.0, created_by="purchaser_b")
    db.add_all([po_a, po_b])
    db.flush()
    db.add_all(
        [
            PurchaseOrderItem(order_id=po_a.id, product_id=prod_shared.id, quantity=10,
                              unit_price=100, amount=1000),
            PurchaseOrderItem(order_id=po_b.id, product_id=prod_shared.id, quantity=100000000,
                              unit_price=0.00001, amount=9000),
        ]
    )
    sp = SupplierPayment(payment_no="SP-B-001", supplier_id=sup_b.id, amount=9000.0,
                         pay_date=recent, status="posted", created_by="purchaser_b")
    db.add(sp)
    db.flush()
    db.add(SupplierPaymentAllocation(payment_id=sp.id, order_id=po_b.id, amount=9000.0))
    db.commit()

    tokens = {
        name: create_access_token(user.id, user.username)
        for name, user in users.items()
    }
    client = TestClient(app)
    ctx = {
        "db_factory": SessionLocal,
        "client": client,
        "tokens": tokens,
        "customer_a": cust_a.id,
        "customer_b": cust_b.id,
        "supplier_a": sup_a.id,
        "supplier_b": sup_b.id,
        "product_shared": prod_shared.id,
        "product_b_only": prod_b_only.id,
    }
    yield ctx
    app.dependency_overrides.pop(get_db, None)


def _get(env, name, path):
    response = env["client"].get(path, headers={"Authorization": f"Bearer {env['tokens'][name]}"})
    return response


def _post(env, name, path, payload):
    return env["client"].post(
        path, json=payload, headers={"Authorization": f"Bearer {env['tokens'][name]}"}
    )


def test_unknown_role_fails_closed():
    """未声明角色必须按「仅本人」处理，不能默认放开全部数据。"""
    assert data_scope("sales_lead") == "own"
    user = type("U", (), {"username": "u1", "role": "sales_lead"})()
    assert scope_owner(user) == "u1"


def test_customer_segments_are_scoped(env):
    data = _get(env, "sales_a", "/api/decision/customers/segments").json()
    names = [item["name"] for group in data["groups"] for item in group["customers"]]
    assert names == ["客户A-华东"]
    item = next(c for group in data["groups"] for c in group["customers"])
    # 只统计本人客户：不能出现客户B的 5000 元
    assert item["amount"] == 1000.0
    assert item["paid"] == 300.0


def test_customer_profile_of_other_owner_is_forbidden(env):
    denied = _get(env, "sales_a", f"/api/decision/customers/{env['customer_b']}/profile")
    assert denied.status_code == 403
    allowed = _get(env, "sales_a", f"/api/decision/customers/{env['customer_a']}/profile")
    assert allowed.status_code == 200
    assert allowed.json()["trade"]["total_amount"] == 1000.0


def test_opportunities_do_not_leak_company_sales(env):
    items = _get(env, "sales_a", "/api/decision/customers/opportunities").json()["items"]
    assert all(item["customer"] == "客户A-华东" for item in items)
    for item in items:
        for offer in item["offers"]:
            assert "全公司" not in offer["basis"]


def test_supplier_scores_are_scoped(env):
    items = _get(env, "purchaser_a", "/api/decision/suppliers/scores").json()["items"]
    assert [item["supplier"] for item in items] == ["供应商A"]
    assert items[0]["purchase_amount"] == 1000.0


def test_price_trends_only_show_own_purchase_orders(env):
    data = _get(
        env, "purchaser_a", f"/api/decision/suppliers/price-trends?product_id={env['product_shared']}"
    ).json()
    assert [item["supplier"] for item in data["suppliers"]] == ["供应商A"]


def test_demand_forecast_is_scoped(env):
    db = env["db_factory"]()
    try:
        own = demand_forecast.forecast_product(db, env["product_b_only"], 30, owner="sales_a")
        assert own["predicted_quantity"] == 0
        assert own["status"] == "insufficient"
        company = demand_forecast.forecast_product(db, env["product_b_only"], 30)
        assert company["predicted_quantity"] > 0
    finally:
        db.close()


def test_demand_snapshot_evaluation_is_scoped(env):
    created = _post(
        env, "sales_a",
        f"/api/decision/demand/snapshot?product_id={env['product_shared']}&horizon=30", {},
    )
    assert created.status_code == 200
    evaluation = _get(env, "sales_a", "/api/decision/demand/evaluation").json()
    # 自己的快照尚未到期，不能把未结束周期算作误差
    assert evaluation["samples"] == 0


def test_cashflow_hides_company_balance_for_own_scope(env):
    db = env["db_factory"]()
    try:
        scoped = cashflow.forecast(db, 30, owner="sales_a")
        assert scoped["balance_source"] == "restricted"
        assert scoped["opening_balance"] == 0.0
        b_in = [item for item in scoped["inflows"] if item["class"] == "B"]
        assert [item["partner"] for item in b_in] == ["客户A-华东"]
        assert [item for item in scoped["outflows"] if item["class"] == "B"] == []
        company = cashflow.forecast(db, 30)
        company_partners = {item["partner"] for item in company["inflows"] if item["class"] == "B"}
        assert company_partners == {"客户A-华东", "客户B-华北"}
        scoped_risks = cashflow.risks(db, owner="sales_a")
        assert all("客户B" not in str(item) for item in scoped_risks)
    finally:
        db.close()


def test_cashflow_requires_finance_permission(env):
    assert _get(env, "sales_a", "/api/decision/cashflow?days=30").status_code == 403
    assert _get(env, "finance", "/api/decision/cashflow?days=30").status_code == 200


def test_anomalies_do_not_leak_other_orders(env):
    own = _get(env, "sales_a", "/api/decision/anomalies?days=30").json()["items"]
    assert all(item.get("object") != "SO-B-STALE" for item in own)
    admin = _get(env, "admin", "/api/decision/anomalies?days=30").json()["items"]
    assert any(item.get("object") == "SO-B-STALE" for item in admin)


def test_decision_records_are_scoped(env):
    created = _post(
        env, "sales_b",
        "/api/decision/decisions",
        {"title": "B 的客户回访", "category": "customer", "summary": "内部信息"},
    ).json()
    listed = _get(env, "sales_a", "/api/decision/decisions").json()["items"]
    assert all(item["id"] != created["id"] for item in listed)
    patched = env["client"].patch(
        f"/api/decision/decisions/{created['id']}",
        json={"status": "accepted"},
        headers={"Authorization": f"Bearer {env['tokens']['sales_a']}"},
    )
    assert patched.status_code == 403
    assert _get(env, "sales_b", "/api/decision/decisions").json()["items"][0]["id"] == created["id"]


def test_ai_tools_respect_data_scope(env):
    result = _post(env, "sales_a", "/api/ai/tools/run", {"name": "search_customers", "arguments": {}}).json()
    assert result["ok"] is True
    assert [row["name"] for row in result["data"]["rows"]] == ["客户A-华东"]


def test_ai_tool_denies_and_audits_cross_permission(env):
    result = _post(env, "sales_a", "/api/ai/tools/run", {"name": "search_purchase_orders", "arguments": {}}).json()
    assert result["ok"] is False
    assert result["error"] == "forbidden"
    db = env["db_factory"]()
    try:
        logs = [
            item for item in db.execute(
                __import__("sqlalchemy").text(
                    "SELECT action, result FROM audit_logs WHERE username='sales_a'"
                )
            ).all()
        ]
        assert any(action == "AI 工具越权" and result_ == "denied" for action, result_ in logs)
    finally:
        db.close()


def test_ai_replenishment_uses_own_sales(env):
    result = _post(
        env, "purchaser_a", "/api/ai/tools/run",
        {"name": "get_replenishment_plan", "arguments": {"lead_time": 15}},
    ).json()
    assert result["ok"] is True
    rows = {row["sku"]: row for row in result["data"]["rows"]}
    # 独占商品只有 sales_b 卖过，采购员 A 的补货测算里日均销量必须为 0
    assert rows["P-BONLY"]["avg_daily_sales"] == 0.0


def test_service_level_supplier_scope(env):
    db = env["db_factory"]()
    try:
        scoped = supplier_intel.score_suppliers(db, owner="purchaser_a")
        assert [item["supplier"] for item in scoped] == ["供应商A"]
        all_items = supplier_intel.score_suppliers(db)
        assert {item["supplier"] for item in all_items} == {"供应商A", "供应商B"}
    finally:
        db.close()


def test_service_level_customer_scope(env):
    db = env["db_factory"]()
    try:
        data = customer_intel.segments(db, owner="sales_a")
        customers = [c for group in data["groups"] for c in group["customers"]]
        assert [c["name"] for c in customers] == ["客户A-华东"]
        assert customers[0]["top_product"] == "共享商品"
    finally:
        db.close()


def test_decision_effectiveness_is_scoped(env):
    db = env["db_factory"]()
    try:
        decisions.create(db, {"title": "A 的建议"}, "sales_a")
        decisions.create(db, {"title": "B 的建议"}, "sales_b")
        assert decisions.effectiveness(db)["total"] == 2
        assert decisions.effectiveness(db, owner="sales_a")["total"] == 1
    finally:
        db.close()
