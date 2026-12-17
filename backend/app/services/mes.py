"""MES 车间执行与设备 OEE：工序派工、报工、质检、转序、暂停、返工/报废、WIP 与设备效率。

约束（对应任务书 §9.4–§9.6）：

1. 工序来自已锁定的工艺路线版本（production_route_versions.steps），
   不在执行层另建一套工艺定义；
2. 工序状态机严格：pending → started ⇄ paused → reported → inspected → transferred，
   跳步、重复报工、未质检转序、不良未处置转序都会被拒绝；
3. 设备 OEE 用真实运行记录（production_equipment_runs）与工序报工计算，
   没有采集数据时如实返回 0 并标注数据来源，不伪造实时数据；
4. 本服务只写工序执行事实，不直接改库存：领料/入库仍走现有生产与库存服务。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    Product,
    ProductionEquipment,
    ProductionEquipmentRun,
    ProductionOrder,
    ProductionRouteVersion,
    ProductionStepReport,
)

STEP_STATUS_TEXT = {
    "pending": "待派工",
    "started": "加工中",
    "paused": "已暂停",
    "reported": "已报工",
    "inspected": "已质检",
    "transferred": "已转序",
}


def _latest_route(db: Session, product_id: int) -> Optional[ProductionRouteVersion]:
    return db.scalar(
        select(ProductionRouteVersion)
        .where(ProductionRouteVersion.product_id == product_id)
        .order_by(ProductionRouteVersion.id.desc())
        .limit(1)
    )


def init_steps(
    db: Session,
    production: ProductionOrder,
    *,
    route_version_id: Optional[int] = None,
    username: str = "",
) -> List[ProductionStepReport]:
    """按工艺路线派工：一个工单 × 一道工序一条记录；重复调用返回已有记录。"""
    existing = db.scalars(
        select(ProductionStepReport)
        .where(ProductionStepReport.production_id == production.id)
        .order_by(ProductionStepReport.seq)
    ).all()
    if existing:
        return list(existing)

    route: Optional[ProductionRouteVersion] = None
    if route_version_id:
        route = db.get(ProductionRouteVersion, route_version_id)
        if route is None:
            raise HTTPException(status_code=404, detail="工艺路线版本不存在")
        if route.product_id != production.product_id:
            raise HTTPException(status_code=400, detail="工艺路线与工单产品不一致")
    else:
        route = _latest_route(db, production.product_id)
    if route is None or not route.steps:
        raise HTTPException(
            status_code=400,
            detail="该产品尚未配置工艺路线，请先在工艺路线中维护工序后再派工",
        )

    steps = sorted(route.steps, key=lambda row: int(row.get("seq") or 0))
    rows: List[ProductionStepReport] = []
    for index, step in enumerate(steps, start=1):
        rows.append(
            ProductionStepReport(
                production_id=production.id,
                route_version_id=route.id,
                route_version_no=route.version_no,
                seq=int(step.get("seq") or index),
                step_name=str(step.get("name") or f"工序{index}")[:80],
                equipment_id=int(step["equipment_id"]) if step.get("equipment_id") else None,
                planned_qty=int(production.quantity or 0),
                std_hours=float(step.get("std_hours") or 0),
                created_by=username,
            )
        )
    db.add_all(rows)
    db.flush()
    return rows


def _load_step(db: Session, step_id: int) -> ProductionStepReport:
    row = db.get(ProductionStepReport, step_id)
    if row is None:
        raise HTTPException(status_code=404, detail="工序记录不存在")
    return row


def _ensure_production_started(db: Session, step: ProductionStepReport) -> None:
    order = db.get(ProductionOrder, step.production_id)
    if order and order.status in ("draft",):
        raise HTTPException(status_code=400, detail="工单尚未下达，不能开始工序加工")
    if order and order.status == "released":
        order.status = "in_progress"


def start_step(
    db: Session, step_id: int, *, operator: str = "", equipment_id: Optional[int] = None
) -> ProductionStepReport:
    step = _load_step(db, step_id)
    if step.status not in ("pending", "paused"):
        raise HTTPException(status_code=400, detail=f"工序当前状态「{STEP_STATUS_TEXT.get(step.status, step.status)}」不能开始")
    previous = db.scalar(
        select(ProductionStepReport)
        .where(ProductionStepReport.production_id == step.production_id)
        .where(ProductionStepReport.seq < step.seq)
        .order_by(ProductionStepReport.seq.desc())
        .limit(1)
    )
    if previous and previous.status != "transferred":
        raise HTTPException(
            status_code=400,
            detail=f"上道工序「{previous.step_name}」尚未转序，不能越序开工",
        )
    _ensure_production_started(db, step)
    if equipment_id:
        if db.get(ProductionEquipment, equipment_id) is None:
            raise HTTPException(status_code=404, detail="设备不存在")
        step.equipment_id = equipment_id
    if operator:
        step.operator = operator
    step.status = "started"
    step.started_at = step.started_at or datetime.now()
    step.pause_reason = ""
    db.flush()
    return step


def pause_step(db: Session, step_id: int, *, reason: str) -> ProductionStepReport:
    step = _load_step(db, step_id)
    if step.status != "started":
        raise HTTPException(status_code=400, detail="只有加工中的工序可以暂停")
    if not (reason or "").strip():
        raise HTTPException(status_code=400, detail="暂停必须填写原因")
    step.status = "paused"
    step.pause_reason = reason.strip()[:200]
    db.flush()
    return step


def report_step(
    db: Session,
    step_id: int,
    *,
    reported_qty: int,
    qualified_qty: int,
    unqualified_qty: int = 0,
    actual_hours: float = 0.0,
    operator: str = "",
    remark: str = "",
) -> ProductionStepReport:
    """工序报工：报工数量必须闭合（合格 + 不合格 = 报工），只允许报工一次。"""
    step = _load_step(db, step_id)
    if step.status not in ("started", "paused"):
        raise HTTPException(
            status_code=400,
            detail=f"工序当前状态「{STEP_STATUS_TEXT.get(step.status, step.status)}」不能报工",
        )
    if reported_qty <= 0:
        raise HTTPException(status_code=400, detail="报工数量必须大于 0")
    if qualified_qty < 0 or unqualified_qty < 0:
        raise HTTPException(status_code=400, detail="合格/不合格数量不能为负数")
    if qualified_qty + unqualified_qty != reported_qty:
        raise HTTPException(
            status_code=400,
            detail=f"数量不闭合：合格 {qualified_qty} + 不合格 {unqualified_qty} ≠ 报工 {reported_qty}",
        )
    if int(step.planned_qty or 0) and reported_qty > int(step.planned_qty):
        raise HTTPException(
            status_code=400,
            detail=f"报工数量 {reported_qty} 超过工序计划数量 {step.planned_qty}",
        )
    if actual_hours < 0:
        raise HTTPException(status_code=400, detail="实际工时不能为负数")
    step.reported_qty = reported_qty
    step.qualified_qty = qualified_qty
    step.unqualified_qty = unqualified_qty
    step.actual_hours = round(float(actual_hours), 2)
    if operator:
        step.operator = operator
    if remark:
        step.remark = remark[:300]
    step.status = "reported"
    step.finished_at = datetime.now()
    db.flush()
    return step


def inspect_step(
    db: Session, step_id: int, *, result: str, inspected_by: str = "", remark: str = ""
) -> ProductionStepReport:
    """工序质检：通过/不通过；不通过时必须有不合格数量，否则要求先修正报工。"""
    step = _load_step(db, step_id)
    if step.status != "reported":
        raise HTTPException(status_code=400, detail="只有已报工的工序可以质检")
    result = (result or "").strip().lower()
    if result not in ("pass", "fail", "waived"):
        raise HTTPException(status_code=400, detail="质检结论只能是 pass / fail / waived")
    if result == "fail" and int(step.unqualified_qty or 0) <= 0:
        raise HTTPException(status_code=400, detail="质检不通过必须登记不合格数量")
    if result in ("pass", "waived") and int(step.unqualified_qty or 0) > 0:
        raise HTTPException(
            status_code=400,
            detail="存在不合格数量时不能判合格，请先返工或报废后再质检",
        )
    step.inspection_result = result
    step.inspected_by = inspected_by
    step.inspected_at = datetime.now()
    step.status = "inspected"
    if remark:
        step.remark = remark[:300]
    db.flush()
    return step


def dispose_step(
    db: Session,
    step_id: int,
    *,
    rework_qty: int = 0,
    scrap_qty: int = 0,
    reason: str = "",
) -> ProductionStepReport:
    """不合格处置：返工/报废数量累计，不能超过不合格数量。"""
    step = _load_step(db, step_id)
    if step.status not in ("inspected", "transferred"):
        raise HTTPException(status_code=400, detail="只有已质检的工序可以登记返工/报废")
    if rework_qty < 0 or scrap_qty < 0 or rework_qty + scrap_qty <= 0:
        raise HTTPException(status_code=400, detail="返工/报废数量必须为正")
    total = int(step.rework_qty or 0) + int(step.scrap_qty or 0) + rework_qty + scrap_qty
    if total > int(step.unqualified_qty or 0):
        raise HTTPException(
            status_code=400,
            detail=f"返工 {total} 超过不合格数量 {step.unqualified_qty}",
        )
    step.rework_qty = int(step.rework_qty or 0) + rework_qty
    step.scrap_qty = int(step.scrap_qty or 0) + scrap_qty
    if reason:
        step.remark = f"{step.remark}；处置：{reason}"[:300] if step.remark else f"处置：{reason}"[:300]
    db.flush()
    return step


def transfer_step(db: Session, step_id: int, *, operator: str = "") -> ProductionStepReport:
    """工序转序：必须已质检，且不合格数量全部完成返工/报废处置。"""
    step = _load_step(db, step_id)
    if step.status == "transferred":
        raise HTTPException(status_code=400, detail="工序已转序")
    if step.status != "inspected":
        raise HTTPException(status_code=400, detail="工序必须先质检才能转序")
    handled = int(step.rework_qty or 0) + int(step.scrap_qty or 0)
    if handled < int(step.unqualified_qty or 0):
        raise HTTPException(
            status_code=400,
            detail=(
                f"不合格 {step.unqualified_qty} 尚未处置完："
                f"已返工 {step.rework_qty}、已报废 {step.scrap_qty}"
            ),
        )
    step.status = "transferred"
    step.transferred_at = datetime.now()
    if operator:
        step.operator = operator
    db.flush()
    return step


def list_steps(db: Session, production_id: int) -> List[ProductionStepReport]:
    return list(
        db.scalars(
            select(ProductionStepReport)
            .where(ProductionStepReport.production_id == production_id)
            .order_by(ProductionStepReport.seq)
        ).all()
    )


def serialize_step(db: Session, step: ProductionStepReport) -> dict:
    order = db.get(ProductionOrder, step.production_id)
    product = db.get(Product, order.product_id) if order else None
    equipment = db.get(ProductionEquipment, step.equipment_id) if step.equipment_id else None
    return {
        "id": step.id,
        "production_id": step.production_id,
        "product_id": product.id if product else None,
        "product_name": product.name if product else "",
        "route_version_id": step.route_version_id,
        "route_version_no": step.route_version_no,
        "seq": step.seq,
        "step_name": step.step_name,
        "equipment_id": step.equipment_id,
        "equipment_name": equipment.name if equipment else "",
        "operator": step.operator,
        "status": step.status,
        "status_text": STEP_STATUS_TEXT.get(step.status, step.status),
        "planned_qty": step.planned_qty,
        "reported_qty": step.reported_qty,
        "qualified_qty": step.qualified_qty,
        "unqualified_qty": step.unqualified_qty,
        "rework_qty": step.rework_qty,
        "scrap_qty": step.scrap_qty,
        "std_hours": step.std_hours,
        "actual_hours": step.actual_hours,
        "inspection_result": step.inspection_result,
        "inspected_by": step.inspected_by,
        "pause_reason": step.pause_reason,
        "started_at": step.started_at,
        "finished_at": step.finished_at,
        "inspected_at": step.inspected_at,
        "transferred_at": step.transferred_at,
        "remark": step.remark,
    }


def wip_summary(db: Session, product_id: Optional[int] = None) -> dict:
    """在制品：已开始但未转序的工序数量，按产品汇总。"""
    stmt = (
        select(
            ProductionOrder.product_id,
            func.count(ProductionStepReport.id),
            func.coalesce(func.sum(ProductionStepReport.reported_qty), 0),
            func.coalesce(func.sum(ProductionStepReport.qualified_qty), 0),
        )
        .join(ProductionOrder, ProductionOrder.id == ProductionStepReport.production_id)
        .where(ProductionStepReport.status.in_(("started", "paused", "reported", "inspected")))
        .group_by(ProductionOrder.product_id)
    )
    if product_id:
        stmt = stmt.where(ProductionOrder.product_id == product_id)
    rows = db.execute(stmt).all()
    items = []
    total = 0
    for pid, steps, reported, qualified in rows:
        product = db.get(Product, pid)
        items.append(
            {
                "product_id": pid,
                "sku": product.sku if product else "",
                "name": product.name if product else "",
                "open_steps": int(steps or 0),
                "reported_qty": int(reported or 0),
                "qualified_qty": int(qualified or 0),
                "wip_qty": int(reported or 0),
            }
        )
        total += int(reported or 0)
    return {"items": items, "total_wip_qty": total}


def _overlap_hours(start: datetime, end: Optional[datetime], win_start: datetime, win_end: datetime) -> float:
    begin = max(start, win_start)
    finish = min(end or win_end, win_end)
    return max((finish - begin).total_seconds() / 3600, 0.0)


def oee_report(
    db: Session,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    equipment_id: Optional[int] = None,
) -> dict:
    """设备 OEE：可用率 × 性能 × 质量，全部来自运行记录与工序报工的真实数据。"""
    end = datetime.now()
    start = end - timedelta(days=7)
    if start_date:
        try:
            start = datetime.strptime(start_date, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="开始日期格式应为 YYYY-MM-DD") from exc
    if end_date:
        try:
            end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="结束日期格式应为 YYYY-MM-DD") from exc
    if start >= end:
        raise HTTPException(status_code=400, detail="开始日期必须早于结束日期")
    period_hours = (end - start).total_seconds() / 3600

    stmt = select(ProductionEquipment)
    if equipment_id:
        stmt = stmt.where(ProductionEquipment.id == equipment_id)
    equipments = db.scalars(stmt.order_by(ProductionEquipment.id)).all()
    if not equipments:
        return {"items": [], "overall": _empty_oee(period_hours), "period_hours": round(period_hours, 2)}

    runs = db.execute(
        select(ProductionEquipmentRun)
        .where(ProductionEquipmentRun.start_at < end)
        .where((ProductionEquipmentRun.end_at.is_(None)) | (ProductionEquipmentRun.end_at >= start))
    ).scalars().all()
    run_by_equipment: Dict[int, List[ProductionEquipmentRun]] = {}
    for run in runs:
        run_by_equipment.setdefault(run.equipment_id, []).append(run)

    step_rows = db.execute(
        select(
            ProductionStepReport.equipment_id,
            func.coalesce(func.sum(ProductionStepReport.reported_qty), 0),
            func.coalesce(func.sum(ProductionStepReport.qualified_qty), 0),
        )
        .where(ProductionStepReport.equipment_id.is_not(None))
        .where(ProductionStepReport.finished_at.is_not(None))
        .where(ProductionStepReport.finished_at >= start)
        .where(ProductionStepReport.finished_at < end)
        .group_by(ProductionStepReport.equipment_id)
    ).all()
    steps_by_equipment = {
        int(eq): (int(reported or 0), int(qualified or 0)) for eq, reported, qualified in step_rows
    }

    items = []
    sums = {"run_hours": 0.0, "output_qty": 0.0, "qualified_qty": 0.0, "reported_qty": 0.0, "capacity_qty": 0.0}
    for equipment in equipments:
        histories = run_by_equipment.get(equipment.id, [])
        run_hours = 0.0
        output = 0.0
        for run in histories:
            hours = _overlap_hours(run.start_at, run.end_at, start, end)
            run_hours += hours
            if run.output_qty:
                output += float(run.output_qty)
        reported, qualified = steps_by_equipment.get(equipment.id, (0, 0))
        if output <= 0 and reported:
            output = float(reported)
            qualified = qualified or reported
        capacity_qty = float(equipment.capacity_per_hour or 0) * run_hours
        availability = min(run_hours / period_hours, 1.0) if period_hours else 0.0
        performance = min(output / capacity_qty, 1.0) if capacity_qty > 0 else 0.0
        quality = min(qualified / reported, 1.0) if reported > 0 else 0.0
        oee = availability * performance * quality
        items.append(
            {
                "equipment_id": equipment.id,
                "code": equipment.code,
                "name": equipment.name,
                "status": equipment.status,
                "capacity_per_hour": float(equipment.capacity_per_hour or 0),
                "period_hours": round(period_hours, 2),
                "run_hours": round(run_hours, 2),
                "planned_capacity_qty": round(capacity_qty, 2),
                "actual_output_qty": round(output, 2),
                "reported_qty": reported,
                "qualified_qty": qualified,
                "availability": round(availability, 4),
                "performance": round(performance, 4),
                "quality": round(quality, 4),
                "oee": round(oee, 4),
                "data_source": "runs+steps" if histories or reported else "no_data",
            }
        )
        sums["run_hours"] += run_hours
        sums["output_qty"] += output
        sums["qualified_qty"] += qualified
        sums["reported_qty"] += reported
        sums["capacity_qty"] += capacity_qty

    overall = _empty_oee(period_hours)
    overall["run_hours"] = round(sums["run_hours"], 2)
    overall["planned_capacity_qty"] = round(sums["capacity_qty"], 2)
    overall["actual_output_qty"] = round(sums["output_qty"], 2)
    overall["reported_qty"] = int(sums["reported_qty"])
    overall["qualified_qty"] = int(sums["qualified_qty"])
    if equipments:
        overall["availability"] = round(min((sums["run_hours"] / len(equipments)) / period_hours, 1.0), 4) if period_hours else 0.0
    if sums["capacity_qty"] > 0:
        overall["performance"] = round(min(sums["output_qty"] / sums["capacity_qty"], 1.0), 4)
    if sums["reported_qty"] > 0:
        overall["quality"] = round(min(sums["qualified_qty"] / sums["reported_qty"], 1.0), 4)
    overall["oee"] = round(overall["availability"] * overall["performance"] * overall["quality"], 4)
    return {"items": items, "overall": overall, "period_hours": round(period_hours, 2)}


def _empty_oee(period_hours: float) -> dict:
    return {
        "period_hours": round(period_hours, 2),
        "run_hours": 0.0,
        "planned_capacity_qty": 0.0,
        "actual_output_qty": 0.0,
        "reported_qty": 0,
        "qualified_qty": 0,
        "availability": 0.0,
        "performance": 0.0,
        "quality": 0.0,
        "oee": 0.0,
        "data_source": "no_data",
    }
