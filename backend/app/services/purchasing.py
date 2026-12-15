"""采购草稿创建的唯一实现。

自动化规则、销售订单缺口补货、人工快捷补货都必须走这里，避免不同入口
各写一套采购单结构，导致金额口径、单号规则与审计不一致。
"""
from __future__ import annotations
from typing import Dict, List, Optional

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    InboundItem,
    InboundOrder,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
)
from ..utils import gen_order_no

PURCHASE_OPEN_STATUS = ("draft", "pending", "ordered")


def create_drafts(
    db: Session,
    items_by_supplier: Dict[int, List[dict]],
    *,
    remark: str,
    operator: str,
    tax_rate: float = 0.0,
) -> List[dict]:
    """按供应商分组创建采购草稿；items 需含 product_id/quantity/unit_price。"""
    suppliers = {row.id: row for row in db.scalars(select(Supplier)).all()}
    created: List[dict] = []
    for supplier_id, items in (items_by_supplier or {}).items():
        supplier = suppliers.get(int(supplier_id))
        if supplier is None or not items:
            continue
        total = round(sum(float(item.get("amount") or 0) for item in items), 2)
        order = PurchaseOrder(
            order_no=gen_order_no(db, PurchaseOrder, "PO"),
            supplier_id=supplier.id,
            status="draft",
            order_date=datetime.now(),
            total_amount=total,
            tax_rate=float(tax_rate or 0),
            remark=(remark or "")[:2000],
            created_by=operator,
        )
        for item in items:
            order.items.append(
                PurchaseOrderItem(
                    product_id=int(item["product_id"]),
                    quantity=int(item["quantity"]),
                    unit_price=round(float(item.get("unit_price") or 0), 2),
                    amount=round(float(item.get("amount") or 0), 2),
                )
            )
        db.add(order)
        db.flush()
        created.append(
            {
                "id": order.id,
                "order_no": order.order_no,
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "item_count": len(items),
                "amount": order.total_amount,
            }
        )
    return created


def open_quantities(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """在途采购量：未完成采购单里的数量，用于避免重复补货。"""
    stmt = (
        select(PurchaseOrderItem.product_id, PurchaseOrderItem.quantity)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrder.status.in_(PURCHASE_OPEN_STATUS))
    )
    if product_ids:
        stmt = stmt.where(PurchaseOrderItem.product_id.in_(product_ids))
    result: Dict[int, int] = {}
    for product_id, quantity in db.execute(stmt).all():
        result[int(product_id)] = result.get(int(product_id), 0) + int(quantity or 0)
    return result


def last_supplier_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """商品最近一次采购的供应商；没有历史时由调用方按分类兜底。"""
    stmt = (
        select(PurchaseOrderItem.product_id, PurchaseOrder.supplier_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .order_by(PurchaseOrder.id.desc())
    )
    if product_ids:
        stmt = stmt.where(PurchaseOrderItem.product_id.in_(product_ids))
    result: Dict[int, int] = {}
    for product_id, supplier_id in db.execute(stmt).all():
        result.setdefault(int(product_id), int(supplier_id))
    return result


def supplier_for_products(db: Session, products: List[Product]) -> Dict[int, int]:
    """给每个商品选供应商：最近采购优先，其次按供应分类匹配。"""
    ids = [product.id for product in products]
    history = last_supplier_map(db, ids)
    by_category: Dict[str, int] = {}
    for supplier in db.scalars(select(Supplier)).all():
        if supplier.supply_category:
            by_category.setdefault(supplier.supply_category, supplier.id)
    return {
        product.id: history.get(product.id) or by_category.get(product.category)
        for product in products
        if product is not None
    }


def receipt_summary(db: Session, order: PurchaseOrder) -> dict:
    """采购订单到货汇总：多次入库累计、剩余待入、已入库金额与超额提示。

    只统计「已确认」入库单，草稿/取消的入库单不计入，避免未到货就冲减待入。
    """
    received_rows = db.execute(
        select(
            InboundItem.product_id,
            func.sum(InboundItem.quantity),
            func.sum(InboundItem.amount),
            func.count(InboundItem.id),
        )
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .where(InboundOrder.purchase_order_id == order.id)
        .where(InboundOrder.status == "confirmed")
        .group_by(InboundItem.product_id)
    ).all()
    received = {
        int(product_id): {
            "quantity": int(quantity or 0),
            "amount": round(float(amount or 0), 2),
            "receipt_count": int(count or 0),
        }
        for product_id, quantity, amount, count in received_rows
    }

    items: List[dict] = []
    total_ordered_qty = 0
    total_received_qty = 0
    total_ordered_amount = 0.0
    total_received_amount = 0.0
    warnings: List[str] = []
    for item in order.items:
        product = item.product
        ordered_qty = int(item.quantity or 0)
        ordered_amount = round(float(item.amount or 0), 2)
        if ordered_amount == 0:
            ordered_amount = round(ordered_qty * float(item.unit_price or 0), 2)
        got = received.get(item.product_id, {"quantity": 0, "amount": 0.0, "receipt_count": 0})
        remaining = max(ordered_qty - got["quantity"], 0)
        over = max(got["quantity"] - ordered_qty, 0)
        received_amount = got["amount"]
        remaining_amount = round(remaining * float(item.unit_price or 0), 2)
        status = "received" if remaining == 0 else ("partial" if got["quantity"] > 0 else "pending")
        if over:
            warnings.append(
                f"{product.name if product else item.product_id} 超额入库 {over}"
                f"（订购 {ordered_qty}，已入库 {got['quantity']}）"
            )
        items.append(
            {
                "product_id": item.product_id,
                "product_sku": product.sku if product else "",
                "product_name": product.name if product else "",
                "unit": product.unit if product else "",
                "ordered_qty": ordered_qty,
                "unit_price": float(item.unit_price or 0),
                "ordered_amount": ordered_amount,
                "received_qty": got["quantity"],
                "received_amount": received_amount,
                "remaining_qty": remaining,
                "remaining_amount": remaining_amount,
                "over_qty": over,
                "receipt_count": got["receipt_count"],
                "status": status,
            }
        )
        total_ordered_qty += ordered_qty
        total_received_qty += got["quantity"]
        total_ordered_amount += ordered_amount
        total_received_amount += received_amount

    inbound_rows = db.execute(
        select(InboundOrder)
        .where(InboundOrder.purchase_order_id == order.id)
        .order_by(InboundOrder.id.desc())
    ).scalars().all()
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "supplier_name": order.supplier.name if order.supplier else "",
        "status": order.status,
        "receipt_status": (
            "received" if total_received_qty >= total_ordered_qty and total_ordered_qty > 0
            else ("partial" if total_received_qty > 0 else "pending")
        ),
        "item_count": len(items),
        "ordered_qty": total_ordered_qty,
        "received_qty": total_received_qty,
        "remaining_qty": max(total_ordered_qty - total_received_qty, 0),
        "over_qty": max(total_received_qty - total_ordered_qty, 0),
        "ordered_amount": round(total_ordered_amount, 2),
        "received_amount": round(total_received_amount, 2),
        "remaining_amount": round(
            sum(row["remaining_amount"] for row in items), 2
        ),
        "items": items,
        "inbounds": [
            {
                "id": row.id,
                "inbound_no": row.inbound_no,
                "status": row.status,
                "receipt_date": row.receipt_date,
                "total_amount": row.total_amount,
                "created_by": row.created_by,
            }
            for row in inbound_rows
        ],
        "warnings": warnings,
    }


