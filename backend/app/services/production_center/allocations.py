"""全局物料分配与仓库备料任务。

预留只占用可用量，不产生库存流水；只有正式领料/超领发料才扣减仓库库存。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    ProductionMaterial,
    ProductionMaterialAllocation,
    ProductionOrder,
    StockBalance,
)
from .common import parse_dt, round_qty
from .mrp import available_stock, order_readiness, shortages


def _allocated_total(db: Session, product_id: int, exclude_id: Optional[int] = None) -> float:
    stmt = (
        select(func.coalesce(func.sum(ProductionMaterialAllocation.quantity), 0))
        .where(ProductionMaterialAllocation.product_id == product_id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
    )
    if exclude_id:
        stmt = stmt.where(ProductionMaterialAllocation.id != exclude_id)
    return round_qty(db.scalar(stmt) or 0)


def list_allocations(db: Session, production_id: Optional[int] = None) -> List[dict]:
    stmt = (
        select(ProductionMaterialAllocation)
        .order_by(ProductionMaterialAllocation.id.desc())
        .limit(300)
    )
    if production_id:
        stmt = stmt.where(ProductionMaterialAllocation.production_id == production_id)
    rows = db.scalars(stmt).all()
    orders = {
        order.id: order
        for order in db.scalars(
            select(ProductionOrder).where(
                ProductionOrder.id.in_([row.production_id for row in rows] or [0])
            )
        ).all()
    }
    return [
        {
            "id": row.id,
            "production_id": row.production_id,
            "order_no": orders[row.production_id].order_no if row.production_id in orders else "",
            "product_id": row.product_id,
            "product_name": row.product.name if row.product else "",
            "warehouse_id": row.warehouse_id,
            "location_id": row.location_id,
            "batch_no": row.batch_no,
            "quantity": round_qty(row.quantity),
            "status": row.status,
            "demand_date": row.demand_date,
            "note": row.note,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def create_allocation(db: Session, payload: dict, user) -> ProductionMaterialAllocation:
    order = db.get(ProductionOrder, int(payload.get("production_id") or 0))
    if not order:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    if order.status in ("completed", "cancelled"):
        raise HTTPException(status_code=400, detail="已完工或已取消工单不能预留物料")
    product_id = int(payload.get("product_id") or 0)
    material = next((row for row in order.materials if row.product_id == product_id), None)
    if not material:
        raise HTTPException(status_code=400, detail="该原料不在工单用料清单中")
    qty = round_qty(payload.get("quantity") or 0)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="预留数量必须大于 0")
    free = round_qty(available_stock(db, product_id) - _allocated_total(db, product_id))
    if qty > free:
        raise HTTPException(
            status_code=400, detail=f"可用量不足：未被预留的库存仅 {max(free, 0):g}，本次预留 {qty:g}"
        )
    row = ProductionMaterialAllocation(
        production_id=order.id,
        material_id=material.id,
        product_id=product_id,
        warehouse_id=payload.get("warehouse_id"),
        location_id=payload.get("location_id"),
        batch_no=str(payload.get("batch_no") or "")[:60],
        quantity=qty,
        status="locked" if payload.get("lock") else "reserved",
        demand_date=parse_dt(payload.get("demand_date")),
        note=str(payload.get("note") or "")[:200],
        created_by=user.username,
    )
    db.add(row)
    material.allocated_qty = round_qty(material.allocated_qty + qty)
    db.commit()
    db.refresh(row)
    return row


def release_allocation(db: Session, allocation_id: int, user) -> dict:
    row = db.get(ProductionMaterialAllocation, allocation_id)
    if not row:
        raise HTTPException(status_code=404, detail="物料预留不存在")
    if row.status not in ("reserved", "locked"):
        raise HTTPException(status_code=400, detail="该预留已释放或已领用")
    row.status = "released"
    material = (
        db.get(ProductionMaterial, row.material_id)
        if row.material_id
        else db.scalar(
            select(ProductionMaterial)
            .where(ProductionMaterial.production_id == row.production_id)
            .where(ProductionMaterial.product_id == row.product_id)
        )
    )
    if material:
        material.allocated_qty = round_qty(max(float(material.allocated_qty or 0) - float(row.quantity or 0), 0))
    db.commit()
    return {"id": row.id, "status": row.status}


def prep_tasks(db: Session, production_id: Optional[int] = None) -> List[dict]:
    """仓库备料任务：由工单用料与预留推导，不产生库存流水。"""
    stmt = (
        select(ProductionOrder)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .order_by(ProductionOrder.priority.desc(), ProductionOrder.plan_start, ProductionOrder.id)
    )
    if production_id:
        stmt = stmt.where(ProductionOrder.id == production_id)
    orders = db.scalars(stmt).all()
    result: List[dict] = []
    for order in orders:
        readiness = order_readiness(db, order)
        shortage_map = {row["product_id"]: row for row in readiness["shortages"]}
        rows = []
        for item in readiness["items"]:
            shortage = float(shortage_map.get(item["product_id"], {}).get("shortage", 0))
            status = "待备料"
            if item["allocated_qty"] >= item["required_qty"] and item["required_qty"] > 0:
                status = "已齐套"
            elif item["allocated_qty"] > 0:
                status = "部分备料"
            if shortage > 0 and item["free_stock"] + item["allocated_qty"] < item["remaining_qty"]:
                status = "缺料"
            rows.append(
                {
                    **item,
                    "pending_qty": round_qty(max(item["remaining_qty"] - item["allocated_qty"], 0)),
                    "prep_status": status,
                }
            )
        result.append(
            {
                "production_id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "quantity": float(order.quantity or 0),
                "line_name": order.line.name if order.line else "",
                "bom_version": order.bom_version,
                "plan_start": order.plan_start,
                "status": order.status,
                "ready": readiness["ready"],
                "readiness_rate": readiness["readiness_rate"],
                "items": rows,
            }
        )
    return result


def allocation_board(db: Session) -> dict:
    """物料分配总览：现存量、预留、可用与缺料工单。"""
    rows = db.execute(
        select(StockBalance.product_id, func.sum(StockBalance.quantity)).group_by(
            StockBalance.product_id
        )
    ).all()
    on_hand = {row[0]: round_qty(row[1]) for row in rows}
    allocated_rows = db.execute(
        select(
            ProductionMaterialAllocation.product_id,
            func.sum(ProductionMaterialAllocation.quantity),
        )
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
        .group_by(ProductionMaterialAllocation.product_id)
    ).all()
    allocated = {row[0]: round_qty(row[1]) for row in allocated_rows}
    product_ids = sorted(set(on_hand) | set(allocated))
    from ...models import Product

    products = {
        product.id: product
        for product in db.scalars(
            select(Product).where(Product.id.in_(product_ids or [0]))
        ).all()
    }
    return {
        "items": [
            {
                "product_id": product_id,
                "product_name": products[product_id].name if product_id in products else "",
                "on_hand": on_hand.get(product_id, 0),
                "allocated": allocated.get(product_id, 0),
                "free": round_qty(on_hand.get(product_id, 0) - allocated.get(product_id, 0)),
            }
            for product_id in product_ids
        ],
        "shortage_orders": shortages(db),
        "updated_at": datetime.now(),
    }
