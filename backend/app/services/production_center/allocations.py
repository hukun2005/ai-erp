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
    Product,
    ProductionMaterial,
    ProductionMaterialAllocation,
    ProductionOrder,
    StockBalance,
    StorageLocation,
    Warehouse,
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


def _recommend_stock_location(
    db: Session,
    product_id: int,
    preferred_warehouse_id: Optional[int] = None,
    preferred_location_id: Optional[int] = None,
) -> dict:
    """推荐备料仓库/库位/批次：优先 BOM/工单默认仓，其次库存最集中的仓库，批次按先进先出。"""
    balances = db.scalars(
        select(StockBalance)
        .where(StockBalance.product_id == product_id)
        .where(StockBalance.quantity > 0)
        .order_by(StockBalance.id)
    ).all()
    if not balances:
        return {
            "recommended_warehouse_id": preferred_warehouse_id,
            "recommended_warehouse_name": "",
            "recommended_location_id": preferred_location_id,
            "recommended_location_code": "",
            "recommended_location_name": "",
            "recommended_batch_no": "",
            "recommended_available_qty": 0.0,
        }
    chosen = None
    if preferred_warehouse_id:
        in_warehouse = [row for row in balances if row.warehouse_id == preferred_warehouse_id]
        if in_warehouse:
            if preferred_location_id:
                chosen = next(
                    (row for row in in_warehouse if row.location_id == preferred_location_id), None
                )
            chosen = chosen or max(in_warehouse, key=lambda row: float(row.quantity or 0))
    if chosen is None:
        # 库存最集中的仓库优先；同仓库内取最早入库批次（先进先出）
        totals: dict = {}
        for row in balances:
            totals[row.warehouse_id] = totals.get(row.warehouse_id, 0.0) + float(row.quantity or 0)
        best_warehouse = max(totals, key=lambda wid: totals[wid])
        in_best = [row for row in balances if row.warehouse_id == best_warehouse]
        chosen = max(in_best, key=lambda row: float(row.quantity or 0))
    warehouse = db.get(Warehouse, chosen.warehouse_id)
    location = db.get(StorageLocation, chosen.location_id) if chosen.location_id else None
    return {
        "recommended_warehouse_id": chosen.warehouse_id,
        "recommended_warehouse_name": warehouse.name if warehouse else "",
        "recommended_location_id": chosen.location_id,
        "recommended_location_code": location.code if location else "",
        "recommended_location_name": location.name if location else "",
        "recommended_batch_no": chosen.batch_no or "",
        "recommended_available_qty": round_qty(
            sum(
                float(row.quantity or 0)
                for row in balances
                if row.warehouse_id == chosen.warehouse_id
                and (not chosen.location_id or row.location_id == chosen.location_id)
            )
        ),
    }


def _bom_item_defaults(order: ProductionOrder, product_id: int) -> tuple:
    bom = order.bom
    if bom:
        for item in bom.items:
            if item.product_id == product_id:
                return item.default_warehouse_id, item.default_location_id
    return None, None


def prep_tasks(db: Session, production_id: Optional[int] = None) -> List[dict]:
    """仓库备料任务：由工单用料与预留推导，带推荐仓库/批次/库位与备料进度。

    备料只建立/占用预留，不产生库存流水；正式领料过账后才扣减库存。
    """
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
        ready_count = partial_count = shortage_count = 0
        for item in readiness["items"]:
            shortage = float(shortage_map.get(item["product_id"], {}).get("shortage", 0))
            status = "待备料"
            if item["allocated_qty"] >= item["required_qty"] and item["required_qty"] > 0:
                status = "已齐套"
                ready_count += 1
            elif item["allocated_qty"] > 0:
                status = "部分备料"
                partial_count += 1
            if shortage > 0 and item["free_stock"] + item["allocated_qty"] < item["remaining_qty"]:
                status = "缺料"
                shortage_count += 1
            material = next(
                (m for m in order.materials if m.product_id == item["product_id"]), None
            )
            default_wh, default_loc = _bom_item_defaults(order, item["product_id"])
            preferred_wh = (
                (material.warehouse_id if material else None)
                or default_wh
                or order.warehouse_id
            )
            recommend = _recommend_stock_location(
                db, item["product_id"], preferred_wh, default_loc
            )
            pending = round_qty(max(item["remaining_qty"] - item["allocated_qty"], 0))
            prep_rate = (
                round(
                    min(float(item["allocated_qty"] or 0) / float(item["remaining_qty"]), 1) * 100,
                    1,
                )
                if float(item["remaining_qty"] or 0) > 0
                else 100.0
            )
            rows.append(
                {
                    **item,
                    "pending_qty": pending,
                    "prep_status": status,
                    **recommend,
                    "prep_progress": {
                        "required_qty": item["remaining_qty"],
                        "allocated_qty": item["allocated_qty"],
                        "issued_qty": item["issued_qty"],
                        "pending_qty": pending,
                        "shortage_qty": shortage,
                        "rate": prep_rate,
                    },
                }
            )
        total_items = len(rows)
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
                "prep_progress": {
                    "total_items": total_items,
                    "ready_items": ready_count,
                    "partial_items": partial_count,
                    "shortage_items": shortage_count,
                    "rate": round(
                        (ready_count + partial_count * 0.5) / total_items * 100, 1
                    )
                    if total_items
                    else 0.0,
                },
                "items": rows,
            }
        )
    return result