def refresh_receipt_status(db: Session, order: PurchaseOrder) -> dict:
    """入库确认/取消后回写采购订单状态：全部到货置 received，回滚到部分到货则退回 ordered。"""
    summary = receipt_summary(db, order)
    if order.status == "cancelled":
        return summary
    if summary["remaining_qty"] == 0 and summary["ordered_qty"] > 0:
        order.status = "received"
    elif summary["remaining_qty"] > 0 and order.status == "received":
        order.status = "ordered"
    return summary


def received_qty_by_product(
    db: Session, order_id: int, exclude_inbound_id: Optional[int] = None
) -> Dict[int, int]:
    """订单已确认入库数量（按商品聚合），可排除某张入库单，用于校验本次超收。"""
    stmt = (
        select(InboundItem.product_id, func.sum(InboundItem.quantity))
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .where(InboundOrder.purchase_order_id == order_id)
        .where(InboundOrder.status == "confirmed")
        .group_by(InboundItem.product_id)
    )
    if exclude_inbound_id:
        stmt = stmt.where(InboundOrder.id != exclude_inbound_id)
    return {int(pid): int(qty or 0) for pid, qty in db.execute(stmt).all()}


def over_receipt_detail(
    db: Session, order: PurchaseOrder, quantities: Dict[int, int], exclude_inbound_id: Optional[int] = None
) -> List[str]:
    """返回本次入库相对订单未入数量的超收明细；空列表表示未超收。

    quantities 是「本次入库的基本单位数量」，按商品聚合后再比较，避免同商品多行漏检。
    """
    if not quantities:
        return []
    already = received_qty_by_product(db, order.id, exclude_inbound_id=exclude_inbound_id)
    ordered = {int(item.product_id): int(item.quantity or 0) for item in order.items}
    details: List[str] = []
    for product_id, qty in quantities.items():
        allowed = max(ordered.get(int(product_id), 0) - already.get(int(product_id), 0), 0)
        if qty > allowed:
            product = db.get(Product, product_id)
            name = product.name if product else str(product_id)
            details.append(
                f"{name} 本次 {qty} 超过未入数量 {allowed}"
                f"（订购 {ordered.get(int(product_id), 0)}，已入 {already.get(int(product_id), 0)}）"
            )
    return details


def received_amount_by_order(
    db: Session, supplier_id: Optional[int] = None
) -> Dict[int, float]:
    """已确认入库金额（按采购订单聚合），应付入账口径的唯一取数入口。

    与 receipt_summary 一样只统计 confirmed 入库单；草稿/取消的入库单不计入，
    保证「未过账不计应付」与「未过账不计库存」口径一致。
    """
    stmt = (
        select(InboundOrder.purchase_order_id, func.sum(InboundOrder.total_amount))
        .join(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(InboundOrder.status == "confirmed")
        .where(PurchaseOrder.status != "cancelled")
        .group_by(InboundOrder.purchase_order_id)
    )
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    return {
        int(order_id): round(float(amount or 0), 2)
        for order_id, amount in db.execute(stmt).all()
        if order_id is not None
    }
