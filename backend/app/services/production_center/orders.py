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
    OutboundItem,
    OutboundOrder,
    Product,
    ProductionChangeRequest,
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
    """未完工在制/已计划数量（含已创建草稿工单），用于防止需求重复计算。"""
    total = db.scalar(
        select(func.coalesce(func.sum(ProductionOrder.quantity), 0))
        .where(ProductionOrder.product_id == product_id)
        .where(ProductionOrder.status.in_(["draft", "planned", "released", "in_progress"]))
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
        reserved_all = int(ctx.get("reserved_qty", 0))
        reserved_others = _reserved_by_others(db, product.id, sales_order.id)
        safety = float(policy["safety_stock"] or 0)
        allocatable = max(on_hand - frozen - reserved_others, 0)
        usable = max(allocatable - safety, 0) if item.quantity <= allocatable else allocatable
        deliver_now = min(int(item.quantity), int(usable))
        gross_need = max(int(item.quantity) - deliver_now, 0)
        wip = _wip_qty(db, product.id)
        # 防重复计算：尚未完工的在制工单数量已覆盖的部分不再重复生成需求
        need = max(gross_need - wip, 0)
        if policy["strategy"] == "mts" and policy["min_batch"]:
            need = max(need, int(policy["min_batch"])) if need > 0 else 0
        shortage_stock = max(int(item.quantity) - allocatable, 0)
        items.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "product_sku": product.sku,
                "quantity": int(item.quantity),
                "stock_on_hand": on_hand,
                "frozen_qty": frozen,
                "reserved_qty": reserved_all,
                "reserved_by_others": reserved_others,
                "available_qty": int(ctx.get("available_qty", 0)),
                "allocatable_qty": allocatable,
                "pending_in_qty": int(ctx.get("pending_in_qty", 0)),
                "safety_stock": safety,
                "deliver_now": deliver_now,
                "gross_need": gross_need,
                "need_produce": need,
                "wip_qty": wip,
                "already_planned_qty": min(wip, gross_need),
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
    """按分析结果创建生产工单；同一销售订单同一产品不重复建未完工工单。

    只有已确认（confirmed）的销售订单才允许生成正式生产任务，草稿/待确认订单只能分析不能下达。
    """
    if sales_order.status != "confirmed":
        raise HTTPException(
            status_code=400,
            detail="销售订单尚未确认，不能直接生成正式生产任务；请先完成销售订单确认",
        )
    analysis = analyze_sales_order(db, sales_order)
    created: List[dict] = []
    skipped: List[dict] = []
    for row in analysis["items"]:
        if product_ids and row["product_id"] not in product_ids:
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
        if row["need_produce"] <= 0:
            skipped.append({**row, "reason": "库存或在制工单已覆盖，无需重复生产"})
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
        # 库存口径统一走库存服务（实际库存），不使用可能滞后的商品缓存字段
        on_hand = int(stock_context(db, [product.id]).get(product.id, {}).get("actual_qty", 0))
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


def production_demands(db: Session, product_ids: Optional[List[int]] = None) -> dict:
    """生产需求统一识别：已确认销售订单、授权补货需求、已审核计划调整与在制工单调整。

    每条需求保留原始来源单据；数量均扣除当前可用成品库存与未完工在制数量，
    避免对已经满足的需求重复生成生产任务。未确认销售订单不进入正式生产需求。
    """
    rows: Dict[int, dict] = {}
    allowed = set(int(pid) for pid in product_ids) if product_ids else None

    def ensure(product: Product) -> dict:
        entry = rows.setdefault(
            product.id,
            {
                "product_id": product.id,
                "product_sku": product.sku,
                "product_name": product.name,
                "spec": product.spec or "",
                "unit": product.unit,
                "gross_required_qty": 0.0,
                "need_produce_qty": 0.0,
                "already_covered_qty": 0.0,
                "sources": [],
            },
        )
        return entry

    # 1) 已确认销售订单：未交付数量 − 成品可分配库存 − 在制工单
    sales_orders = db.scalars(
        select(SalesOrder)
        .options(selectinload(SalesOrder.items).selectinload(SalesOrderItem.product))
        .where(SalesOrder.status == "confirmed")
        .order_by(SalesOrder.id)
    ).all()
    for sales_order in sales_orders:
        if not sales_order.items:
            continue
        analysis = analyze_sales_order(db, sales_order)
        for item in analysis["items"]:
            if allowed and item["product_id"] not in allowed:
                continue
            product = db.get(Product, item["product_id"])
            if not product:
                continue
            entry = ensure(product)
            gross = float(item["gross_need"])
            need = float(item["need_produce"])
            covered = max(gross - need, 0.0)
            entry["gross_required_qty"] = round_qty(entry["gross_required_qty"] + gross)
            entry["need_produce_qty"] = round_qty(entry["need_produce_qty"] + need)
            entry["already_covered_qty"] = round_qty(entry["already_covered_qty"] + covered)
            entry["sources"].append(
                {
                    "type": "sales_order",
                    "order_no": sales_order.order_no,
                    "sales_order_id": sales_order.id,
                    "status": sales_order.status,
                    "quantity": round_qty(gross),
                    "need_qty": round_qty(need),
                    "covered_qty": round_qty(covered),
                    "due_date": sales_order.order_date,
                    "customer_id": sales_order.customer_id,
                }
            )

    # 2) 授权补货需求：仅 MTS / 混合策略且维护了目标库存与补货点的产品
    for suggestion in stock_replenishment_suggestions(db):
        if allowed and suggestion["product_id"] not in allowed:
            continue
        product = db.get(Product, suggestion["product_id"])
        if not product:
            continue
        entry = ensure(product)
        qty = float(suggestion["suggest_qty"])
        entry["gross_required_qty"] = round_qty(entry["gross_required_qty"] + qty)
        entry["need_produce_qty"] = round_qty(entry["need_produce_qty"] + qty)
        entry["sources"].append(
            {
                "type": "replenishment",
                "order_no": "",
                "quantity": round_qty(qty),
                "need_qty": round_qty(qty),
                "covered_qty": 0.0,
                "due_date": datetime.now() + timedelta(days=int(suggestion.get("lead_days") or 0)),
                "note": suggestion["reason"],
                "strategy": suggestion["strategy"],
            }
        )

    # 3) 已审核生产计划调整（生产变更审批通过后的 plan_adjust）
    plan_requests = db.scalars(
        select(ProductionChangeRequest)
        .where(ProductionChangeRequest.change_type == "plan_adjust")
        .where(ProductionChangeRequest.status == "approved")
        .order_by(ProductionChangeRequest.id)
    ).all()
    for request in plan_requests:
        payload = request.payload or {}
        product_id = int(payload.get("product_id") or 0)
        if not product_id and request.production_id:
            order = db.get(ProductionOrder, request.production_id)
            product_id = order.product_id if order else 0
        product = db.get(Product, product_id) if product_id else None
        if not product or (allowed and product.id not in allowed):
            continue
        qty = float(payload.get("quantity") or payload.get("additional_qty") or 0)
        if qty <= 0:
            continue
        entry = ensure(product)
        entry["gross_required_qty"] = round_qty(entry["gross_required_qty"] + qty)
        entry["need_produce_qty"] = round_qty(entry["need_produce_qty"] + qty)
        entry["sources"].append(
            {
                "type": "approved_plan",
                "order_no": request.request_no,
                "production_id": request.production_id,
                "quantity": round_qty(qty),
                "need_qty": round_qty(qty),
                "covered_qty": 0.0,
                "due_date": request.decided_at,
                "note": request.reason,
            }
        )

    # 4) 已有生产工单的调整需求：实际投产已超出计划数量的部分需要补充计划
    active = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.product))
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .where(ProductionOrder.reported_qty > ProductionOrder.quantity)
        .order_by(ProductionOrder.id)
    ).all()
    for order in active:
        product = order.product
        if not product or (allowed and product.id not in allowed):
            continue
        extra = round_qty(float(order.reported_qty or 0) - float(order.quantity or 0))
        if extra <= 0:
            continue
        entry = ensure(product)
        entry["gross_required_qty"] = round_qty(entry["gross_required_qty"] + extra)
        entry["need_produce_qty"] = round_qty(entry["need_produce_qty"] + extra)
        entry["sources"].append(
            {
                "type": "work_order_adjust",
                "order_no": order.order_no,
                "production_id": order.id,
                "quantity": extra,
                "need_qty": extra,
                "covered_qty": 0.0,
                "due_date": order.plan_end,
                "note": "实际投产数量已超过工单计划数量，需确认是否追加计划或调整工单",
            }
        )

    # 成品库存与在制汇总统一来自库存服务口径，不在前端另行计算
    context = stock_context(db, list(rows))
    items: List[dict] = []
    for product_id, entry in rows.items():
        ctx = context.get(product_id, {})
        entry["stock_on_hand"] = ctx.get("actual_qty", 0)
        entry["reserved_qty"] = ctx.get("reserved_qty", 0)
        entry["frozen_qty"] = ctx.get("frozen_qty", 0)
        entry["available_qty"] = ctx.get("available_qty", 0)
        entry["pending_in_qty"] = ctx.get("pending_in_qty", 0)
        entry["wip_qty"] = _wip_qty(db, product_id)
        entry["has_bom"] = bool(active_bom(db, product_id))
        items.append(entry)
    items.sort(key=lambda row: (-row["need_produce_qty"], row["product_name"]))
    return {
        "items": items,
        "summary": {
            "product_count": len(items),
            "need_produce_total": round_qty(sum(row["need_produce_qty"] for row in items)),
            "sales_order_count": len(sales_orders),
        },
        "note": (
            "仅已确认销售订单、授权补货策略、已审核计划调整与超产工单调整进入需求；"
            "数量已扣除当前成品可用库存与未完工在制工单，避免重复计算"
        ),
    }