def prep_by_material(db: Session) -> List[dict]:
    """按物料集中备料视图：跨工单汇总待备料数量、缺料与推荐库位/批次。"""
    aggregated: dict = {}
    for order in prep_tasks(db):
        for item in order["items"]:
            pending = float(item["pending_qty"] or 0)
            shortage = float(item.get("shortage", 0) or 0)
            entry = aggregated.setdefault(
                item["product_id"],
                {
                    "product_id": item["product_id"],
                    "product_sku": item["product_sku"],
                    "product_name": item["product_name"],
                    "spec": item.get("spec", ""),
                    "unit": item["unit"],
                    "total_pending_qty": 0.0,
                    "total_shortage_qty": 0.0,
                    "allocated_qty": 0.0,
                    "recommended_warehouse_id": item.get("recommended_warehouse_id"),
                    "recommended_warehouse_name": item.get("recommended_warehouse_name", ""),
                    "recommended_location_id": item.get("recommended_location_id"),
                    "recommended_location_code": item.get("recommended_location_code", ""),
                    "recommended_location_name": item.get("recommended_location_name", ""),
                    "recommended_batch_no": item.get("recommended_batch_no", ""),
                    "recommended_available_qty": item.get("recommended_available_qty", 0),
                    "orders": [],
                },
            )
            entry["total_pending_qty"] = round_qty(entry["total_pending_qty"] + pending)
            entry["total_shortage_qty"] = round_qty(entry["total_shortage_qty"] + shortage)
            entry["allocated_qty"] = round_qty(
                entry["allocated_qty"] + float(item["allocated_qty"] or 0)
            )
            entry["orders"].append(
                {
                    "production_id": order["production_id"],
                    "order_no": order["order_no"],
                    "product_name": order["product_name"],
                    "plan_start": order["plan_start"],
                    "pending_qty": item["pending_qty"],
                    "prep_status": item["prep_status"],
                }
            )
    rows = list(aggregated.values())
    rows.sort(key=lambda row: (-row["total_shortage_qty"], -row["total_pending_qty"]))
    return rows


