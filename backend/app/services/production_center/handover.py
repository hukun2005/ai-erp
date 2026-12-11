"""AI 自动交接班：班次总结与下一班任务全部从真实业务数据汇总。

系统已经掌握的数字不再要求员工重复录入；只有确实需要人工判断的事项
（例如质量处理意见）才保留签收与备注。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    ProductionEquipment,
    ProductionEquipmentFault,
    ProductionException,
    ProductionMaintenanceTask,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionOverissue,
    ProductionShift,
    ProductionShiftHandover,
)
from ...utils import gen_order_no
from . import materials
from .common import round_qty


def serialize_handover(row: ProductionShiftHandover) -> dict:
    return {
        "id": row.id,
        "handover_no": row.handover_no,
        "shift_code": row.shift_code,
        "line_id": row.line_id,
        "shift_date": row.shift_date,
        "window_start": row.window_start,
        "window_end": row.window_end,
        "summary": row.summary,
        "tasks": row.tasks,
        "exceptions": row.exceptions,
        "status": row.status,
        "auto_generated": bool(row.auto_generated),
        "generated_by": row.generated_by,
        "confirmed_by": row.confirmed_by,
        "confirmed_at": row.confirmed_at,
        "created_at": row.created_at,
    }


def ensure_default_shift(db: Session) -> ProductionShift:
    row = db.scalar(select(ProductionShift).where(ProductionShift.enabled.is_(True)))
    if row:
        return row
    row = ProductionShift(
        code="DAY",
        name="白班",
        start_hour=8,
        end_hour=20,
        enabled=True,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_shifts(db: Session) -> List[dict]:
    rows = db.scalars(select(ProductionShift).order_by(ProductionShift.id)).all()
    return [
        {
            "id": row.id,
            "code": row.code,
            "name": row.name,
            "start_hour": row.start_hour,
            "end_hour": row.end_hour,
            "line_id": row.line_id,
            "enabled": bool(row.enabled),
        }
        for row in rows
    ]


def create_shift(db: Session, payload: dict, user) -> ProductionShift:
    code = str(payload.get("code") or "").strip()[:20]
    if not code:
        raise HTTPException(status_code=400, detail="班次编码必填")
    if db.scalar(select(ProductionShift).where(ProductionShift.code == code)):
        raise HTTPException(status_code=409, detail="班次编码已存在")
    row = ProductionShift(
        code=code,
        name=str(payload.get("name") or code)[:40],
        start_hour=int(payload.get("start_hour") if payload.get("start_hour") is not None else 8),
        end_hour=int(payload.get("end_hour") if payload.get("end_hour") is not None else 20),
        line_id=payload.get("line_id"),
        enabled=bool(payload.get("enabled", True)),
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _window(shift: ProductionShift, day: str) -> tuple:
    try:
        base = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        day = base.strftime("%Y-%m-%d")
    start = base.replace(hour=int(shift.start_hour or 0))
    end = base.replace(hour=int(shift.end_hour or 0))
    if end <= start:
        end = end + timedelta(days=1)
    return start, end, day


def _ledger_scope(db: Session, order_ids: List[int], start: datetime, end: datetime) -> dict:
    if not order_ids:
        return {"issued": 0, "overissue": 0, "consumed": 0, "returned": 0, "damaged": 0, "amount": 0}
    rows = db.scalars(
        select(ProductionMaterialLedger)
        .where(
            ProductionMaterialLedger.production_id.in_(order_ids),
            ProductionMaterialLedger.created_at >= start,
            ProductionMaterialLedger.created_at <= end,
        )
    ).all()
    totals = {"issued": 0.0, "overissue": 0.0, "consumed": 0.0, "returned": 0.0, "damaged": 0.0, "amount": 0.0}
    for row in rows:
        qty = float(row.quantity or 0)
        if row.event_type == "issue":
            totals["issued"] += qty
        elif row.event_type == "overissue_issue":
            totals["overissue"] += qty
        elif row.event_type == "consumption":
            totals["consumed"] += qty
        elif row.event_type == "return":
            totals["returned"] += qty
        elif row.event_type in ("damage", "scrap"):
            totals["damaged"] += qty
        totals["amount"] += float(row.amount or 0)
    return {key: round_qty(value) if key != "amount" else round(value, 2) for key, value in totals.items()}


def generate_report(db: Session, payload: dict, user) -> dict:
    """生成交接班报告；同一班次同一产线同一天重复调用返回既有报告。"""
    shift_code = str(payload.get("shift_code") or "").strip()
    if shift_code:
        shift = db.scalar(select(ProductionShift).where(ProductionShift.code == shift_code))
        if not shift:
            raise HTTPException(status_code=404, detail="班次不存在")
    else:
        shift = ensure_default_shift(db)
    line_id = payload.get("line_id")
    line_id = int(line_id) if line_id else None
    day = str(payload.get("shift_date") or datetime.now().strftime("%Y-%m-%d"))
    start, end, day = _window(shift, day)
    existing = db.scalar(
        select(ProductionShiftHandover)
        .where(
            ProductionShiftHandover.shift_code == shift.code,
            ProductionShiftHandover.line_id == line_id,
            ProductionShiftHandover.shift_date == day,
        )
        .order_by(ProductionShiftHandover.id.desc())
    )
    if existing:
        return {"duplicate": True, "handover": serialize_handover(existing)}

    query = select(ProductionOrder).where(
        ProductionOrder.status.in_(["planned", "released", "in_progress", "completed"])
    )
    if line_id:
        query = query.where(ProductionOrder.line_id == line_id)
    orders = db.scalars(query.order_by(ProductionOrder.priority.desc(), ProductionOrder.id)).all()
    active = [
        order
        for order in orders
        if order.status in ("released", "in_progress")
        or (order.completed_at and start <= order.completed_at <= end)
        or (order.created_at and start <= order.created_at <= end)
    ]
    order_ids = [order.id for order in active]
    ledger = _ledger_scope(db, order_ids, start, end)
    planned = sum(float(order.quantity or 0) for order in active)
    reported = sum(float(order.reported_qty or 0) for order in active)
    good = sum(float(order.good_qty or 0) for order in active)
    defect = sum(float(order.defect_qty or 0) for order in active)
    rework = sum(float(order.rework_qty or 0) for order in active)
    scraps = sum(float(order.scrap_qty or 0) for order in active)
    progress = round(good / planned * 100, 1) if planned else 0

    material_balance = []
    for order in active:
        if order.status not in ("released", "in_progress"):
            continue
        for row in materials.material_summary(db, order):
            if float(row.get("balance") or 0) > 0:
                material_balance.append(
                    {
                        "production_id": order.id,
                        "order_no": order.order_no,
                        "product_id": row["product_id"],
                        "product_name": row["product_name"],
                        "balance": row["balance"],
                        "unit": row.get("unit") or "",
                    }
                )

    faults = []
    if line_id:
        equipment_ids = [
            row.id
            for row in db.scalars(
                select(ProductionEquipment).where(ProductionEquipment.line_id == line_id)
            ).all()
        ]
        if equipment_ids:
            faults = [
                {
                    "equipment_id": row.equipment_id,
                    "fault_type": row.fault_type,
                    "reason": row.reason,
                    "downtime_minutes": round(float(row.downtime_minutes or 0), 1),
                    "status": row.status,
                    "occurred_at": row.occurred_at,
                }
                for row in db.scalars(
                    select(ProductionEquipmentFault).where(
                        ProductionEquipmentFault.equipment_id.in_(equipment_ids),
                        ProductionEquipmentFault.occurred_at >= start,
                        ProductionEquipmentFault.occurred_at <= end,
                    )
                ).all()
            ]

    open_exceptions = [
        {
            "id": row.id,
            "exception_type": row.exception_type,
            "level": row.level,
            "title": row.title,
            "status": row.status,
            "detected_at": row.detected_at,
        }
        for row in db.scalars(
            select(ProductionException).where(
                ProductionException.status.in_(["open", "processing"]),
                ProductionException.production_id.is_not(None),
                ProductionException.production_id.in_(order_ids or [0]),
            )
        ).all()
    ]

    tasks = []
    for order in orders:
        if order.status not in ("planned", "released", "in_progress"):
            continue
        remaining = round_qty(max(float(order.quantity or 0) - float(order.good_qty or 0), 0))
        if remaining <= 0:
            continue
        tasks.append(
            {
                "type": "continue_production",
                "priority": "high" if order.priority >= 8 else "medium",
                "production_id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "title": f"继续生产 {order.order_no}",
                "remaining_qty": remaining,
                "line_id": order.line_id,
                "plan_end": order.plan_end,
                "detail": (
                    f"计划 {round_qty(order.quantity)}，良品 {round_qty(order.good_qty)}，"
                    f"剩余 {remaining:g}"
                ),
            }
        )
        if order.plan_end and order.plan_end < datetime.now() + timedelta(days=3):
            tasks.append(
                {
                    "type": "delivery_risk",
                    "priority": "high",
                    "production_id": order.id,
                    "order_no": order.order_no,
                    "title": f"交期临近：{order.order_no}",
                    "plan_end": order.plan_end,
                    "detail": "计划完工时间在 3 天内，请优先安排",
                }
            )
    overissues = db.scalars(
        select(ProductionOverissue).where(
            ProductionOverissue.status.in_(["submitted", "warehouse_review", "approved", "partial_issued"])
        )
    ).all()
    for row in overissues:
        if line_id:
            order = db.get(ProductionOrder, row.production_id)
            if not order or order.line_id != line_id:
                continue
        tasks.append(
            {
                "type": "pending_overissue",
                "priority": "high" if row.status == "warehouse_review" else "medium",
                "production_id": row.production_id,
                "title": f"待处理超领 {row.overissue_no}",
                "detail": f"状态 {row.status}，数量 {round_qty(row.requested_qty)}",
                "status": row.status,
            }
        )
    for item in material_balance:
        tasks.append(
            {
                "type": "return_material",
                "priority": "medium",
                "production_id": item["production_id"],
                "order_no": item["order_no"],
                "title": f"线边余料待退回：{item['product_name']}",
                "detail": f"剩余 {item['balance']:g}{item['unit']}",
            }
        )
    maintenance_query = select(ProductionMaintenanceTask).where(
        ProductionMaintenanceTask.status.in_(["planned", "assigned"]),
        ProductionMaintenanceTask.planned_start.is_not(None),
        ProductionMaintenanceTask.planned_start <= end + timedelta(days=2),
    )
    if line_id:
        maintenance_query = maintenance_query.where(ProductionMaintenanceTask.line_id == line_id)
    for row in db.scalars(maintenance_query).all():
        tasks.append(
            {
                "type": "maintenance",
                "priority": "medium",
                "title": f"设备维护 {row.task_no}",
                "detail": f"计划 {row.planned_start:%Y-%m-%d %H:%M}，负责人 {row.assignee or '未派工'}",
                "task_no": row.task_no,
            }
        )

    summary = {
        "shift_code": shift.code,
        "shift_name": shift.name,
        "line_id": line_id,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "orders": len(active),
        "planned_qty": round_qty(planned),
        "reported_qty": round_qty(reported),
        "good_qty": round_qty(good),
        "defect_qty": round_qty(defect),
        "rework_qty": round_qty(rework),
        "scrap_qty": round_qty(scraps),
        "progress_rate": progress,
        "material_issued": ledger["issued"],
        "material_overissue": ledger["overissue"],
        "material_consumed": ledger["consumed"],
        "material_returned": ledger["returned"],
        "material_damaged": ledger["damaged"],
        "material_amount": ledger["amount"],
        "line_side_balance": [
            {"product_name": item["product_name"], "quantity": item["balance"]}
            for item in material_balance
        ],
        "faults": faults,
        "open_exceptions": len(open_exceptions),
        "order_list": [
            {
                "id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "status": order.status,
                "planned_qty": round_qty(order.quantity),
                "good_qty": round_qty(order.good_qty),
                "remaining_qty": round_qty(
                    max(float(order.quantity or 0) - float(order.good_qty or 0), 0)
                ),
            }
            for order in active
        ],
        "data_note": "全部数字来自生产工单、材料台账、设备故障与异常中心的正式记录",
    }
    row = ProductionShiftHandover(
        handover_no=gen_order_no(db, ProductionShiftHandover, "SH", field="handover_no"),
        shift_code=shift.code,
        line_id=line_id,
        shift_date=day,
        window_start=start,
        window_end=end,
        summary=summary,
        tasks=tasks,
        exceptions=open_exceptions,
        status="generated",
        auto_generated=True,
        generated_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"duplicate": False, "handover": serialize_handover(row)}


def list_reports(db: Session, params: dict) -> dict:
    query = select(ProductionShiftHandover)
    if params.get("line_id"):
        query = query.where(ProductionShiftHandover.line_id == int(params["line_id"]))
    if params.get("shift_code"):
        query = query.where(ProductionShiftHandover.shift_code == params["shift_code"])
    if params.get("shift_date"):
        query = query.where(ProductionShiftHandover.shift_date == params["shift_date"])
    rows = db.scalars(
        query.order_by(ProductionShiftHandover.id.desc()).limit(int(params.get("limit") or 50))
    ).all()
    return {"items": [serialize_handover(row) for row in rows], "total": len(rows)}


def get_report(db: Session, handover_id: int) -> ProductionShiftHandover:
    row = db.get(ProductionShiftHandover, handover_id)
    if not row:
        raise HTTPException(status_code=404, detail="交接班报告不存在")
    return row


def confirm_report(db: Session, row: ProductionShiftHandover, payload: dict, user) -> ProductionShiftHandover:
    if row.status == "confirmed":
        return row
    row.status = "confirmed"
    row.confirmed_by = user.username
    row.confirmed_at = datetime.now()
    if payload.get("note"):
        summary = dict(row.summary or {})
        summary["handover_note"] = str(payload["note"])[:500]
        row.summary = summary
    db.commit()
    db.refresh(row)
    return row
