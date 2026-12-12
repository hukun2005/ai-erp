"""智能生产日期预测：物料齐套 + 产线可用 + 工作日历 + 班次 + 维护窗口。

严禁「数量 ÷ 平均日产量」直接给出交期：这里逐日推进排程窗口，工序之间按顺序
传递完成时间，所有日期都能回溯到具体约束（产能模型、班次、维护、物料）。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    Product,
    ProductionEquipment,
    ProductionLine,
    ProductionLineCapability,
    ProductionLineMaintenance,
    ProductionMaterial,
    ProductionMaterialAllocation,
    ProductionOrder,
    ProductionOrderVersionLock,
    ProductionRouteVersion,
    ProductionStaffingConfig,
)
from . import bom_versions, knowledge, mrp
from .common import get_settings
from .lines import candidate_capabilities, changeover_minutes

MAX_FORWARD_DAYS = 180


def _free_stock(db: Session, product_id: int, exclude_order_id: Optional[int] = None) -> dict:
    on_hand = mrp.stock_on_hand(db, product_id)
    stmt = (
        select(func.coalesce(func.sum(ProductionMaterialAllocation.quantity), 0))
        .where(ProductionMaterialAllocation.product_id == product_id)
        .where(ProductionMaterialAllocation.status.in_(["reserved", "locked"]))
    )
    if exclude_order_id:
        stmt = stmt.where(ProductionMaterialAllocation.production_id != exclude_order_id)
    allocated = float(db.scalar(stmt) or 0)
    product = db.get(Product, product_id)
    safety = float(getattr(product, "safety_stock", 0) or 0)
    return {
        "stock_on_hand": round(on_hand, 4),
        "allocated_by_others": round(allocated, 4),
        "safety_stock": round(safety, 4),
        "free_stock": round(max(on_hand - allocated - safety, 0.0), 4),
    }


def _wip_qty(db: Session, product_id: int, exclude_order_id: Optional[int] = None) -> float:
    stmt = (
        select(func.coalesce(func.sum(ProductionOrder.quantity - ProductionOrder.good_qty), 0))
        .where(ProductionOrder.product_id == product_id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
    )
    if exclude_order_id:
        stmt = stmt.where(ProductionOrder.id != exclude_order_id)
    return round(float(db.scalar(stmt) or 0), 4)


def _line_cursor(db: Session, line_id: int, exclude_order_id: Optional[int], now: datetime) -> datetime:
    stmt = (
        select(func.max(ProductionOrder.plan_end))
        .where(ProductionOrder.line_id == line_id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .where(ProductionOrder.plan_end.is_not(None))
    )
    if exclude_order_id:
        stmt = stmt.where(ProductionOrder.id != exclude_order_id)
    value = db.scalar(stmt)
    return max(value, now) if value else now


def _maintenance(db: Session, line_id: int, start: datetime, end: datetime) -> List[ProductionLineMaintenance]:
    return list(
        db.scalars(
            select(ProductionLineMaintenance)
            .where(ProductionLineMaintenance.line_id == line_id)
            .where(ProductionLineMaintenance.end_at >= start)
            .where(ProductionLineMaintenance.start_at <= end)
            .order_by(ProductionLineMaintenance.start_at)
        ).all()
    )


def place_forward(
    db: Session,
    line: ProductionLine,
    cursor: datetime,
    minutes: float,
    *,
    shift_hours: Optional[float] = None,
    skip_weekend: bool = True,
) -> dict:
    """在工作日历与班次窗口内逐段推进工期；跨天任务会拆到多个班次。"""
    settings = get_settings(db)
    shift_hours = float(shift_hours or settings.shift_hours or 8)
    remaining = max(float(minutes), 0.0)
    start = max(cursor, datetime.now())
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    skipped_days: List[str] = []
    segments: List[dict] = []
    first_start: Optional[datetime] = None
    for _ in range(MAX_FORWARD_DAYS):
        workday, reason = knowledge.is_workday(db, day)
        if skip_weekend and not workday:
            skipped_days.append(f"{day.strftime('%Y-%m-%d')}（{reason}）")
            day += timedelta(days=1)
            continue
        windows = knowledge.shift_windows(db, day, shift_hours)
        blocks = _maintenance(db, line.id, day, day + timedelta(days=1))
        for begin, end, code in windows:
            cursor_at = max(start, begin)
            if cursor_at >= end:
                continue
            while cursor_at < end and remaining > 0:
                conflict = next(
                    (block for block in blocks if block.start_at < end and block.end_at > cursor_at),
                    None,
                )
                if conflict:
                    cursor_at = max(conflict.end_at, cursor_at)
                    if cursor_at >= end:
                        break
                    continue
                available = (end - cursor_at).total_seconds() / 60
                usable = min(available, remaining)
                if usable <= 0:
                    break
                segment_end = cursor_at + timedelta(minutes=usable)
                if first_start is None:
                    first_start = cursor_at
                segments.append(
                    {
                        "shift_code": code,
                        "start": cursor_at,
                        "end": segment_end,
                        "hours": round(usable / 60, 2),
                    }
                )
                remaining -= usable
                cursor_at = segment_end
                if remaining <= 0:
                    break
            if remaining <= 0:
                break
        if remaining <= 0:
            break
        day += timedelta(days=1)
    finish = segments[-1]["end"] if segments else start
    return {
        "start": first_start or start,
        "end": finish,
        "segments": segments,
        "remaining_minutes": round(remaining, 2),
        "skipped_days": skipped_days,
        "complete": remaining <= 0.001,
    }


def _route_of(db: Session, order: Optional[ProductionOrder], product_id: int) -> dict:
    if order:
        lock = db.scalar(
            select(ProductionOrderVersionLock).where(
                ProductionOrderVersionLock.production_id == order.id
            )
        )
        if lock and lock.route_version_id:
            row = db.get(ProductionRouteVersion, lock.route_version_id)
            if row:
                return {"route_version": row.version_no, "steps": row.steps or [], "source": "locked"}
    row = bom_versions.effective_route(db, product_id)
    if row:
        return {"route_version": row.version_no, "steps": row.steps or [], "source": "effective"}
    return {"route_version": "", "steps": [], "source": "none"}


def _material_plan(
    db: Session,
    product_id: int,
    quantity: float,
    order: Optional[ProductionOrder],
) -> dict:
    if order:
        readiness = mrp.order_readiness(db, order)
        return {
            "ready": readiness["ready"],
            "readiness_rate": readiness["readiness_rate"],
            "items": readiness["items"],
            "shortages": readiness["shortages"],
            "source": "order_readiness",
            "note": "按工单真实库存、预留与领料数据计算",
        }
    exploded = mrp.explode(db, product_id, quantity)
    items = []
    shortages = []
    for item in exploded["items"]:
        on_hand = mrp.stock_on_hand(db, item["product_id"])
        required = float(item["required_qty"])
        free = max(on_hand, 0.0)
        shortage = max(required - free, 0.0)
        items.append(
            {
                "product_id": item["product_id"],
                "product_name": item["product_name"],
                "required_qty": required,
                "stock_on_hand": on_hand,
                "free_stock": free,
                "shortage": round(shortage, 4),
            }
        )
        if shortage > 0:
            shortages.append(
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"],
                    "shortage": round(shortage, 4),
                }
            )
    total = sum(row["required_qty"] for row in items)
    ready_qty = sum(min(row["required_qty"], row["free_stock"]) for row in items)
    return {
        "ready": not shortages,
        "readiness_rate": round(ready_qty / total * 100, 1) if total else 100.0,
        "items": items,
        "shortages": shortages,
        "warnings": exploded["warnings"],
        "source": "bom_explosion",
        "note": "按有效 BOM 展开的原料需求；采购在途不作为确定可用库存",
    }


def _cost_estimate(
    db: Session,
    line: ProductionLine,
    hours: float,
    quantity: float,
    material_items: List[dict],
    people_count: int = 0,
) -> dict:
    """方案成本：只计算有真实配置依据的部分，缺失项明确标记。"""
    missing: List[str] = []
    stmt = (
        select(ProductionStaffingConfig)
        .where(ProductionStaffingConfig.line_id == line.id)
        .where(ProductionStaffingConfig.labor_hour_cost > 0)
        .order_by(ProductionStaffingConfig.confidence.desc())
    )
    if people_count:
        stmt = stmt.where(ProductionStaffingConfig.people_count == int(people_count))
    staffing = db.scalar(stmt)
    if not staffing and people_count:
        staffing = db.scalar(
            select(ProductionStaffingConfig)
            .where(ProductionStaffingConfig.line_id == line.id)
            .where(ProductionStaffingConfig.labor_hour_cost > 0)
            .order_by(ProductionStaffingConfig.confidence.desc())
        )
    labor_cost = None
    if staffing and float(staffing.labor_hour_cost or 0) > 0:
        labor_cost = round(float(staffing.labor_hour_cost) * int(staffing.people_count or 0) * hours, 2)
    else:
        missing.append("人工工时单价未配置")
    equipment_total = float(
        db.scalar(
            select(func.coalesce(func.sum(ProductionEquipment.hour_cost), 0))
            .where(ProductionEquipment.line_id == line.id)
            .where(ProductionEquipment.is_active == True)  # noqa: E712
        )
        or 0
    )
    equipment_cost = round(equipment_total * hours, 2) if equipment_total > 0 else None
    if equipment_cost is None:
        missing.append("设备小时成本未配置")
    material_cost = 0.0
    material_known = True
    for item in material_items:
        product = db.get(Product, item["product_id"])
        unit = float(getattr(product, "avg_cost", 0) or getattr(product, "cost_price", 0) or 0)
        if unit <= 0:
            material_known = False
            continue
        material_cost += unit * float(item.get("required_qty") or 0)
    if not material_known:
        missing.append("部分原料缺少成本价")
    total = (labor_cost or 0) + (equipment_cost or 0) + material_cost
    return {
        "labor_cost": labor_cost,
        "equipment_cost": equipment_cost,
        "material_cost": round(material_cost, 2) if material_known else None,
        "total_cost": round(total, 2),
        "missing": missing,
        "note": "成本为方案估算，正式成本以工单成本结算为准",
    }


def _buffer_ratio(confidence_level: str, downtime_ratio: float) -> float:
    base = {"high": 0.05, "medium": 0.15, "low": 0.3, "unknown": 0.5}.get(confidence_level, 0.4)
    return round(base + max(float(downtime_ratio or 0), 0) * 0.5, 3)


def _delay_probability(due: Optional[datetime], expected: datetime, risk: datetime) -> Optional[float]:
    """延期概率：按「最可能 / 风险」两档做正态近似，只作风险提示，不作为承诺。"""
    if not due:
        return None
    if due >= risk:
        return 0.05
    spread_days = max((risk - expected).total_seconds() / 86400, 0.5)
    sigma = max(spread_days / 2, 0.25)
    delta_days = (due - expected).total_seconds() / 86400
    z = delta_days / sigma
    probability = 0.5 * (1 - math.erf(z / math.sqrt(2)))
    return round(min(max(probability, 0.02), 0.98), 2)


def predict(
    db: Session,
    *,
    product_id: Optional[int] = None,
    order_id: Optional[int] = None,
    quantity: Optional[float] = None,
    line_id: Optional[int] = None,
    due_date: Optional[str] = None,
    goal: str = "balance",
    skip_weekend: bool = True,
) -> dict:
    now = datetime.now()
    order: Optional[ProductionOrder] = None
    if order_id:
        order = db.scalar(
            select(ProductionOrder)
            .options(
                selectinload(ProductionOrder.materials).selectinload(ProductionMaterial.product),
                selectinload(ProductionOrder.product),
                selectinload(ProductionOrder.line),
            )
            .where(ProductionOrder.id == order_id)
        )
        if not order:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="生产工单不存在")
        product_id = order.product_id
        quantity = float(order.quantity or 0) - (
            float(order.good_qty or 0) if order.status in ("in_progress", "released") else 0.0
        )
        quantity = max(quantity, 0.0)
    if not product_id:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="请提供产品或在生产工单")
    product = db.get(Product, product_id)
    if not product:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="产品不存在")

    requested_qty = float(quantity if quantity is not None else 1)
    stock = _free_stock(db, product_id, order.id if order else None)
    wip = _wip_qty(db, product_id, order.id if order else None)
    if order:
        net_qty = requested_qty
        net_note = "按工单剩余数量计算（工单已按库存净需求生成）"
    else:
        net_qty = max(requested_qty - stock["free_stock"], 0.0)
        net_note = "净生产数量 = 需求数量 − 可分配成品库存（不含安全库存与在制）"

    bom_version = order.bom_version if order else ""
    if not bom_version:
        bom = mrp.active_bom(db, product_id)
        bom_version = bom.version if bom else ""
    route = _route_of(db, order, product_id)
    materials = _material_plan(db, product_id, net_qty if net_qty > 0 else requested_qty, order)

    due = None
    if due_date:
        from .common import parse_dt

        due = parse_dt(due_date)

    settings = get_settings(db)
    constraints: List[dict] = [
        {
            "type": "material",
            "label": "原料齐套",
            "value": "已齐套" if materials["ready"] else f"缺 {len(materials['shortages'])} 项原料",
            "blocking": not materials["ready"],
            "source": materials["source"],
        },
        {
            "type": "calendar",
            "label": "工作日历",
            "value": "跳过休息日" if skip_weekend else "不跳过休息日",
            "blocking": False,
            "source": "production_work_calendars",
        },
        {
            "type": "shift",
            "label": "班次窗口",
            "value": f"每日 {float(settings.shift_hours or 8):g} 小时（未配置班次时按默认）",
            "blocking": False,
            "source": "production_shifts",
        },
    ]

    if net_qty <= 0:
        return {
            "target": {
                "product_id": product_id,
                "product_name": product.name,
                "order_id": order.id if order else None,
                "order_no": order.order_no if order else "",
                "requested_qty": requested_qty,
            },
            "net_required": 0.0,
            "net_note": net_note,
            "stock": stock,
            "wip_qty": wip,
            "materials": materials,
            "constraints": constraints,
            "candidates": [],
            "chosen": None,
            "dates": {
                "earliest_start": None,
                "expected_finish": None,
                "optimistic_finish": None,
                "risk_finish": None,
                "due_date": due,
                "delay_probability": 0.0,
            },
            "confidence": {"level": "high", "score": 1.0, "note": "库存可直接满足，无需生产"},
            "risks": [],
            "process_steps": [],
            "notes": ["可分配成品库存已覆盖需求，无需安排生产"],
        }

    capabilities = [row for row in candidate_capabilities(db, product_id) if row.allowed]
    if line_id:
        capabilities = [row for row in capabilities if row.line_id == line_id]
    candidates: List[dict] = []
    chosen: Optional[dict] = None
    for capability in capabilities:
        line = capability.line
        if not line or not line.is_active:
            continue
        speed = knowledge.effective_speed(
            db,
            product_id,
            line,
            capability,
            bom_version=bom_version,
            route_version=route["route_version"],
        )
        status_block = line.status in ("maintenance", "fault", "paused")
        entry = {
            "line_id": line.id,
            "line_name": line.name,
            "line_status": line.status,
            "speed_per_hour": speed["speed_per_hour"],
            "speed_source": speed["source_type"],
            "speed_source_label": speed["source_label"],
            "confidence": speed["confidence"],
            "confidence_level": speed["confidence_level"],
            "model_id": speed["model_id"],
            "feasible": True,
            "reason": "",
            "setup_minutes": 0.0,
            "duration_minutes": 0.0,
            "plan_start": None,
            "plan_end": None,
            "hours": 0.0,
            "cost": None,
        }
        if status_block:
            entry["feasible"] = False
            entry["reason"] = f"产线当前状态为 {line.status}，不可安排生产"
            candidates.append(entry)
            continue
        if speed["speed_per_hour"] <= 0:
            entry["feasible"] = False
            entry["reason"] = "产能未知：既无学习模型也未配置产线速度，需试生产"
            candidates.append(entry)
            continue
        if not materials["ready"]:
            entry["feasible"] = False
            entry["reason"] = "关键原料未齐套且没有已批准的替代方案，不能确定开工日期"
        buffer_ratio = _buffer_ratio(speed["confidence_level"], 0)
        setup = changeover_minutes(line, capability)
        base_minutes = float(net_qty) / speed["speed_per_hour"] * 60
        duration = round(setup + base_minutes * (1 + buffer_ratio), 2)
        cursor = _line_cursor(db, line.id, order.id if order else None, now)
        placed = place_forward(db, line, cursor, duration, shift_hours=settings.shift_hours, skip_weekend=skip_weekend)
        optimistic_minutes = setup + (float(net_qty) / float(speed["range"][1] or speed["speed_per_hour"]) * 60) if speed["range"] and speed["range"][1] > 0 else duration
        risk_speed = float(speed["range"][0] or 0) if speed["range"] else 0.0
        risk_minutes = setup + (
            float(net_qty) / risk_speed * 60 if risk_speed > 0 else base_minutes * (1 + max(buffer_ratio, 0.5))
        )
        optimistic = place_forward(db, line, cursor, round(optimistic_minutes, 2), shift_hours=settings.shift_hours, skip_weekend=skip_weekend)
        risk = place_forward(db, line, cursor, round(risk_minutes, 2), shift_hours=settings.shift_hours, skip_weekend=skip_weekend)
        entry.update(
            {
                "setup_minutes": round(setup, 1),
                "duration_minutes": duration,
                "buffer_ratio": buffer_ratio,
                "plan_start": placed["start"],
                "plan_end": placed["end"],
                "hours": round(duration / 60, 2),
                "optimistic_finish": optimistic["end"],
                "risk_finish": risk["end"],
                "segments": len(placed["segments"]),
                "skipped_days": placed["skipped_days"][:3],
                "cost": _cost_estimate(db, line, duration / 60, net_qty, materials["items"]),
            }
        )
        candidates.append(entry)
        if entry["feasible"] and entry["plan_end"]:
            if chosen is None:
                chosen = entry
            else:
                chosen = _pick_better(chosen, entry, goal)
    if not candidates:
        constraints.append(
            {
                "type": "line",
                "label": "生产线适配",
                "value": "没有可用的产品-产线适配关系",
                "blocking": True,
                "source": "production_line_capabilities",
            }
        )

    process_steps: List[dict] = []
    steps = route["steps"] or []
    if chosen and len(steps) > 1:
        process_steps = _multi_process(
            db,
            product_id=product_id,
            quantity=net_qty,
            steps=steps,
            chosen=chosen,
            capabilities=capabilities,
            settings=settings,
            skip_weekend=skip_weekend,
        )
        if process_steps and process_steps[-1].get("end"):
            chosen = dict(chosen)
            chosen["plan_start"] = process_steps[0]["start"] or chosen["plan_start"]
            chosen["plan_end"] = process_steps[-1]["end"]
            chosen["hours"] = round(
                sum(float(step.get("hours") or 0) for step in process_steps), 2
            )

    dates = {
        "earliest_start": chosen["plan_start"] if chosen else None,
        "expected_finish": chosen["plan_end"] if chosen else None,
        "optimistic_finish": chosen.get("optimistic_finish") if chosen else None,
        "risk_finish": chosen.get("risk_finish") if chosen else None,
        "due_date": due,
        "delay_probability": _delay_probability(
            due, chosen["plan_end"], chosen.get("risk_finish") or chosen["plan_end"]
        )
        if chosen and chosen.get("plan_end")
        else None,
        "estimated_ship_date": None,
        "ship_note": "生产完工日期不等于客户交付日期；发货日期需按检验、包装与物流实际安排确认",
    }

    confidence_score = float(chosen["confidence"]) if chosen else 0.0
    if not materials["ready"]:
        confidence_score = min(confidence_score, 0.25)
    level = knowledge._level(confidence_score)
    risks: List[dict] = []
    if not materials["ready"]:
        risks.append(
            {
                "type": "material_shortage",
                "level": "high",
                "detail": "关键原料未齐套，开工日期无法确定；请先采购或审批替代料",
            }
        )
    if chosen and chosen["speed_source"] == "configured":
        risks.append(
            {
                "type": "unverified_capacity",
                "level": "medium",
                "detail": "产能来自企业配置，尚无真实样本验证，计划已加缓冲",
            }
        )
    if chosen and chosen["confidence_level"] in ("low", "unknown"):
        risks.append(
            {
                "type": "low_confidence",
                "level": "medium",
                "detail": "产能模型置信度低，建议先安排小批量试生产",
            }
        )
    if dates["delay_probability"] is not None and dates["delay_probability"] >= 0.5:
        risks.append(
            {
                "type": "due_risk",
                "level": "high" if dates["delay_probability"] >= 0.7 else "medium",
                "detail": f"预计延期概率约 {dates['delay_probability'] * 100:.0f}%，需评估加急或插单方案",
            }
        )
    blocked = any(row["blocking"] for row in constraints)
    notes: List[str] = []
    if blocked:
        notes.append("存在阻塞约束，只能给出「不早于」日期，不能承诺交付")
    if not steps:
        notes.append("产品没有生效的工艺路线，按单工序产能模型预测")
    notes.append("日期按班次窗口逐段推进计算，未使用「数量 ÷ 日均产量」的粗略估算")

    return {
        "target": {
            "product_id": product_id,
            "product_name": product.name,
            "product_sku": product.sku,
            "order_id": order.id if order else None,
            "order_no": order.order_no if order else "",
            "requested_qty": round(requested_qty, 4),
            "bom_version": bom_version,
            "route_version": route["route_version"],
            "route_source": route["source"],
            "goal": goal,
        },
        "net_required": round(net_qty, 4),
        "net_note": net_note,
        "stock": stock,
        "wip_qty": wip,
        "materials": materials,
        "constraints": constraints,
        "candidates": candidates,
        "chosen": chosen,
        "dates": dates,
        "confidence": {
            "level": level,
            "label": knowledge.CONFIDENCE_LABELS.get(level, level),
            "score": round(confidence_score, 2),
            "note": "置信度由样本量、数据完整度、样本新鲜度与产能稳定性共同决定",
        },
        "risks": risks,
        "process_steps": process_steps,
        "notes": notes,
        "generated_at": now,
    }


def _pick_better(current: dict, candidate: dict, goal: str) -> dict:
    """不同优化目标使用不同比较规则，并把取舍原因写回结果。"""
    if not current.get("plan_end"):
        return candidate
    if not candidate.get("plan_end"):
        return current
    current_finish = current["plan_end"]
    candidate_finish = candidate["plan_end"]
    if goal in ("cost", "cost_first"):
        current_cost = (current.get("cost") or {}).get("total_cost") or 0
        candidate_cost = (candidate.get("cost") or {}).get("total_cost") or 0
        if candidate_cost and (not current_cost or candidate_cost < current_cost):
            candidate["reason"] = "成本优先：预计成本更低"
            return candidate
        current["reason"] = current.get("reason") or "成本优先：预计成本更低"
        return current
    if goal in ("utilization", "efficiency"):
        if float(candidate.get("speed_per_hour") or 0) > float(current.get("speed_per_hour") or 0):
            candidate["reason"] = "效率优先：单位产能更高"
            return candidate
        current["reason"] = current.get("reason") or "效率优先：单位产能更高"
        return current
    if candidate_finish < current_finish:
        candidate["reason"] = "交期优先：预计完工更早"
        return candidate
    if candidate_finish == current_finish and float(candidate.get("confidence") or 0) > float(
        current.get("confidence") or 0
    ):
        candidate["reason"] = "交期相同，选择数据可信度更高的产线"
        return candidate
    current["reason"] = current.get("reason") or "交期优先：预计完工更早"
    return current


def _multi_process(
    db: Session,
    *,
    product_id: int,
    quantity: float,
    steps: List[dict],
    chosen: dict,
    capabilities: List[ProductionLineCapability],
    settings,
    skip_weekend: bool,
) -> List[dict]:
    """多工序：按工序顺序传递时间，工序之间保留必要的等待与转移时间。"""
    result: List[dict] = []
    cursor = chosen["plan_start"] or datetime.now()
    for index, step in enumerate(steps):
        seq = int(step.get("seq") or index + 1)
        line_ids = step.get("line_ids") or []
        line = None
        for row in capabilities:
            if row.line_id in line_ids:
                line = row.line
                break
        if line is None:
            for row in capabilities:
                if row.line_id == chosen["line_id"]:
                    line = row.line
                    break
        if line is None:
            result.append(
                {
                    "seq": seq,
                    "name": step.get("name") or f"工序 {seq}",
                    "line_id": None,
                    "line_name": "",
                    "start": cursor,
                    "end": cursor,
                    "hours": 0.0,
                    "feasible": False,
                    "reason": "工序没有可用生产线，无法计算该工序日期",
                }
            )
            continue
        changeover = float(step.get("changeover_minutes") or line.changeover_minutes or 0)
        capacity = float(step.get("std_capacity") or 0)
        speed_source = "route_standard"
        if capacity <= 0:
            speed = knowledge.effective_speed(db, product_id, line)
            capacity = float(speed["speed_per_hour"])
            speed_source = speed["source_type"]
        if capacity <= 0:
            result.append(
                {
                    "seq": seq,
                    "name": step.get("name") or f"工序 {seq}",
                    "line_id": line.id,
                    "line_name": line.name,
                    "start": cursor,
                    "end": None,
                    "hours": 0.0,
                    "feasible": False,
                    "reason": "工序产能未知（未配置标准产能且无真实样本）",
                }
            )
            cursor = cursor + timedelta(hours=1)
            continue
        std_hours = float(step.get("std_hours") or 0)
        wait_minutes = float(step.get("wait_minutes") or 0)
        run_minutes = std_hours * 60 * quantity if std_hours > 0 else quantity / capacity * 60
        total_minutes = changeover + run_minutes + wait_minutes
        placed = place_forward(
            db,
            line,
            cursor,
            round(total_minutes, 2),
            shift_hours=settings.shift_hours,
            skip_weekend=skip_weekend,
        )
        result.append(
            {
                "seq": seq,
                "name": step.get("name") or f"工序 {seq}",
                "line_id": line.id,
                "line_name": line.name,
                "start": placed["start"],
                "end": placed["end"],
                "hours": round(total_minutes / 60, 2),
                "capacity_per_hour": round(capacity, 3),
                "capacity_source": speed_source,
                "wait_minutes": wait_minutes,
                "feasible": True,
                "reason": "",
            }
        )
        cursor = placed["end"] + timedelta(minutes=float(step.get("transfer_minutes") or 0))
    return result


def plan_vs_actual(db: Session, order: ProductionOrder) -> dict:
    """计划与实际对比：为模型学习提供反馈，无真实完工数据时明确标注未完成。"""
    from . import execution

    base = execution.variance(db, order)
    sample = db.scalar(
        select(knowledge.ProductionKnowledgeSample).where(
            knowledge.ProductionKnowledgeSample.production_id == order.id
        )
    )
    model = None
    if order.line_id:
        model = knowledge.capacity_lookup(
            db, order.product_id, order.line_id, bom_version=order.bom_version or ""
        )
    actual_speed = float(sample.speed_per_hour) if sample and sample.valid else None
    planned_speed = float(model.speed_per_hour) if model else None
    gap = None
    if actual_speed and planned_speed:
        gap = round((actual_speed - planned_speed) / planned_speed * 100, 1)
    return {
        "order_no": order.order_no,
        "status": order.status,
        "plan": base["plan"],
        "actual": base["actual"],
        "diff": base["diff"],
        "quantity": {"plan": base["plan"]["quantity"], "actual": base["actual"]["reported_qty"]},
        "speed": {
            "planned_speed_per_hour": planned_speed,
            "actual_speed_per_hour": actual_speed,
            "gap_ratio": gap,
            "model_confidence": model.confidence_level if model else "unknown",
        },
        "yield_rate": base["yield_rate"],
        "defect_rate": base["defect_rate"],
        "sample": knowledge.serialize_sample(sample) if sample else None,
        "note": "未完工工单只能对比进行中数据，不能作为完整周期样本" if order.status != "completed" else "",
    }
