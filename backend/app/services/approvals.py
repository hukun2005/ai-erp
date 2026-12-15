"""订单审批流：草稿 → 待审批 → 已通过 / 驳回。

审批动作逐条写入 ApprovalLog，订单本身只更新 status，
这样既能展示完整审批轨迹，也不必改动既有订单表结构。
"""
from __future__ import annotations
from typing import List, Tuple

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import (
    ApprovalLog,
    OutboundItem,
    OutboundOrder,
    Payment,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseRequisition,
    PurchaseRequisitionItem,
    PurchaseReturn,
    PurchaseReturnItem,
    SalesOrder,
    SalesOrderItem,
    SalesReturn,
    SalesReturnItem,
    StocktakeItem,
    StocktakeOrder,
    SupplierPayment,
    TransferItem,
    TransferOrder,
)

ACTION_LABELS = {"submit": "提交审批", "approve": "审批通过", "reject": "审批驳回"}


def log_action(
    db: Session,
    order_type: str,
    order_id: int,
    action: str,
    user,
    comment: str = "",
    level: int = 0,
    principal: str = "",
) -> ApprovalLog:
    entry = ApprovalLog(
        order_type=order_type,
        order_id=order_id,
        action=action,
        level=int(level or 0),
        operator=user.username,
        principal=(principal or user.username),
        role=user.role,
        comment=(comment or "")[:300],
        created_at=datetime.now(),
    )
    db.add(entry)

    # 审批版本快照：提交时冻结流程与业务数据，审批/驳回时关闭对应版本
    from . import approval_snapshot

    doc_model = approval_snapshot.DOC_MODELS.get(order_type)
    order = db.get(doc_model, order_id) if doc_model is not None else None
    if action == "submit":
        approval_snapshot.capture(db, order_type, order, user)
    else:
        approval_snapshot.snapshot_for_action(
            db, order_type, order_id, action, getattr(order, "status", "") if order else ""
        )

    # 提交审批：给持有该单据审批权限的人（含 admin）发一条站内消息，和飞书并存
    if action == "submit":
        from . import approval_flow, inbox

        permission = approval_flow.DEFAULT_PERMISSIONS.get(order_type, "")
        if permission:
            label = approval_flow.DOC_LABELS.get(order_type, order_type)
            inbox.push(
                db,
                inbox.users_by_permission(db, permission),
                category="approval",
                title=f"待审批：{label}",
                body=f"{label}（ID {order_id}）已提交审批，请尽快处理。",
                ref_type=order_type,
                ref_id=order_id,
            )

    return entry


def order_logs(db: Session, order_type: str, order_id: int) -> List[ApprovalLog]:
    return list(
        db.scalars(
            select(ApprovalLog)
            .where(ApprovalLog.order_type == order_type)
            .where(ApprovalLog.order_id == order_id)
            .order_by(ApprovalLog.id)
        ).all()
    )


def _items_summary(items) -> str:
    summary = "、".join(
        f"{item.product.name if getattr(item, 'product', None) else item.product_id}×{item.quantity}"
        for item in items[:3]
    )
    if len(items) > 3:
        summary += f" 等 {len(items)} 项"
    return summary


def _entry(order_type, order, order_no, partner_name, amount, when, summary) -> dict:
    return {
        "order_type": order_type,
        "order_id": order.id,
        "order_no": order_no,
        "partner_name": partner_name,
        "total_amount": round(float(amount or 0), 2),
        "created_by": getattr(order, "created_by", ""),
        "order_date": when,
        "item_summary": summary,
        "status": order.status,
        # 多级审批进度：老单据这两个字段为 0，前端按单级展示
        "approval_required": int(getattr(order, "approval_required", 0) or 0),
        "approval_approved": int(getattr(order, "approval_approved", 0) or 0),
        "current_level": int(getattr(order, "approval_approved", 0) or 0) + 1,
    }


