"""采购草稿创建的唯一实现。

自动化规则、销售订单缺口补货、人工快捷补货都必须走这里，避免不同入口
各写一套采购单结构，导致金额口径、单号规则与审计不一致。
"""
from __future__ import annotations
from typing import Dict, List, Optional

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Product, PurchaseOrder, PurchaseOrderItem, Supplier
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
