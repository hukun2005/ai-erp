"""应付与供应商对账服务，口径与应收完全对称：

应付 = 已入库采购单金额 − 已确认采购退货 − 已付款核销；
付款单可作废，作废后自动回退应付；
供应商对账单同样是某一期台账的冻结快照。
"""
from __future__ import annotations
from typing import Dict, List, Optional

import json
from datetime import datetime, timedelta
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    InboundOrder,
    OpeningBalance,
    PurchaseOrder,
    PurchaseReturn,
    Supplier,
    SupplierPayment,
    SupplierPaymentAllocation,
    SupplierStatement,
)
from .finance_calc import allocate_amounts, quantize

AP_STATUS = ("received",)  # 形成应付的采购单状态


def allocated_by_supplier(db: Session) -> Dict[int, float]:
    rows = db.execute(
        select(PurchaseOrder.supplier_id, func.sum(SupplierPaymentAllocation.amount))
        .join(SupplierPaymentAllocation, SupplierPaymentAllocation.order_id == PurchaseOrder.id)
        .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
        .where(SupplierPayment.status == "posted")
        .group_by(PurchaseOrder.supplier_id)
    ).all()
    return {int(sid): round(float(amount or 0), 2) for sid, amount in rows}


def allocated_by_order(db: Session, supplier_id: Optional[int] = None) -> Dict[int, float]:
    stmt = (
        select(SupplierPaymentAllocation.order_id, func.sum(SupplierPaymentAllocation.amount))
        .join(SupplierPayment, SupplierPayment.id == SupplierPaymentAllocation.payment_id)
        .where(SupplierPayment.status == "posted")
        .group_by(SupplierPaymentAllocation.order_id)
    )
    if supplier_id:
        stmt = stmt.join(PurchaseOrder, PurchaseOrder.id == SupplierPaymentAllocation.order_id).where(
            PurchaseOrder.supplier_id == supplier_id
        )
    return {int(oid): round(float(amount or 0), 2) for oid, amount in db.execute(stmt).all()}


def _returned_amount(db: Session) -> Dict[int, float]:
    rows = db.execute(
        select(PurchaseReturn.supplier_id, func.sum(PurchaseReturn.total_amount))
        .where(PurchaseReturn.status == "confirmed")
        .group_by(PurchaseReturn.supplier_id)
    ).all()
    return {int(sid): round(float(amount or 0), 2) for sid, amount in rows}