def batch_prepare(db: Session, payload: dict, user) -> dict:
    """批量/连续扫码备料：按工单逐项建立或累加预留，支持部分备料与缺料提示。

    备料≠正式领料：只占用可用量，不写库存流水、不扣减库存；事务一次性提交。
    """
    raw_items = payload.get("items") or []
    if not isinstance(raw_items, list) or not raw_items:
        raise HTTPException(status_code=400, detail="请扫描或选择要备料的物料明细")
    prepared: List[dict] = []
    failed: List[dict] = []
    order_cache: dict = {}
    for entry in raw_items:
        production_id = int(entry.get("production_id") or 0)
        product_id = int(entry.get("product_id") or 0)
        order = order_cache.get(production_id) or db.get(ProductionOrder, production_id)
        if not order:
            failed.append({"production_id": production_id, "product_id": product_id, "reason": "生产工单不存在"})
            continue
        order_cache[production_id] = order
        if order.status in ("completed", "cancelled"):
            failed.append({"production_id": production_id, "product_id": product_id, "reason": "已完工或已取消工单不能备料"})
            continue
        material = next((row for row in order.materials if row.product_id == product_id), None)
        if not material:
            failed.append({"production_id": production_id, "product_id": product_id, "reason": "该物料不在工单用料清单中"})
            continue
        readiness_item = next(
            (
                row
                for row in order_readiness(db, order)["items"]
                if row["product_id"] == product_id
            ),
            None,
        )
        pending = round_qty(
            max(
                float(readiness_item["remaining_qty"] - readiness_item["allocated_qty"]),
                0,
            )
            if readiness_item
            else float(material.required_qty or 0) - float(material.issued_qty or 0) - float(material.allocated_qty or 0)
        )
        requested = entry.get("quantity")
        qty = round_qty(requested if requested is not None else pending)
        if qty <= 0:
            failed.append(
                {
                    "production_id": production_id,
                    "product_id": product_id,
                    "product_name": material.product.name if material.product else "",
                    "reason": "该物料已备齐，无需重复备料",
                }
            )
            continue
        if pending > 0 and qty > pending:
            failed.append(
                {
                    "production_id": production_id,
                    "product_id": product_id,
                    "product_name": material.product.name if material.product else "",
                    "reason": f"备料数量 {qty:g} 超过工单待备料数量 {pending:g}",
                }
            )
            continue
        free = round_qty(available_stock(db, product_id) - _allocated_total(db, product_id))
        if free <= 0:
            failed.append(
                {
                    "production_id": production_id,
                    "product_id": product_id,
                    "product_name": material.product.name if material.product else "",
                    "shortage_qty": qty,
                    "reason": f"可用库存不足，当前可备料 0，缺料 {qty:g}",
                }
            )
            continue
        prepare_qty = min(qty, free)
        default_wh, default_loc = _bom_item_defaults(order, product_id)
        recommend = _recommend_stock_location(
            db,
            product_id,
            entry.get("warehouse_id")
            or material.warehouse_id
            or default_wh
            or order.warehouse_id,
            entry.get("location_id") or default_loc,
        )
        warehouse_id = entry.get("warehouse_id") or recommend.get("recommended_warehouse_id")
        location_id = entry.get("location_id") or recommend.get("recommended_location_id")
        batch_no = str(entry.get("batch_no") or recommend.get("recommended_batch_no") or "")[:60]
        existing = db.scalar(
            select(ProductionMaterialAllocation)
            .where(ProductionMaterialAllocation.production_id == order.id)
            .where(ProductionMaterialAllocation.product_id == product_id)
            .where(ProductionMaterialAllocation.status == "reserved")
            .where(ProductionMaterialAllocation.warehouse_id == warehouse_id)
            .where(ProductionMaterialAllocation.location_id == location_id)
            .where(ProductionMaterialAllocation.batch_no == batch_no)
        )
        if existing:
            existing.quantity = round_qty(float(existing.quantity or 0) + prepare_qty)
            row = existing
        else:
            row = ProductionMaterialAllocation(
                production_id=order.id,
                material_id=material.id,
                product_id=product_id,
                warehouse_id=warehouse_id,
                location_id=location_id,
                batch_no=batch_no,
                quantity=prepare_qty,
                status="locked" if entry.get("lock") else "reserved",
                demand_date=parse_dt(entry.get("demand_date") or order.plan_start),
                note=str(entry.get("note") or "批量备料")[:200],
                created_by=user.username,
            )
            db.add(row)
        material.allocated_qty = round_qty(float(material.allocated_qty or 0) + prepare_qty)
        db.flush()
        prepared.append(
            {
                "allocation_id": row.id,
                "production_id": order.id,
                "order_no": order.order_no,
                "product_id": product_id,
                "product_name": material.product.name if material.product else "",
                "requested_qty": qty,
                "prepared_qty": prepare_qty,
                "shortage_qty": round_qty(qty - prepare_qty),
                "partial": prepare_qty < qty,
                "warehouse_id": warehouse_id,
                "warehouse_name": recommend.get("recommended_warehouse_name", ""),
                "location_id": location_id,
                "batch_no": batch_no,
                "status": row.status,
                "note": (
                    f"库存仅可备 {prepare_qty:g}，缺料 {qty - prepare_qty:g}"
                    if prepare_qty < qty
                    else "已备料（预留占用，未扣库存）"
                ),
            }
        )
    if not prepared and failed:
        raise HTTPException(status_code=400, detail="；".join(row["reason"] for row in failed[:5]))
    db.commit()
    return {
        "prepared": prepared,
        "failed": failed,
        "summary": {
            "prepared_count": len(prepared),
            "failed_count": len(failed),
            "prepared_qty": round_qty(sum(row["prepared_qty"] for row in prepared)),
            "shortage_qty": round_qty(sum(row["shortage_qty"] for row in prepared)),
        },
        "note": "备料只占用可用量并生成预留，不扣减库存；正式领料过账后才扣减库存",
    }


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
