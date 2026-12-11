"""AI 经营决策中心测试：指标口径、健康评分、异常、报告、现金流、客户与需求预测。"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models import Customer, Product, PurchaseOrder, PurchaseOrderItem, SalesOrder, SalesOrderItem


def _seed_sales(api, days_ago: int, quantity: int, price: float, status: str = "completed") -> int:
    db = api.session()
    try:
        order = SalesOrder(
            order_no=f"SO-DC-{days_ago}-{quantity}-{price}",
            customer_id=api.customer_id,
            status=status,
            order_date=datetime.now() - timedelta(days=days_ago),
            total_amount=quantity * price,
            created_by="admin",
        )
        db.add(order)
        db.flush()
        db.add(
            SalesOrderItem(
                order_id=order.id,
                product_id=api.product_id,
                quantity=quantity,
                unit_price=price,
                amount=quantity * price,
            )
        )
        db.commit()
        return order.id
    finally:
        db.close()


def _seed_purchase(api, days_ago: int, quantity: int, price: float) -> int:
    db = api.session()
    try:
        order = PurchaseOrder(
            order_no=f"PO-DC-{days_ago}-{quantity}-{price}",
            supplier_id=api.supplier_id,
            status="received",
            order_date=datetime.now() - timedelta(days=days_ago),
            total_amount=quantity * price,
            created_by="admin",
        )
        db.add(order)
        db.flush()
        db.add(
            PurchaseOrderItem(
                order_id=order.id,
                product_id=api.material_id,
                quantity=quantity,
                unit_price=price,
                amount=quantity * price,
            )
        )
        db.commit()
        return order.id
    finally:
        db.close()


def test_overview_requires_finance_permission(api):
    denied = api.client.get(
        "/api/decision/overview",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert denied.status_code == 403
    assert "finance:view" in denied.json()["detail"]

    ok = api.client.get("/api/decision/overview", params={"range": "30d"})
    assert ok.status_code == 200
    data = ok.json()
    assert data["range_label"] == "最近 30 天"
    assert "sales" in data["metrics"]
    assert data["health"]["dimensions"]


def test_health_score_is_explainable(api):
    _seed_sales(api, 1, 4, 150.0)
    _seed_sales(api, 10, 2, 150.0)
    data = api.client.get("/api/decision/health").json()
    keys = {item["key"] for item in data["dimensions"]}
    assert {"sales", "profit", "inventory", "customer", "risk"} <= keys
    sales = next(item for item in data["dimensions"] if item["key"] == "sales")
    assert sales["status"] == "ok"
    assert sales["formula"]
    assert sales["evidence"]["revenue"] == 900.0
    assert data["overall"] is not None
    assert data["grade"] in ("优秀", "良好", "一般", "需关注", "高风险")


def test_health_without_data_marks_insufficient(api):
    data = api.client.get("/api/decision/health").json()
    sales = next(item for item in data["dimensions"] if item["key"] == "sales")
    assert sales["status"] == "insufficient"
    assert sales["score"] is None
    assert "没有有效销售数据" in "".join(sales["deductions"])


def test_detect_anomalies_includes_stale_order_and_stockout(api):
    stale = _seed_sales(api, 45, 1, 100.0, status="pending")
    db = api.session()
    try:
        db.get(Product, api.product_id).stock_qty = 0
        db.commit()
    finally:
        db.close()

    data = api.client.get("/api/decision/anomalies").json()
    types = {item["type"] for item in data["items"]}
    assert "order_stale" in types
    assert "stockout" in types
    stale_anomaly = next(item for item in data["items"] if item["type"] == "order_stale")
    assert stale_anomaly["object_id"] == stale
    assert stale_anomaly["evidence"]
    assert data["summary"]["total"] == len(data["items"])


def test_daily_report_has_sources_and_confidence(api):
    _seed_sales(api, 0, 2, 150.0)
    data = api.client.get("/api/decision/report/daily").json()
    assert data["report_date"]
    assert data["data_sources"]
    assert 0 <= data["confidence"] <= 1
    assert any(section["key"] == "sales" for section in data["sections"])
    assert data["metrics"]["sales"]["revenue"] == 300.0


def test_cashflow_forecast_splits_confirmed_and_estimated(api):
    _seed_sales(api, 5, 2, 150.0)
    data = api.client.get("/api/decision/cashflow", params={"days": 30}).json()
    assert data["horizon_days"] == 30
    assert data["buckets"]
    assert data["summary"]["expected_inflow"] >= 300.0
    assert "confirmed" in data["certainty_note"]
    assert data["assumptions"]["collection_cycle_days"] > 0


def test_cashflow_rejects_unsupported_horizon(api):
    response = api.client.get("/api/decision/cashflow", params={"days": 45})
    assert response.status_code == 400


def test_supplier_score_and_purchase_suggestion(api):
    _seed_purchase(api, 3, 10, 100.0)
    _seed_purchase(api, 25, 10, 120.0)
    scores = api.client.get("/api/decision/suppliers/scores").json()["items"]
    assert scores
    supplier = scores[0]
    assert supplier["supplier_id"] == api.supplier_id
    assert {dim["key"] for dim in supplier["dimensions"]} >= {"quality", "delivery", "price", "cooperation"}

    trends = api.client.get(
        "/api/decision/suppliers/price-trends", params={"product_id": api.material_id}
    ).json()
    assert trends["product_id"] == api.material_id
    assert trends["suppliers"][0]["latest_price"] == 100.0


def test_customer_segments_and_profile(api):
    _seed_sales(api, 1, 5, 150.0)
    _seed_sales(api, 45, 1, 100.0)
    data = api.client.get("/api/decision/customers/segments").json()
    assert data["total"] >= 1
    groups = {group["key"]: group for group in data["groups"]}
    assert groups["potential"]["count"] >= 1

    profile = api.client.get(f"/api/decision/customers/{api.customer_id}/profile").json()
    assert profile["trade"]["orders"] == 2
    assert profile["trade"]["total_amount"] == 850.0
    assert profile["segment"] in ("potential", "normal")


def test_sales_scope_cannot_read_other_customer_profile(api):
    response = api.client.get(
        f"/api/decision/customers/{api.customer_id}/profile",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    # 测试客户没有分配给销售员，own 数据范围下必须拒绝
    assert response.status_code == 403


def test_demand_forecast_and_snapshot_evaluation(api):
    for offset in range(1, 15):
        _seed_sales(api, offset, 2, 150.0)
    data = api.client.get(
        "/api/decision/demand", params={"horizon": 30, "product_id": api.product_id}
    ).json()
    assert data["status"] == "ok"
    assert data["predicted_quantity"] > 0
    assert len(data["daily"]) == 30
    assert data["inputs"]["data_days"] >= 7

    created = api.client.post(
        "/api/decision/demand/snapshot",
        params={"product_id": api.product_id, "horizon": 7},
    )
    assert created.status_code == 200
    evaluation = api.client.get("/api/decision/demand/evaluation").json()
    assert "accuracy" in evaluation
