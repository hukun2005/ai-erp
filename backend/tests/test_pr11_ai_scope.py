"""PR-11：AI 查询按数据范围过滤 + 越权留痕 + 建议转业务草稿。"""
from __future__ import annotations

from datetime import datetime

from app.models import (
    AiActionLog,
    BillOfMaterials,
    DataScopeRule,
    Product,
    ProductionOrder,
    SalesOrder,
    StockBalance,
    StorageLocation,
    Warehouse,
)


def _run_tool(ctx, token, name, arguments=None):
    return ctx.client.post(
        "/api/ai/tools/run",
        json={"name": name, "arguments": arguments or {}},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_sales_ai_query_only_sees_own_orders(api):
    """own 范围：AI 检索订单只能看到本人负责的单据。"""
    db = api.session()
    try:
        db.add_all(
            [
                SalesOrder(
                    order_no="SO-AI-OWN",
                    customer_id=api.customer_id,
                    order_date=datetime.now(),
                    status="confirmed",
                    total_amount=100.0,
                    created_by="sales",
                ),
                SalesOrder(
                    order_no="SO-AI-OTHER",
                    customer_id=api.customer_id,
                    order_date=datetime.now(),
                    status="confirmed",
                    total_amount=200.0,
                    created_by="admin",
                ),
            ]
        )
        db.commit()
    finally:
        db.close()

    resp = _run_tool(api, api.sales_token, "search_orders", {"limit": 50})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    order_nos = {row["order_no"] for row in body["data"]["rows"]}
    assert "SO-AI-OWN" in order_nos
    assert "SO-AI-OTHER" not in order_nos, "AI 查询绕过了 own 数据范围"


def test_stock_query_respects_warehouse_scope(api):
    """库存范围：配置指定仓库后，AI 只能按授权仓库余额汇总。"""
    db = api.session()
    try:
        warehouse = Warehouse(code="W2", name="二仓", is_default=False, is_active=True)
        db.add(warehouse)
        db.flush()
        location = StorageLocation(warehouse_id=warehouse.id, code="B-01", name="B 区", is_active=True)
        product = Product(
            sku="SKU-SCOPE",
            name="范围内商品",
            category="电动工具",
            unit="台",
            cost_price=10.0,
            sale_price=20.0,
            stock_qty=3,
            safety_stock=0,
        )
        db.add_all([location, product])
        db.flush()
        db.add(
            StockBalance(
                product_id=product.id,
                warehouse_id=warehouse.id,
                location_id=location.id,
                quantity=3,
            )
        )
        db.add(
            DataScopeRule(
                subject_type="role",
                subject="sales",
                resource="inventory",
                scope_type="warehouse",
                warehouse_ids=str(warehouse.id),
            )
        )
        db.commit()
        scoped_sku, scoped_qty = product.sku, 3
    finally:
        db.close()

    resp = _run_tool(api, api.sales_token, "get_stock", {"limit": 50})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["data"]["warehouse_scoped"] is True
    rows = {row["sku"]: row for row in body["data"]["rows"]}
    assert scoped_sku in rows and rows[scoped_sku]["stock_qty"] == scoped_qty
    assert "SKU-1001" not in rows, "未授权仓库的商品不应出现在 AI 库存结果中"


def test_denied_tool_writes_ai_audit(api):
    """越权查询被拒绝，并写入 ai_action_logs（status=denied）。"""
    resp = _run_tool(api, api.sales_token, "get_payables", {})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error"] == "forbidden"

    db = api.session()
    try:
        log = (
            db.query(AiActionLog)
            .filter(AiActionLog.username == "sales", AiActionLog.status == "denied")
            .order_by(AiActionLog.id.desc())
            .first()
        )
        assert log is not None
        assert log.tool_name == "get_payables"
        assert "缺少权限" in (log.result or "")
    finally:
        db.close()


def test_replenishment_can_create_production_drafts(api):
    """AI 生产建议接入业务：缺货成品 + 启用 BOM → 生成生产订单草稿。"""
    db = api.session()
    try:
        product = Product(
            sku="FG-AI-01",
            name="AI 成品",
            category="电动工具",
            unit="台",
            product_type="finished_good",
            cost_price=50.0,
            sale_price=120.0,
            stock_qty=0,
            safety_stock=10,
        )
        db.add(product)
        db.flush()
        db.add(
            BillOfMaterials(
                bom_no="BOM-AI-01",
                product_id=product.id,
                name="AI 成品标准 BOM",
                base_qty=1,
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()

    resp = api.client.post(
        "/api/ai/replenishment/create-production",
        json={"idempotency_key": "pr11-production-1"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] >= 1
    created_skus = {item["product"] for item in body["created"]}
    assert "AI 成品" in created_skus
    assert body["skipped"] is not None
    assert body["audit_log_id"]

    db = api.session()
    try:
        order = (
            db.query(ProductionOrder)
            .filter(ProductionOrder.order_no == body["created"][0]["order_no"])
            .first()
        )
        assert order is not None
        assert order.status == "draft", "AI 只能生成草稿，不能直接下达"
        assert order.bom_id is not None
        log = db.query(AiActionLog).filter(AiActionLog.id == body["audit_log_id"]).first()
        assert log is not None and log.action_level == "L2"
    finally:
        db.close()

    # 幂等键重复提交不会重复建单
    again = api.client.post(
        "/api/ai/replenishment/create-production",
        json={"idempotency_key": "pr11-production-1"},
    )
    assert again.status_code == 409
