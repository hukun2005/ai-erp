"""PR-15 金额精度：金额列登记、写入按分舍入、历史尾差体检与规整。"""
from __future__ import annotations

from sqlalchemy import text

from app.models import Product, SalesOrder
from app.services.money_guard import is_money_name, money_columns, quantize_money


def test_money_columns_registry_covers_amounts_not_rates():
    """金额列由模型元数据推导：包含金额语义列，排除税率/数量等非金额列。"""
    pairs = set(money_columns())
    assert len(pairs) >= 100, f"金额列数量异常：{len(pairs)}"
    assert ("sales_orders", "total_amount") in pairs
    assert ("purchase_orders", "total_amount") in pairs
    assert ("sales_order_items", "unit_price") in pairs
    assert ("products", "cost_price") in pairs
    assert ("products", "avg_cost") in pairs
    # 税率、数量、比率不是金额，不能被舍入
    assert ("sales_orders", "tax_rate") not in pairs
    assert ("products", "stock_qty") not in pairs
    # AI 计费按 token 单价折算，单次成本常小于 1 分，不做分位舍入
    assert ("ai_usage_records", "cost") not in pairs
    assert ("ai_model_configs", "input_price_per_1k") not in pairs
    assert not is_money_name("loss_rate")
    assert not is_money_name("quantity")
    assert is_money_name("total_amount")


def test_quantize_money_rounds_half_up():
    assert quantize_money(12.3456) == 12.35
    assert quantize_money(0.005) == 0.01
    assert quantize_money(-0.005) == -0.01
    assert quantize_money(None) is None


def test_orm_write_rounds_money_to_cent(api):
    """任何 ORM 写入都会把金额列按分舍入，避免尾差进入数据库。"""
    db = api.session()
    try:
        product = Product(
            sku="SKU-PR15",
            name="精度测试件",
            category="五金",
            unit="个",
            cost_price=12.3456,
            sale_price=0.005,
            stock_qty=0,
            safety_stock=0,
        )
        db.add(product)
        db.commit()
        assert product.cost_price == 12.35
        assert product.sale_price == 0.01

        order = SalesOrder(
            order_no="SO-PR15",
            customer_id=api.customer_id,
            order_date=product.created_at,
            status="draft",
            total_amount=1005.005,
            created_by="admin",
        )
        db.add(order)
        db.commit()
        assert order.total_amount == 1005.01
    finally:
        db.close()


def test_audit_detects_and_normalizes_legacy_drift(api):
    """历史超分位值（绕过 ORM 写入）可被体检发现，并在确认后按分规整。"""
    db = api.session()
    try:
        db.execute(text("UPDATE products SET cost_price = 15.678 WHERE id = :pid"), {"pid": api.product_id})
        db.commit()
    finally:
        db.close()

    resp = api.client.get("/api/finance/precision/audit", params={"only_issues": True})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["normalized"] is False
    columns = {(item["table"], item["column"]) for item in body["items"]}
    assert ("products", "cost_price") in columns
    assert body["drift_rows"] >= 1

    # 默认 dry-run：只报告，不改数据
    dry = api.client.post("/api/finance/precision/normalize", json={})
    assert dry.status_code == 200, dry.text
    assert dry.json()["dry_run"] is True
    db = api.session()
    try:
        assert db.get(Product, api.product_id).cost_price == 15.678
    finally:
        db.close()

    # 显式确认后才规整到分
    done = api.client.post("/api/finance/precision/normalize", json={"confirm": True})
    assert done.status_code == 200, done.text
    assert done.json()["dry_run"] is False
    assert done.json()["rows"] >= 1
    db = api.session()
    try:
        assert db.get(Product, api.product_id).cost_price == 15.68
    finally:
        db.close()

    again = api.client.get("/api/finance/precision/audit", params={"only_issues": True})
    assert again.status_code == 200
    assert again.json()["normalized"] is True


def test_audit_requires_finance_permission(api):
    resp = api.client.get(
        "/api/finance/precision/audit",
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert resp.status_code == 403

    write = api.client.post(
        "/api/finance/precision/normalize",
        json={"confirm": True},
        headers={"Authorization": f"Bearer {api.sales_token}"},
    )
    assert write.status_code == 403
