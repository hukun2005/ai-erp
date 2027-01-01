"""销售订单确认后的跨模块自动推进测试。

覆盖：库存充足建出库草稿、缺货生成采购草稿、成品有 BOM 建生产工单、
在途采购不重复下单、其他仓库有货生成调拨建议、重复执行不重复建单、
通知失败不回滚业务。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.models import (
    AutonomousOutbox,
    AutonomousTask,
    BillOfMaterials,
    Notification,
    OutboundOrder,
    ProductionOrder,
    PurchaseOrder,
    StorageLocation,
    PurchaseOrderItem,
    SalesOrder,
    StockBalance,
    StockReservation,
    Supplier,
    Warehouse,
)
from app.services.autonomous import engine

# 与 test_order_intake.py 相同：交期使用相对当前日期的未来日期，避免固定日期过期后
# 订单进入高风险审批分支（status=pending），使跨模块自动推进用例随日历失效。
_TODAY = datetime.now()
_ORDER_DATE = _TODAY.strftime("%Y-%m-%d")
_DELIVERY_DATE = (_TODAY + timedelta(days=7)).strftime("%Y-%m-%d")

CSV_TEMPLATE = (
    "客户名称:杭州远航机电有限公司\n"
    "客户订单号:PO-2026-%03d\n"
    f"订单日期:{_ORDER_DATE}\n"
    f"交货日期:{_DELIVERY_DATE}\n"
    "商品名称,数量,单价,金额,单位\n"
    "冲击钻,%d,150,%d,台\n"
)


def _confirm_order(api, quantity: int, seq: int = 1) -> dict:
    content = CSV_TEMPLATE % (seq, quantity, quantity * 150)
    response = api.client.post(
        "/api/order-intake/upload",
        files=[("files", ("order-%d.csv" % seq, content.encode("utf-8"), "text/csv"))],
        data={"process_now": "true"},
    )
    assert response.status_code == 200, response.text
    intake_id = response.json()["files"][0]["file"]["intake_id"]
    confirmed = api.client.post(
        "/api/order-intake/intakes/%d/confirm" % intake_id, params={"confirm": "true"}
    )
    assert confirmed.status_code == 200, confirmed.text
    return confirmed.json()


def _run_engine(db) -> None:
    engine.run_due(db, worker="test-worker", limit=20)
    engine.dispatch(db)


def test_sufficient_stock_creates_outbound_draft(api):
    _confirm_order(api, 3)
    db = api.session()
    try:
        _run_engine(db)
        outbound = db.scalar(select(OutboundOrder))
        assert outbound is not None
        assert outbound.status == "draft"
        assert outbound.total_quantity == 3
        assert db.scalar(select(func.count()).select_from(Notification)) > 0
        task = db.scalar(
            select(AutonomousTask)
            .where(AutonomousTask.task_type == "sales.order.followup")
            .order_by(AutonomousTask.id.desc())
        )
        assert task.status == "COMPLETED"
        assert task.progress == 100
        steps = {step.step_key: step.status for step in task.steps}
        assert steps.get("execute") == "COMPLETED"
    finally:
        db.close()


def test_shortage_creates_purchase_draft_and_partial_reservation(api):
    db = api.session()
    try:
        supplier = db.get(Supplier, api.supplier_id)
        supplier.supply_category = "电动工具"
        db.commit()
    finally:
        db.close()

    body = _confirm_order(api, 8)
    assert body["shortages"], body
    db = api.session()
    try:
        order = db.get(SalesOrder, body["sales_order"]["id"])
        assert order.status == "confirmed"
        reserved = db.scalar(
            select(func.sum(StockReservation.quantity))
            .where(StockReservation.order_id == order.id)
            .where(StockReservation.status == "active")
        )
        assert int(reserved or 0) == 5

        _run_engine(db)
        purchase = db.scalar(select(PurchaseOrder))
        assert purchase is not None
        assert purchase.status == "draft"
        item = db.scalar(select(PurchaseOrderItem).where(PurchaseOrderItem.order_id == purchase.id))
        assert item.quantity == 3
        assert purchase.supplier_id == api.supplier_id
    finally:
        db.close()


def test_bom_product_creates_production_order(api):
    db = api.session()
    try:
        db.add(
            BillOfMaterials(
                bom_no="BOM-1001",
                product_id=api.product_id,
                name="冲击钻标准 BOM",
                version="V1.0",
                base_qty=1,
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()

    _confirm_order(api, 8)
    db = api.session()
    try:
        _run_engine(db)
        production = db.scalar(select(ProductionOrder))
        assert production is not None
        assert production.quantity == 3
        assert production.source_type == "sales"
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 0
    finally:
        db.close()


def test_incoming_purchase_prevents_duplicate_purchase(api):
    db = api.session()
    try:
        db.add(
            PurchaseOrder(
                order_no="PO-EXIST-001",
                supplier_id=api.supplier_id,
                status="ordered",
                total_amount=450,
                items=[PurchaseOrderItem(product_id=api.product_id, quantity=10, unit_price=100, amount=1000)],
            )
        )
        db.commit()
    finally:
        db.close()

    _confirm_order(api, 8)
    db = api.session()
    try:
        _run_engine(db)
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 1
        task = db.scalar(
            select(AutonomousTask)
            .where(AutonomousTask.task_type == "sales.order.followup")
            .order_by(AutonomousTask.id.desc())
        )
        actions = (engine._loads(task.result_json, {}) or {}).get("actions") or []
        assert actions and actions[0]["action"] == "incoming"
    finally:
        db.close()


def test_other_warehouse_stock_creates_transfer_suggestion(api):
    db = api.session()
    try:
        second = Warehouse(code="WH2", name="二仓", is_default=False, is_active=True)
        db.add(second)
        db.flush()
        second_location = StorageLocation(
            warehouse_id=second.id, code="B-01", name="B 区", is_active=True
        )
        db.add(second_location)
        db.flush()
        db.add(
            StockBalance(
                product_id=api.product_id,
                warehouse_id=second.id,
                location_id=second_location.id,
                quantity=20,
            )
        )
        db.commit()
    finally:
        db.close()

    _confirm_order(api, 8)
    db = api.session()
    try:
        _run_engine(db)
        transfer = db.scalar(
            select(AutonomousTask)
            .where(AutonomousTask.task_type == "stock.transfer.suggest")
            .order_by(AutonomousTask.id.desc())
        )
        assert transfer is not None
        assert transfer.status == "WAITING_CONFIRMATION"
        assert transfer.requires_confirmation is True
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 0
    finally:
        db.close()


def test_repeat_followup_does_not_duplicate_documents(api):
    body = _confirm_order(api, 3)
    db = api.session()
    try:
        _run_engine(db)
        assert db.scalar(select(func.count()).select_from(OutboundOrder)) == 1

        # 模拟人工重放：新建一条同业务的任务（不同幂等键），动作必须幂等
        engine.create_task(
            db,
            task_type="sales.order.followup",
            title="重放推进",
            payload={"sales_order_id": body["sales_order"]["id"]},
            biz_type="sales_order",
            biz_id=body["sales_order"]["id"],
            idempotency_key="manual-replay:%d" % body["sales_order"]["id"],
            actor="admin",
            level="L3",
        )
        db.commit()
        _run_engine(db)
        assert db.scalar(select(func.count()).select_from(OutboundOrder)) == 1
    finally:
        db.close()


def test_notification_failure_does_not_rollback_business(api, monkeypatch):
    from app.services.autonomous import notifications

    def boom(db, title, lines):
        raise RuntimeError("飞书不可用")

    monkeypatch.setattr(notifications, "_send_feishu", boom)
    body = _confirm_order(api, 3)

    db = api.session()
    try:
        _run_engine(db)
        order = db.get(SalesOrder, body["sales_order"]["id"])
        assert order.status == "confirmed"
        assert db.scalar(select(func.count()).select_from(OutboundOrder)) == 1
        outbox = db.scalar(
            select(AutonomousOutbox).where(AutonomousOutbox.topic == "sales.order.followup.done")
        )
        assert outbox is not None
        assert outbox.status == "pending"
        assert outbox.attempts == 1
        assert "飞书" in outbox.last_error
    finally:
        db.close()
