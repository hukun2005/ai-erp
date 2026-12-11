"""设备档案、运行记录、故障与维护任务。

设备数据只有两个来源：人工登记与真实设备接口。没有接口时不会伪造实时运行
数据；设备故障造成的停机写入产线占用，排程会自动跳过该时间段。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    Product,
    ProductionEquipment,
    ProductionEquipmentFault,
    ProductionEquipmentRun,
    ProductionLine,
    ProductionLineCapability,
    ProductionLineMaintenance,
    ProductionMaintenancePlan,
    ProductionMaintenanceTask,
    ProductionOrder,
)
from ...utils import gen_order_no
from .common import money, parse_dt, round_qty

EQUIPMENT_STATUS_LABELS = {
    "running": "运行中",
    "idle": "待机",
    "maintenance": "维护中",
    "fault": "故障停机",
    "offline": "停用",
}
TASK_STATUS_LABELS = {
    "planned": "已计划",
    "assigned": "已派工",
    "in_progress": "维保中",
    "done": "已完成",
    "cancelled": "已取消",
}


def serialize_equipment(row: ProductionEquipment) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "line_id": row.line_id,
        "line_name": row.line.name if row.line else "",
        "category": row.category,
        "capacity_per_hour": round(float(row.capacity_per_hour or 0), 2),
        "status": row.status,
        "status_label": EQUIPMENT_STATUS_LABELS.get(row.status, row.status),
        "commissioned_at": row.commissioned_at,
        "maintenance_cycle_days": row.maintenance_cycle_days,
        "hour_cost": round(float(row.hour_cost or 0), 2),
        "data_source": row.data_source,
        "remark": row.remark,
        "is_active": bool(row.is_active),
    }


def serialize_fault(row: ProductionEquipmentFault) -> dict:
    return {
        "id": row.id,
        "equipment_id": row.equipment_id,
        "equipment_name": row.equipment.name if row.equipment else "",
        "line_id": row.line_id,
        "occurred_at": row.occurred_at,
        "resolved_at": row.resolved_at,
        "fault_type": row.fault_type,
        "reason": row.reason,
        "downtime_minutes": round(float(row.downtime_minutes or 0), 1),
        "repair_cost": money(row.repair_cost),
        "production_impact": row.production_impact,
        "status": row.status,
        "reported_by": row.reported_by,
    }


def serialize_plan(row: ProductionMaintenancePlan) -> dict:
    return {
        "id": row.id,
        "equipment_id": row.equipment_id,
        "equipment_name": row.equipment.name if hasattr(row, "equipment") and row.equipment else "",
        "line_id": row.line_id,
        "kind": row.kind,
        "cycle_days": row.cycle_days,
        "next_due_at": row.next_due_at,
        "standard_minutes": row.standard_minutes,
        "material_note": row.material_note,
        "enabled": bool(row.enabled),
        "note": row.note,
    }


def serialize_task(row: ProductionMaintenanceTask) -> dict:
    return {
        "id": row.id,
        "task_no": row.task_no,
        "equipment_id": row.equipment_id,
        "equipment_name": row.equipment.name if row.equipment else "",
        "line_id": row.line_id,
        "plan_id": row.plan_id,
        "kind": row.kind,
        "status": row.status,
        "status_label": TASK_STATUS_LABELS.get(row.status, row.status),
        "risk_level": row.risk_level,
        "approval_status": row.approval_status,
        "planned_start": row.planned_start,
        "planned_end": row.planned_end,
        "assignee": row.assignee,
        "actual_start": row.actual_start,
        "actual_end": row.actual_end,
        "material_cost": money(row.material_cost),
        "labor_cost": money(row.labor_cost),
        "total_cost": money(row.total_cost),
        "note": row.note,
    }


def list_equipments(db: Session, params: dict) -> List[dict]:
    query = select(ProductionEquipment)
    if params.get("line_id"):
        query = query.where(ProductionEquipment.line_id == int(params["line_id"]))
    if params.get("status"):
        query = query.where(ProductionEquipment.status == params["status"])
    if params.get("keyword"):
        kw = f"%{params['keyword'].strip()}%"
        query = query.where(
            ProductionEquipment.code.ilike(kw) | ProductionEquipment.name.ilike(kw)
        )
    return [
        serialize_equipment(row)
        for row in db.scalars(query.order_by(ProductionEquipment.id)).all()
    ]


def create_equipment(db: Session, payload: dict, user) -> ProductionEquipment:
    code = str(payload.get("code") or "").strip()[:40]
    name = str(payload.get("name") or "").strip()[:80]
    if not code or not name:
        raise HTTPException(status_code=400, detail="设备编号与名称必填")
    if db.scalar(select(ProductionEquipment).where(ProductionEquipment.code == code)):
        raise HTTPException(status_code=409, detail="设备编号已存在")
    line_id = payload.get("line_id")
    if line_id and not db.get(ProductionLine, int(line_id)):
        raise HTTPException(status_code=400, detail="所属生产线不存在")
    row = ProductionEquipment(
        code=code,
        name=name,
        line_id=int(line_id) if line_id else None,
        category=str(payload.get("category") or "")[:40],
        capacity_per_hour=float(payload.get("capacity_per_hour") or 0),
        status=str(payload.get("status") or "idle")[:20],
        commissioned_at=parse_dt(payload.get("commissioned_at")),
        maintenance_cycle_days=int(payload.get("maintenance_cycle_days") or 0),
        hour_cost=float(payload.get("hour_cost") or 0),
        data_source=str(payload.get("data_source") or "manual")[:20],
        remark=str(payload.get("remark") or "")[:2000],
        is_active=True,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_equipment(db: Session, row: ProductionEquipment, payload: dict, user) -> ProductionEquipment:
    if payload.get("line_id") is not None:
        line_id = payload["line_id"]
        if line_id and not db.get(ProductionLine, int(line_id)):
            raise HTTPException(status_code=400, detail="所属生产线不存在")
        row.line_id = int(line_id) if line_id else None
    for field in (
        "name",
        "category",
        "status",
        "data_source",
        "remark",
    ):
        if payload.get(field) is not None:
            setattr(row, field, str(payload[field])[:2000 if field == "remark" else 80])
    for field in ("capacity_per_hour", "hour_cost"):
        if payload.get(field) is not None:
            setattr(row, field, float(payload[field] or 0))
    if payload.get("maintenance_cycle_days") is not None:
        row.maintenance_cycle_days = int(payload["maintenance_cycle_days"] or 0)
    if payload.get("is_active") is not None:
        row.is_active = bool(payload["is_active"])
    row.updated_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row


def start_run(db: Session, equipment: ProductionEquipment, payload: dict, user) -> ProductionEquipmentRun:
    existing = db.scalar(
        select(ProductionEquipmentRun).where(
            ProductionEquipmentRun.equipment_id == equipment.id,
            ProductionEquipmentRun.status == "running",
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="该设备已有未结束的运行记录")
    row = ProductionEquipmentRun(
        equipment_id=equipment.id,
        start_at=payload.get("start_at") or datetime.now(),
        end_at=None,
        run_hours=0,
        output_qty=0,
        source=str(payload.get("source") or equipment.data_source or "manual")[:20],
        status="running",
        note=str(payload.get("note") or "")[:300],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    equipment.status = "running"
    db.commit()
    db.refresh(row)
    return row


def stop_run(db: Session, equipment: ProductionEquipment, payload: dict, user) -> ProductionEquipmentRun:
    row = db.scalar(
        select(ProductionEquipmentRun).where(
            ProductionEquipmentRun.equipment_id == equipment.id,
            ProductionEquipmentRun.status == "running",
        )
    )
    if not row:
        raise HTTPException(status_code=404, detail="没有进行中的运行记录")
    end_at = payload.get("end_at") or datetime.now()
    row.end_at = end_at
    hours = max((end_at - row.start_at).total_seconds() / 3600, 0)
    if payload.get("run_hours") is not None:
        hours = max(float(payload["run_hours"] or 0), 0)
    row.run_hours = round(hours, 2)
    row.output_qty = round_qty(payload.get("output_qty") or 0)
    row.status = "stopped"
    equipment.status = "idle"
    db.commit()
    db.refresh(row)
    return row


def register_fault(db: Session, payload: dict, user) -> ProductionEquipmentFault:
    """登记设备故障：写入停机占用，并评估受影响工单，重大停机转变更审批。"""
    equipment = db.get(ProductionEquipment, int(payload.get("equipment_id") or 0))
    if not equipment:
        raise HTTPException(status_code=400, detail="设备不存在")
    downtime = max(float(payload.get("downtime_minutes") or 0), 0)
    row = ProductionEquipmentFault(
        equipment_id=equipment.id,
        line_id=equipment.line_id,
        occurred_at=parse_dt(payload.get("occurred_at")) or datetime.now(),
        resolved_at=None,
        fault_type=str(payload.get("fault_type") or "")[:40],
        reason=str(payload.get("reason") or "")[:300],
        downtime_minutes=downtime,
        repair_cost=float(payload.get("repair_cost") or 0),
        production_impact="",
        status="open",
        reported_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    equipment.status = "fault"
    if equipment.line_id:
        start = row.occurred_at
        end = start + timedelta(minutes=downtime or 60)
        db.add(
            ProductionLineMaintenance(
                line_id=equipment.line_id,
                start_at=start,
                end_at=end,
                kind="downtime",
                reason=f"设备 {equipment.name} 故障：{row.reason or row.fault_type}",
                created_by=user.username,
                created_at=datetime.now(),
            )
        )
    db.flush()
    analysis = fault_schedule_analysis(db, row)
    row.production_impact = (
        f"受影响工单 {len(analysis['affected_orders'])} 张，"
        f"剩余数量 {analysis['remaining_qty']:g}"
    )
    db.commit()
    db.refresh(row)
    return row


def resolve_fault(db: Session, row: ProductionEquipmentFault, payload: dict, user) -> ProductionEquipmentFault:
    if row.status == "resolved":
        return row
    row.status = "resolved"
    row.resolved_at = parse_dt(payload.get("resolved_at")) or datetime.now()
    if payload.get("downtime_minutes") is not None:
        row.downtime_minutes = max(float(payload["downtime_minutes"] or 0), 0)
    if payload.get("repair_cost") is not None:
        row.repair_cost = float(payload["repair_cost"] or 0)
    if payload.get("reason"):
        row.reason = str(payload["reason"])[:300]
    equipment = db.get(ProductionEquipment, row.equipment_id)
    if equipment and equipment.status == "fault":
        equipment.status = "idle"
    db.commit()
    db.refresh(row)
    return row


def list_faults(db: Session, params: dict) -> List[dict]:
    query = select(ProductionEquipmentFault)
    if params.get("status"):
        query = query.where(ProductionEquipmentFault.status == params["status"])
    if params.get("line_id"):
        query = query.where(ProductionEquipmentFault.line_id == int(params["line_id"]))
    if params.get("equipment_id"):
        query = query.where(
            ProductionEquipmentFault.equipment_id == int(params["equipment_id"])
        )
    rows = db.scalars(query.order_by(ProductionEquipmentFault.id.desc()).limit(200)).all()
    result = []
    for row in rows:
        data = serialize_fault(row)
        equipment = db.get(ProductionEquipment, row.equipment_id)
        data["equipment_name"] = equipment.name if equipment else ""
        result.append(data)
    return result


def fault_schedule_analysis(db: Session, fault: ProductionEquipmentFault) -> dict:
    """设备故障的排程影响：受影响工单、剩余数量、可替代产线与交期变化。"""
    line_id = fault.line_id
    orders: List[ProductionOrder] = []
    if line_id:
        orders = db.scalars(
            select(ProductionOrder)
            .where(
                ProductionOrder.line_id == line_id,
                ProductionOrder.status.in_(["planned", "released", "in_progress"]),
            )
            .order_by(ProductionOrder.priority.desc(), ProductionOrder.id)
        ).all()
    remaining = sum(
        max(float(order.quantity or 0) - float(order.good_qty or 0), 0) for order in orders
    )
    alternates = []
    if line_id:
        capabilities = db.scalars(
            select(ProductionLineCapability).where(
                ProductionLineCapability.line_id == line_id,
                ProductionLineCapability.allowed.is_(True),
            )
        ).all()
        product_ids = {cap.product_id for cap in capabilities}
        if product_ids:
            rows = db.scalars(
                select(ProductionLineCapability).where(
                    ProductionLineCapability.product_id.in_(product_ids),
                    ProductionLineCapability.line_id != line_id,
                    ProductionLineCapability.allowed.is_(True),
                )
            ).all()
            seen = set()
            for cap in rows:
                line = db.get(ProductionLine, cap.line_id)
                if not line or not line.is_active or line.status in ("fault", "maintenance"):
                    continue
                if line.id in seen:
                    continue
                seen.add(line.id)
                capacity = float(cap.speed or line.speed or 0) * float(line.efficiency or 1)
                remaining_minutes = (
                    round(remaining / capacity * 60, 1) if capacity > 0 and remaining else None
                )
                alternates.append(
                    {
                        "line_id": line.id,
                        "line_name": line.name,
                        "status": line.status,
                        "changeover_minutes": int(cap.changeover_minutes or line.changeover_minutes or 0),
                        "capacity_per_hour": round(capacity, 2),
                        "estimated_minutes": remaining_minutes,
                        "products": sorted(product_ids & {cap.product_id}),
                    }
                )
    return {
        "fault_id": fault.id,
        "equipment_id": fault.equipment_id,
        "line_id": line_id,
        "downtime_minutes": round(float(fault.downtime_minutes or 0), 1),
        "affected_orders": [
            {
                "id": order.id,
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "quantity": round_qty(order.quantity),
                "good_qty": round_qty(order.good_qty),
                "remaining_qty": round_qty(
                    max(float(order.quantity or 0) - float(order.good_qty or 0), 0)
                ),
                "status": order.status,
                "priority": order.priority,
                "plan_end": order.plan_end,
                "in_progress": bool(order.started_at),
            }
            for order in orders
        ],
        "remaining_qty": round_qty(remaining),
        "alternate_lines": alternates,
        "suggestion": (
            "存在可替代产线，建议将未开工工单转线并重排"
            if alternates
            else "没有可用替代产线，建议等待维修完成或调整交期并通知销售"
        ),
        "auto_executable": bool(alternates)
        and all(not order.started_at for order in orders),
    }


def auto_apply_fault_plan(db: Session, fault: ProductionEquipmentFault, user) -> dict:
    """低风险自动调整：只允许挪动未开工工单，已开工工单必须人工确认。"""
    analysis = fault_schedule_analysis(db, fault)
    if not analysis["auto_executable"]:
        return {
            "applied": 0,
            "skipped": True,
            "reason": "存在已开工工单或没有替代产线，需人工确认",
            "analysis": analysis,
        }
    target = next(
        (line for line in analysis["alternate_lines"] if line["status"] == "normal"), None
    )
    if not target:
        return {"applied": 0, "skipped": True, "reason": "没有正常状态的替代产线", "analysis": analysis}
    applied = 0
    for order in db.scalars(
        select(ProductionOrder).where(
            ProductionOrder.line_id == fault.line_id,
            ProductionOrder.status.in_(["planned", "released"]),
            ProductionOrder.started_at.is_(None),
        )
    ).all():
        order.line_id = target["line_id"]
        order.ai_reason = f"设备故障自动转线：{fault.reason or fault.fault_type}"[:300]
        applied += 1
    db.commit()
    return {"applied": applied, "skipped": False, "target_line": target, "analysis": analysis}


def list_plans(db: Session, params: dict) -> List[dict]:
    query = select(ProductionMaintenancePlan)
    if params.get("equipment_id"):
        query = query.where(
            ProductionMaintenancePlan.equipment_id == int(params["equipment_id"])
        )
    rows = db.scalars(query.order_by(ProductionMaintenancePlan.id)).all()
    result = []
    for row in rows:
        data = serialize_plan(row)
        equipment = db.get(ProductionEquipment, row.equipment_id)
        data["equipment_name"] = equipment.name if equipment else ""
        result.append(data)
    return result


def create_plan(db: Session, payload: dict, user) -> ProductionMaintenancePlan:
    equipment = db.get(ProductionEquipment, int(payload.get("equipment_id") or 0))
    if not equipment:
        raise HTTPException(status_code=400, detail="设备不存在")
    cycle = int(payload.get("cycle_days") or 0)
    if cycle <= 0:
        raise HTTPException(status_code=400, detail="维护周期必须大于 0 天")
    row = ProductionMaintenancePlan(
        equipment_id=equipment.id,
        line_id=equipment.line_id,
        kind=str(payload.get("kind") or "periodic")[:20],
        cycle_days=cycle,
        next_due_at=parse_dt(payload.get("next_due_at")) or (datetime.now() + timedelta(days=cycle)),
        standard_minutes=int(payload.get("standard_minutes") or 60),
        material_note=str(payload.get("material_note") or "")[:300],
        enabled=bool(payload.get("enabled", True)),
        note=str(payload.get("note") or "")[:300],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def generate_due_tasks(db: Session, user, lookahead_days: int = 7) -> dict:
    """按计划生成到期维护任务，同一计划同一到期日只生成一次。"""
    now = datetime.now()
    horizon = now + timedelta(days=max(lookahead_days, 0))
    created = 0
    skipped = 0
    for plan in db.scalars(
        select(ProductionMaintenancePlan).where(
            ProductionMaintenancePlan.enabled.is_(True),
            ProductionMaintenancePlan.next_due_at <= horizon,
        )
    ).all():
        due_date = plan.next_due_at.date().isoformat()
        exists = db.scalar(
            select(ProductionMaintenanceTask).where(
                ProductionMaintenanceTask.plan_id == plan.id,
                ProductionMaintenanceTask.note.like(f"到期日 {due_date}%"),
            )
        )
        if exists:
            skipped += 1
            continue
        equipment = db.get(ProductionEquipment, plan.equipment_id)
        db.add(
            ProductionMaintenanceTask(
                task_no=gen_order_no(db, ProductionMaintenanceTask, "MT", field="task_no"),
                equipment_id=plan.equipment_id,
                line_id=plan.line_id,
                plan_id=plan.id,
                kind=plan.kind,
                status="planned",
                risk_level="low",
                approval_status="pending" if plan.line_id else "not_required",
                planned_start=plan.next_due_at,
                planned_end=plan.next_due_at + timedelta(minutes=plan.standard_minutes),
                note=f"到期日 {due_date} 自动生成；{plan.material_note}"[:300],
                created_by=user.username,
                created_at=now,
            )
        )
        plan.next_due_at = plan.next_due_at + timedelta(days=plan.cycle_days)
        created += 1
    db.commit()
    return {"created": created, "skipped": skipped}


def create_task(db: Session, payload: dict, user) -> ProductionMaintenanceTask:
    equipment = db.get(ProductionEquipment, int(payload.get("equipment_id") or 0))
    if not equipment:
        raise HTTPException(status_code=400, detail="设备不存在")
    risk = str(payload.get("risk_level") or "low")
    if risk not in ("low", "medium", "high"):
        risk = "low"
    approval = "pending" if risk != "low" or equipment.line_id else "not_required"
    row = ProductionMaintenanceTask(
        task_no=gen_order_no(db, ProductionMaintenanceTask, "MT", field="task_no"),
        equipment_id=equipment.id,
        line_id=equipment.line_id,
        kind=str(payload.get("kind") or "repair")[:20],
        status="planned",
        risk_level=risk,
        approval_status=approval,
        planned_start=parse_dt(payload.get("planned_start")) or datetime.now(),
        planned_end=parse_dt(payload.get("planned_end")),
        assignee=str(payload.get("assignee") or "")[:50],
        note=str(payload.get("note") or "")[:300],
        created_by=user.username,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_task_status(db: Session, row: ProductionMaintenanceTask, payload: dict, user) -> ProductionMaintenanceTask:
    action = str(payload.get("action") or "").strip()
    if row.approval_status == "pending" and action in ("start", "done"):
        raise HTTPException(status_code=400, detail="该维护任务影响生产线，需先审批")
    if action == "approve":
        row.approval_status = "approved"
    elif action == "assign":
        row.assignee = str(payload.get("assignee") or "")[:50]
        row.status = "assigned"
    elif action == "start":
        row.status = "in_progress"
        row.actual_start = datetime.now()
        equipment = db.get(ProductionEquipment, row.equipment_id)
        if equipment:
            equipment.status = "maintenance"
        if row.line_id:
            db.add(
                ProductionLineMaintenance(
                    line_id=row.line_id,
                    start_at=row.planned_start or datetime.now(),
                    end_at=row.planned_end or (datetime.now() + timedelta(hours=1)),
                    kind="maintenance",
                    reason=f"维护任务 {row.task_no}",
                    created_by=user.username,
                    created_at=datetime.now(),
                )
            )
    elif action == "done":
        row.status = "done"
        row.actual_end = datetime.now()
        row.material_cost = float(payload.get("material_cost") or row.material_cost or 0)
        row.labor_cost = float(payload.get("labor_cost") or row.labor_cost or 0)
        row.total_cost = round(row.material_cost + row.labor_cost, 2)
        equipment = db.get(ProductionEquipment, row.equipment_id)
        if equipment and equipment.status == "maintenance":
            equipment.status = "idle"
        if payload.get("note"):
            row.note = str(payload["note"])[:300]
    elif action == "cancel":
        row.status = "cancelled"
    else:
        raise HTTPException(status_code=400, detail="不支持的维护任务操作")
    db.commit()
    db.refresh(row)
    return row


def list_tasks(db: Session, params: dict) -> List[dict]:
    query = select(ProductionMaintenanceTask)
    if params.get("status"):
        query = query.where(ProductionMaintenanceTask.status == params["status"])
    if params.get("equipment_id"):
        query = query.where(
            ProductionMaintenanceTask.equipment_id == int(params["equipment_id"])
        )
    if params.get("line_id"):
        query = query.where(ProductionMaintenanceTask.line_id == int(params["line_id"]))
    rows = db.scalars(query.order_by(ProductionMaintenanceTask.id.desc()).limit(200)).all()
    return [serialize_task(row) for row in rows]


def maintenance_calendar(db: Session, params: dict) -> dict:
    """维护日历：未来维护任务、未处理故障与到期计划统一按日期展示。"""
    now = datetime.now()
    end = now + timedelta(days=int(params.get("days") or 30))
    tasks = db.scalars(
        select(ProductionMaintenanceTask)
        .where(
            ProductionMaintenanceTask.planned_start.is_not(None),
            ProductionMaintenanceTask.planned_start <= end,
            ProductionMaintenanceTask.status.in_(["planned", "assigned", "in_progress"]),
        )
        .order_by(ProductionMaintenanceTask.planned_start)
    ).all()
    faults = db.scalars(
        select(ProductionEquipmentFault)
        .where(
            ProductionEquipmentFault.occurred_at >= now - timedelta(days=30),
            ProductionEquipmentFault.occurred_at <= end,
        )
        .order_by(ProductionEquipmentFault.occurred_at)
    ).all()
    plans = db.scalars(
        select(ProductionMaintenancePlan).where(
            ProductionMaintenancePlan.enabled.is_(True),
            ProductionMaintenancePlan.next_due_at <= end,
        )
    ).all()
    return {
        "tasks": [serialize_task(row) for row in tasks],
        "faults": [serialize_fault(row) for row in faults],
        "plans": [serialize_plan(row) for row in plans],
    }


def _equipment_cost_by_line(db: Session, line_id: int) -> float:
    total = 0.0
    for row in db.scalars(
        select(ProductionEquipment).where(ProductionEquipment.line_id == line_id)
    ).all():
        total += float(row.hour_cost or 0)
    return total
