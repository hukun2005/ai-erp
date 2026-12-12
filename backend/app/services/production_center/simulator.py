"""AI 生产计划模拟器：只读推演人员、班次、产线、插单、延期与故障方案。

硬约束：模拟过程绝不修改工单、库存、物料分配、采购单或财务数据；只写入
「模拟方案记录」一张表，正式执行必须由人工通过现有排程 / 审批服务完成。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionOrder,
    ProductionSimulationScenario,
    ProductionStaffingConfig,
)
from ...utils import gen_order_no
from . import knowledge, prediction
from .common import get_settings
from .lines import candidate_capabilities, changeover_minutes

SCENARIO_LABELS = {
    "staffing_add": "增加人员",
    "staffing_reduce": "减少人员",
    "shift_add": "增加班次",
    "hours_extend": "延长生产时间",
    "line_change": "更换生产线",
    "order_reorder": "调整工单顺序",
    "supplier_delay": "供应商延期",
    "equipment_downtime": "设备停机",
    "urgent_order": "加急插单",
    "due_change": "交期变更",
    "early_build": "提前备货",
}

MAX_IMPACT_ORDERS = 20


def serialize_scenario(row: ProductionSimulationScenario) -> dict:
    return {
        "id": row.id,
        "scenario_no": row.scenario_no,
        "scenario_type": row.scenario_type,
        "scenario_label": SCENARIO_LABELS.get(row.scenario_type, row.scenario_type),
        "title": row.title,
        "params": row.params or {},
        "baseline": row.baseline or {},
        "result": row.result or {},
        "comparison": row.comparison or [],
        "confidence": row.confidence,
        "status": row.status,
        "applied_plan_version": row.applied_plan_version,
        "applied_by": row.applied_by,
        "note": row.note,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def list_scenarios(db: Session, limit: int = 50) -> List[dict]:
    rows = db.scalars(
        select(ProductionSimulationScenario)
        .order_by(ProductionSimulationScenario.id.desc())
        .limit(max(int(limit), 1))
    ).all()
    return [serialize_scenario(row) for row in rows]


def _iso(value) -> Optional[str]:
    return value.isoformat(timespec="minutes") if value else None


def _json_safe(value):
    """把 datetime 等对象转成可写入 JSON 列的值。"""
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _load_order(db: Session, order_id: int) -> ProductionOrder:
    order = db.scalar(
        select(ProductionOrder)
        .options(
            selectinload(ProductionOrder.product),
            selectinload(ProductionOrder.line),
            selectinload(ProductionOrder.materials),
        )
        .where(ProductionOrder.id == order_id)
    )
    if not order:
        raise HTTPException(status_code=404, detail="生产工单不存在")
    return order


def _capability(db: Session, product_id: int, line_id: Optional[int]) -> tuple:
    rows = [row for row in candidate_capabilities(db, product_id) if row.allowed]
    if line_id:
        for row in rows:
            if row.line_id == line_id:
                return row.line, row
        return None, None
    for row in rows:
        if row.line and row.line.status not in ("maintenance", "fault", "paused"):
            return row.line, row
    return (rows[0].line, rows[0]) if rows else (None, None)


def _job(
    db: Session,
    *,
    product_id: int,
    quantity: float,
    line_id: Optional[int] = None,
    order: Optional[ProductionOrder] = None,
    cursor: Optional[datetime] = None,
    shift_hours: Optional[float] = None,
    shift_code: str = "",
    people_count: int = 0,
    materials: Optional[dict] = None,
    skip_weekend: bool = True,
    speed_override: Optional[float] = None,
    hold_days: int = 0,
) -> dict:
    """在内存中推演一个生产任务，不写库。"""
    settings = get_settings(db)
    line, capability = _capability(db, product_id, line_id or (order.line_id if order else None))
    if not line:
        return {
            "feasible": False,
            "reason": "产品没有适配生产线",
            "plan_start": None,
            "plan_end": None,
            "hours": 0.0,
            "cost": None,
            "speed_source": "unknown",
            "confidence": 0.0,
        }
    speed = knowledge.effective_speed(
        db,
        product_id,
        line,
        capability,
        bom_version=order.bom_version if order else "",
        shift_code=shift_code,
        people_count=people_count,
    )
    speed_value = float(speed_override if speed_override is not None else speed["speed_per_hour"])
    if speed_value <= 0:
        return {
            "feasible": False,
            "reason": "产能未知：既无学习模型也未配置产线速度",
            "line_id": line.id,
            "line_name": line.name,
            "plan_start": None,
            "plan_end": None,
            "hours": 0.0,
            "cost": None,
            "speed_source": "unknown",
            "confidence": 0.0,
        }
    if materials is not None and not materials.get("ready", True):
        return {
            "feasible": False,
            "reason": "物料未齐套，无法确定开工日期",
            "line_id": line.id,
            "line_name": line.name,
            "plan_start": None,
            "plan_end": None,
            "hours": 0.0,
            "cost": None,
            "speed_source": speed["source_type"],
            "confidence": speed["confidence"],
        }
    buffer_ratio = prediction._buffer_ratio(speed["confidence_level"], 0)
    setup = changeover_minutes(line, capability)
    minutes = setup + quantity / speed_value * 60 * (1 + buffer_ratio)
    begin = cursor or datetime.now()
    begin = begin + timedelta(days=max(int(hold_days), 0))
    placed = prediction.place_forward(
        db,
        line,
        begin,
        round(minutes, 2),
        shift_hours=shift_hours or settings.shift_hours,
        skip_weekend=skip_weekend,
    )
    material_items = (materials or {}).get("items") or []
    cost = prediction._cost_estimate(
        db, line, minutes / 60, quantity, material_items, people_count=people_count
    )
    return {
        "feasible": placed["complete"],
        "reason": "" if placed["complete"] else "在 180 天窗口内无法排完，请检查班次与维护窗口",
        "line_id": line.id,
        "line_name": line.name,
        "plan_start": placed["start"],
        "plan_end": placed["end"],
        "hours": round(minutes / 60, 2),
        "speed_per_hour": round(speed_value, 3),
        "speed_source": speed["source_type"],
        "confidence": speed["confidence"],
        "cost": cost,
        "skipped_days": placed["skipped_days"][:3],
    }


def _baseline(db: Session, payload: dict) -> dict:
    if payload.get("order_id"):
        order = _load_order(db, int(payload["order_id"]))
        data = prediction.predict(db, order_id=order.id, due_date=payload.get("due_date"))
        return {
            "kind": "order",
            "order_id": order.id,
            "order_no": order.order_no,
            "product_id": order.product_id,
            "product_name": order.product.name if order.product else "",
            "quantity": data["net_required"],
            "plan_start": data["dates"]["earliest_start"],
            "plan_end": data["dates"]["expected_finish"],
            "hours": (data["chosen"] or {}).get("hours"),
            "cost": (data["chosen"] or {}).get("cost"),
            "delay_probability": data["dates"]["delay_probability"],
            "confidence": data["confidence"],
            "line_id": (data["chosen"] or {}).get("line_id"),
            "line_name": (data["chosen"] or {}).get("line_name"),
            "materials": data["materials"],
            "prediction": data,
        }
    product_id = int(payload.get("product_id") or 0)
    if not product_id:
        raise HTTPException(status_code=400, detail="请提供 order_id 或 product_id")
    quantity = float(payload.get("quantity") or 0)
    if quantity <= 0:
        raise HTTPException(status_code=400, detail="数量必须大于 0")
    data = prediction.predict(
        db,
        product_id=product_id,
        quantity=quantity,
        line_id=payload.get("line_id"),
        due_date=payload.get("due_date"),
    )
    return {
        "kind": "product",
        "order_id": None,
        "order_no": "",
        "product_id": product_id,
        "product_name": data["target"]["product_name"],
        "quantity": data["net_required"],
        "plan_start": data["dates"]["earliest_start"],
        "plan_end": data["dates"]["expected_finish"],
        "hours": (data["chosen"] or {}).get("hours"),
        "cost": (data["chosen"] or {}).get("cost"),
        "delay_probability": data["dates"]["delay_probability"],
        "confidence": data["confidence"],
        "line_id": (data["chosen"] or {}).get("line_id"),
        "line_name": (data["chosen"] or {}).get("line_name"),
        "materials": data["materials"],
        "prediction": data,
    }


def _compare(baseline: dict, scenario: dict) -> List[dict]:
    rows: List[dict] = []

    def add(metric: str, unit: str, key: str, note: str = "") -> None:
        left = baseline.get(key)
        right = scenario.get(key)
        if isinstance(left, datetime) or isinstance(right, datetime):
            left = _iso(left)
            right = _iso(right)
            delta = None
            if baseline.get(key) and scenario.get(key):
                delta = round(
                    (scenario[key] - baseline[key]).total_seconds() / 3600, 2
                )
        elif isinstance(left, (int, float)) and isinstance(right, (int, float)):
            delta = round(float(right) - float(left), 3)
        else:
            delta = None
        rows.append(
            {
                "metric": metric,
                "unit": unit,
                "baseline": left,
                "scenario": right,
                "delta": delta,
                "note": note,
            }
        )

    add("预计开工", "", "plan_start", "模拟方案开工时间")
    add("预计完工", "", "plan_end", "模拟方案完工时间")
    add("生产工时", "小时", "hours", "含换线与缓冲")
    rows.append(
        {
            "metric": "预计成本",
            "unit": "元",
            "baseline": (baseline.get("cost") or {}).get("total_cost"),
            "scenario": (scenario.get("cost") or {}).get("total_cost"),
            "delta": round(
                float((scenario.get("cost") or {}).get("total_cost") or 0)
                - float((baseline.get("cost") or {}).get("total_cost") or 0),
                2,
            ),
            "note": "仅统计有配置依据的人工 / 设备 / 材料成本",
        }
    )
    add("延期概率", "", "delay_probability", "按最可能与风险两档估算")
    return rows


def _finish_summary(job: dict) -> dict:
    return {
        "plan_start": job.get("plan_start"),
        "plan_end": job.get("plan_end"),
        "hours": job.get("hours"),
        "cost": job.get("cost"),
        "line_id": job.get("line_id"),
        "line_name": job.get("line_name"),
        "delay_probability": None,
        "feasible": job.get("feasible"),
        "reason": job.get("reason", ""),
    }


def _staffing_speed(db: Session, line_id: int, shift_code: str, people: int) -> Optional[float]:
    rows = db.scalars(
        select(ProductionStaffingConfig)
        .where(ProductionStaffingConfig.line_id == line_id)
        .where(ProductionStaffingConfig.people_count == int(people))
        .order_by(ProductionStaffingConfig.confidence.desc())
    ).all()
    if not rows:
        return None
    matching = [row for row in rows if (row.shift_code or "") == (shift_code or "")]
    for row in matching + [row for row in rows if row not in matching]:
        if float(row.measured_speed_per_hour or 0) > 0:
            return float(row.measured_speed_per_hour)
    return None


def run(db: Session, payload: dict, user) -> dict:
    """执行一次只读模拟并保存方案记录；不触碰任何正式业务数据。"""
    scenario_type = str(payload.get("scenario_type") or "").strip()
    if scenario_type not in SCENARIO_LABELS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的模拟类型：{scenario_type or '未填写'}",
        )
    baseline = _baseline(db, payload)
    baseline_job = _finish_summary(
        {
            "plan_start": baseline.get("plan_start"),
            "plan_end": baseline.get("plan_end"),
            "hours": baseline.get("hours"),
            "cost": baseline.get("cost"),
            "line_id": baseline.get("line_id"),
            "line_name": baseline.get("line_name"),
            "feasible": baseline.get("plan_end") is not None,
        }
    )
    baseline_job["delay_probability"] = baseline.get("delay_probability")
    notes: List[str] = []
    impact: List[dict] = []
    scenario: dict = {}
    product_id = baseline["product_id"]
    quantity = float(baseline["quantity"] or 0)
    order = _load_order(db, baseline["order_id"]) if baseline.get("order_id") else None
    materials = baseline["materials"]

    if scenario_type in ("staffing_add", "staffing_reduce"):
        people = int(payload.get("people_count") or 0)
        if people <= 0:
            raise HTTPException(status_code=400, detail="请填写模拟的人员数量")
        line_id = int(payload.get("line_id") or baseline["line_id"] or 0)
        speed = _staffing_speed(db, line_id, str(payload.get("shift_code") or ""), people)
        if not speed:
            scenario = {
                "feasible": False,
                "reason": f"缺少 {people} 人配置下的真实产出样本，不能推算产能；请先试生产并记录人数",
                "plan_start": None,
                "plan_end": None,
                "hours": None,
                "cost": None,
                "line_id": line_id,
                "confidence": 0.0,
            }
            notes.append("人员与产能关系必须来自真实样本，系统不会按人数线性放大产量")
        else:
            job = _job(
                db,
                product_id=product_id,
                quantity=quantity,
                line_id=line_id,
                order=order,
                people_count=people,
                materials=materials,
                speed_override=speed,
            )
            scenario = _finish_summary(job)
            scenario["confidence"] = job.get("confidence")
            scenario["people_count"] = people
    elif scenario_type == "shift_add":
        extra = max(int(payload.get("extra_shifts") or 1), 1)
        settings = get_settings(db)
        hours = float(settings.shift_hours or 8) * (1 + extra)
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            order=order,
            shift_hours=hours,
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["shift_hours"] = hours
        notes.append("增加班次只增加每日可用工时，不改变单位小时产能；需确认人员可排班")
    elif scenario_type == "hours_extend":
        extra_hours = float(payload.get("extra_hours") or 2)
        if extra_hours <= 0:
            raise HTTPException(status_code=400, detail="延长小时数必须大于 0")
        settings = get_settings(db)
        hours = float(settings.shift_hours or 8) + extra_hours
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            order=order,
            shift_hours=hours,
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["shift_hours"] = hours
        notes.append("延长生产时间可能触发加班成本，请在人员配置中维护加班倍率")
    elif scenario_type == "line_change":
        target_line = int(payload.get("line_id") or 0)
        if not target_line:
            raise HTTPException(status_code=400, detail="请选择目标生产线")
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            line_id=target_line,
            order=order,
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
    elif scenario_type == "order_reorder":
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            order=order,
            cursor=datetime.now(),
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
        notes.append("顺序调整方案假设该工单排到产线队首；会影响后续工单交期，需评估影响面")
        impact = _line_impact(db, job.get("line_id"), quantity, order)
    elif scenario_type == "supplier_delay":
        delay_days = max(int(payload.get("delay_days") or 0), 1)
        start = baseline.get("plan_start") or datetime.now()
        shifted_start = start + timedelta(days=delay_days)
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            order=order,
            cursor=shifted_start,
            materials={**materials, "ready": True},
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
        scenario["delay_days"] = delay_days
        notes.append(f"假设原料到货整体延后 {delay_days} 天，开工与完工相应顺延")
    elif scenario_type == "equipment_downtime":
        line_id = int(payload.get("line_id") or baseline["line_id"] or 0)
        days = max(int(payload.get("downtime_days") or 1), 1)
        start_at = datetime.now()
        job = _job(
            db,
            product_id=product_id,
            quantity=quantity,
            line_id=line_id,
            order=order,
            cursor=start_at + timedelta(days=days),
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
        scenario["downtime_days"] = days
        notes.append("设备停机按整条产线不可用估算；已开工工单不会自动取消")
    elif scenario_type == "urgent_order":
        urgent_qty = float(payload.get("quantity") or quantity)
        job = _job(
            db,
            product_id=product_id,
            quantity=urgent_qty,
            order=order,
            cursor=datetime.now(),
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
        impact = _line_impact(db, job.get("line_id"), urgent_qty, order)
        notes.append("加急插单会影响同产线后续工单，请按审批规则确认客户交期变更")
    elif scenario_type == "due_change":
        due = payload.get("due_date")
        data = prediction.predict(
            db,
            product_id=product_id,
            order_id=baseline.get("order_id"),
            quantity=None if baseline.get("order_id") else quantity,
            due_date=due,
        )
        scenario = {
            "plan_start": data["dates"]["earliest_start"],
            "plan_end": data["dates"]["expected_finish"],
            "hours": (data["chosen"] or {}).get("hours"),
            "cost": (data["chosen"] or {}).get("cost"),
            "line_id": (data["chosen"] or {}).get("line_id"),
            "line_name": (data["chosen"] or {}).get("line_name"),
            "delay_probability": data["dates"]["delay_probability"],
            "confidence": data["confidence"]["score"],
            "feasible": data["dates"]["expected_finish"] is not None,
        }
        notes.append("交期变更只重新计算延期概率与风险，不修改客户订单")
    else:  # early_build
        extra_qty = float(payload.get("quantity") or quantity)
        job = _job(
            db,
            product_id=product_id,
            quantity=extra_qty,
            order=order,
            materials=materials,
        )
        scenario = _finish_summary(job)
        scenario["confidence"] = job.get("confidence")
        scenario["quantity"] = extra_qty
        notes.append("提前备货会增加成品库存与资金占用，需结合 MTS 策略评估")

    scenario.setdefault("delay_probability", None)
    comparison = _compare(baseline_job, scenario)
    row = ProductionSimulationScenario(
        scenario_no=gen_order_no(db, ProductionSimulationScenario, "PSM", field="scenario_no"),
        scenario_type=scenario_type,
        title=f"{SCENARIO_LABELS[scenario_type]}：{baseline.get('product_name') or ''}",
        params={
            key: value
            for key, value in payload.items()
            if key
            in (
                "order_id",
                "product_id",
                "quantity",
                "line_id",
                "people_count",
                "shift_code",
                "extra_shifts",
                "extra_hours",
                "delay_days",
                "downtime_days",
                "due_date",
            )
        },
        baseline=_json_safe(baseline_job),
        result=_json_safe(scenario),
        comparison=_json_safe(comparison),
        confidence=str(scenario.get("confidence") or "unknown")[:20],
        status="simulated",
        note="；".join(notes)[:300],
        created_by=user.username if user else "",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "scenario": serialize_scenario(row),
        "baseline": baseline_job,
        "result": scenario,
        "comparison": comparison,
        "impact_orders": impact,
        "notes": notes + ["模拟结果未写入工单、库存、采购或财务数据"],
        "read_only": True,
    }


def _line_impact(
    db: Session, line_id: Optional[int], extra_qty: float, order: Optional[ProductionOrder]
) -> List[dict]:
    """插单 / 顺序调整对同产线其他未开工工单的影响（只读估算）。"""
    if not line_id:
        return []
    rows = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.line_id == line_id)
        .where(ProductionOrder.status.in_(["draft", "planned", "released"]))
        .where(ProductionOrder.id != (order.id if order else 0))
        .order_by(ProductionOrder.plan_start)
        .limit(MAX_IMPACT_ORDERS)
    ).all()
    return [
        {
            "order_id": row.id,
            "order_no": row.order_no,
            "plan_start": row.plan_start,
            "plan_end": row.plan_end,
            "priority": row.priority,
            "status": row.status,
            "note": "加急任务排在队首时该工单可能顺延，需重新排程确认",
        }
        for row in rows
    ]
