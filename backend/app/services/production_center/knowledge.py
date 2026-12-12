"""企业生产知识自主学习：样本采集、能力建模、可信度、版本与回滚。

原则：
1. 样本只来自正式业务流水（工单开工/完工时间、报工数量、设备停机记录）。
2. 每条学习结论都标注来源类型、样本数量、计算方法与可信度，AI 估算不伪装成真实记录。
3. 模型更新保留历史版本，可回滚；样本无效时直接排除，不进入正常产能模型。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    Product,
    ProductionCapacityModel,
    ProductionCapacityModelVersion,
    ProductionEquipmentFault,
    ProductionKnowledgeSample,
    ProductionLearningLog,
    ProductionLine,
    ProductionLineCapability,
    ProductionLineMaintenance,
    ProductionOrder,
    ProductionReport,
    ProductionShift,
    ProductionStaffingConfig,
    ProductionWorkCalendar,
)
from ...utils import gen_order_no
from .common import get_settings, parse_dt, round_qty

SOURCE_LABELS = {
    "erp": "企业真实业务记录",
    "manual": "企业人工配置",
    "equipment": "设备自动采集",
    "ai_estimate": "AI 历史数据估算",
    "real": "真实生产数据",
    "configured": "企业配置参数",
    "estimate": "AI 估算",
    "assumption": "未验证假设",
}

CONFIDENCE_LABELS = {"high": "高", "medium": "中", "low": "低", "unknown": "数据不足"}

MODEL_STATUS_LABELS = {
    "active": "生效中",
    "insufficient": "样本不足",
    "disabled": "已停用",
}

SAMPLE_KIND_LABELS = {"historical": "历史工单", "trial": "试生产", "manual": "人工补录"}

MAX_SPEED = 20000.0
MIN_SPEED = 0.01
MIN_EFFECTIVE_HOURS = 0.15


# ---------------- 序列化 ----------------
def serialize_sample(row: ProductionKnowledgeSample, *, with_detail: bool = False) -> dict:
    data = {
        "id": row.id,
        "production_id": row.production_id,
        "order_no": row.order_no,
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "line_id": row.line_id,
        "line_name": row.production.line.name if row.production and row.production.line else "",
        "shift_code": row.shift_code,
        "sample_kind": row.sample_kind,
        "sample_kind_label": SAMPLE_KIND_LABELS.get(row.sample_kind, row.sample_kind),
        "source_type": row.source_type,
        "source_label": SOURCE_LABELS.get(row.source_type, row.source_type),
        "people_count": row.people_count,
        "good_qty": round_qty(row.good_qty),
        "effective_hours": round(row.effective_hours, 3),
        "elapsed_hours": round(row.elapsed_hours, 3),
        "downtime_hours": round(row.downtime_hours, 3),
        "setup_hours": round(row.setup_hours, 3),
        "speed_per_hour": round(row.speed_per_hour, 3),
        "unit_minutes": round(row.unit_minutes, 3),
        "valid": bool(row.valid),
        "invalid_reason": row.invalid_reason,
        "quality_score": round(row.quality_score, 2),
        "bom_version": row.bom_version,
        "route_version": row.route_version,
        "start_at": row.start_at,
        "end_at": row.end_at,
        "collected_at": row.collected_at,
    }
    if with_detail:
        data["detail"] = row.detail or {}
    return data


def serialize_model(row: ProductionCapacityModel) -> dict:
    return {
        "id": row.id,
        "product_id": row.product_id,
        "product_name": row.product.name if row.product else "",
        "line_id": row.line_id,
        "line_name": row.line.name if row.line else "",
        "bom_version": row.bom_version,
        "route_version": row.route_version,
        "shift_code": row.shift_code,
        "shift_label": row.shift_code or "未区分班次",
        "speed_per_hour": round(row.speed_per_hour, 3),
        "unit_minutes": round(row.unit_minutes, 3),
        "setup_minutes": round(row.setup_minutes, 1),
        "downtime_ratio": round(row.downtime_ratio, 3),
        "speed_range": [round(row.range_low, 3), round(row.range_high, 3)],
        "sample_count": row.sample_count,
        "valid_sample_count": row.valid_sample_count,
        "latest_sample_at": row.latest_sample_at,
        "confidence": round(row.confidence, 2),
        "confidence_level": row.confidence_level,
        "confidence_label": CONFIDENCE_LABELS.get(row.confidence_level, row.confidence_level),
        "source_type": row.source_type,
        "source_label": SOURCE_LABELS.get(row.source_type, row.source_type),
        "status": row.status,
        "status_label": MODEL_STATUS_LABELS.get(row.status, row.status),
        "version": row.version,
        "factors": row.factors or {},
        "note": row.note,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def serialize_log(row: ProductionLearningLog) -> dict:
    return {
        "id": row.id,
        "log_no": row.log_no,
        "learning_type": row.learning_type,
        "scope": row.scope,
        "product_id": row.product_id,
        "line_id": row.line_id,
        "samples_used": row.samples_used,
        "samples_rejected": row.samples_rejected,
        "models_touched": row.models_touched,
        "updates": row.updates or [],
        "status": row.status,
        "reason": row.reason,
        "idempotency_key": row.idempotency_key,
        "created_by": row.created_by,
        "created_at": row.created_at,
    }


def serialize_staffing(row: ProductionStaffingConfig) -> dict:
    return {
        "id": row.id,
        "line_id": row.line_id,
        "line_name": row.line.name if row.line else "",
        "shift_code": row.shift_code or "未区分班次",
        "people_count": row.people_count,
        "roles": row.roles or [],
        "labor_hour_cost": round(row.labor_hour_cost, 2),
        "overtime_multiplier": round(row.overtime_multiplier, 2),
        "measured_speed_per_hour": round(row.measured_speed_per_hour, 3),
        "sample_count": row.sample_count,
        "source": row.source,
        "source_label": SOURCE_LABELS.get(row.source, row.source),
        "confidence": round(row.confidence, 2),
        "note": row.note,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


def serialize_calendar(row: ProductionWorkCalendar) -> dict:
    return {
        "id": row.id,
        "calendar_date": row.calendar_date,
        "is_workday": bool(row.is_workday),
        "shift_codes": row.shift_codes or [],
        "note": row.note,
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


# ---------------- 样本采集 ----------------
def _overlap_hours(start: datetime, end: datetime, left: datetime, right: datetime) -> float:
    begin = max(start, left)
    finish = min(end, right)
    if finish <= begin:
        return 0.0
    return (finish - begin).total_seconds() / 3600


def _downtime_hours(db: Session, order: ProductionOrder, start: datetime, end: datetime) -> tuple:
    """已确认停机 + 计划停机占用：只统计能关联到该产线的真实记录。"""
    fault_hours = 0.0
    maint_hours = 0.0
    if order.line_id:
        faults = db.scalars(
            select(ProductionEquipmentFault)
            .where(ProductionEquipmentFault.line_id == order.line_id)
            .where(ProductionEquipmentFault.occurred_at <= end)
        ).all()
        for fault in faults:
            fault_end = fault.resolved_at or end
            fault_hours += _overlap_hours(start, end, fault.occurred_at, fault_end)
        blocks = db.scalars(
            select(ProductionLineMaintenance)
            .where(ProductionLineMaintenance.line_id == order.line_id)
            .where(ProductionLineMaintenance.kind.in_(["downtime", "changeover"]))
            .where(ProductionLineMaintenance.start_at <= end)
        ).all()
        for block in blocks:
            hours = _overlap_hours(start, end, block.start_at, block.end_at)
            if block.kind == "changeover":
                maint_hours += hours
            else:
                fault_hours += hours
    return round(fault_hours, 3), round(maint_hours, 3)


def _shift_code(db: Session, order: ProductionOrder, start: datetime) -> str:
    rows = db.scalars(
        select(ProductionReport).where(ProductionReport.production_id == order.id)
    ).all()
    codes = [row.shift for row in rows if row.shift]
    if codes:
        return max(set(codes), key=codes.count)[:20]
    shifts = db.scalars(select(ProductionShift).where(ProductionShift.enabled == True)).all()  # noqa: E712
    hour = start.hour
    for shift in shifts:
        if shift.start_hour <= hour < shift.end_hour or (
            shift.end_hour < shift.start_hour and (hour >= shift.start_hour or hour < shift.end_hour)
        ):
            return shift.code[:20]
    return ""


def build_sample(db: Session, order: ProductionOrder, *, kind: str = "") -> ProductionKnowledgeSample:
    """把一张完工工单转成知识样本；不合规数据标记无效并写明原因。"""
    if not kind:
        kind = "trial" if (order.source_type or "") == "trial" else "historical"
    reports = db.scalars(
        select(ProductionReport).where(ProductionReport.production_id == order.id)
    ).all()
    start = order.started_at
    end = order.completed_at
    good_qty = float(order.good_qty or 0)
    reasons: List[str] = []
    if not start or not end:
        reasons.append("缺少开工或完工时间")
    if start and end and end <= start:
        reasons.append("完工时间早于开工时间")
    if good_qty <= 0:
        reasons.append("良品数量为 0")
    if not order.line_id:
        reasons.append("工单没有关联生产线")

    elapsed = (end - start).total_seconds() / 3600 if start and end and end > start else 0.0
    downtime = setup = 0.0
    if start and end and elapsed > 0:
        downtime, setup = _downtime_hours(db, order, start, end)
    effective = max(elapsed - downtime - setup, 0.0)
    if elapsed > 0 and effective < MIN_EFFECTIVE_HOURS:
        reasons.append(
            f"有效运行时间不足（{effective:.2f} 小时），无法计算真实产能"
        )
    speed = good_qty / effective if effective > 0 else 0.0
    if effective > 0 and (speed > MAX_SPEED or speed < MIN_SPEED):
        reasons.append(f"产能 {speed:.2f} 件/小时超出合理范围，疑似单位或数量登记错误")

    quality = 0.5
    if order.line_id:
        quality += 0.1
    if reports:
        quality += 0.15
    if order.bom_version:
        quality += 0.1
    if order.plan_start and order.plan_end:
        quality += 0.05
    if effective > 0:
        quality += 0.1
    if any(row.shift for row in reports):
        quality += 0.05
    if any(row.operator for row in reports):
        quality += 0.05

    plan_hours = 0.0
    if order.plan_start and order.plan_end:
        plan_hours = (order.plan_end - order.plan_start).total_seconds() / 3600

    sample = ProductionKnowledgeSample(
        production_id=order.id,
        order_no=order.order_no,
        product_id=order.product_id,
        line_id=order.line_id,
        bom_version=order.bom_version or "",
        route_version="",
        shift_code=_shift_code(db, order, start) if start else "",
        sample_kind=kind,
        source_type="erp",
        people_count=0.0,
        good_qty=round_qty(good_qty),
        defect_qty=round_qty(order.defect_qty),
        input_qty=round_qty(order.reported_qty),
        start_at=start,
        end_at=end,
        elapsed_hours=round(elapsed, 3),
        downtime_hours=downtime,
        setup_hours=setup,
        wait_material_hours=0.0,
        effective_hours=round(effective, 3),
        speed_per_hour=round(speed, 4),
        unit_minutes=round(effective * 60 / good_qty, 4) if good_qty > 0 else 0.0,
        plan_qty=round_qty(order.quantity),
        plan_hours=round(plan_hours, 3),
        valid=not reasons,
        invalid_reason="；".join(reasons)[:200],
        quality_score=round(min(quality, 1.0), 2),
        detail={
            "reports": len(reports),
            "reported_qty": round_qty(order.reported_qty),
            "planned_quantity": round_qty(order.quantity),
            "plan_start": order.plan_start.isoformat(timespec="minutes") if order.plan_start else None,
            "plan_end": order.plan_end.isoformat(timespec="minutes") if order.plan_end else None,
            "started_at": start.isoformat(timespec="minutes") if start else None,
            "completed_at": end.isoformat(timespec="minutes") if end else None,
            "material_cost": round(float(order.material_cost or 0), 2),
            "total_cost": round(float(order.total_cost or 0), 2),
            "note": "数量与时间取自正式报工与完工记录；缺项不猜测",
        },
    )
    return sample


def collect_samples(
    db: Session,
    user,
    *,
    days: int = 365,
    product_id: Optional[int] = None,
    force: bool = False,
    idempotency_key: Optional[str] = None,
    limit: int = 500,
) -> dict:
    """采集已完工工单为知识样本；幂等键与工单唯一约束保证不重复采样。"""
    key = (idempotency_key or "").strip()[:120] or None
    if key:
        existing = db.scalar(
            select(ProductionLearningLog).where(ProductionLearningLog.idempotency_key == key)
        )
        if existing:
            return {
                "duplicate": True,
                "collected": 0,
                "rejected": 0,
                "log": serialize_log(existing),
                "samples": [],
            }

    since = datetime.now() - timedelta(days=max(int(days), 1))
    stmt = (
        select(ProductionOrder)
        .where(ProductionOrder.status == "completed")
        .where(ProductionOrder.completed_at.is_not(None))
        .where(ProductionOrder.completed_at >= since)
        .order_by(ProductionOrder.completed_at.desc())
        .limit(max(int(limit), 1))
    )
    if product_id:
        stmt = stmt.where(ProductionOrder.product_id == product_id)
    orders = list(db.scalars(stmt).all())
    sampled_ids = {
        row
        for row in db.scalars(select(ProductionKnowledgeSample.production_id)).all()
    }

    collected: List[dict] = []
    rejected = 0
    for order in orders:
        if order.id in sampled_ids and not force:
            continue
        sample = build_sample(db, order)
        existing = db.scalar(
            select(ProductionKnowledgeSample).where(
                ProductionKnowledgeSample.production_id == order.id
            )
        )
        if existing and force:
            for field in (
                "good_qty",
                "defect_qty",
                "input_qty",
                "start_at",
                "end_at",
                "elapsed_hours",
                "downtime_hours",
                "setup_hours",
                "effective_hours",
                "speed_per_hour",
                "unit_minutes",
                "valid",
                "invalid_reason",
                "quality_score",
                "detail",
                "shift_code",
            ):
                setattr(existing, field, getattr(sample, field))
            sample = existing
        elif existing:
            continue
        else:
            db.add(sample)
        if not sample.valid:
            rejected += 1
        collected.append(sample)

    db.flush()
    log = ProductionLearningLog(
        log_no=gen_order_no(db, ProductionLearningLog, "PKL", field="log_no"),
        learning_type="collect",
        scope=f"近 {days} 天完工工单",
        product_id=product_id,
        samples_used=len(collected) - rejected,
        samples_rejected=rejected,
        models_touched=0,
        updates=[
            {"order_no": row.order_no, "valid": bool(row.valid), "reason": row.invalid_reason}
            for row in collected[:50]
        ],
        status="success",
        reason="采集完工工单为生产知识样本",
        idempotency_key=key,
        created_by=user.username if user else "",
    )
    db.add(log)
    db.commit()
    return {
        "duplicate": False,
        "collected": len(collected) - rejected,
        "rejected": rejected,
        "total": len(collected),
        "log": serialize_log(log),
        "samples": [serialize_sample(row) for row in collected],
    }


# ---------------- 能力建模 ----------------
def _level(confidence: float) -> str:
    if confidence >= 0.7:
        return "high"
    if confidence >= 0.45:
        return "medium"
    if confidence > 0:
        return "low"
    return "unknown"


def _confidence(
    samples: List[ProductionKnowledgeSample], now: Optional[datetime] = None
) -> tuple:
    """可信度：样本量 + 数据完整度 + 样本新鲜度 + 产能稳定性，四项加权后封顶。"""
    now = now or datetime.now()
    count = len(samples)
    if count == 0:
        return 0.0, {"samples": 0, "reason": "没有有效样本"}
    if count >= 8:
        base = 0.55
    elif count >= 5:
        base = 0.45
    elif count >= 3:
        base = 0.32
    else:
        base = 0.18
    completeness = sum(float(row.quality_score or 0) for row in samples) / count
    latest = max((row.end_at or row.collected_at) for row in samples)
    age_days = (now - latest).total_seconds() / 86400
    if age_days <= 30:
        recency = 0.2
    elif age_days <= 90:
        recency = 0.12
    elif age_days <= 180:
        recency = 0.04
    elif age_days <= 365:
        recency = -0.06
    else:
        recency = -0.15
    speeds = [float(row.speed_per_hour or 0) for row in samples if float(row.speed_per_hour or 0) > 0]
    mean = sum(speeds) / len(speeds) if speeds else 0.0
    if len(speeds) >= 2 and mean > 0:
        variance = sum((value - mean) ** 2 for value in speeds) / len(speeds)
        cv = math.sqrt(variance) / mean
    else:
        cv = 0.0
    if cv <= 0.1:
        stability = 0.15
    elif cv <= 0.25:
        stability = 0.08
    elif cv <= 0.5:
        stability = -0.05
    else:
        stability = -0.15
    confidence = max(min(base * 0.55 + completeness * 0.25 + recency * 0.5 + stability, 0.95), 0.02)
    factors = {
        "sample_count": count,
        "completeness": round(completeness, 2),
        "latest_sample_days": round(age_days, 1),
        "speed_cv": round(cv, 3),
        "formula": "样本量×0.55 + 完整度×0.25 + 新鲜度×0.5 + 稳定性，上限 0.95",
    }
    return round(confidence, 3), factors


def _mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: List[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = _mean(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _group_key(sample: ProductionKnowledgeSample) -> tuple:
    return (
        sample.product_id,
        sample.line_id,
        sample.bom_version or "",
        sample.route_version or "",
        sample.shift_code or "",
        0,
    )


def _apply_model(model: ProductionCapacityModel, samples: List[ProductionKnowledgeSample]) -> dict:
    speeds = [float(row.speed_per_hour) for row in samples if float(row.speed_per_hour or 0) > 0]
    units = [float(row.unit_minutes) for row in samples if float(row.unit_minutes or 0) > 0]
    mean_speed = _mean(speeds)
    std_speed = _std(speeds)
    confidence, factors = _confidence(samples)
    latest = max((row.end_at or row.collected_at) for row in samples)
    elapsed = sum(float(row.elapsed_hours or 0) for row in samples)
    downtime = sum(float(row.downtime_hours or 0) for row in samples)
    setup = sum(float(row.setup_hours or 0) for row in samples)
    model.speed_per_hour = round(mean_speed, 4)
    model.unit_minutes = round(_mean(units), 4) if units else round(60 / mean_speed, 4) if mean_speed else 0.0
    model.setup_minutes = round(setup / len(samples) * 60, 1)
    model.downtime_ratio = round(downtime / elapsed, 3) if elapsed > 0 else 0.0
    model.range_low = round(max(mean_speed - 1.28 * std_speed, 0.0), 4)
    model.range_high = round(mean_speed + 1.28 * std_speed, 4)
    model.sample_count = len(samples)
    model.valid_sample_count = len(samples)
    model.latest_sample_at = latest
    model.confidence = confidence
    model.confidence_level = _level(confidence)
    model.source_type = "real" if any(row.source_type == "erp" for row in samples) else "estimate"
    model.status = "active" if mean_speed > 0 else "insufficient"
    model.factors = factors
    model.note = (
        f"基于 {len(samples)} 个有效工单样本，平均产能 {mean_speed:.2f} 件/小时；"
        "样本不足时请以低置信度排产并安排试生产"
        if mean_speed > 0
        else "样本产能为 0，模型暂不可用"
    )
    return {
        "speed_per_hour": model.speed_per_hour,
        "confidence": confidence,
        "samples": len(samples),
    }


def _snapshot(model: ProductionCapacityModel) -> dict:
    return {
        "product_id": model.product_id,
        "line_id": model.line_id,
        "bom_version": model.bom_version,
        "route_version": model.route_version,
        "shift_code": model.shift_code,
        "people_bucket": model.people_bucket,
        "speed_per_hour": model.speed_per_hour,
        "unit_minutes": model.unit_minutes,
        "setup_minutes": model.setup_minutes,
        "downtime_ratio": model.downtime_ratio,
        "range_low": model.range_low,
        "range_high": model.range_high,
        "sample_count": model.sample_count,
        "confidence": model.confidence,
        "confidence_level": model.confidence_level,
        "source_type": model.source_type,
        "status": model.status,
        "version": model.version,
        "factors": model.factors or {},
    }


def learn(
    db: Session,
    user,
    *,
    product_id: Optional[int] = None,
    line_id: Optional[int] = None,
    reason: str = "",
    min_samples: int = 1,
    idempotency_key: Optional[str] = None,
) -> dict:
    """按 产品×产线×BOM版本×工艺版本×班次 学习产能；每次变更生成模型版本快照。"""
    key = (idempotency_key or "").strip()[:120] or None
    if key:
        existing = db.scalar(
            select(ProductionLearningLog).where(ProductionLearningLog.idempotency_key == key)
        )
        if existing:
            return {
                "duplicate": True,
                "models": [],
                "updated": 0,
                "log": serialize_log(existing),
            }

    stmt = select(ProductionKnowledgeSample).where(ProductionKnowledgeSample.valid == True)  # noqa: E712
    if product_id:
        stmt = stmt.where(ProductionKnowledgeSample.product_id == product_id)
    if line_id:
        stmt = stmt.where(ProductionKnowledgeSample.line_id == line_id)
    samples = list(db.scalars(stmt).all())
    groups: Dict[tuple, List[ProductionKnowledgeSample]] = {}
    for sample in samples:
        groups.setdefault(_group_key(sample), []).append(sample)

    touched: List[dict] = []
    for key_tuple, rows in groups.items():
        if len(rows) < max(int(min_samples), 1):
            continue
        pid, lid, bom_version, route_version, shift_code, bucket = key_tuple
        if not lid:
            continue
        model = db.scalar(
            select(ProductionCapacityModel)
            .where(ProductionCapacityModel.product_id == pid)
            .where(ProductionCapacityModel.line_id == lid)
            .where(ProductionCapacityModel.bom_version == bom_version)
            .where(ProductionCapacityModel.route_version == route_version)
            .where(ProductionCapacityModel.shift_code == shift_code)
            .where(ProductionCapacityModel.people_bucket == bucket)
        )
        created = model is None
        if created:
            model = ProductionCapacityModel(
                product_id=pid,
                line_id=lid,
                bom_version=bom_version,
                route_version=route_version,
                shift_code=shift_code,
                people_bucket=bucket,
                version=1,
            )
            db.add(model)
            db.flush()
        before = float(model.speed_per_hour or 0)
        stats = _apply_model(model, rows)
        model.updated_by = user.username if user else ""
        model.version = int(model.version or 1) + (0 if created else 1)
        if not created and abs(before - stats["speed_per_hour"]) < 0.0001 and model.confidence > 0:
            # 结果未变化时不新增版本，避免重复学习刷版本号
            model.version = int(model.version) - 1
            changed = False
        else:
            changed = True
        if changed or created:
            version = ProductionCapacityModelVersion(
                model_id=model.id,
                version=int(model.version or 1),
                snapshot=_snapshot(model),
                change_reason=(reason or "根据最新真实工单重新学习产能")[:300],
                sample_ids=[row.id for row in rows],
                created_by=user.username if user else "",
            )
            for old in db.scalars(
                select(ProductionCapacityModelVersion)
                .where(ProductionCapacityModelVersion.model_id == model.id)
                .where(ProductionCapacityModelVersion.status == "active")
            ).all():
                old.status = "superseded"
            db.add(version)
        touched.append(
            {
                "model_id": model.id,
                "product_id": pid,
                "line_id": lid,
                "version": model.version,
                "speed_per_hour": stats["speed_per_hour"],
                "confidence": stats["confidence"],
                "samples": stats["samples"],
                "changed": changed,
                "created": created,
            }
        )

    log = ProductionLearningLog(
        log_no=gen_order_no(db, ProductionLearningLog, "PKL", field="log_no"),
        learning_type="train",
        scope=f"产品 {product_id or '全部'} / 产线 {line_id or '全部'}",
        product_id=product_id,
        line_id=line_id,
        samples_used=sum(row["samples"] for row in touched),
        samples_rejected=len(samples) - sum(row["samples"] for row in touched),
        models_touched=len(touched),
        updates=touched,
        status="success",
        reason=reason or "按真实工单样本学习产能模型",
        idempotency_key=key,
        created_by=user.username if user else "",
    )
    db.add(log)
    db.commit()
    models = []
    for row in touched:
        model = db.get(ProductionCapacityModel, row["model_id"])
        if model:
            models.append(serialize_model(model))
    return {
        "duplicate": False,
        "models": models,
        "updated": len(touched),
        "log": serialize_log(log),
        "note": "样本不足的产品不会生成模型；已生成模型均带样本数量与可信度",
    }


def rollback_model(
    db: Session, model: ProductionCapacityModel, version_id: int, user, reason: str = ""
) -> dict:
    """回滚到指定历史模型版本；回滚本身也生成新版本，历史快照永不删除。"""
    target = db.get(ProductionCapacityModelVersion, version_id)
    if not target or target.model_id != model.id:
        raise HTTPException(status_code=404, detail="模型版本不存在")
    snapshot = target.snapshot or {}
    for field in (
        "speed_per_hour",
        "unit_minutes",
        "setup_minutes",
        "downtime_ratio",
        "range_low",
        "range_high",
        "sample_count",
        "confidence",
        "confidence_level",
        "source_type",
        "status",
        "factors",
    ):
        if field in snapshot:
            setattr(model, field, snapshot[field])
    model.note = f"已回滚到版本 V{target.version}（{reason or '人工回滚'}）"[:300]
    model.updated_by = user.username if user else ""
    model.version = int(model.version or 1) + 1
    for old in db.scalars(
        select(ProductionCapacityModelVersion)
        .where(ProductionCapacityModelVersion.model_id == model.id)
        .where(ProductionCapacityModelVersion.status == "active")
    ).all():
        old.status = "rolled_back"
    row = ProductionCapacityModelVersion(
        model_id=model.id,
        version=model.version,
        snapshot=_snapshot(model),
        change_reason=f"回滚到 V{target.version}：{(reason or '人工回滚')[:200]}",
        sample_ids=target.sample_ids or [],
        created_by=user.username if user else "",
    )
    db.add(row)
    log = ProductionLearningLog(
        log_no=gen_order_no(db, ProductionLearningLog, "PKL", field="log_no"),
        learning_type="rollback",
        scope=f"模型 {model.id}",
        product_id=model.product_id,
        line_id=model.line_id,
        samples_used=int(target.snapshot.get("sample_count") or 0) if target.snapshot else 0,
        models_touched=1,
        updates=[{"model_id": model.id, "rolled_back_to": target.version, "new_version": model.version}],
        status="success",
        reason=(reason or "人工回滚产能模型")[:300],
        created_by=user.username if user else "",
    )
    db.add(log)
    db.commit()
    db.refresh(model)
    return {"model": serialize_model(model), "log": serialize_log(log)}


# ---------------- 查询 ----------------
def list_models(db: Session, params: dict) -> List[dict]:
    stmt = (
        select(ProductionCapacityModel)
        .options(
            selectinload(ProductionCapacityModel.product),
            selectinload(ProductionCapacityModel.line),
        )
        .order_by(ProductionCapacityModel.confidence.desc(), ProductionCapacityModel.id)
    )
    if params.get("product_id"):
        stmt = stmt.where(ProductionCapacityModel.product_id == int(params["product_id"]))
    if params.get("line_id"):
        stmt = stmt.where(ProductionCapacityModel.line_id == int(params["line_id"]))
    if params.get("keyword"):
        keyword = f"%{params['keyword']}%"
        stmt = stmt.join(ProductionCapacityModel.product).where(Product.name.like(keyword))
    return [serialize_model(row) for row in db.scalars(stmt.limit(500)).all()]


def list_samples(db: Session, params: dict) -> dict:
    stmt = select(ProductionKnowledgeSample).options(
        selectinload(ProductionKnowledgeSample.product),
        selectinload(ProductionKnowledgeSample.production).selectinload(ProductionOrder.line),
    )
    if params.get("product_id"):
        stmt = stmt.where(ProductionKnowledgeSample.product_id == int(params["product_id"]))
    if params.get("line_id"):
        stmt = stmt.where(ProductionKnowledgeSample.line_id == int(params["line_id"]))
    if params.get("only_valid"):
        stmt = stmt.where(ProductionKnowledgeSample.valid == True)  # noqa: E712
    rows = db.scalars(stmt.order_by(ProductionKnowledgeSample.collected_at.desc()).limit(500)).all()
    return {
        "items": [serialize_sample(row, with_detail=True) for row in rows],
        "valid": sum(1 for row in rows if row.valid),
        "invalid": sum(1 for row in rows if not row.valid),
    }


def list_logs(db: Session, limit: int = 100) -> List[dict]:
    rows = db.scalars(
        select(ProductionLearningLog)
        .order_by(ProductionLearningLog.id.desc())
        .limit(max(int(limit), 1))
    ).all()
    return [serialize_log(row) for row in rows]


def list_versions(db: Session, model_id: int) -> List[dict]:
    model = db.get(ProductionCapacityModel, model_id)
    if not model:
        raise HTTPException(status_code=404, detail="产能模型不存在")
    rows = db.scalars(
        select(ProductionCapacityModelVersion)
        .where(ProductionCapacityModelVersion.model_id == model_id)
        .order_by(ProductionCapacityModelVersion.version.desc())
    ).all()
    return [
        {
            "id": row.id,
            "model_id": row.model_id,
            "version": row.version,
            "snapshot": row.snapshot,
            "change_reason": row.change_reason,
            "sample_ids": row.sample_ids,
            "status": row.status,
            "created_by": row.created_by,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def overview(db: Session) -> dict:
    """知识总览：已有模型 / 缺失模型 / 学习中 / 低置信度与数据完整度。"""
    models = db.scalars(select(ProductionCapacityModel)).all()
    samples = db.scalars(select(ProductionKnowledgeSample)).all()
    products = db.scalars(select(Product.id).where(Product.is_active == True)).all()  # noqa: E712
    active_products = len(products)
    modeled_products = {row.product_id for row in models if row.status == "active"}
    modeled_lines = {row.line_id for row in models if row.status == "active"}
    lines = db.scalars(select(ProductionLine.id).where(ProductionLine.is_active == True)).all()  # noqa: E712
    latest = db.scalar(select(func.max(ProductionLearningLog.created_at)))
    valid_samples = [row for row in samples if row.valid]
    completeness = (
        round(sum(float(row.quality_score or 0) for row in valid_samples) / len(valid_samples) * 100, 1)
        if valid_samples
        else 0.0
    )
    return {
        "products_total": active_products,
        "products_modeled": len(modeled_products),
        "products_missing": max(active_products - len(modeled_products), 0),
        "lines_total": len(lines),
        "lines_modeled": len(modeled_lines),
        "models_total": len(models),
        "models_low_confidence": sum(1 for row in models if row.confidence_level in ("low", "unknown")),
        "models_learning": sum(1 for row in models if row.status == "insufficient"),
        "samples_total": len(samples),
        "samples_valid": len(valid_samples),
        "samples_invalid": len(samples) - len(valid_samples),
        "data_completeness": completeness,
        "last_learned_at": latest,
        "missing_products": [
            {"product_id": pid, "product_name": (db.get(Product, pid).name if db.get(Product, pid) else "")}
            for pid in products
            if pid not in modeled_products
        ][:50],
        "note": "模型数量与可信度均来自真实样本；缺失模型的产品需试生产或补充产线适配",
    }


def capacity_lookup(
    db: Session,
    product_id: int,
    line_id: int,
    *,
    bom_version: str = "",
    route_version: str = "",
    shift_code: str = "",
    people_count: int = 0,
) -> Optional[ProductionCapacityModel]:
    """取匹配度最高的模型：完全匹配优先，其次忽略班次 / 人员维度。"""
    candidates = db.scalars(
        select(ProductionCapacityModel)
        .where(ProductionCapacityModel.product_id == product_id)
        .where(ProductionCapacityModel.line_id == line_id)
        .where(ProductionCapacityModel.status == "active")
    ).all()
    if not candidates:
        return None
    scored = []
    for row in candidates:
        score = 0
        score += 4 if row.bom_version == (bom_version or "") else 0
        score += 3 if row.route_version == (route_version or "") else 0
        score += 2 if row.shift_code == (shift_code or "") else 0
        score += 1 if int(row.people_bucket or 0) == int(people_count or 0) else 0
        scored.append((score, float(row.confidence or 0), row))
    scored.sort(key=lambda item: (-item[0], -item[1]))
    return scored[0][2]


def effective_speed(
    db: Session,
    product_id: int,
    line: ProductionLine,
    capability: Optional[ProductionLineCapability] = None,
    *,
    bom_version: str = "",
    route_version: str = "",
    shift_code: str = "",
    people_count: int = 0,
) -> dict:
    """预测用产能：学习模型 > 企业配置产线速度 > 未知。

    返回来源类型与置信度，调用方不得把未知产能当成确定产能使用。
    """
    model = capacity_lookup(
        db,
        product_id,
        line.id,
        bom_version=bom_version,
        route_version=route_version,
        shift_code=shift_code,
        people_count=people_count,
    )
    if model and float(model.speed_per_hour or 0) > 0:
        return {
            "speed_per_hour": float(model.speed_per_hour),
            "source_type": "real",
            "source_label": SOURCE_LABELS["real"],
            "confidence": float(model.confidence or 0),
            "confidence_level": model.confidence_level,
            "model_id": model.id,
            "model_version": model.version,
            "range": [float(model.range_low or 0), float(model.range_high or 0)],
            "setup_minutes": float(model.setup_minutes or 0),
            "note": f"来自 {model.valid_sample_count} 个真实样本的学习模型",
        }
    configured = 0.0
    if capability is not None and float(capability.speed or 0) > 0:
        configured = float(capability.speed)
    elif float(line.speed or 0) > 0:
        configured = float(line.speed)
    if configured > 0:
        efficiency = float(line.efficiency or 1)
        if capability is not None and float(capability.speed or 0) > 0:
            efficiency = float(capability.efficiency or 1)
        return {
            "speed_per_hour": round(configured * efficiency, 4),
            "source_type": "configured",
            "source_label": SOURCE_LABELS["configured"],
            "confidence": 0.4,
            "confidence_level": "low",
            "model_id": None,
            "model_version": 0,
            "range": [],
            "setup_minutes": float(line.changeover_minutes or 0),
            "note": "企业配置的标准产能，尚无真实样本验证",
        }
    return {
        "speed_per_hour": 0.0,
        "source_type": "unknown",
        "source_label": "数据不足",
        "confidence": 0.0,
        "confidence_level": "unknown",
        "model_id": None,
        "model_version": 0,
        "range": [],
        "setup_minutes": float(line.changeover_minutes or 0),
        "note": "没有学习模型，也未配置产线产能，需试生产后学习",
    }


def confidence_board(db: Session, limit: int = 200) -> dict:
    """模型可信度看板：按来源类型分组，明确真实数据 / 配置 / 估算 / 数据不足。"""
    models = [serialize_model(row) for row in db.scalars(
        select(ProductionCapacityModel)
        .options(
            selectinload(ProductionCapacityModel.product),
            selectinload(ProductionCapacityModel.line),
        )
        .order_by(ProductionCapacityModel.confidence.desc())
        .limit(limit)
    ).all()]
    buckets = {"real": 0, "configured": 0, "estimate": 0, "assumption": 0}
    for row in models:
        buckets[row["source_type"]] = buckets.get(row["source_type"], 0) + 1
    return {
        "items": models,
        "buckets": [
            {"source_type": key, "label": SOURCE_LABELS.get(key, key), "count": value}
            for key, value in buckets.items()
        ],
        "levels": [
            {"level": "high", "label": "高可信度", "count": sum(1 for row in models if row["confidence_level"] == "high")},
            {"level": "medium", "label": "中可信度", "count": sum(1 for row in models if row["confidence_level"] == "medium")},
            {"level": "low", "label": "低可信度", "count": sum(1 for row in models if row["confidence_level"] == "low")},
            {"level": "unknown", "label": "数据不足", "count": sum(1 for row in models if row["confidence_level"] == "unknown")},
        ],
    }


# ---------------- 人员与班次 ----------------
def list_staffing(db: Session, params: dict) -> List[dict]:
    stmt = select(ProductionStaffingConfig).options(selectinload(ProductionStaffingConfig.line))
    if params.get("line_id"):
        stmt = stmt.where(ProductionStaffingConfig.line_id == int(params["line_id"]))
    rows = db.scalars(
        stmt.order_by(ProductionStaffingConfig.line_id, ProductionStaffingConfig.shift_code)
    ).all()
    return [serialize_staffing(row) for row in rows]


def upsert_staffing(db: Session, payload: dict, user) -> ProductionStaffingConfig:
    line_id = int(payload.get("line_id") or 0)
    if not line_id or not db.get(ProductionLine, line_id):
        raise HTTPException(status_code=400, detail="请选择存在的生产线")
    shift_code = str(payload.get("shift_code") or "")[:20]
    people = int(payload.get("people_count") or 0)
    if people <= 0:
        raise HTTPException(status_code=400, detail="人员数量必须大于 0（未知请留空不填）")
    row = db.scalar(
        select(ProductionStaffingConfig)
        .where(ProductionStaffingConfig.line_id == line_id)
        .where(ProductionStaffingConfig.shift_code == shift_code)
        .where(ProductionStaffingConfig.people_count == people)
    )
    if not row:
        row = ProductionStaffingConfig(line_id=line_id, shift_code=shift_code, people_count=people)
        db.add(row)
    if payload.get("labor_hour_cost") is not None:
        row.labor_hour_cost = max(float(payload["labor_hour_cost"]), 0.0)
    if payload.get("overtime_multiplier") is not None:
        row.overtime_multiplier = max(float(payload["overtime_multiplier"]), 1.0)
    if payload.get("roles") is not None:
        row.roles = payload["roles"] if isinstance(payload["roles"], list) else []
    row.note = str(payload.get("note") or "")[:200]
    row.source = "manual"
    row.updated_by = user.username if user else ""
    db.commit()
    db.refresh(row)
    return row


def learn_staffing(db: Session, user) -> dict:
    """从带真实人数的样本学习「人数 → 实际产能」，人数缺失的样本不参与。"""
    samples = db.scalars(
        select(ProductionKnowledgeSample)
        .where(ProductionKnowledgeSample.valid == True)  # noqa: E712
        .where(ProductionKnowledgeSample.people_count > 0)
    ).all()
    groups: Dict[tuple, List[ProductionKnowledgeSample]] = {}
    for sample in samples:
        if not sample.line_id:
            continue
        groups.setdefault((sample.line_id, sample.shift_code or "", int(sample.people_count)), []).append(sample)
    updated = []
    for (line_id, shift_code, people), rows in groups.items():
        config = db.scalar(
            select(ProductionStaffingConfig)
            .where(ProductionStaffingConfig.line_id == line_id)
            .where(ProductionStaffingConfig.shift_code == shift_code)
            .where(ProductionStaffingConfig.people_count == people)
        )
        if not config:
            config = ProductionStaffingConfig(
                line_id=line_id, shift_code=shift_code, people_count=people, source="learned"
            )
            db.add(config)
        qty = sum(float(row.good_qty or 0) for row in rows)
        hours = sum(float(row.effective_hours or 0) for row in rows)
        config.measured_speed_per_hour = round(qty / hours, 4) if hours > 0 else 0.0
        config.sample_count = len(rows)
        config.source = "learned"
        config.confidence = _confidence(rows)[0]
        config.note = f"来自 {len(rows)} 个带人数的真实样本"[:200]
        config.updated_by = user.username if user else ""
        updated.append(
            {
                "line_id": line_id,
                "shift_code": shift_code,
                "people_count": people,
                "speed_per_hour": config.measured_speed_per_hour,
                "samples": len(rows),
            }
        )
    log = ProductionLearningLog(
        log_no=gen_order_no(db, ProductionLearningLog, "PKL", field="log_no"),
        learning_type="staffing",
        scope="人员与班次产能学习",
        samples_used=len(samples),
        models_touched=len(updated),
        updates=updated,
        status="success",
        reason="按真实人数与产出学习人员组合效率" if updated else "没有带人数信息的有效样本，未生成人员模型",
        created_by=user.username if user else "",
    )
    db.add(log)
    db.commit()
    return {"updated": len(updated), "items": updated, "log": serialize_log(log)}


def staffing_for(db: Session, line_id: int, shift_code: str = "", people_count: int = 0) -> Optional[ProductionStaffingConfig]:
    stmt = select(ProductionStaffingConfig).where(ProductionStaffingConfig.line_id == line_id)
    if shift_code:
        stmt = stmt.where(ProductionStaffingConfig.shift_code == shift_code)
    if people_count:
        stmt = stmt.where(ProductionStaffingConfig.people_count == int(people_count))
    stmt = stmt.order_by(ProductionStaffingConfig.confidence.desc())
    return db.scalar(stmt)


# ---------------- 工作日历 ----------------
def list_calendar(db: Session, start: Optional[str] = None, days: int = 60) -> List[dict]:
    stmt = select(ProductionWorkCalendar)
    begin = parse_dt(start) or datetime.now()
    begin_text = begin.strftime("%Y-%m-%d")
    end_text = (begin + timedelta(days=max(int(days), 1))).strftime("%Y-%m-%d")
    stmt = stmt.where(ProductionWorkCalendar.calendar_date >= begin_text).where(
        ProductionWorkCalendar.calendar_date <= end_text
    )
    rows = db.scalars(stmt.order_by(ProductionWorkCalendar.calendar_date)).all()
    return [serialize_calendar(row) for row in rows]


def upsert_calendar(db: Session, payload: dict, user) -> dict:
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="请提交日历条目（日期 + 是否工作日）")
    saved = []
    for item in items[:366]:
        date_text = str(item.get("calendar_date") or "")[:10]
        if len(date_text) != 10:
            raise HTTPException(status_code=400, detail=f"日期格式应为 YYYY-MM-DD：{date_text}")
        row = db.scalar(
            select(ProductionWorkCalendar).where(
                ProductionWorkCalendar.calendar_date == date_text
            )
        )
        if not row:
            row = ProductionWorkCalendar(calendar_date=date_text)
            db.add(row)
        row.is_workday = bool(item.get("is_workday", True))
        row.shift_codes = item.get("shift_codes") if isinstance(item.get("shift_codes"), list) else []
        row.note = str(item.get("note") or "")[:200]
        row.updated_by = user.username if user else ""
        saved.append(row)
    db.commit()
    return {"saved": len(saved), "items": [serialize_calendar(row) for row in saved]}


def is_workday(db: Session, moment: datetime) -> tuple:
    """默认按周一至周五工作；企业配置优先，休息日不安排生产。"""
    row = db.scalar(
        select(ProductionWorkCalendar).where(
            ProductionWorkCalendar.calendar_date == moment.strftime("%Y-%m-%d")
        )
    )
    if row:
        return bool(row.is_workday), (row.note or "企业日历配置")
    return moment.weekday() < 5, "未配置企业日历，按周一至周五默认工作日"


def shift_windows(db: Session, date: datetime, shift_hours: float) -> List[tuple]:
    """当天可用生产窗口：按企业班次定义，未定义时按设置的单班窗口。"""
    settings = get_settings(db)
    rows = db.scalars(
        select(ProductionShift).where(ProductionShift.enabled == True)  # noqa: E712
    ).all()
    windows = []
    if rows:
        for shift in rows:
            begin = date.replace(hour=int(shift.start_hour), minute=0, second=0, microsecond=0)
            end_hour = int(shift.end_hour)
            end = date.replace(hour=end_hour, minute=0, second=0, microsecond=0)
            if end <= begin:
                end += timedelta(days=1)
            windows.append((begin, end, shift.code))
        return windows
    begin = date.replace(hour=int(settings.shift_start_hour), minute=0, second=0, microsecond=0)
    return [(begin, begin + timedelta(hours=float(shift_hours or 8)), "default")]
