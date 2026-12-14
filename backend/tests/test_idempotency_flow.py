"""PR-G 幂等与并发验收：重复提交/重复发货/重复审批不产生重复业务记录。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select

from app.models import (
    ApprovalLog,
    OutboundItem,
    OutboundOrder,
    SalesOrder,
    SalesOrderItem,
    StockLog,
)


def _order(session, api, order_no: str = "SO-IDEM-1", status: str = "draft"):
    order = SalesOrder(
        order_no=order_no,
        customer_id=api.customer_id,
        status=status,
        order_date=datetime.now(),
        total_amount=100.0,
        created_by="sales",
    )
    order.items.append(
        SalesOrderItem(product_id=api.product_id, quantity=2, unit_price=50, amount=100)
    )
    session.add(order)
    session.commit()
    session.refresh(order)
    return order


def test_duplicate_submit_is_rejected(api):
    session = api.session()
    order = _order(session, api, "SO-IDEM-SUBMIT")
    headers = {"Authorization": f"Bearer {api.sales_token}"}

    first = api.client.post(
        f"/api/sales-orders/{order.id}/status", json={"action": "submit"}, headers=headers
    )
    assert first.status_code == 200
    second = api.client.post(
        f"/api/sales-orders/{order.id}/status", json={"action": "submit"}, headers=headers
    )
    assert second.status_code == 400

    submits = session.scalar(
        select(func.count(ApprovalLog.id))
        .where(ApprovalLog.order_type == "sales")
        .where(ApprovalLog.order_id == order.id)
        .where(ApprovalLog.action == "submit")
    )
    assert submits == 1


def test_duplicate_approve_does_not_create_second_decision(api):
    session = api.session()
    order = _order(session, api, "SO-IDEM-APPROVE")
    headers = {"Authorization": f"Bearer {api.sales_token}"}
    api.client.post(
        f"/api/sales-orders/{order.id}/status", json={"action": "submit"}, headers=headers
    )
    first = api.client.post(f"/api/sales-orders/{order.id}/status", json={"action": "approve"})
    assert first.status_code == 200
    second = api.client.post(f"/api/sales-orders/{order.id}/status", json={"action": "approve"})
    assert second.status_code == 400

    approves = session.scalar(
        select(func.count(ApprovalLog.id))
        .where(ApprovalLog.order_type == "sales")
        .where(ApprovalLog.order_id == order.id)
        .where(ApprovalLog.action == "approve")
    )
    assert approves == 1


def test_duplicate_ship_deducts_stock_once(api):
    session = api.session()
    order = _order(session, api, "SO-IDEM-SHIP", status="confirmed")
    outbound = OutboundOrder(
        outbound_no="OB-IDEM-1",
        sales_order_id=order.id,
        customer_id=api.customer_id,
        warehouse_id=api.warehouse_id,
        status="draft",
        total_amount=100.0,
        created_by="sales",
    )
    outbound.items.append(
        OutboundItem(
            order_item_id=order.items[0].id,
            product_id=api.product_id,
            quantity=2,
            unit_price=50,
            amount=100,
        )
    )
    session.add(outbound)
    session.commit()
    session.refresh(outbound)

    first = api.client.post(f"/api/outbounds/{outbound.id}/status", json={"action": "ship"})
    assert first.status_code == 200
    second = api.client.post(f"/api/outbounds/{outbound.id}/status", json={"action": "ship"})
    assert second.status_code == 400

    out_logs = session.scalar(
        select(func.count(StockLog.id))
        .where(StockLog.biz_type == "销售出库")
        .where(StockLog.ref_no == "OB-IDEM-1")
    )
    assert out_logs == 1


def test_duplicate_payment_void_is_rejected(api):
    session = api.session()
    from app.models import Payment

    payment = Payment(
        payment_no="PM-IDEM-1",
        customer_id=api.customer_id,
        amount=100.0,
        pay_date=datetime.now(),
        status="posted",
        created_by="admin",
    )
    session.add(payment)
    session.commit()
    session.refresh(payment)

    first = api.client.post(f"/api/payments/{payment.id}/void?reason=测试作废")
    assert first.status_code == 200
    second = api.client.post(f"/api/payments/{payment.id}/void?reason=重复作废")
    assert second.status_code == 400