def payable_basis(db: Session) -> Dict[int, dict]:
    """采购订单的应付入账基数：只认「已确认入库金额」。

    与库存、到货汇总保持同一口径：草稿/取消的入库单不计入应付，部分入库只按
    实际入库金额入账。旧库兼容：历史订单若状态已是已入库但没有任何入库单
    （旧版直接改订单状态），退回按订单金额入账，避免升级后应付凭空消失。
    """
    stmt = (
        select(
            InboundOrder.purchase_order_id,
            PurchaseOrder.order_no,
            PurchaseOrder.supplier_id,
            PurchaseOrder.order_date,
            func.sum(InboundOrder.total_amount),
            func.min(InboundOrder.receipt_date),
        )
        .join(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(InboundOrder.status == "confirmed")
        .where(PurchaseOrder.status != "cancelled")
        .group_by(
            InboundOrder.purchase_order_id,
            PurchaseOrder.order_no,
            PurchaseOrder.supplier_id,
            PurchaseOrder.order_date,
        )
    )
    basis: Dict[int, dict] = {}
    for order_id, order_no, supplier_id, order_date, amount, first_date in db.execute(stmt).all():
        if order_id is None:
            continue
        basis[int(order_id)] = {
            "order_id": int(order_id),
            "order_no": str(order_no or ""),
            "supplier_id": int(supplier_id),
            "amount": round(float(amount or 0), 2),
            "date": first_date or order_date,
        }

    legacy_stmt = (
        select(PurchaseOrder)
        .outerjoin(
            InboundOrder,
            (InboundOrder.purchase_order_id == PurchaseOrder.id)
            & (InboundOrder.status == "confirmed"),
        )
        .where(PurchaseOrder.status.in_(AP_STATUS))
        .where(InboundOrder.id.is_(None))
    )
    legacy_rows = db.execute(
        legacy_stmt.with_only_columns(
            PurchaseOrder.id,
            PurchaseOrder.order_no,
            PurchaseOrder.supplier_id,
            PurchaseOrder.total_amount,
            PurchaseOrder.order_date,
        )
    ).all()
    for order_id, order_no, supplier_id, total_amount, order_date in legacy_rows:
        basis[int(order_id)] = {
            "order_id": int(order_id),
            "order_no": order_no,
            "supplier_id": int(supplier_id),
            "amount": round(float(total_amount or 0), 2),
            "date": order_date,
        }
    return basis


def supplier_payables(db: Session) -> List[dict]:
    """供应商维度应付账龄：只返回还有余额的供应商。"""
    basis = payable_basis(db)
    allocated = allocated_by_supplier(db)
    returned = _returned_amount(db)
    opening_rows = db.scalars(
        select(OpeningBalance).where(OpeningBalance.partner_type == "supplier")
    ).all()
    opening_map = {int(row.partner_id): row for row in opening_rows}
    today = datetime.now().date()

    grouped: Dict[int, dict] = {}
    for item in basis.values():
        bucket = grouped.setdefault(
            item["supplier_id"], {"total": 0.0, "orders": 0, "oldest": None}
        )
        bucket["total"] = round(bucket["total"] + item["amount"], 2)
        bucket["orders"] += 1
        when = item["date"]
        if when is not None and (bucket["oldest"] is None or when < bucket["oldest"]):
            bucket["oldest"] = when

    suppliers = {
        row.id: row
        for row in db.scalars(select(Supplier).where(Supplier.id.in_(list(grouped)))).all()
    } if grouped else {}

    items = []
    for supplier_id, bucket in grouped.items():
        supplier = suppliers.get(supplier_id)
        if supplier is None:
            continue
        total = bucket["total"]
        returned_amount = returned.get(supplier_id, 0.0)
        paid = allocated.get(supplier_id, 0.0)
        balance = round(total - returned_amount - paid, 2)
        opening = opening_map.pop(supplier_id, None)
        oldest = bucket["oldest"].date() if bucket["oldest"] else today
        if opening and opening.amount > 0:
            balance = round(balance + float(opening.amount), 2)
            oldest = min(oldest, opening.balance_date.date())
        if balance <= 0.005:
            continue
        age = (today - oldest).days
        items.append(
            {
                "supplier_id": supplier_id,
                "supplier": supplier.name,
                "category": supplier.supply_category,
                "total": total,
                "returned": returned_amount,
                "paid": paid,
                "balance": balance,
                "opening": round(float(opening.amount), 2) if opening else 0.0,
                "orders": bucket["orders"],
                "age_days": age,
                "bucket": "0-30天" if age <= 30 else ("31-60天" if age <= 60 else "60天以上"),
            }
        )

    # 只有期初欠款、还没发生过采购的供应商，也要出现在账龄里
    for supplier_id, opening in opening_map.items():
        if opening.amount <= 0.005:
            continue
        supplier = db.get(Supplier, supplier_id)
        if not supplier:
            continue
        age = (today - opening.balance_date.date()).days
        items.append(
            {
                "supplier_id": supplier_id,
                "supplier": supplier.name,
                "category": supplier.supply_category,
                "total": 0.0,
                "returned": 0.0,
                "paid": 0.0,
                "balance": round(float(opening.amount), 2),
                "opening": round(float(opening.amount), 2),
                "orders": 0,
                "age_days": age,
                "bucket": "0-30天" if age <= 30 else ("31-60天" if age <= 60 else "60天以上"),
            }
        )
    items.sort(key=lambda item: item["balance"], reverse=True)
    return items


def payable_total(db: Session) -> float:
    total = sum(item["amount"] for item in payable_basis(db).values())
    returned = sum(_returned_amount(db).values())
    paid = db.scalar(
        select(func.coalesce(func.sum(SupplierPayment.amount), 0)).where(
            SupplierPayment.status == "posted"
        )
    ) or 0
    opening = db.scalar(
        select(func.coalesce(func.sum(OpeningBalance.amount), 0)).where(
            OpeningBalance.partner_type == "supplier"
        )
    ) or 0
    return round(float(total) - float(returned) - float(paid) + float(opening), 2)


def open_orders(db: Session, supplier_id: int) -> List[dict]:
    """供应商未结清入库单，按时间正序，供付款核销。金额取已确认入库金额。"""
    allocated = allocated_by_order(db, supplier_id)
    returned = {
        int(oid): round(float(amount or 0), 2)
        for oid, amount in db.execute(
            select(PurchaseReturn.order_id, func.sum(PurchaseReturn.total_amount))
            .where(PurchaseReturn.supplier_id == supplier_id)
            .where(PurchaseReturn.status == "confirmed")
            .group_by(PurchaseReturn.order_id)
        ).all()
    }
    basis = {
        oid: item
        for oid, item in payable_basis(db).items()
        if item["supplier_id"] == supplier_id
    }
    items = []
    for order_id in sorted(basis, key=lambda oid: (basis[oid]["date"] or datetime.min, oid)):
        item = basis[order_id]
        paid = allocated.get(order_id, 0.0)
        returned_amount = returned.get(order_id, 0.0)
        balance = round(item["amount"] - returned_amount - paid, 2)
        if balance <= 0.005:
            continue
        when = item["date"]
        items.append(
            {
                "order_id": order_id,
                "order_no": item["order_no"],
                "order_date": when.strftime("%Y-%m-%d") if when else "",
                "total_amount": round(item["amount"], 2),
                "returned": returned_amount,
                "allocated": paid,
                "balance": balance,
            }
        )
    return items


def _cents(value) -> int:
    """转成分的整数，核销校验与分摊统一用整数，避免 float 减法漂移。"""
    return int((quantize(value) * 100).to_integral_value())


def allocate(db: Session, payment: SupplierPayment, allocations: Optional[List[dict]]) -> None:
    """把付款核销到入库单；未指定时按先进先出自动分摊。

    金额以「分」为整数参与比较与分摊，保证核销合计与付款金额严格一致。
    """
    open_rows = {row["order_id"]: row["balance"] for row in open_orders(db, payment.supplier_id)}
    payment_cents = _cents(payment.amount)

    if allocations:
        allocated_cents = 0
        for item in allocations:
            order_id = int(item["order_id"])
            amount_cents = _cents(item["amount"])
            if order_id not in open_rows:
                raise ValueError(f"采购单 {order_id} 不属于该供应商或已结清")
            if amount_cents <= 0:
                raise ValueError("核销金额必须大于 0")
            if amount_cents > _cents(open_rows[order_id]):
                raise ValueError(f"核销金额超过采购单 {order_id} 的未结余额 {open_rows[order_id]}")
            if allocated_cents + amount_cents > payment_cents:
                raise ValueError("核销金额合计超过付款金额")
            payment.allocations.append(
                SupplierPaymentAllocation(order_id=order_id, amount=amount_cents / 100)
            )
            allocated_cents += amount_cents
        return

    order_ids = list(open_rows)
    amounts = allocate_amounts(payment.amount, [open_rows[oid] for oid in order_ids])
    for order_id, amount in zip(order_ids, amounts):
        if amount <= 0:
            continue
        payment.allocations.append(SupplierPaymentAllocation(order_id=order_id, amount=amount))


# ---------------- 对账单 ----------------
def _canonical(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_statement(db: Session, supplier_id: int, period_start: str, period_end: str) -> dict:
    supplier = db.get(Supplier, supplier_id)
    if not supplier:
        raise ValueError("供应商不存在")
    start = datetime.fromisoformat(period_start)
    end_exclusive = datetime.fromisoformat(period_end) + timedelta(days=1)
    if end_exclusive <= start:
        raise ValueError("账期结束日期必须晚于开始日期")

    basis = {
        oid: item
        for oid, item in payable_basis(db).items()
        if item["supplier_id"] == supplier_id
    }
    orders_before = sum(
        item["amount"]
        for item in basis.values()
        if item["date"] is not None and item["date"] < start
    )
    returns_before = db.scalar(
        select(func.coalesce(func.sum(PurchaseReturn.total_amount), 0))
        .where(PurchaseReturn.supplier_id == supplier_id)
        .where(PurchaseReturn.status == "confirmed")
        .where(PurchaseReturn.confirmed_at < start)
    ) or 0
    paid_before = db.scalar(
        select(func.coalesce(func.sum(SupplierPayment.amount), 0))
        .where(SupplierPayment.supplier_id == supplier_id)
        .where(SupplierPayment.status == "posted")
        .where(SupplierPayment.pay_date < start)
    ) or 0
    opening_record = db.scalar(
        select(OpeningBalance)
        .where(OpeningBalance.partner_type == "supplier")
        .where(OpeningBalance.partner_id == supplier_id)
    )
    opening_extra = 0.0
    opening_entries: List[dict] = []
    if opening_record and opening_record.amount > 0:
        if opening_record.balance_date < start:
            opening_extra = round(float(opening_record.amount), 2)
        elif opening_record.balance_date < end_exclusive:
            opening_entries.append(
                {
                    "date": opening_record.balance_date.strftime("%Y-%m-%d"),
                    "sort": opening_record.balance_date,
                    "type": "opening",
                    "no": "期初",
                    "summary": "期初应付余额",
                    "increase": round(float(opening_record.amount), 2),
                    "decrease": 0.0,
                    "ref_id": opening_record.id,
                }
            )
    opening = round(
        float(orders_before) - float(returns_before) - float(paid_before) + opening_extra, 2
    )

    period_orders = sorted(
        (
            item
            for item in basis.values()
            if item["date"] is not None and start <= item["date"] < end_exclusive
        ),
        key=lambda item: (item["date"], item["order_id"]),
    )
    returns = db.scalars(
        select(PurchaseReturn)
        .where(PurchaseReturn.supplier_id == supplier_id)
        .where(PurchaseReturn.status == "confirmed")
        .where(PurchaseReturn.confirmed_at >= start)
        .where(PurchaseReturn.confirmed_at < end_exclusive)
        .order_by(PurchaseReturn.confirmed_at, PurchaseReturn.id)
    ).all()
    payments = db.scalars(
        select(SupplierPayment)
        .where(SupplierPayment.supplier_id == supplier_id)
        .where(SupplierPayment.status == "posted")
        .where(SupplierPayment.pay_date >= start)
        .where(SupplierPayment.pay_date < end_exclusive)
        .order_by(SupplierPayment.pay_date, SupplierPayment.id)
    ).all()

    entries: List[dict] = []
    for item in period_orders:
        entries.append(
            {
                "date": item["date"].strftime("%Y-%m-%d"),
                "sort": item["date"],
                "type": "order",
                "no": item["order_no"],
                "summary": "采购入库（按已确认入库金额）",
                "increase": round(float(item["amount"]), 2),
                "decrease": 0.0,
                "ref_id": item["order_id"],
            }
        )
    for ret in returns:
        entries.append(
            {
                "date": ret.confirmed_at.strftime("%Y-%m-%d"),
                "sort": ret.confirmed_at,
                "type": "return",
                "no": ret.return_no,
                "summary": f"采购退货（原单 {ret.order.order_no if ret.order else ''}）",
                "increase": 0.0,
                "decrease": round(float(ret.total_amount), 2),
                "ref_id": ret.id,
            }
        )
    for payment in payments:
        method = payment.method + (f" {payment.reference}" if payment.reference else "")
        entries.append(
            {
                "date": payment.pay_date.strftime("%Y-%m-%d"),
                "sort": payment.pay_date,
                "type": "payment",
                "no": payment.payment_no,
                "summary": f"付款（{method}）",
                "increase": 0.0,
                "decrease": round(float(payment.amount), 2),
                "ref_id": payment.id,
            }
        )
    entries.extend(opening_entries)
    entries.sort(key=lambda item: (item["sort"], item["type"]))

    balance = opening
    lines = []
    for entry in entries:
        balance = round(balance + entry["increase"] - entry["decrease"], 2)
        lines.append(
            {
                "date": entry["date"],
                "type": entry["type"],
                "no": entry["no"],
                "summary": entry["summary"],
                "increase": entry["increase"],
                "decrease": entry["decrease"],
                "balance": balance,
                "ref_id": entry["ref_id"],
            }
        )

    increase_sum = round(sum(line["increase"] for line in lines), 2)
    decrease_sum = round(sum(line["decrease"] for line in lines), 2)
    return {
        "supplier": {
            "id": supplier.id,
            "name": supplier.name,
            "contact": supplier.contact,
            "phone": supplier.phone,
            "category": supplier.supply_category,
        },
        "period": {"start": period_start, "end": period_end},
        "opening": opening,
        "increase": increase_sum,
        "decrease": decrease_sum,
        "closing": round(opening + increase_sum - decrease_sum, 2),
        "lines": lines,
    }


def freeze_statement(
    db: Session, supplier_id: int, period_start: str, period_end: str, created_by: str
) -> SupplierStatement:
    payload = build_statement(db, supplier_id, period_start, period_end)
    previous = db.scalar(
        select(func.count())
        .select_from(SupplierStatement)
        .where(SupplierStatement.supplier_id == supplier_id)
        .where(SupplierStatement.period_start == period_start)
        .where(SupplierStatement.period_end == period_end)
    ) or 0
    version = int(previous) + 1
    period_tag = period_end.replace("-", "")
    statement = SupplierStatement(
        statement_no=f"SDC{period_tag}-{supplier_id:04d}-V{version}",
        supplier_id=supplier_id,
        period_start=period_start,
        period_end=period_end,
        version=version,
        opening_amount=payload["opening"],
        increase_amount=payload["increase"],
        decrease_amount=payload["decrease"],
        closing_amount=payload["closing"],
        payload=json.dumps(payload, ensure_ascii=False),
        content_hash=sha256(_canonical(payload).encode("utf-8")).hexdigest(),
        created_by=created_by,
    )
    db.add(statement)
    db.flush()
    return statement


def statement_payload(statement: SupplierStatement) -> dict:
    return json.loads(statement.payload or "{}")
