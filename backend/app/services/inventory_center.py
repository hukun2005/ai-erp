"""库存实时口径聚合：实际 / 预留 / 冻结 / 可用 / 待入 / 待出 / 在途 / 最后出入库。

只读聚合，不新增余额表：
- 实际库存：StockBalance.quantity 汇总（已完成正式入库、尚未出库）；
- 预留：StockReservation 活跃占用（销售确认订单）；
- 冻结：StockBalance.frozen_qty（质检/客诉/待处理等不可动用部分）；
- 可用 = 实际 − 预留 − 冻结；
- 待入库：未完成采购订单数量 − 已确认入库数量（只按真实单据计算，不把在途当可用）；
- 待出库：活跃预留数量（已有有效出库分配但未完成出库）；
- 在途：调拨已发出未到达确认的数量（与服务层 transfer.in_transit_map 同源）；
- 最后入库/出库：stock_logs 的 in/out 最大时间。

禁止前端自行计算并回写库存；本服务只给列表/详情/看板提供统一口径。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    InboundItem,
    InboundOrder,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    StockBalance,
    StockLog,
    StorageLocation,
    Warehouse,
)

OPEN_PURCHASE_STATUS = ("draft", "pending", "ordered")


def frozen_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """各商品冻结合计（跨仓库/库位/批次）。"""
    stmt = (
        select(StockBalance.product_id, func.sum(StockBalance.frozen_qty))
        .group_by(StockBalance.product_id)
    )
    if product_ids:
        stmt = stmt.where(StockBalance.product_id.in_(set(product_ids)))
    return {int(pid): int(qty or 0) for pid, qty in db.execute(stmt).all()}


def pending_in_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    """待入库 = 未完成采购订单数量 − 关联这些订单的已确认入库数量。"""
    open_stmt = (
        select(PurchaseOrderItem.product_id, func.sum(PurchaseOrderItem.quantity))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrder.status.in_(OPEN_PURCHASE_STATUS))
        .group_by(PurchaseOrderItem.product_id)
    )
    received_stmt = (
        select(InboundItem.product_id, func.sum(InboundItem.quantity))
        .join(InboundOrder, InboundOrder.id == InboundItem.inbound_id)
        .join(PurchaseOrder, PurchaseOrder.id == InboundOrder.purchase_order_id)
        .where(InboundOrder.status == "confirmed")
        .where(PurchaseOrder.status.in_(OPEN_PURCHASE_STATUS))
        .group_by(InboundItem.product_id)
    )
    if product_ids:
        open_stmt = open_stmt.where(PurchaseOrderItem.product_id.in_(set(product_ids)))
        received_stmt = received_stmt.where(InboundItem.product_id.in_(set(product_ids)))
    ordered = {int(pid): int(qty or 0) for pid, qty in db.execute(open_stmt).all()}
    received = {int(pid): int(qty or 0) for pid, qty in db.execute(received_stmt).all()}
    return {
        product_id: max(quantity - received.get(product_id, 0), 0)
        for product_id, quantity in ordered.items()
    }


def last_move_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, dict]:
    """每个商品最后一次入库 / 出库时间（来自库存流水）。"""
    stmt = (
        select(StockLog.product_id, StockLog.change_type, func.max(StockLog.created_at))
        .where(StockLog.change_type.in_(("in", "out")))
        .group_by(StockLog.product_id, StockLog.change_type)
    )
    if product_ids:
        stmt = stmt.where(StockLog.product_id.in_(set(product_ids)))
    result: Dict[int, dict] = {}
    for product_id, change_type, created_at in db.execute(stmt).all():
        row = result.setdefault(int(product_id), {"last_in_at": None, "last_out_at": None})
        if change_type == "in":
            row["last_in_at"] = created_at
        else:
            row["last_out_at"] = created_at
    return result


def actual_map(db: Session, product_ids: Optional[List[int]] = None) -> Dict[int, int]:
    stmt = select(StockBalance.product_id, func.sum(StockBalance.quantity)).group_by(
        StockBalance.product_id
    )
    if product_ids:
        stmt = stmt.where(StockBalance.product_id.in_(set(product_ids)))
    return {int(pid): int(qty or 0) for pid, qty in db.execute(stmt).all()}


def set_frozen(
    db: Session,
    balance_id: int,
    quantity: int,
    reason: str,
    username: str,
) -> dict:
    """设置某库存行的冻结数量：0 表示解冻；不能超过该行实际库存。"""
    balance = db.get(StockBalance, balance_id)
    if not balance:
        raise HTTPException(status_code=404, detail="库存行不存在")
    if quantity < 0:
        raise HTTPException(status_code=400, detail="冻结数量不能为负数")
    if quantity > int(balance.quantity or 0):
        raise HTTPException(
            status_code=400,
            detail=f"冻结数量 {quantity} 超过该库存行实际库存 {balance.quantity}",
        )
    before = int(balance.frozen_qty or 0)
    if before == quantity:
        raise HTTPException(status_code=400, detail="冻结数量未变化")
    if not (reason or "").strip():
        raise HTTPException(status_code=400, detail="冻结/解冻必须填写原因")
    balance.frozen_qty = quantity
    db.commit()
    db.refresh(balance)
    return {
        "balance_id": balance.id,
        "product_id": balance.product_id,
        "warehouse_id": balance.warehouse_id,
        "location_id": balance.location_id,
        "batch_no": balance.batch_no,
        "quantity": balance.quantity,
        "frozen_before": before,
        "frozen_qty": balance.frozen_qty,
        "available_qty": int(balance.quantity) - int(balance.frozen_qty or 0),
        "reason": reason,
        "operator": username,
        "updated_at": datetime.now(),
    }


def product_snapshot(db: Session, product_id: int, log_limit: int = 20) -> dict:
    """单商品库存明细：余额（含冻结/可用）+ 预留/待入/待出/在途 + 最近流水。"""
    from . import reservation, transfer

    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")

    rows = db.execute(
        select(StockBalance, Warehouse, StorageLocation)
        .join(Warehouse, Warehouse.id == StockBalance.warehouse_id)
        .join(StorageLocation, StorageLocation.id == StockBalance.location_id)
        .where(StockBalance.product_id == product_id)
        .order_by(
            Warehouse.code, StorageLocation.code, StockBalance.batch_no, StockBalance.expiry_date
        )
    ).all()
    balances = [
        {
            "balance_id": balance.id,
            "warehouse_id": warehouse.id,
            "warehouse_code": warehouse.code,
            "warehouse_name": warehouse.name,
            "location_id": location.id,
            "location_code": location.code,
            "location_name": location.name,
            "batch_no": balance.batch_no,
            "expiry_date": balance.expiry_date,
            "actual_qty": int(balance.quantity or 0),
            "frozen_qty": int(balance.frozen_qty or 0),
            "available_qty": int(balance.quantity or 0) - int(balance.frozen_qty or 0),
            "unit_cost": float(balance.unit_cost or 0),
            "updated_at": balance.updated_at,
        }
        for balance, warehouse, location in rows
    ]

    reserved = reservation.reserved_map(db, [product_id]).get(product_id, 0)
    actual = sum(row["actual_qty"] for row in balances) or int(product.stock_qty or 0)
    frozen = sum(row["frozen_qty"] for row in balances)
    pending_in = pending_in_map(db, [product_id]).get(product_id, 0)
    in_transit = transfer.in_transit_map(db).get(product_id, 0)
    last_move = last_move_map(db, [product_id]).get(product_id, {})

    logs = db.scalars(
        select(StockLog)
        .where(StockLog.product_id == product_id)
        .order_by(StockLog.id.desc())
        .limit(log_limit)
    ).all()
    return {
        "product": {
            "id": product.id,
            "sku": product.sku,
            "name": product.name,
            "category": product.category,
            "product_type": product.product_type,
            "spec": product.spec,
            "unit": product.unit,
            "barcode": product.barcode,
            "batch_managed": product.batch_managed,
            "safety_stock": product.safety_stock,
        },
        "summary": {
            "actual_qty": actual,
            "reserved_qty": reserved,
            "frozen_qty": frozen,
            "available_qty": actual - reserved - frozen,
            "pending_in_qty": pending_in,
            "pending_out_qty": reserved,
            "in_transit_qty": in_transit,
            "safety_stock": product.safety_stock,
            "shortage_qty": max(int(product.safety_stock or 0) - (actual - reserved - frozen), 0),
            "last_in_at": last_move.get("last_in_at"),
            "last_out_at": last_move.get("last_out_at"),
        },
        "balances": balances,
        "logs": [
            {
                "id": log.id,
                "change_type": log.change_type,
                "biz_type": log.biz_type,
                "ref_no": log.ref_no,
                "batch_no": log.batch_no,
                "change_qty": log.change_qty,
                "stock_before": log.stock_before,
                "stock_after": log.stock_after,
                "reason": log.reason,
                "created_by": log.created_by,
                "created_at": log.created_at,
            }
            for log in logs
        ],
    }
