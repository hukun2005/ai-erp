"""生产工单生命周期与销售订单生产需求分配（MTO / MTS / 混合）。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    BillOfMaterials,
    Product,
    ProductionOrder,
    ProductionPolicy,
    SalesOrder,
    SalesOrderItem,
    StockReservation,
    Warehouse,
)
from ...utils import gen_order_no
from . import legacy_release, materials
from .common import parse_dt, round_qty
from .mrp import active_bom, assert_bom_acyclic, build_materials_from_bom, explode, stock_context

STRATEGIES = ("mto", "mts", "hybrid")


def policy_for(db: Session, product_id: int) -> dict:
    """产品生产策略；没有配置时返回安全默认值（按订单生产、不提前备货）。"""
    row = db.scalar(select(ProductionPolicy).where(ProductionPolicy.product_id == product_id))
    if not row:
        product = db.get(Product, product_id)
        return {
            "product_id": product_id,
            "product_name": product.name if product else "",
            "strategy": "mto",
            "allow_early": True,
            "safety_stock": float(product.safety_stock or 0) if product else 0.0,
            "min_stock": 0.0,
            "max_stock": 0.0,
            "reorder_point": float(product.safety_stock or 0) if product else 0.0,
            "target_stock": 0.0,
            "min_batch": 0.0,
            "max_batch": 0.0,
            "lead_days": 0,
            "default_line_id": None,
            "default_line_name": "",
            "configured": False,
        }
    return {
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "strategy": row.strategy,
        "allow_early": bool(row.allow_early),
        "safety_stock": float(row.safety_stock or 0),
        "min_stock": float(row.min_stock or 0),
        "max_stock": float(row.max_stock or 0),
        "reorder_point": float(row.reorder_point or 0),
        "target_stock": float(row.target_stock or 0),
        "min_batch": float(row.min_batch or 0),
        "max_batch": float(row.max_batch or 0),
        "lead_days": int(row.lead_days or 0),
        "default_line_id": row.default_line_id,
        "default_line_name": row.default_line.name if row.default_line else "",
        "configured": True,
    }


def upsert_policy(db: Session, product_id: int, payload: dict, user) -> dict:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="产品不存在")
    strategy = str(payload.get("strategy") or "mto")
    if strategy not in STRATEGIES:
        raise HTTPException(status_code=400, detail="生产策略只能是 mto / mts / hybrid")
    row = db.scalar(select(ProductionPolicy).where(ProductionPolicy.product_id == product_id))
    if not row:
        row = ProductionPolicy(product_id=product_id)
        db.add(row)
    row.strategy = strategy
    row.allow_early = bool(payload.get("allow_early", True))
    for field in (
        "safety_stock",
        "min_stock",
        "max_stock",
        "reorder_point",
        "target_stock",
        "min_batch",
        "max_batch",
    ):
        if payload.get(field) is not None:
            setattr(row, field, float(payload[field]))
    if payload.get("lead_days") is not None:
        row.lead_days = int(payload["lead_days"])
    if payload.get("default_line_id") is not None:
        row.default_line_id = int(payload["default_line_id"]) or None
    row.remark = str(payload.get("remark") or "")[:2000]
    row.updated_by = user.username
    db.commit()
    return policy_for(db, product_id)


def create_work_order(
    db: Session,
    *,
    product_id: int,
    quantity: float,
    warehouse_id: int,
    user,
    bom_id: Optional[int] = None,
    priority: int = 5,
    source_type: str = "manual",
    source_no: str = "",
    plan_start: Optional[datetime] = None,
    plan_end: Optional[datetime] = None,
    remark: str = "",
    status: str = "draft",
) -> ProductionOrder:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=400, detail="产出成品不存在")
    if not db.get(Warehouse, warehouse_id):
        raise HTTPException(status_code=400, detail="入库仓库不存在")
    qty = round_qty(quantity)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="生产数量必须大于 0")
    bom = db.get(BillOfMaterials, bom_id) if bom_id else active_bom(db, product_id)
    if not bom:
        raise HTTPException(status_code=400, detail="该成品没有启用的 BOM，无法生成生产工单")
    assert_bom_acyclic(db, bom.product_id, bom=bom, context="生成生产工单用料")
    policy = policy_for(db, product_id)
    order = ProductionOrder(
        order_no=gen_order_no(db, ProductionOrder, "MO"),
        product_id=product_id,
        bom_id=bom.id,
        quantity=int(qty) if abs(qty - round(qty)) < 0.0001 else qty,
        warehouse_id=warehouse_id,
        status=status if status in ("draft", "planned") else "draft",
        strategy=policy["strategy"],
        priority=max(1, min(int(priority or 5), 10)),
        source_type=source_type[:20],
        source_no=(source_no or "")[:40],
        plan_start=parse_dt(plan_start),
        plan_end=parse_dt(plan_end),
        bom_version=bom.version or "",
        remark=(remark or "")[:2000],
        created_by=user.username,
    )
    db.add(order)
    db.flush()
    for material in build_materials_from_bom(db, order, bom):
        order.materials.append(material)
    db.commit()
    db.refresh(order)
    return order


def release_work_order(
    db: Session, order: ProductionOrder, user, *, legacy: bool = False
) -> ProductionOrder:
    """下达工单：固化 BOM 版本与用料；后续正式 BOM 变更不影响本工单。

    legacy=True 只供旧 `/api/production-orders` 兼容入口使用，沿用旧页面的
    工序、BOM 快照、来源关联与成本语义；新生产协同中心使用默认分支。
    """
    if legacy:
        return legacy_release.release_work_order_legacy(db, order, user)
    if order.status not in ("draft", "planned"):
        raise HTTPException(status_code=400, detail="只有草稿或已排程工单可以下达")
    bom = db.get(BillOfMaterials, order.bom_id) if order.bom_id else active_bom(db, order.product_id)
    if not bom:
        raise HTTPException(status_code=400, detail="工单没有可用 BOM，无法下达")
    assert_bom_acyclic(db, bom.product_id, bom=bom, context="生产下达")
    if abs(float(bom.base_qty or 1) - 1.0) > 0.0001 and not order.materials:
        raise HTTPException(status_code=400, detail="BOM 基准产出不为 1 时需先展开用料")
    if not order.materials:
        for material in build_materials_from_bom(db, order, bom):
            order.materials.append(material)
    order.bom_id = bom.id
    order.bom_version = bom.version or ""
    if not (order.bom_snapshot or "").strip():
        order.bom_snapshot = json.dumps(
            {
                "bom_id": bom.id,
                "bom_no": bom.bom_no,
                "version": bom.version or "",
                "base_qty": bom.base_qty,
                "audit_status": bom.audit_status,
                "cost_source": bom.cost_source,
                "items": [
                    {
                        "product_id": item.product_id,
                        "product_sku": item.product.sku if item.product else "",
                        "product_name": item.product.name if item.product else "",
                        "quantity": item.quantity,
                        "loss_rate": item.loss_rate,
                        "unit": item.unit,
                    }
                    for item in bom.items
                ],
                "locked_at": datetime.now().isoformat(),
            },
            ensure_ascii=False,
        )
    order.status = "released"
    order.released_at = datetime.now()
    db.commit()
    db.refresh(order)
    return order


def cancel_work_order(db: Session, order: ProductionOrder, user, reason: str = "") -> dict:
    if order.status == "completed":
        raise HTTPException(status_code=400, detail="已完工工单不能取消")
    if order.status == "cancelled":
        raise HTTPException(status_code=400, detail="工单已取消")
    result = materials.cancel_order_materials(db, order, user)
    order.status = "cancelled"
    order.cancelled_at = datetime.now()
    if reason:
        order.remark = (order.remark + f"；取消原因：{reason}")[:2000]
    db.commit()
    return result


def _reserved_by_others(db: Session, product_id: int, sales_order_id: int) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(StockReservation.quantity), 0))
        .where(StockReservation.product_id == product_id)
        .where(StockReservation.status == "active")
        .where(StockReservation.order_id != sales_order_id)
    )
    return int(total or 0)


def _wip_qty(db: Session, product_id: int) -> float:
    total = db.scalar(
        select(func.coalesce(func.sum(ProductionOrder.quantity), 0))
        .where(ProductionOrder.product_id == product_id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
    )
    return round_qty(total or 0)


def analyze_sales_order(db: Session, sales_order: SalesOrder) -> dict:
    """销售订单生产需求分析：库存、预留、在制、在途与缺口的真实计算。"""
    items: List[dict] = []
    context = stock_context(
        db, [item.product_id for item in sales_order.items if item.product]
    )
    for item in sales_order.items:
        product = item.product
        if not product:
            continue
        policy = policy_for(db, product.id)
        ctx = context.get(product.id, {})
        on_hand = int(ctx.get("actual_qty", 0))
        frozen = int(ctx.get("frozen_qty", 0))
        reserved_others = _reserved_by_others(db, product.id, sales_order.id)
        safety = float(policy["safety_stock"] or 0)
        allocatable = max(on_hand - frozen - reserved_others, 0)
        usable = max(allocatable - safety, 0) if item.quantity <= allocatable else allocatable
        deliver_now = min(int(item.quantity), int(usable))
        need = max(int(item.quantity) - deliver_now, 0)
        if policy["strategy"] == "mts" and policy["min_batch"]:
            need = max(need, int(policy["min_batch"])) if need > 0 else 0
        wip = _wip_qty(db, product.id)
        shortage_stock = max(int(item.quantity) - allocatable, 0)
        items.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "product_sku": product.sku,
                "quantity": int(item.quantity),
                "stock_on_hand": on_hand,
                "frozen_qty": frozen,
                "reserved_by_others": reserved_others,
                "available_qty": int(ctx.get("available_qty", 0)),
                "pending_in_qty": int(ctx.get("pending_in_qty", 0)),
                "safety_stock": safety,
                "deliver_now": deliver_now,
                "need_produce": need,
                "wip_qty": wip,
                "strategy": policy["strategy"],
                "lead_days": policy["lead_days"],
                "uses_safety_stock": bool(item.quantity > allocatable - safety and item.quantity > 0),
                "stock_shortage": shortage_stock,
                "estimated_start": datetime.now() + timedelta(days=0),
                "estimated_finish": datetime.now()
                + timedelta(days=int(policy["lead_days"] or 0)),
                "risk": "缺料" if need > 0 and not active_bom(db, product.id) else "",
            }
        )
    return {
        "sales_order_id": sales_order.id,
        "order_no": sales_order.order_no,
        "customer_name": sales_order.customer.name if sales_order.customer else "",
        "order_date": sales_order.order_date,
        "status": sales_order.status,
        "items": items,
        "need_produce_total": sum(row["need_produce"] for row in items),
        "deliver_now_total": sum(row["deliver_now"] for row in items),
        "note": "待生产数量 = 订单需求 − 可分配成品库存；安全库存默认不占用，加急需审批",
    }


def create_from_sales(
    db: Session,
    sales_order: SalesOrder,
    user,
    *,
    product_ids: Optional[List[int]] = None,
    warehouse_id: Optional[int] = None,
    priority: int = 6,
    dry_run: bool = False,
) -> dict:
    """按分析结果创建生产工单；同一销售订单同一产品不重复建未完工工单。"""
    analysis = analyze_sales_order(db, sales_order)
    created: List[dict] = []
    skipped: List[dict] = []
    for row in analysis["items"]:
        if product_ids and row["product_id"] not in product_ids:
            continue
        if row["need_produce"] <= 0:
            skipped.append({**row, "reason": "库存可覆盖，无需生产"})
            continue
        existing = db.scalar(
            select(ProductionOrder)
            .where(ProductionOrder.source_type == "sales")
            .where(ProductionOrder.source_no == sales_order.order_no)
            .where(ProductionOrder.product_id == row["product_id"])
            .where(ProductionOrder.status.in_(["draft", "planned", "released", "in_progress"]))
        )
        if existing:
            skipped.append({**row, "reason": f"已存在未完工工单 {existing.order_no}"})
            continue
        if not active_bom(db, row["product_id"]):
            skipped.append({**row, "reason": "缺少启用 BOM，无法生产"})
            continue
        if dry_run:
            created.append({**row, "dry_run": True})
            continue
        target_warehouse = warehouse_id or db.scalar(
            select(Warehouse.id).where(Warehouse.is_active == True).order_by(Warehouse.id)  # noqa: E712
        )
        order = create_work_order(
            db,
            product_id=row["product_id"],
            quantity=row["need_produce"],
            warehouse_id=int(target_warehouse),
            user=user,
            priority=priority,
            source_type="sales",
            source_no=sales_order.order_no,
            remark=f"销售订单 {sales_order.order_no} 生产需求",
        )
        created.append({"order_id": order.id, "order_no": order.order_no, **row})
    return {"analysis": analysis, "created": created, "skipped": skipped}


def stock_replenishment_suggestions(db: Session) -> List[dict]:
    """MTS / 混合策略的备货建议：目标库存 − 现有 − 在制；没有策略或目标时不给建议。"""
    rows: List[dict] = []
    policies = db.scalars(
        select(ProductionPolicy)
        .options(selectinload(ProductionPolicy.product))
        .where(ProductionPolicy.strategy.in_(["mts", "hybrid"]))
    ).all()
    for policy in policies:
        product = policy.product
        if not product:
            continue
        on_hand = int(product.stock_qty or 0)
        wip = _wip_qty(db, product.id)
        target = float(policy.target_stock or policy.max_stock or 0)
        reorder = float(policy.reorder_point or policy.safety_stock or 0)
        if target <= 0:
            continue
        gap = round_qty(target - on_hand - wip)
        if gap <= 0:
            continue
        if on_hand > reorder and gap < float(policy.min_batch or 0):
            continue
        suggest = max(gap, float(policy.min_batch or 0))
        if policy.max_batch:
            suggest = min(suggest, float(policy.max_batch))
        rows.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "strategy": policy.strategy,
                "on_hand": on_hand,
                "wip": wip,
                "target_stock": target,
                "reorder_point": reorder,
                "suggest_qty": round_qty(suggest),
                "reason": "低于目标库存，建议补货生产" if on_hand <= reorder else "低于目标库存",
                "allow_early": bool(policy.allow_early),
                "lead_days": int(policy.lead_days or 0),
            }
        )
    rows.sort(key=lambda row: (-row["suggest_qty"], row["product_name"]))
    return rows


def demand_forecast_hint(db: Session, product_id: int, days: int = 30) -> dict:
    """复用现有需求预测服务；数据不足时如实返回低置信度，不编造销量。"""
    from .. import demand_forecast

    try:
        result = demand_forecast.forecast_product(db, product_id, horizon_days=days)
    except Exception:  # noqa: BLE001 - 预测只是辅助，不能阻断生产业务
        return {"available": False, "note": "需求预测暂不可用，生产计划不受影响"}
    if not result:
        return {"available": False, "note": "历史销量不足，暂不给出预测"}
    return {"available": True, "forecast": result}
