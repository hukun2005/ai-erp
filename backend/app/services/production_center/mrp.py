"""BOM 展开与动态 MRP：多级展开、净需求、缺料与采购建议。

原则：采购在途只有在「有明确到货日期且已确认」时才允许从净需求中扣减；
本仓库没有采购承诺到货日期字段，因此默认只展示在途，不当作确定可用库存。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    BillOfMaterials,
    BomItem,
    Product,
    ProductionMaterial,
    ProductionOrder,
    PurchaseOrder,
    PurchaseOrderItem,
    StockBalance,
    Supplier,
)
from .common import money, round_qty

MAX_BOM_DEPTH = 6


def active_bom(db: Session, product_id: int) -> Optional[BillOfMaterials]:
    return db.scalar(
        select(BillOfMaterials)
        .options(selectinload(BillOfMaterials.items).selectinload(BomItem.product))
        .where(BillOfMaterials.product_id == product_id)
        .where(BillOfMaterials.status == "active")
        .order_by(BillOfMaterials.id.desc())
    )


def stock_on_hand(db: Session, product_id: int, warehouse_id: Optional[int] = None) -> float:
    stmt = select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
        StockBalance.product_id == product_id
    )
    if warehouse_id:
        stmt = stmt.where(StockBalance.warehouse_id == warehouse_id)
    return round_qty(db.scalar(stmt) or 0)


def in_transit(db: Session, product_id: int) -> float:
    """已下单未入库的采购在途数量（仅作参考，不当作按期可用）。"""
    total = db.scalar(
        select(func.coalesce(func.sum(PurchaseOrderItem.quantity), 0))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrderItem.product_id == product_id)
        .where(PurchaseOrder.status.in_(["ordered", "pending"]))
    )
    return round_qty(total or 0)


def explode(
    db: Session,
    product_id: int,
    quantity: float,
    *,
    level: int = 1,
    path: Optional[List[int]] = None,
    result: Optional[Dict[int, dict]] = None,
    warnings: Optional[List[str]] = None,
) -> dict:
    """按有效 BOM 递归展开，返回叶级原料需求与缺 BOM 提示。

    半成品（本身有启用 BOM 的成品）继续向下展开，原材料作为叶节点汇总。
    成环或超过层级上限时停止并给出警告，绝不静默死循环。
    """
    path = path or []
    result = result if result is not None else {}
    warnings = warnings if warnings is not None else []
    if product_id in path:
        warnings.append(f"BOM 存在循环引用（商品 {product_id}），已停止展开该分支")
        return {"items": list(result.values()), "warnings": warnings}
    if level > MAX_BOM_DEPTH:
        warnings.append(f"BOM 层级超过 {MAX_BOM_DEPTH} 层，已停止继续展开")
        return {"items": list(result.values()), "warnings": warnings}

    bom = active_bom(db, product_id)
    product = db.get(Product, product_id)
    if not bom or not bom.items:
        warnings.append(
            f"{product.name if product else product_id} 没有启用的 BOM，无法计算其下属用料"
        )
        return {"items": list(result.values()), "warnings": warnings}

    base = float(bom.base_qty or 1) or 1.0
    for item in bom.items:
        child = db.get(Product, item.product_id)
        need = round_qty(quantity * float(item.quantity or 0) / base)
        if need <= 0:
            continue
        child_bom = active_bom(db, item.product_id)
        if child_bom and child_bom.items and level < MAX_BOM_DEPTH:
            explode(
                db,
                item.product_id,
                need,
                level=level + 1,
                path=path + [product_id],
                result=result,
                warnings=warnings,
            )
            continue
        row = result.setdefault(
            item.product_id,
            {
                "product_id": item.product_id,
                "product_name": child.name if child else "",
                "product_sku": child.sku if child else "",
                "unit": child.unit if child else "",
                "required_qty": 0.0,
                "level": level,
                "bom_no": bom.bom_no,
                "bom_version": bom.version,
            },
        )
        row["required_qty"] = round_qty(row["required_qty"] + need)
        row["level"] = min(row["level"], level)
    return {"items": list(result.values()), "warnings": warnings}


def _allocated_for_others(db: Session, product_id: int, production_id: int) -> float:
    from ...models import ProductionMaterialAllocation

    total = db.scalar(
        select(func.coalesce(func.sum(ProductionMaterialAllocation.quantity), 0))
        .where(ProductionMaterialAllocation.product_id == product_id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
        .where(ProductionMaterialAllocation.production_id != production_id)
    )
    return round_qty(total or 0)


def requirements(db: Session, order: ProductionOrder) -> List[dict]:
    """某工单的物料需求与缺料：只用真实库存、预留、领料与在途数据。"""
    rows: List[dict] = []
    for material in order.materials:
        product = material.product
        required = round_qty(material.required_qty)
        issued = round_qty(material.issued_qty)
        overissued = round_qty(material.overissue_issued_qty)
        allocated = round_qty(material.allocated_qty)
        on_hand = stock_on_hand(db, product.id)
        others = _allocated_for_others(db, product.id, order.id)
        safety = round_qty(product.safety_stock if product else 0)
        transit = in_transit(db, product.id)
        free = max(on_hand - others - safety, 0.0)
        remaining = round_qty(required - issued - overissued)
        net = max(round_qty(remaining + safety - free), 0.0)
        shortage = max(round_qty(remaining - on_hand - allocated), 0.0)
        rows.append(
            {
                "material_id": material.id,
                "product_id": product.id,
                "product_name": product.name,
                "product_sku": product.sku,
                "unit": product.unit,
                "required_qty": required,
                "issued_qty": issued,
                "overissue_issued_qty": overissued,
                "allocated_qty": allocated,
                "remaining_qty": remaining,
                "stock_on_hand": on_hand,
                "other_allocated": others,
                "safety_stock": safety,
                "free_stock": free,
                "in_transit": transit,
                "net_required": net,
                "shortage": shortage,
                "status": "shortage" if shortage > 0 else ("allocated" if allocated > 0 else "ok"),
            }
        )
    return rows


def order_readiness(db: Session, order: ProductionOrder) -> dict:
    rows = requirements(db, order)
    shortages = [row for row in rows if row["shortage"] > 0]
    total_required = sum(row["required_qty"] for row in rows)
    total_ready = sum(min(row["required_qty"], row["issued_qty"] + row["overissue_issued_qty"] + row["free_stock"]) for row in rows)
    return {
        "production_id": order.id,
        "order_no": order.order_no,
        "ready": not shortages,
        "readiness_rate": round(total_ready / total_required * 100, 1) if total_required else 100.0,
        "items": rows,
        "shortages": [
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "shortage": row["shortage"],
                "required_qty": row["required_qty"],
                "stock_on_hand": row["stock_on_hand"],
            }
            for row in shortages
        ],
    }


def active_orders(db: Session) -> List[ProductionOrder]:
    return list(
        db.scalars(
            select(ProductionOrder)
            .options(
                selectinload(ProductionOrder.materials).selectinload(ProductionMaterial.product),
                selectinload(ProductionOrder.product),
            )
            .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
            .order_by(ProductionOrder.priority.desc(), ProductionOrder.id)
        ).all()
    )


def shortages(db: Session) -> List[dict]:
    """全局缺料分析：按工单优先级汇总，影响面包含客户订单号。"""
    result: List[dict] = []
    for order in active_orders(db):
        ready = order_readiness(db, order)
        if ready["ready"]:
            continue
        result.append(
            {
                "production_id": order.id,
                "order_no": order.order_no,
                "product_id": order.product_id,
                "product_name": order.product.name if order.product else "",
                "quantity": order.quantity,
                "priority": int(order.priority or 5),
                "plan_start": order.plan_start,
                "plan_end": order.plan_end,
                "source_type": order.source_type,
                "source_no": order.source_no,
                "line_name": order.line.name if order.line else "",
                "shortages": ready["shortages"],
                "readiness_rate": ready["readiness_rate"],
            }
        )
    return result


def _last_purchase(db: Session, product_id: int) -> Optional[PurchaseOrderItem]:
    return db.scalar(
        select(PurchaseOrderItem)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.order_id)
        .where(PurchaseOrderItem.product_id == product_id)
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrderItem.id.desc())
        .limit(1)
    )


def purchase_suggestions(db: Session) -> List[dict]:
    """缺料 → 采购建议：推荐供应商只依据历史采购记录，数据不足时明确标注。"""
    aggregated: Dict[int, dict] = {}
    for row in shortages(db):
        for item in row["shortages"]:
            entry = aggregated.setdefault(
                item["product_id"],
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"],
                    "shortage": 0.0,
                    "affect_orders": [],
                    "needed_by": None,
                },
            )
            entry["shortage"] = round_qty(entry["shortage"] + item["shortage"])
            entry["affect_orders"].append(row["order_no"])
            if row["plan_start"] and (
                entry["needed_by"] is None or row["plan_start"] < entry["needed_by"]
            ):
                entry["needed_by"] = row["plan_start"]

    suggestions: List[dict] = []
    for entry in aggregated.values():
        product = db.get(Product, entry["product_id"])
        last = _last_purchase(db, entry["product_id"])
        supplier = db.get(Supplier, last.order.supplier_id) if last and last.order else None
        unit_price = float(last.unit_price or 0) if last else float(
            product.cost_price if product else 0
        )
        suggestions.append(
            {
                **entry,
                "unit": product.unit if product else "",
                "supplier_id": supplier.id if supplier else None,
                "supplier_name": supplier.name if supplier else "",
                "last_price": money(unit_price),
                "estimated_cost": money(unit_price * entry["shortage"]),
                "lead_time": "数据不足（系统未记录承诺到货日期）" if not last else "",
                "on_time_rate": None,
                "quality_rate": None,
                "basis": "历史最近一次采购价与供应商" if last else "无采购历史，采用商品参考成本",
                "note": "采购建议仅为需求计算，正式采购订单需人工确认并走审批",
            }
        )
    suggestions.sort(key=lambda row: (-row["shortage"], row["product_name"]))
    return suggestions


def supplier_performance(db: Session) -> List[dict]:
    """供应商表现：只统计系统真实记录，没有到货日期就不虚构准时率。"""
    suppliers = db.scalars(select(Supplier).order_by(Supplier.id)).all()
    result: List[dict] = []
    for supplier in suppliers:
        orders = db.scalars(
            select(PurchaseOrder).where(PurchaseOrder.supplier_id == supplier.id)
        ).all()
        if not orders:
            continue
        total_amount = sum(float(order.total_amount or 0) for order in orders)
        ordered = [order for order in orders if order.status in ("ordered", "received")]
        received = [order for order in orders if order.status == "received"]
        delayed_known = 0
        on_time_known = 0
        result.append(
            {
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "order_count": len(orders),
                "ordered_count": len(ordered),
                "received_count": len(received),
                "total_amount": money(total_amount),
                "on_time_rate": round(on_time_known / (on_time_known + delayed_known) * 100, 1)
                if (on_time_known + delayed_known)
                else None,
                "quality_rate": None,
                "delay_days": None,
                "data_note": "系统未记录承诺到货日期与质检结果，准时率/合格率暂无真实数据"
                if not (on_time_known + delayed_known)
                else "",
            }
        )
    result.sort(key=lambda row: (-row["order_count"], row["supplier_name"]))
    return result


def build_materials_from_bom(
    db: Session, order: ProductionOrder, bom: BillOfMaterials
) -> List[ProductionMaterial]:
    """按 BOM 生成工单用料（多级 BOM 展开到叶级原料），返回待落库的用料行。"""
    if not bom.items:
        raise HTTPException(status_code=400, detail="BOM 没有用料明细，无法生成工单用料")
    exploded = explode(db, bom.product_id, float(order.quantity))
    if not exploded["items"]:
        raise HTTPException(
            status_code=400,
            detail="；".join(exploded["warnings"]) or "BOM 展开后没有任何可用原料",
        )
    return [
        ProductionMaterial(
            product_id=item["product_id"],
            required_qty=round_qty(item["required_qty"]),
            issued_qty=0,
        )
        for item in exploded["items"]
    ]
