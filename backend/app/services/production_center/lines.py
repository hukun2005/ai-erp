"""生产线档案、产品适配、维护窗口与产能计算。"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionLine,
    ProductionLineCapability,
    ProductionLineMaintenance,
    ProductionOrder,
)
from .common import LINE_STATUS_LABELS, get_settings, money, round_qty


def serialize_capability(row: ProductionLineCapability) -> dict:
    return {
        "id": row.id,
        "line_id": row.line_id,
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "product_sku": row.product.sku if row.product else "",
        "priority": int(row.priority or 1),
        "speed": float(row.speed or 0),
        "efficiency": float(row.efficiency if row.efficiency is not None else 1),
        "changeover_minutes": int(row.changeover_minutes or 0),
        "allowed": bool(row.allowed),
        "restriction": row.restriction or "",
    }


def serialize_line(line: ProductionLine, *, with_capabilities: bool = True) -> dict:
    return {
        "id": line.id,
        "code": line.code,
        "name": line.name,
        "workshop": line.workshop or "",
        "status": line.status,
        "status_label": LINE_STATUS_LABELS.get(line.status, line.status),
        "shift_hours": float(line.shift_hours or 0),
        "shifts": int(line.shifts or 1),
        "speed": float(line.speed or 0),
        "efficiency": float(line.efficiency if line.efficiency is not None else 1),
        "changeover_minutes": int(line.changeover_minutes or 0),
        "cleaning_minutes": int(line.cleaning_minutes or 0),
        "allow_overtime": bool(line.allow_overtime),
        "manager": line.manager or "",
        "remark": line.remark or "",
        "is_active": bool(line.is_active),
        "capacity_minutes_per_day": capacity_minutes_per_day(line),
        "capabilities": [serialize_capability(item) for item in (line.capabilities or [])]
        if with_capabilities
        else [],
    }


def capacity_minutes_per_day(line: ProductionLine, shift_hours: Optional[float] = None) -> float:
    """每天可用产能（分钟）：班次 × 每班工时 × 效率 − 清洁时间。"""
    hours = float(shift_hours if shift_hours is not None else (line.shift_hours or 0))
    efficiency = float(line.efficiency if line.efficiency is not None else 1)
    minutes = hours * 60 * int(line.shifts or 1) * max(efficiency, 0.05)
    minutes -= int(line.cleaning_minutes or 0)
    return max(round(minutes, 2), 0)


def list_lines(db: Session, include_inactive: bool = False) -> List[ProductionLine]:
    stmt = (
        select(ProductionLine)
        .options(
            selectinload(ProductionLine.capabilities).selectinload(
                ProductionLineCapability.product
            )
        )
        .order_by(ProductionLine.id)
    )
    if not include_inactive:
        stmt = stmt.where(ProductionLine.is_active == True)  # noqa: E712
    return list(db.scalars(stmt).all())


def get_line(db: Session, line_id: int) -> ProductionLine:
    line = db.get(ProductionLine, line_id)
    if not line:
        raise HTTPException(status_code=404, detail="生产线不存在")
    return line


def create_line(db: Session, payload: dict, user) -> ProductionLine:
    code = str(payload.get("code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="生产线编号不能为空")
    if db.scalar(select(ProductionLine).where(ProductionLine.code == code)):
        raise HTTPException(status_code=400, detail="生产线编号已存在")
    line = ProductionLine(
        code=code[:30],
        name=str(payload.get("name") or code)[:80],
        workshop=str(payload.get("workshop") or "")[:60],
        status=str(payload.get("status") or "normal"),
        shift_hours=float(payload.get("shift_hours") or 8),
        shifts=int(payload.get("shifts") or 1),
        speed=float(payload.get("speed") or 0),
        efficiency=float(payload.get("efficiency") or 1),
        changeover_minutes=int(payload.get("changeover_minutes") or 0),
        cleaning_minutes=int(payload.get("cleaning_minutes") or 0),
        allow_overtime=bool(payload.get("allow_overtime")),
        manager=str(payload.get("manager") or "")[:50],
        remark=str(payload.get("remark") or ""),
        is_active=bool(payload.get("is_active", True)),
    )
    db.add(line)
    db.commit()
    db.refresh(line)
    return line


def update_line(db: Session, line_id: int, payload: dict) -> ProductionLine:
    line = get_line(db, line_id)
    for field in ("name", "workshop", "status", "manager", "remark"):
        if field in payload and payload[field] is not None:
            setattr(line, field, str(payload[field])[: (300 if field == "remark" else 80)])
    for field, cast in (
        ("shift_hours", float),
        ("shifts", int),
        ("speed", float),
        ("efficiency", float),
        ("changeover_minutes", int),
        ("cleaning_minutes", int),
    ):
        if field in payload and payload[field] is not None:
            setattr(line, field, cast(payload[field]))
    if "allow_overtime" in payload:
        line.allow_overtime = bool(payload["allow_overtime"])
    if "is_active" in payload:
        line.is_active = bool(payload["is_active"])
    db.commit()
    db.refresh(line)
    return line


def delete_line(db: Session, line_id: int) -> None:
    line = get_line(db, line_id)
    used = db.scalar(
        select(ProductionOrder.id).where(ProductionOrder.line_id == line.id).limit(1)
    )
    if used:
        raise HTTPException(status_code=400, detail="该生产线已有生产工单引用，不能删除，可改为停用")
    db.query(ProductionLineCapability).filter(
        ProductionLineCapability.line_id == line.id
    ).delete()
    db.query(ProductionLineMaintenance).filter(
        ProductionLineMaintenance.line_id == line.id
    ).delete()
    db.delete(line)
    db.commit()


def add_capability(db: Session, line_id: int, payload: dict) -> ProductionLineCapability:
    line = get_line(db, line_id)
    product_id = int(payload.get("product_id") or 0)
    if not product_id:
        raise HTTPException(status_code=400, detail="请选择产品")
    row = db.scalar(
        select(ProductionLineCapability)
        .where(ProductionLineCapability.line_id == line.id)
        .where(ProductionLineCapability.product_id == product_id)
    )
    if row:
        raise HTTPException(status_code=400, detail="该产品与生产线适配关系已存在")
    row = ProductionLineCapability(
        line_id=line.id,
        product_id=product_id,
        priority=int(payload.get("priority") or 1),
        speed=float(payload.get("speed") or 0),
        efficiency=float(payload.get("efficiency") or 1),
        changeover_minutes=int(payload.get("changeover_minutes") or 0),
        allowed=bool(payload.get("allowed", True)),
        restriction=str(payload.get("restriction") or "")[:200],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def remove_capability(db: Session, line_id: int, capability_id: int) -> None:
    row = db.get(ProductionLineCapability, capability_id)
    if not row or row.line_id != line_id:
        raise HTTPException(status_code=404, detail="适配关系不存在")
    db.delete(row)
    db.commit()


def add_maintenance(db: Session, line_id: int, payload: dict, user) -> ProductionLineMaintenance:
    line = get_line(db, line_id)
    start = payload.get("start_at")
    end = payload.get("end_at")
    if not start or not end:
        raise HTTPException(status_code=400, detail="请填写维护开始与结束时间")
    try:
        start_at = datetime.fromisoformat(str(start))
        end_at = datetime.fromisoformat(str(end))
    except ValueError:
        raise HTTPException(status_code=400, detail="时间格式不正确")
    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="维护结束时间必须晚于开始时间")
    row = ProductionLineMaintenance(
        line_id=line.id,
        start_at=start_at,
        end_at=end_at,
        kind=str(payload.get("kind") or "maintenance"),
        reason=str(payload.get("reason") or "")[:200],
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def remove_maintenance(db: Session, maintenance_id: int) -> None:
    row = db.get(ProductionLineMaintenance, maintenance_id)
    if not row:
        raise HTTPException(status_code=404, detail="维护窗口不存在")
    db.delete(row)
    db.commit()


def candidate_capabilities(db: Session, product_id: int) -> List[ProductionLineCapability]:
    """产品可用的生产线适配：只返回 allowed 且产线启用的记录，按优先级排序。"""
    rows = db.scalars(
        select(ProductionLineCapability)
        .options(selectinload(ProductionLineCapability.line))
        .where(ProductionLineCapability.product_id == product_id)
        .where(ProductionLineCapability.allowed == True)  # noqa: E712
        .order_by(ProductionLineCapability.priority, ProductionLineCapability.id)
    ).all()
    return [
        row
        for row in rows
        if row.line
        and row.line.is_active
        and row.line.status not in ("fault", "paused")
    ]


def effective_speed(line: ProductionLine, capability: Optional[ProductionLineCapability]) -> float:
    """有效产能（件/小时）：适配速度优先，其次产线标准速度。0 表示未配置。"""
    speed = float(capability.speed or 0) if capability else 0.0
    if speed <= 0:
        speed = float(line.speed or 0)
    efficiency = float(
        (capability.efficiency if capability and capability.efficiency else None)
        or line.efficiency
        or 1
    )
    return max(speed * max(efficiency, 0.05), 0.0)


def changeover_minutes(
    line: ProductionLine, capability: Optional[ProductionLineCapability]
) -> int:
    if capability and int(capability.changeover_minutes or 0) > 0:
        return int(capability.changeover_minutes)
    return int(line.changeover_minutes or 0)


def maintenance_blocks(db: Session, line_id: int, start: datetime, end: datetime) -> List[dict]:
    rows = db.scalars(
        select(ProductionLineMaintenance)
        .where(ProductionLineMaintenance.line_id == line_id)
        .where(ProductionLineMaintenance.end_at >= start)
        .where(ProductionLineMaintenance.start_at <= end)
        .order_by(ProductionLineMaintenance.start_at)
    ).all()
    return [
        {
            "id": row.id,
            "start_at": row.start_at,
            "end_at": row.end_at,
            "kind": row.kind,
            "reason": row.reason,
        }
        for row in rows
    ]


def schedule_conflicts(
    db: Session, line_id: int, start: datetime, end: datetime, exclude_wo_id: Optional[int] = None
) -> List[dict]:
    """同一产线时间重叠检测：工单与维护窗口都算冲突。"""
    rows = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.line_id == line_id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .where(ProductionOrder.plan_start.is_not(None))
        .where(ProductionOrder.plan_end.is_not(None))
        .where(ProductionOrder.plan_start < end)
        .where(ProductionOrder.plan_end > start)
    ).all()
    conflicts = [
        {
            "type": "work_order",
            "id": row.id,
            "order_no": row.order_no,
            "start_at": row.plan_start,
            "end_at": row.plan_end,
        }
        for row in rows
        if exclude_wo_id is None or row.id != exclude_wo_id
    ]
    conflicts.extend(
        {"type": "maintenance", **block}
        for block in maintenance_blocks(db, line_id, start, end)
    )
    return conflicts


def utilization(db: Session, line: ProductionLine, days: int = 7) -> dict:
    """产线利用率：近期已排程工时 / 可用产能。没有真实排程时返回 0，不编造。"""
    from datetime import timedelta

    settings = get_settings(db)
    now = datetime.now()
    end = now + timedelta(days=days)
    rows = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.line_id == line.id)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress", "completed"]))
        .where(ProductionOrder.plan_start.is_not(None))
        .where(ProductionOrder.plan_end.is_not(None))
        .where(ProductionOrder.plan_end >= now)
        .where(ProductionOrder.plan_start <= end)
    ).all()
    scheduled_minutes = sum(
        max((row.plan_end - row.plan_start).total_seconds() / 60, 0) for row in rows
    )
    capacity = capacity_minutes_per_day(line, settings.shift_hours) * days
    return {
        "line_id": line.id,
        "line_name": line.name,
        "days": days,
        "scheduled_minutes": round(scheduled_minutes, 1),
        "capacity_minutes": round(capacity, 1),
        "rate": round(scheduled_minutes / capacity * 100, 1) if capacity else 0,
        "work_orders": len(rows),
        "cost_rate": money(line.speed),
    }
