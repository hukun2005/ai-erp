"""AI 智能排程：产能约束、四级计划、冻结窗口、加急插单与计划版本。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionAiDecision,
    ProductionChangeRequest,
    ProductionLine,
    ProductionLineMaintenance,
    ProductionOrder,
    ProductionPlanVersion,
)
from ...utils import gen_order_no
from .. import reservation
from .common import (
    LINE_STATUS_LABELS,
    WO_STATUS_LABELS,
    day_start,
    get_settings,
    next_day,
    parse_dt,
    round_qty,
)
from .lines import (
    candidate_capabilities,
    capacity_minutes_per_day,
    changeover_minutes,
    effective_speed,
    get_line,
    schedule_conflicts,
)
from .mrp import active_bom, explode, order_readiness, stock_context, stock_on_hand


def _horizon_maintenance(db: Session, line_id: int) -> List[ProductionLineMaintenance]:
    now = datetime.now()
    return list(
        db.scalars(
            select(ProductionLineMaintenance)
            .where(ProductionLineMaintenance.line_id == line_id)
            .where(ProductionLineMaintenance.end_at >= now)
            .where(ProductionLineMaintenance.start_at <= now + timedelta(days=120))
            .order_by(ProductionLineMaintenance.start_at)
        ).all()
    )


def _place(
    line: ProductionLine,
    cursor: datetime,
    duration_minutes: float,
    shift_hours: float,
    maintenance: List[ProductionLineMaintenance],
    start_hour: int = 8,
) -> tuple:
    """在产线每日可用工时窗口内找最早空档；维护/停机时间必须跳过。"""
    start = max(cursor, datetime.now())
    capacity = capacity_minutes_per_day(line, shift_hours)
    if capacity <= 0 or duration_minutes <= 0:
        raise HTTPException(status_code=400, detail=f"生产线「{line.name}」未配置可用产能")
    hour = int(start_hour)
    for _ in range(120):
        day = day_start(start, hour)
        if start < day:
            start = day
        window_end = day + timedelta(minutes=capacity)
        if start >= window_end:
            start = next_day(day, hour)
            continue
        end = start + timedelta(minutes=duration_minutes)
        conflict = next(
            (block for block in maintenance if block.start_at < end and block.end_at > start),
            None,
        )
        if conflict:
            start = max(conflict.end_at, start + timedelta(minutes=1))
            continue
        if end <= window_end:
            return start, end
        start = next_day(day, hour)
    return start, start + timedelta(minutes=duration_minutes)


def _duration(
    db: Session,
    line: ProductionLine,
    capability,
    quantity: float,
    *,
    product_id: Optional[int] = None,
    bom_version: str = "",
) -> float:
    """工期：优先使用真实工单学习到的产能，其次企业配置的标准产能。"""
    if product_id:
        from . import knowledge

        learned = knowledge.effective_speed(
            db, product_id, line, capability, bom_version=bom_version
        )
        speed = float(learned.get("speed_per_hour") or 0)
        if speed > 0:
            return round(changeover_minutes(line, capability) + float(quantity) / speed * 60, 2)
        raise HTTPException(
            status_code=400,
            detail=(
                f"生产线「{line.name}」没有学习到的产能，也未配置标准产能（件/小时），"
                "无法计算排程，请先维护产能参数或完成试生产"
            ),
        )
    speed = effective_speed(line, capability)
    if speed <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"生产线「{line.name}」没有配置标准产能（件/小时），无法计算排程，请先维护产能参数",
        )
    return round(changeover_minutes(line, capability) + float(quantity) / speed * 60, 2)


def _is_protected(order: ProductionOrder, freeze_days: int, now: Optional[datetime] = None) -> bool:
    now = now or datetime.now()
    if order.status in ("in_progress", "completed", "cancelled"):
        return True
    if order.frozen:
        return True
    if order.status == "released" and order.started_at:
        return True
    if order.plan_start and order.plan_start <= now + timedelta(days=freeze_days):
        return True
    return False


def _line_cursor(db: Session, line_id: int, exclude_ids: List[int]) -> datetime:
    stmt = (
        select(func.max(ProductionOrder.plan_end))
        .where(ProductionOrder.line_id == line_id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .where(ProductionOrder.plan_end.is_not(None))
    )
    if exclude_ids:
        stmt = stmt.where(ProductionOrder.id.notin_(exclude_ids))
    value = db.scalar(stmt)
    return value or datetime.now()


def _pick_capability(db: Session, order: ProductionOrder, line_id: Optional[int]):
    candidates = candidate_capabilities(db, order.product_id)
    if not candidates:
        return None, None
    if line_id:
        for row in candidates:
            if row.line_id == line_id:
                return row.line, row
    for row in candidates:
        if row.line and row.line.status not in ("maintenance", "fault", "paused"):
            return row.line, row
    row = candidates[0]
    return row.line, row


def schedule(
    db: Session,
    *,
    user,
    reason: str = "",
    source: str = "auto",
    dry_run: bool = False,
    include_draft: bool = True,
) -> dict:
    """批量排程：未开工工单按优先级与交期占用产线；冻结/已开工工单保持不动。"""
    settings = get_settings(db)
    now = datetime.now()
    statuses = ["planned"] + (["draft"] if include_draft else [])
    orders = list(
        db.scalars(
            select(ProductionOrder)
            .options(selectinload(ProductionOrder.product))
            .where(ProductionOrder.status.in_(statuses))
            .order_by(ProductionOrder.priority.desc(), ProductionOrder.plan_start, ProductionOrder.id)
        ).all()
    )
    protected = list(
        db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.status.in_(["released", "in_progress"]))
            .where(ProductionOrder.line_id.is_not(None))
            .where(ProductionOrder.plan_end.is_not(None))
        ).all()
    )
    protected_ids = [order.id for order in protected]
    cursors: Dict[int, datetime] = {}
    for order in protected:
        if order.line_id and order.plan_end:
            cursors[order.line_id] = max(cursors.get(order.line_id, order.plan_end), order.plan_end)

    assignments: List[dict] = []
    skipped: List[dict] = []
    maintenance_cache: Dict[int, List[ProductionLineMaintenance]] = {}
    for order in orders:
        if _is_protected(order, settings.freeze_days, now):
            skipped.append({"order_no": order.order_no, "reason": "计划冻结或已开工，保持不动"})
            continue
        line, capability = _pick_capability(db, order, order.line_id)
        if not line:
            skipped.append({"order_no": order.order_no, "reason": "产品没有适配的生产线"})
            continue
        try:
            duration = _duration(
                db,
                line,
                capability,
                float(order.quantity or 0),
                product_id=order.product_id,
                bom_version=order.bom_version or "",
            )
        except HTTPException as exc:
            skipped.append({"order_no": order.order_no, "reason": exc.detail})
            continue
        if line.id not in maintenance_cache:
            maintenance_cache[line.id] = _horizon_maintenance(db, line.id)
        cursor = max(cursors.get(line.id, now), now)
        start, end = _place(
            line,
            cursor,
            duration,
            settings.shift_hours,
            maintenance_cache[line.id],
            settings.shift_start_hour,
        )
        cursors[line.id] = end
        assignments.append(
            {
                "order_id": order.id,
                "order_no": order.order_no,
                "product_id": order.product_id,
                "product_name": order.product.name if order.product else "",
                "quantity": float(order.quantity or 0),
                "line_id": line.id,
                "line_name": line.name,
                "plan_start": start,
                "plan_end": end,
                "duration_minutes": duration,
                "priority": int(order.priority or 5),
            }
        )
        if not dry_run:
            order.line_id = line.id
            order.plan_start = start
            order.plan_end = end
            order.status = "planned"
            order.ai_reason = (reason or "AI 自动排程")[:300]

    if dry_run:
        return {
            "dry_run": True,
            "assignments": assignments,
            "skipped": skipped,
            "summary": _summary(assignments),
            "note": "试排结果未写入数据库",
        }

    version = _next_version(db)
    _save_version(db, version, "auto" if source == "auto" else source, reason, assignments, user)
    _log_decision(
        db,
        "auto_schedule" if source == "auto" else "reschedule",
        None,
        {"assignments": len(assignments), "skipped": len(skipped), "version": version},
        "low",
        True,
        False,
        reason or "低风险排程，未改变已开工与冻结计划",
        user,
    )
    db.commit()
    return {
        "dry_run": False,
        "version": version,
        "assignments": assignments,
        "skipped": skipped,
        "summary": _summary(assignments),
    }


def reschedule(db: Session, *, user, reason: str = "") -> dict:
    """动态重排：只动未开工且未冻结的工单，已备料/已开工/已完工保持不动。"""
    return schedule(
        db,
        user=user,
        reason=reason or "业务变化触发动态重排",
        source="reschedule",
        include_draft=False,
    )


def _summary(assignments: List[dict]) -> dict:
    lines = {row["line_name"] for row in assignments}
    minutes = sum(row["duration_minutes"] for row in assignments)
    earliest = min((row["plan_start"] for row in assignments), default=None)
    latest = max((row["plan_end"] for row in assignments), default=None)
    return {
        "work_orders": len(assignments),
        "lines": sorted(lines),
        "total_hours": round(minutes / 60, 2),
        "earliest": earliest.isoformat(timespec="minutes") if earliest else None,
        "latest": latest.isoformat(timespec="minutes") if latest else None,
    }


def _next_version(db: Session) -> int:
    value = db.scalar(select(func.max(ProductionPlanVersion.version)))
    return int(value or 0) + 1


def _save_version(
    db: Session, version: int, source: str, reason: str, assignments: List[dict], user
) -> None:
    items = [
        {
            **row,
            "plan_start": row["plan_start"].isoformat(timespec="minutes"),
            "plan_end": row["plan_end"].isoformat(timespec="minutes"),
        }
        for row in assignments
    ]
    db.add(
        ProductionPlanVersion(
            version=version,
            source=source,
            reason=(reason or "")[:300],
            summary=_summary(assignments),
            items=items,
            created_by=user.username,
        )
    )
    db.flush()


def restore_plan(db: Session, version_id: int, user, reason: str = "") -> dict:
    """恢复历史计划版本：已开工/冻结工单保持不动，其余按历史快照重排并生成新版本。"""
    row = db.get(ProductionPlanVersion, version_id)
    if not row:
        raise HTTPException(status_code=404, detail="计划版本不存在")
    settings = get_settings(db)
    applied: List[dict] = []
    skipped: List[dict] = []
    now = datetime.now()
    for item in row.items or []:
        order = db.get(ProductionOrder, int(item.get("order_id") or 0))
        if not order:
            skipped.append({"order_id": item.get("order_id"), "reason": "工单不存在"})
            continue
        if order.status in ("in_progress", "completed", "cancelled") or order.frozen:
            skipped.append({"order_no": order.order_no, "reason": "已开工/冻结/结束，保持不动"})
            continue
        start = parse_dt(item.get("plan_start"))
        end = parse_dt(item.get("plan_end"))
        if not start or not end or end <= start:
            skipped.append({"order_no": order.order_no, "reason": "历史版本时间数据不完整"})
            continue
        order.line_id = item.get("line_id") or order.line_id
        order.plan_start = start
        order.plan_end = end
        if order.status in ("draft", "planned"):
            order.status = "planned"
        order.ai_reason = (reason or f"恢复计划版本 V{row.version}")[:300]
        applied.append(
            {
                "order_id": order.id,
                "order_no": order.order_no,
                "product_id": order.product_id,
                "product_name": order.product.name if order.product else "",
                "quantity": float(order.quantity or 0),
                "line_id": order.line_id,
                "line_name": order.line.name if order.line else "",
                "plan_start": start,
                "plan_end": end,
                "duration_minutes": round((end - start).total_seconds() / 60, 2),
                "priority": int(order.priority or 5),
            }
        )
    if not applied:
        raise HTTPException(status_code=400, detail="该版本没有可恢复的工单（均已开工或冻结）")
    new_version = _next_version(db)
    _save_version(db, new_version, "restore", reason or f"恢复到 V{row.version}", applied, user)
    _log_decision(
        db,
        "plan_restore",
        None,
        {"from_version": row.version, "to_version": new_version, "applied": len(applied)},
        "medium",
        True,
        False,
        reason or f"负责人恢复计划版本 V{row.version}，已开工与冻结工单保持不动",
        user,
    )
    db.commit()
    return {
        "restored_from": row.version,
        "version": new_version,
        "applied": applied,
        "skipped": skipped,
        "settings_freeze_days": settings.freeze_days,
        "checked_at": now,
    }


def plan_versions(db: Session, limit: int = 50) -> List[dict]:
    rows = db.scalars(
        select(ProductionPlanVersion).order_by(ProductionPlanVersion.version.desc()).limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "version": row.version,
            "source": row.source,
            "reason": row.reason,
            "summary": row.summary,
            "items": row.items,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def board(db: Session, start: Optional[datetime] = None, days: int = 7) -> dict:
    """多产线时间轴：工单、维护、空闲与冲突。"""
    start = start or datetime.now()
    end = start + timedelta(days=days)
    lines = list(
        db.scalars(
            select(ProductionLine)
            .where(ProductionLine.is_active == True)  # noqa: E712
            .order_by(ProductionLine.id)
        ).all()
    )
    orders = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.product))
        .where(ProductionOrder.line_id.is_not(None))
        .where(ProductionOrder.plan_start.is_not(None))
        .where(ProductionOrder.plan_end.is_not(None))
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress", "completed"]))
        .where(ProductionOrder.plan_start <= end)
        .where(ProductionOrder.plan_end >= start)
        .order_by(ProductionOrder.plan_start)
    ).all()
    result = []
    for line in lines:
        blocks = [
            {
                "type": "work_order",
                "order_id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "quantity": float(order.quantity or 0),
                "status": order.status,
                "status_label": WO_STATUS_LABELS.get(order.status, order.status),
                "start_at": order.plan_start,
                "end_at": order.plan_end,
                "priority": int(order.priority or 5),
            }
            for order in orders
            if order.line_id == line.id
        ]
        for block in _horizon_maintenance(db, line.id):
            if block.start_at <= end and block.end_at >= start:
                blocks.append(
                    {
                        "type": block.kind,
                        "start_at": block.start_at,
                        "end_at": block.end_at,
                        "reason": block.reason,
                    }
                )
        blocks.sort(key=lambda row: row["start_at"])
        conflicts = []
        work_blocks = [row for row in blocks if row["type"] == "work_order"]
        for current, nxt in zip(work_blocks, work_blocks[1:]):
            if current["end_at"] > nxt["start_at"]:
                conflicts.append(
                    {
                        "order_no": current["order_no"],
                        "next_order_no": nxt["order_no"],
                        "overlap_minutes": round(
                            (current["end_at"] - nxt["start_at"]).total_seconds() / 60, 1
                        ),
                    }
                )
        result.append(
            {
                "line_id": line.id,
                "line_name": line.name,
                "line_code": line.code,
                "status": line.status,
                "status_label": LINE_STATUS_LABELS.get(line.status, line.status),
                "capacity_minutes_per_day": capacity_minutes_per_day(line),
                "blocks": blocks,
                "conflicts": conflicts,
            }
        )
    return {"start": start, "end": end, "days": days, "lines": result}


def _simulate_insert(
    db: Session, product_id: int, quantity: float, due_date: Optional[datetime]
) -> dict:
    """模拟加急插单：按最高优先级占用最早可用的适配产线，估算对其他工单的挤压。"""
    settings = get_settings(db)
    capability_rows = candidate_capabilities(db, product_id)
    if not capability_rows:
        return {"available": False, "reason": "产品没有适配的生产线，无法插单"}
    best = None
    for capability in capability_rows:
        line = capability.line
        try:
            duration = _duration(db, line, capability, quantity, product_id=product_id)
        except HTTPException:
            continue
        protected = list(
            db.scalars(
                select(ProductionOrder)
                .where(ProductionOrder.line_id == line.id)
                .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
                .where(ProductionOrder.plan_end.is_not(None))
                .order_by(ProductionOrder.plan_start)
            ).all()
        )
        cursor = max((order.plan_end for order in protected), default=datetime.now())
        cursor = max(cursor, datetime.now())
        start, end = _place(
            line,
            cursor,
            duration,
            settings.shift_hours,
            _horizon_maintenance(db, line.id),
            settings.shift_start_hour,
        )
        delayed = [
            {
                "order_no": order.order_no,
                "plan_end": order.plan_end,
                "delay_minutes": round(duration, 1)
                if order.plan_start >= start and order.status in ("planned",)
                else 0,
            }
            for order in protected
        ]
        delayed = [row for row in delayed if row["delay_minutes"] > 0]
        option = {
            "available": True,
            "line_id": line.id,
            "line_name": line.name,
            "start_at": start,
            "end_at": end,
            "duration_minutes": duration,
            "delayed_orders": delayed,
            "delay_hours": round(sum(row["delay_minutes"] for row in delayed) / 60, 2),
            "meets_due": (end <= due_date) if due_date else None,
        }
        if best is None or option["end_at"] < best["end_at"]:
            best = option
    return best or {"available": False, "reason": "所有适配产线都未配置可用产能"}


def urgent_analysis(
    db: Session,
    *,
    product_id: int,
    quantity: float,
    due_date: Optional[datetime] = None,
    sales_order_id: Optional[int] = None,
) -> dict:
    """加急订单三方案对比：用库存 / 调整顺序 / 增加产能，各自给出真实口径的风险。"""
    from ...models import Product, SalesOrder

    due_date = parse_dt(due_date)
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="产品不存在")
    qty = round_qty(quantity)
    if qty <= 0:
        raise HTTPException(status_code=400, detail="加急数量必须大于 0")
    if sales_order_id:
        order = db.get(SalesOrder, sales_order_id)
        if not order:
            raise HTTPException(status_code=404, detail="销售订单不存在")

    ctx = stock_context(db, [product_id]).get(product_id, {})
    on_hand = round_qty(ctx.get("actual_qty", 0))
    reserved = round_qty(ctx.get("reserved_qty", 0))
    frozen = round_qty(ctx.get("frozen_qty", 0))
    safety = float(product.safety_stock or 0)
    free = max(on_hand - reserved - frozen, 0)
    usable = max(free - safety, 0)
    option_a = {
        "key": "stock",
        "name": "方案 A：使用现有库存",
        "deliver_now": min(qty, usable),
        "shortage": max(qty - usable, 0),
        "uses_safety_stock": qty > usable and qty <= free,
        "on_hand": on_hand,
        "reserved": reserved,
        "frozen": frozen,
        "safety_stock": safety,
        "risk": "low" if qty <= usable else ("medium" if qty <= free else "high"),
        "note": "占用安全库存需负责人审批" if qty > usable and qty <= free else "",
    }

    insert = _simulate_insert(db, product_id, qty, due_date)
    option_b = {
        "key": "reorder",
        "name": "方案 B：调整生产顺序（插单）",
        **insert,
        "risk": "low"
        if insert.get("available") and not insert.get("delayed_orders")
        else ("medium" if insert.get("available") else "high"),
        "note": "插入最早可用产线，未配置产能的产线不参与计算",
    }

    capability_rows = candidate_capabilities(db, product_id)
    overtime_lines = [row.line for row in capability_rows if row.line and row.line.allow_overtime]
    extra = None
    if capability_rows:
        base_option = insert
        if base_option.get("available"):
            extra_hours = round(base_option["duration_minutes"] / 60 * 0.35, 2)
            extra = {
                "available": True,
                "line_id": base_option["line_id"],
                "line_name": base_option["line_name"],
                "overtime_hours": extra_hours,
                "estimated_finish": base_option["end_at"] - timedelta(hours=extra_hours),
            }
    option_c = {
        "key": "capacity",
        "name": "方案 C：增加生产能力（加班 / 增加班次）",
        **(extra or {"available": False, "reason": "没有允许加班的适配产线"}),
        "risk": "medium" if extra else "high",
        "cost_note": "系统未记录人工费率，加班成本需人工评估并走审批",
    }

    options = [option_a, option_b, option_c]
    feasible = [row for row in options if row.get("risk") != "high"]
    recommended = min(feasible, key=lambda row: row["risk"]) if feasible else option_c
    material_ready = order_readiness_for_product(db, product_id, qty)
    return {
        "product_id": product_id,
        "product_name": product.name,
        "quantity": qty,
        "due_date": due_date,
        "options": options,
        "recommended": recommended["key"],
        "material": material_ready,
        "approval_required": recommended["key"] != "stock" or recommended.get("risk") != "low",
        "note": "AI 只给出方案与风险，重大加班、客户承诺变化必须审批",
    }


def order_readiness_for_product(db: Session, product_id: int, quantity: float) -> dict:
    """按产品数量检查 BOM 齐套（多级展开 + 单位换算 + 可用量），不创建工单。"""
    bom = active_bom(db, product_id)
    if not bom:
        return {"ready": False, "reason": "缺少启用 BOM", "items": []}
    exploded = explode(db, product_id, quantity)
    if not exploded["items"]:
        return {
            "ready": False,
            "reason": "；".join(exploded["warnings"]) or "BOM 展开后没有可用原料",
            "items": [],
            "bom_no": bom.bom_no,
        }
    context = stock_context(db, [item["product_id"] for item in exploded["items"]])
    items = []
    ready = True
    for item in exploded["items"]:
        ctx = context.get(item["product_id"], {})
        on_hand = round_qty(ctx.get("actual_qty", 0))
        available = round_qty(ctx.get("available_qty", 0))
        shortage = max(round_qty(float(item["required_qty"]) - available), 0)
        if shortage > 0:
            ready = False
        items.append(
            {
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "required_qty": round_qty(item["required_qty"]),
                "stock_on_hand": on_hand,
                "available_qty": available,
                "reserved_qty": round_qty(ctx.get("reserved_qty", 0)),
                "frozen_qty": round_qty(ctx.get("frozen_qty", 0)),
                "shortage": shortage,
            }
        )
    return {"ready": ready, "items": items, "bom_no": bom.bom_no}


def apply_urgent(
    db: Session, payload: dict, user
) -> dict:
    """执行加急方案：低风险自动建单排程，中高风险生成审批请求，不绕过审批。"""
    from .orders import create_work_order

    analysis = urgent_analysis(
        db,
        product_id=int(payload.get("product_id") or 0),
        quantity=float(payload.get("quantity") or 0),
        due_date=parse_dt(payload.get("due_date")),
        sales_order_id=payload.get("sales_order_id"),
    )
    choice = str(payload.get("option") or analysis["recommended"])
    option = next((row for row in analysis["options"] if row["key"] == choice), None)
    if not option:
        raise HTTPException(status_code=400, detail="请选择有效方案")
    if choice == "stock":
        raise HTTPException(status_code=400, detail="使用库存方案不创建生产工单，请直接在销售出库中处理")
    warehouse_id = payload.get("warehouse_id") or db.scalar(
        select(ProductionOrder.warehouse_id).order_by(ProductionOrder.id)
    )
    if not warehouse_id:
        from ..stock import default_warehouse as _default_warehouse

        warehouse_id = _default_warehouse(db).id
    if not option.get("available"):
        raise HTTPException(status_code=400, detail=option.get("reason") or "该方案当前不可执行")

    risk = option.get("risk", "medium")
    if risk != "low":
        request = ProductionChangeRequest(
            request_no=gen_order_no(db, ProductionChangeRequest, "MCR", field="request_no"),
            change_type="urgent_insert",
            payload={
                **payload,
                "option": choice,
                "analysis": {
                    "recommended": analysis["recommended"],
                    "options": [
                        {k: v for k, v in row.items() if k != "analysis"}
                        for row in analysis["options"]
                    ],
                },
            },
            reason=str(payload.get("reason") or "加急插单")[:2000],
            risk_level=risk,
            status="pending",
            requested_by=user.username,
        )
        db.add(request)
        db.commit()
        return {
            "status": "pending_approval",
            "request_no": request.request_no,
            "risk": risk,
            "analysis": analysis,
        }

    order = create_work_order(
        db,
        product_id=analysis["product_id"],
        quantity=analysis["quantity"],
        warehouse_id=int(warehouse_id),
        user=user,
        priority=10,
        source_type="urgent",
        source_no=str(payload.get("sales_order_no") or "")[:40],
        plan_start=option.get("start_at"),
        plan_end=option.get("end_at"),
        remark="加急插单（低风险自动执行）",
    )
    order.line_id = option.get("line_id")
    order.plan_start = option.get("start_at")
    order.plan_end = option.get("end_at")
    order.status = "planned"
    order.ai_reason = "加急订单低风险插单：不影响其他已排程工单"
    _log_decision(
        db,
        "urgent_insert",
        order.id,
        {"option": choice, "risk": risk},
        risk,
        True,
        False,
        order.ai_reason,
        user,
    )
    db.commit()
    return {"status": "created", "order_id": order.id, "order_no": order.order_no, "analysis": analysis}


def _log_decision(
    db: Session,
    decision_type: str,
    production_id: Optional[int],
    payload: dict,
    risk: str,
    auto: bool,
    approval_required: bool,
    reason: str,
    user,
) -> None:
    db.add(
        ProductionAiDecision(
            decision_type=decision_type,
            production_id=production_id,
            payload=payload,
            risk_level=risk,
            auto_executed=auto,
            approval_required=approval_required,
            reason=(reason or "")[:2000],
            operator=getattr(user, "username", ""),
        )
    )
    db.flush()


def change_requests(db: Session, status: str = "pending") -> List[dict]:
    stmt = select(ProductionChangeRequest).order_by(ProductionChangeRequest.id.desc())
    if status:
        stmt = stmt.where(ProductionChangeRequest.status == status)
    rows = db.scalars(stmt.limit(100)).all()
    return [
        {
            "id": row.id,
            "request_no": row.request_no,
            "change_type": row.change_type,
            "production_id": row.production_id,
            "payload": row.payload,
            "reason": row.reason,
            "risk_level": row.risk_level,
            "status": row.status,
            "requested_by": row.requested_by,
            "requested_at": row.requested_at,
            "decided_by": row.decided_by,
            "decided_at": row.decided_at,
            "comment": row.comment,
        }
        for row in rows
    ]


def decide_change_request(
    db: Session, request_id: int, action: str, user, comment: str = ""
) -> dict:
    row = db.get(ProductionChangeRequest, request_id)
    if not row:
        raise HTTPException(status_code=404, detail="变更请求不存在")
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="该变更请求已处理")
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="审批动作不合法")
    row.status = "approved" if action == "approve" else "rejected"
    row.decided_by = user.username
    row.decided_at = datetime.now()
    row.comment = (comment or "")[:300]
    if action == "approve":
        _log_decision(
            db,
            "change_request_approved",
            row.production_id,
            {"request_no": row.request_no, "change_type": row.change_type},
            row.risk_level,
            True,
            False,
            f"负责人 {user.username} 批准后执行",
            user,
        )
    db.commit()
    return {"id": row.id, "status": row.status, "request_no": row.request_no}


def line_fault(db: Session, line_id: int, payload: dict, user) -> dict:
    """产线故障 / 维护：标记状态、写入停机窗口并触发重排（已开工工单保护）。"""
    line = get_line(db, line_id)
    kind = str(payload.get("kind") or "fault")
    line.status = "fault" if kind == "fault" else ("maintenance" if kind == "maintenance" else "paused")
    start = payload.get("start_at") or datetime.now()
    end = payload.get("end_at") or (datetime.now() + timedelta(hours=float(payload.get("hours") or 4)))
    db.add(
        ProductionLineMaintenance(
            line_id=line.id,
            start_at=start,
            end_at=end,
            kind="downtime" if kind == "fault" else kind,
            reason=str(payload.get("reason") or "产线异常")[:200],
            created_by=user.username,
        )
    )
    db.commit()
    result = reschedule(db, user=user, reason=f"产线 {line.name} {kind}，自动重排未开工工单")
    return {"line_status": line.status, "reschedule": result}