def pending_orders(db: Session) -> List[dict]:
    """待审批列表：订单、出库、退货、收付款、采购申请与盘点差异，按提交时间倒序。"""
    items: List[dict] = []

    # 1) 订单：销售 / 采购（预加载往来单位与明细，避免逐行懒加载 N+1）
    for order in db.scalars(
        select(SalesOrder)
        .options(
            selectinload(SalesOrder.customer),
            selectinload(SalesOrder.items).selectinload(SalesOrderItem.product),
        )
        .where(SalesOrder.status == "pending")
        .order_by(SalesOrder.id.desc())
    ).all():
        items.append(
            _entry(
                "sales", order, order.order_no,
                order.customer.name if order.customer else "",
                order.total_amount, order.order_date, _items_summary(order.items),
            )
        )
    for order in db.scalars(
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.items).selectinload(PurchaseOrderItem.product),
        )
        .where(PurchaseOrder.status == "pending")
        .order_by(PurchaseOrder.id.desc())
    ).all():
        items.append(
            _entry(
                "purchase", order, order.order_no,
                order.supplier.name if order.supplier else "",
                order.total_amount, order.order_date, _items_summary(order.items),
            )
        )

    # 2) 销售出库（待审批时才出库）
    for outbound in db.scalars(
        select(OutboundOrder).where(OutboundOrder.status == "pending").order_by(OutboundOrder.id.desc())
    ).all():
        items.append(
            _entry(
                "outbound", outbound, outbound.outbound_no,
                outbound.customer.name if outbound.customer else "",
                outbound.total_amount, outbound.created_at, _items_summary(outbound.items),
            )
        )

    # 3) 退货：销售 / 采购
    for ret in db.scalars(
        select(SalesReturn)
        .options(
            selectinload(SalesReturn.customer),
            selectinload(SalesReturn.items).selectinload(SalesReturnItem.product),
        )
        .where(SalesReturn.status == "pending")
        .order_by(SalesReturn.id.desc())
    ).all():
        items.append(
            _entry(
                "sales_return", ret, ret.return_no,
                ret.customer.name if ret.customer else "",
                ret.total_amount, ret.created_at, _items_summary(ret.items),
            )
        )
    for ret in db.scalars(
        select(PurchaseReturn)
        .options(
            selectinload(PurchaseReturn.supplier),
            selectinload(PurchaseReturn.items).selectinload(PurchaseReturnItem.product),
        )
        .where(PurchaseReturn.status == "pending")
        .order_by(PurchaseReturn.id.desc())
    ).all():
        items.append(
            _entry(
                "purchase_return", ret, ret.return_no,
                ret.supplier.name if ret.supplier else "",
                ret.total_amount, ret.created_at, _items_summary(ret.items),
            )
        )

    # 4) 收付款单
    for pay in db.scalars(
        select(Payment)
        .options(selectinload(Payment.customer))
        .where(Payment.status == "pending")
        .order_by(Payment.id.desc())
    ).all():
        items.append(
            _entry(
                "payment", pay, pay.payment_no,
                pay.customer.name if pay.customer else "",
                pay.amount, pay.pay_date, pay.remark or "",
            )
        )
    for pay in db.scalars(
        select(SupplierPayment)
        .options(selectinload(SupplierPayment.supplier))
        .where(SupplierPayment.status == "pending")
        .order_by(SupplierPayment.id.desc())
    ).all():
        items.append(
            _entry(
                "supplier_payment", pay, pay.payment_no,
                pay.supplier.name if pay.supplier else "",
                pay.amount, pay.pay_date, pay.remark or "",
            )
        )

    # 5) 采购申请
    for req in db.scalars(
        select(PurchaseRequisition)
        .options(selectinload(PurchaseRequisition.items).selectinload(PurchaseRequisitionItem.product))
        .where(PurchaseRequisition.status == "pending")
        .order_by(PurchaseRequisition.id.desc())
    ).all():
        items.append(
            _entry(
                "requisition", req, req.req_no, "",
                sum(float(item.amount or 0) for item in req.items),
                req.created_at, _items_summary(req.items),
            )
        )

    # 6) 盘点差异
    for stocktake in db.scalars(
        select(StocktakeOrder)
        .options(selectinload(StocktakeOrder.warehouse), selectinload(StocktakeOrder.items))
        .where(StocktakeOrder.status == "pending")
        .order_by(StocktakeOrder.id.desc())
    ).all():
        diffs = [item for item in stocktake.items if item.diff_qty]
        items.append(
            _entry(
                "stocktake", stocktake, stocktake.stocktake_no,
                stocktake.warehouse.name if stocktake.warehouse else "",
                0.0, stocktake.submitted_at or stocktake.created_at,
                f"差异 {len(diffs)} 项",
            )
        )

    # 7) 库存调拨（配置调拨审批规则后才会有 pending 单据）
    for order in db.scalars(
        select(TransferOrder)
        .options(
            selectinload(TransferOrder.from_warehouse),
            selectinload(TransferOrder.to_warehouse),
            selectinload(TransferOrder.items).selectinload(TransferItem.product),
        )
        .where(TransferOrder.status == "pending")
        .order_by(TransferOrder.id.desc())
    ).all():
        items.append(
            _entry(
                "transfer", order, order.transfer_no,
                f"{order.from_warehouse.name if order.from_warehouse else ''} → "
                f"{order.to_warehouse.name if order.to_warehouse else ''}",
                0.0, order.created_at, _items_summary(order.items),
            )
        )

    items.sort(key=lambda row: row["order_date"], reverse=True)
    return items
def ensure_status(order, allowed: Tuple[str, ...], action_label: str) -> None:
    if order.status not in allowed:
        current = {"draft": "草稿", "pending": "待审批"}.get(order.status, order.status)
        raise HTTPException(status_code=400, detail=f"当前状态为「{current}」，无法{action_label}")
