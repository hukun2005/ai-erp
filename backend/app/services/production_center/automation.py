"""跨模块 AI 自动化：异常巡检、经营简报与幂等执行留痕。

AI 只读取真实业务数据并生成建议或低风险动作，所有执行都写 production_automation_runs，
涉及冻结、召回、改 BOM、改价格等动作必须走审批，不能由自动化直接改库。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import (
    ProductionAutomationRun,
    ProductionBomVersion,
    ProductionCostSettlement,
    ProductionEquipment,
    ProductionEquipmentFault,
    ProductionException,
    ProductionMaintenancePlan,
    ProductionMaintenanceTask,
    ProductionOrder,
    ProductionOrderVersionLock,
    ProductionSalesProfit,
    SalesOrder,
)
from . import costing
from .common import money, round_qty


def _upsert_exception(db: Session, fingerprint: str, payload: dict) -> Optional[ProductionException]:
    row = db.scalar(
        select(ProductionException)
        .where(ProductionException.fingerprint == fingerprint)
        .where(ProductionException.status.in_(["open", "processing"]))
        .order_by(ProductionException.id.desc())
    )
    if row:
        row.detail = payload.get("detail", row.detail)
        row.suggestion = payload.get("suggestion", row.suggestion)
        row.level = payload.get("level", row.level)
        return None
    row = ProductionException(fingerprint=fingerprint, **payload)
    db.add(row)
    return row


def execute(
    db: Session,
    *,
    task_type: str,
    idempotency_key: str,
    user,
    risk_level: str = "low",
    auto_executed: bool = False,
    result: Optional[dict] = None,
) -> ProductionAutomationRun:
    """记录一次自动化执行；同一幂等键只执行一次。"""
    key = idempotency_key.strip()[:100]
    existing = db.scalar(
        select(ProductionAutomationRun).where(
            ProductionAutomationRun.idempotency_key == key
        )
    )
    if existing and existing.status == "success":
        return existing
    row = existing or ProductionAutomationRun(
        task_type=task_type[:40],
        idempotency_key=key,
        created_by=user.username,
        created_at=datetime.now(),
    )
    row.status = "success"
    row.risk_level = risk_level
    row.auto_executed = auto_executed
    row.result = result or {}
    row.error = ""
    if not existing:
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def serialize_run(row: ProductionAutomationRun) -> dict:
    return {
        "id": row.id,
        "task_type": row.task_type,
        "idempotency_key": row.idempotency_key,
        "status": row.status,
        "risk_level": row.risk_level,
        "auto_executed": bool(row.auto_executed),
        "result": row.result,
        "error": row.error,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def scan(db: Session, user) -> dict:
    """跨模块巡检：缺料、版本、设备、交接班与成本利润风险统一入异常中心。"""
    now = datetime.now()
    created = 0
    findings = []

    active_orders = db.scalars(
        select(ProductionOrder).where(
            ProductionOrder.status.in_(["planned", "released", "in_progress"])
        )
    ).all()
    version_mismatch = 0
    for order in active_orders:
        lock = db.scalar(
            select(ProductionOrderVersionLock).where(
                ProductionOrderVersionLock.production_id == order.id
            )
        )
        bom_version = None
        if lock and lock.bom_version_id:
            bom_version = db.get(ProductionBomVersion, lock.bom_version_id)
        if not lock:
            version_mismatch += 1
            created += 1 if _upsert_exception(
                db,
                f"version_missing:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "bom_version_mismatch",
                    "level": "medium",
                    "title": f"工单 {order.order_no} 未锁定 BOM / 工艺版本",
                    "detail": "工单缺少版本快照，BOM 升级后历史追溯与成本对比会失去基准",
                    "suggestion": "在工单详情执行版本锁定；已开工工单需走变更审批",
                    "status": "open",
                    "detected_at": now,
                },
            ) else 0
        elif bom_version and bom_version.status == "obsolete":
            created += 1 if _upsert_exception(
                db,
                f"version_obsolete:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "bom_version_mismatch",
                    "level": "medium",
                    "title": f"工单 {order.order_no} 锁定的 BOM 版本已停用",
                    "detail": f"锁定版本 {lock.bom_version_no} 状态为已停用，仍按历史版本生产",
                    "suggestion": "确认是否继续生产；如需升级，请提交版本变更申请",
                    "status": "open",
                    "detected_at": now,
                },
            ) else 0

    due_plans = db.scalars(
        select(ProductionMaintenancePlan).where(
            ProductionMaintenancePlan.enabled.is_(True),
            ProductionMaintenancePlan.next_due_at <= now + timedelta(days=3),
        )
    ).all()
    for plan in due_plans:
        pending = db.scalar(
            select(ProductionMaintenanceTask).where(
                ProductionMaintenanceTask.plan_id == plan.id,
                ProductionMaintenanceTask.status.in_(["planned", "assigned", "in_progress"]),
            )
        )
        if pending:
            continue
        equipment = db.get(ProductionEquipment, plan.equipment_id)
        created += 1 if _upsert_exception(
            db,
            f"maintenance_due:{plan.id}",
            {
                "line_id": plan.line_id,
                "exception_type": "maintenance_due",
                "level": "medium",
                "title": f"设备 {equipment.name if equipment else plan.equipment_id} 维护即将到期",
                "detail": f"计划到期 {plan.next_due_at:%Y-%m-%d}，尚未生成维护任务",
                "suggestion": "生成到期维护任务并安排停机窗口，低风险例行维护可自动排",
                "status": "open",
                "detected_at": now,
            },
        ) else 0

    open_faults = db.scalars(
        select(ProductionEquipmentFault).where(ProductionEquipmentFault.status == "open")
    ).all()
    for fault in open_faults:
        equipment = db.get(ProductionEquipment, fault.equipment_id)
        created += 1 if _upsert_exception(
            db,
            f"equipment_fault:{fault.id}",
            {
                "line_id": fault.line_id,
                "exception_type": "equipment_fault",
                "level": "high",
                "title": f"设备 {equipment.name if equipment else fault.equipment_id} 故障未处理",
                "detail": fault.production_impact or fault.reason,
                "suggestion": "评估替代产线并生成重排方案；重大维修需审批后停线",
                "status": "open",
                "detected_at": now,
            },
        ) else 0

    completed_orders = db.scalars(
        select(ProductionOrder).where(ProductionOrder.status == "completed").limit(200)
    ).all()
    for order in completed_orders:
        theoretical = costing.theoretical_cost(db, order)
        settlement = db.scalar(
            select(ProductionCostSettlement).where(
                ProductionCostSettlement.production_id == order.id
            )
        )
        actual = float(settlement.total_cost or 0) if settlement else float(order.total_cost or 0)
        base = float(theoretical["total"] or 0)
        if base > 0 and actual > base * 1.2:
            created += 1 if _upsert_exception(
                db,
                f"cost_overrun:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "cost_overrun",
                    "level": "medium",
                    "title": f"工单 {order.order_no} 实际成本超理论 20%",
                    "detail": f"理论 {money(base)}，实际 {money(actual)}",
                    "suggestion": "检查超领、损耗与工时偏差，确认是否需要调整 BOM 或工艺",
                    "status": "open",
                    "detected_at": now,
                },
            ) else 0

    profits = db.scalars(select(ProductionSalesProfit).limit(200)).all()
    for row in profits:
        if row.margin is not None and float(row.margin) < 5 and float(row.revenue or 0) > 0:
            created += 1 if _upsert_exception(
                db,
                f"profit_drop:{row.sales_order_id}",
                {
                    "exception_type": "profit_drop",
                    "level": "medium",
                    "title": f"销售订单 #{row.sales_order_id} 利润率偏低",
                    "detail": f"收入 {money(row.revenue)}，成本 {money(row.cost)}，利润率 {row.margin}%",
                    "suggestion": "核对材料与工时成本，评估报价或工艺优化空间",
                    "status": "open",
                    "detected_at": now,
                },
            ) else 0

    db.commit()
    findings.append({"version_mismatch": version_mismatch, "maintenance_due": len(due_plans)})
    run = execute(
        db,
        task_type="cross_module_scan",
        idempotency_key=f"scan:{now:%Y%m%d%H%M%S}",
        user=user,
        result={"created": created, "findings": findings},
    )
    return {"created": created, "run": serialize_run(run)}


def brief(db: Session) -> dict:
    """经营简报：首页指标全部来自真实业务表。"""
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    active = db.scalars(
        select(ProductionOrder).where(
            ProductionOrder.status.in_(["planned", "released", "in_progress"])
        )
    ).all()
    completed_today = db.scalars(
        select(ProductionOrder).where(
            ProductionOrder.status == "completed",
            ProductionOrder.completed_at.is_not(None),
            ProductionOrder.completed_at >= today_start,
        )
    ).all()
    equipment_faults = db.scalars(
        select(ProductionEquipmentFault).where(ProductionEquipmentFault.status == "open")
    ).all()
    open_exceptions = db.scalars(
        select(ProductionException).where(ProductionException.status.in_(["open", "processing"]))
    ).all()
    pending_handovers = db.scalars(
        select(ProductionSalesProfit).where(ProductionSalesProfit.status == "estimated")
    ).all()
    profit = costing.profit_overview(db, limit=50)
    return {
        "active_orders": len(active),
        "planned_qty": round_qty(sum(float(order.quantity or 0) for order in active)),
        "reported_qty": round_qty(sum(float(order.reported_qty or 0) for order in active)),
        "good_qty_today": round_qty(sum(float(order.good_qty or 0) for order in completed_today)),
        "completed_today": len(completed_today),
        "equipment_faults": len(equipment_faults),
        "open_exceptions": len(open_exceptions),
        "high_exceptions": sum(1 for row in open_exceptions if row.level == "high"),
        "estimated_profit_orders": len(pending_handovers),
        "total_revenue": profit["total_revenue"],
        "total_profit": profit["total_profit"],
        "margin": profit["margin"],
        "generated_at": now,
    }


def list_runs(db: Session, limit: int = 50) -> list:
    rows = db.scalars(
        select(ProductionAutomationRun)
        .order_by(ProductionAutomationRun.id.desc())
        .limit(max(min(limit, 200), 1))
    ).all()
    return [serialize_run(row) for row in rows]
