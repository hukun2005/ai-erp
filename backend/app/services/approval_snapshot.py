"""审批快照：提交时冻结审批流程版本与业务数据，并提供关键变更重审判定。

要点：
- 快照只追加、不覆盖：同一单据多次提交/重审形成 version 1..n 的完整历史；
- 审批人看到的是提交瞬间的规则（级别、会签/或签、审批人）与金额，管理员之后
  改规则不会悄悄改变在途审批；
- 关键字段（金额、客户、供应商、折扣、税率、明细数量）变化会判定为需要重新审批。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    ApprovalSnapshot,
    OutboundOrder,
    Payment,
    PurchaseOrder,
    PurchaseRequisition,
    PurchaseReturn,
    SalesOrder,
    SalesReturn,
    StocktakeOrder,
    SupplierPayment,
    TransferOrder,
)
from . import approval_flow

DOC_MODELS = {
    "sales": SalesOrder,
    "purchase": PurchaseOrder,
    "outbound": OutboundOrder,
    "sales_return": SalesReturn,
    "purchase_return": PurchaseReturn,
    "payment": Payment,
    "supplier_payment": SupplierPayment,
    "requisition": PurchaseRequisition,
    "stocktake": StocktakeOrder,
    "transfer": TransferOrder,
}

# 各单据的「关键字段」：变化后必须重新审批（金额、往来单位、价格类字段）
CRITICAL_FIELDS = {
    "sales": ("total_amount", "customer_id", "discount_amount", "tax_rate"),
    "purchase": ("total_amount", "supplier_id", "tax_rate"),
    "outbound": ("total_amount", "sales_order_id", "warehouse_id"),
    "sales_return": ("total_amount", "order_id", "customer_id"),
    "purchase_return": ("total_amount", "order_id", "supplier_id"),
    "payment": ("amount", "customer_id", "method"),
    "supplier_payment": ("amount", "supplier_id", "method"),
    "requisition": ("total_amount",),
    "stocktake": ("warehouse_id",),
    "transfer": ("from_warehouse_id", "to_warehouse_id"),
}

FINAL_STATUSES = {"confirmed", "completed", "ordered", "received", "shipped", "signed", "posted", "approved"}


def _doc_no(order) -> str:
    for field in ("order_no", "outbound_no", "return_no", "payment_no", "req_no", "stocktake_no", "transfer_no"):
        value = getattr(order, field, "")
        if value:
            return str(value)
    return ""


def _amount(order) -> float:
    for field in ("total_amount", "amount"):
        value = getattr(order, field, None)
        if value is not None:
            return float(value)
    return 0.0


def _items(order) -> List[dict]:
    rows = []
    for item in getattr(order, "items", None) or []:
        product = getattr(item, "product", None)
        rows.append({
            "product_id": getattr(item, "product_id", None),
            "sku": getattr(product, "sku", "") if product else "",
            "name": getattr(product, "name", "") if product else "",
            "quantity": float(getattr(item, "quantity", 0) or 0),
            "unit_price": float(getattr(item, "unit_price", 0) or 0),
            "amount": float(getattr(item, "amount", 0) or 0),
        })
    return rows


def _business(order, doc_type: str) -> dict:
    partner_id = getattr(order, "customer_id", None) or getattr(order, "supplier_id", None)
    partner = getattr(order, "customer", None) or getattr(order, "supplier", None)
    data = {
        "order_type": doc_type,
        "order_id": order.id,
        "order_no": _doc_no(order),
        "status": getattr(order, "status", ""),
        "amount": round(_amount(order), 2),
        "partner_id": partner_id,
        "partner_name": getattr(partner, "name", "") if partner else "",
        "created_by": getattr(order, "created_by", ""),
        "remark": getattr(order, "remark", ""),
        "warehouse_id": getattr(order, "warehouse_id", None),
        "approval_required": int(getattr(order, "approval_required", 0) or 0),
        "approval_approved": int(getattr(order, "approval_approved", 0) or 0),
        "items": _items(order),
    }
    if hasattr(order, "tax_rate"):
        data["tax_rate"] = float(order.tax_rate or 0)
    if hasattr(order, "discount_amount"):
        data["discount_amount"] = float(order.discount_amount or 0)
    if hasattr(order, "sales_order_id"):
        data["sales_order_id"] = order.sales_order_id
    if hasattr(order, "order_id"):
        data["source_order_id"] = order.order_id
    return data


def _flow(db: Session, doc_type: str, order, amount: float) -> dict:
    ctx = approval_flow.context_for(db, doc_type, order)
    levels = approval_flow.levels_for(db, doc_type, amount, ctx)
    return {
        "doc_type": doc_type,
        "amount": round(amount, 2),
        "context": {k: v for k, v in ctx.items() if not isinstance(v, (datetime,))},
        "levels": [
            {
                "level": int(rule.level or 1),
                "name": rule.level_name or "",
                "mode": rule.mode or "single",
                "permission": rule.permission or approval_flow.DEFAULT_PERMISSIONS.get(doc_type, ""),
                "approvers": approval_flow.split_approvers(rule),
                "min_amount": float(rule.min_amount or 0),
                "max_amount": rule.max_amount,
                "conditions": rule.conditions or "",
            }
            for rule in levels
        ],
    }


def capture(db: Session, doc_type: str, order, user, reason: str = "submit") -> Optional[ApprovalSnapshot]:
    """提交或重审时写入一版快照；同一单据版本号自增。"""
    if doc_type not in DOC_MODELS or order is None:
        return None
    latest = db.scalar(
        select(ApprovalSnapshot.version)
        .where(ApprovalSnapshot.order_type == doc_type)
        .where(ApprovalSnapshot.order_id == order.id)
        .order_by(ApprovalSnapshot.version.desc())
        .limit(1)
    )
    version = int(latest or 0) + 1
    amount = _amount(order)
    row = ApprovalSnapshot(
        order_type=doc_type,
        order_id=order.id,
        order_no=_doc_no(order),
        version=version,
        status="in_flight",
        amount=round(amount, 2),
        flow=json.dumps(_flow(db, doc_type, order, amount), ensure_ascii=False),
        business=json.dumps(_business(order, doc_type), ensure_ascii=False),
        reason=reason,
        created_by=getattr(user, "username", "") if user is not None else "",
        created_at=datetime.now(),
    )
    db.add(row)
    return row


def close(db: Session, doc_type: str, order_id: int, status: str) -> Optional[ApprovalSnapshot]:
    """把当前在途快照置为终态（approved / rejected / superseded / voided）。"""
    row = db.scalar(
        select(ApprovalSnapshot)
        .where(ApprovalSnapshot.order_type == doc_type)
        .where(ApprovalSnapshot.order_id == order_id)
        .where(ApprovalSnapshot.status == "in_flight")
        .order_by(ApprovalSnapshot.version.desc())
        .limit(1)
    )
    if row is None:
        return None
    row.status = status
    row.closed_at = datetime.now()
    return row


def snapshot_for_action(db: Session, doc_type: str, order_id: int, action: str, order_status: str = "") -> None:
    """提交/审批/驳回统一入口，避免各业务路由分别处理快照状态。"""
    if action == "submit":
        return
    if action == "approve":
        if order_status in FINAL_STATUSES:
            close(db, doc_type, order_id, "approved")
        return
    if action == "reject":
        close(db, doc_type, order_id, "rejected")


def latest(db: Session, doc_type: str, order_id: int) -> Optional[ApprovalSnapshot]:
    return db.scalar(
        select(ApprovalSnapshot)
        .where(ApprovalSnapshot.order_type == doc_type)
        .where(ApprovalSnapshot.order_id == order_id)
        .order_by(ApprovalSnapshot.version.desc())
        .limit(1)
    )


def history(db: Session, doc_type: str, order_id: int) -> List[ApprovalSnapshot]:
    return list(
        db.scalars(
            select(ApprovalSnapshot)
            .where(ApprovalSnapshot.order_type == doc_type)
            .where(ApprovalSnapshot.order_id == order_id)
            .order_by(ApprovalSnapshot.version)
        ).all()
    )


def _frozen_value(frozen: Dict, field: str):
    """快照里的字段命名与单据表略有差异，这里做一次别名归一。"""
    if field in frozen:
        return frozen[field]
    alias = {
        "total_amount": "amount",
        "customer_id": "partner_id",
        "supplier_id": "partner_id",
        "order_id": "source_order_id",
    }
    return frozen.get(alias.get(field, field))


def critical_changes(doc_type: str, snapshot: ApprovalSnapshot, changes: Dict) -> List[dict]:
    """对比拟修改内容与冻结快照，返回触发重审的字段及前后值。"""
    if snapshot is None:
        return []
    try:
        frozen = json.loads(snapshot.business or "{}")
    except ValueError:
        frozen = {}
    reasons = []
    for field in CRITICAL_FIELDS.get(doc_type, ()):
        if field not in changes:
            continue
        before = _frozen_value(frozen, field)
        after = changes[field]
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            if abs(float(before) - float(after)) < 0.005:
                continue
        elif before == after:
            continue
        reasons.append({"field": field, "before": before, "after": after})
    return reasons
