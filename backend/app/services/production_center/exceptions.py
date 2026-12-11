"""生产异常中心：缺料、延期、超领异常、不良率、产线冲突等统一检测与处理。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionDamageRecord,
    ProductionException,
    ProductionOrder,
    ProductionOverissue,
    ProductionPolicy,
    Product,
)
from . import scheduling
from .common import round_qty
from .mrp import active_orders, order_readiness


def _upsert(db: Session, fingerprint: str, payload: dict) -> Optional[ProductionException]:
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
        return row
    row = ProductionException(fingerprint=fingerprint, **payload)
    db.add(row)
    return row


def detect(db: Session, user=None) -> dict:
    """扫描真实业务数据生成异常；同一指纹未处理前不重复刷屏。"""
    created = 0
    now = datetime.now()

    for order in active_orders(db):
        readiness = order_readiness(db, order)
        if not readiness["ready"]:
            missing = "、".join(
                f"{item['product_name']} 缺 {item['shortage']:g}" for item in readiness["shortages"]
            )
            row = _upsert(
                db,
                f"shortage:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "material_shortage",
                    "level": "high" if readiness["readiness_rate"] < 60 else "medium",
                    "title": f"工单 {order.order_no} 缺料",
                    "detail": f"齐套率 {readiness['readiness_rate']}%：{missing}",
                    "suggestion": "检查其他仓库库存、可释放预留与合格替代料，必要时生成采购建议或调整排程",
                    "status": "open",
                    "detected_at": now,
                },
            )
            if row:
                created += 1

        if order.plan_end and order.plan_end < now and order.status != "completed":
            row = _upsert(
                db,
                f"overdue:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "schedule_overdue",
                    "level": "high",
                    "title": f"工单 {order.order_no} 已超计划完工时间",
                    "detail": f"计划完工 {order.plan_end:%Y-%m-%d %H:%M}，当前状态 {order.status}",
                    "suggestion": "核实产线进度与缺料情况，必要时重排并通知相关客户订单负责人",
                    "status": "open",
                    "detected_at": now,
                },
            )
            if row:
                created += 1

        if order.status == "in_progress" and order.started_at:
            stalled_days = (now - order.started_at).days
            if stalled_days >= 3 and float(order.reported_qty or 0) <= 0:
                row = _upsert(
                    db,
                    f"stalled:{order.id}",
                    {
                        "production_id": order.id,
                        "exception_type": "progress_stalled",
                        "level": "medium",
                        "title": f"工单 {order.order_no} 开工后无报工",
                        "detail": f"已开工 {stalled_days} 天仍未登记任何实际产量",
                        "suggestion": "确认产线是否实际投产，补录报工或调整工单状态",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                if row:
                    created += 1

        if float(order.reported_qty or 0) > 0:
            defect_rate = (
                float(order.defect_qty or 0) + float(order.scrap_qty or 0)
            ) / float(order.reported_qty) * 100
            if defect_rate >= 10:
                row = _upsert(
                    db,
                    f"defect:{order.id}",
                    {
                        "production_id": order.id,
                        "exception_type": "defect_rate_high",
                        "level": "high" if defect_rate >= 20 else "medium",
                        "title": f"工单 {order.order_no} 不良率偏高",
                        "detail": f"不良+报废 {defect_rate:.1f}%，投入 {order.reported_qty:g}",
                        "suggestion": "排查原料批次、工艺参数与设备状态；必要时隔离在制品并复检",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                if row:
                    created += 1

        recent = db.scalar(
            select(func.count())
            .select_from(ProductionOverissue)
            .where(ProductionOverissue.production_id == order.id)
            .where(ProductionOverissue.created_at >= now - timedelta(days=7))
        ) or 0
        if int(recent) >= 2:
            amount = db.scalar(
                select(func.coalesce(func.sum(ProductionOverissue.issued_qty), 0))
                .where(ProductionOverissue.production_id == order.id)
                .where(ProductionOverissue.created_at >= now - timedelta(days=7))
            ) or 0
            row = _upsert(
                db,
                f"overissue:{order.id}",
                {
                    "production_id": order.id,
                    "exception_type": "overissue_repeat",
                    "level": "medium",
                    "title": f"工单 {order.order_no} 7 天内多次超领",
                    "detail": f"超领 {recent} 次，累计发料 {round_qty(amount):g}",
                    "suggestion": "核对 BOM 用量与实际损耗，评估是否需要修订标准用量或加强操作培训",
                    "status": "open",
                    "detected_at": now,
                },
            )
            if row:
                created += 1

    board = scheduling.board(db, days=3)
    for line in board["lines"]:
        for conflict in line["conflicts"]:
            row = _upsert(
                db,
                f"conflict:{line['line_id']}:{conflict['order_no']}:{conflict['next_order_no']}",
                {
                    "line_id": line["line_id"],
                    "exception_type": "line_conflict",
                    "level": "high",
                    "title": f"产线 {line['line_name']} 排程冲突",
                    "detail": (
                        f"{conflict['order_no']} 与 {conflict['next_order_no']} 重叠 "
                        f"{conflict['overlap_minutes']} 分钟"
                    ),
                    "suggestion": "运行 AI 重排或手工调整计划，避免同一产线重复占用",
                    "status": "open",
                    "detected_at": now,
                },
            )
            if row:
                created += 1

    damages = db.scalars(
        select(ProductionDamageRecord)
        .where(ProductionDamageRecord.status == "pending")
        .where(ProductionDamageRecord.occurred_at <= now - timedelta(days=1))
    ).all()
    for damage in damages:
        _upsert(
            db,
            f"damage:{damage.id}",
            {
                "production_id": damage.production_id,
                "exception_type": "material_damage_pending",
                "level": "medium",
                "title": "原料损坏待确认",
                "detail": f"损坏 {round_qty(damage.quantity):g}，等待质检确认超过 1 天",
                "suggestion": "尽快完成质量确认与报废处理，避免材料账长期挂账",
                "status": "open",
                "detected_at": now,
            },
        )

    policies = db.scalars(
        select(ProductionPolicy)
        .options(selectinload(ProductionPolicy.product))
        .where(ProductionPolicy.strategy.in_(["mts", "hybrid"]))
    ).all()
    for policy in policies:
        product = policy.product
        if not product or float(policy.safety_stock or 0) <= 0:
            continue
        if float(product.stock_qty or 0) < float(policy.safety_stock or 0):
            _upsert(
                db,
                f"below_safety:{product.id}",
                {
                    "exception_type": "stock_below_safety",
                    "level": "medium",
                    "title": f"{product.name} 低于安全库存",
                    "detail": f"现有 {product.stock_qty}，安全库存 {policy.safety_stock:g}",
                    "suggestion": "按备货策略生成补货生产工单或调整安全库存参数",
                    "status": "open",
                    "detected_at": now,
                },
            )

    db.commit()
    stats = exception_stats(db)
    return {"detected": created, "stats": stats}


def list_exceptions(db: Session, status: str = "", level: str = "", limit: int = 200) -> List[dict]:
    stmt = select(ProductionException).order_by(ProductionException.id.desc())
    if status:
        stmt = stmt.where(ProductionException.status == status)
    if level:
        stmt = stmt.where(ProductionException.level == level)
    rows = db.scalars(stmt.limit(limit)).all()
    names = {
        order.id: order.order_no
        for order in db.scalars(
            select(ProductionOrder).where(
                ProductionOrder.id.in_([row.production_id for row in rows if row.production_id] or [0])
            )
        ).all()
    }
    return [
        {
            "id": row.id,
            "production_id": row.production_id,
            "order_no": names.get(row.production_id, ""),
            "line_id": row.line_id,
            "exception_type": row.exception_type,
            "level": row.level,
            "title": row.title,
            "detail": row.detail,
            "suggestion": row.suggestion,
            "status": row.status,
            "auto_handled": bool(row.auto_handled),
            "detected_at": row.detected_at,
            "resolved_at": row.resolved_at,
            "resolved_by": row.resolved_by,
            "resolve_note": row.resolve_note,
        }
        for row in rows
    ]


def resolve(db: Session, exception_id: int, user, note: str = "", status: str = "resolved") -> dict:
    row = db.get(ProductionException, exception_id)
    if not row:
        raise HTTPException(status_code=404, detail="异常记录不存在")
    if status not in ("resolved", "ignored", "processing"):
        raise HTTPException(status_code=400, detail="异常处理状态不合法")
    row.status = status
    row.resolved_by = user.username
    row.resolved_at = datetime.now() if status in ("resolved", "ignored") else None
    row.resolve_note = (note or "")[:300]
    db.commit()
    return {"id": row.id, "status": row.status}


def exception_stats(db: Session) -> dict:
    rows = db.execute(
        select(ProductionException.level, func.count())
        .where(ProductionException.status.in_(["open", "processing"]))
        .group_by(ProductionException.level)
    ).all()
    by_level = {row[0]: int(row[1]) for row in rows}
    types = db.execute(
        select(ProductionException.exception_type, func.count())
        .where(ProductionException.status.in_(["open", "processing"]))
        .group_by(ProductionException.exception_type)
    ).all()
    return {
        "open_total": sum(by_level.values()),
        "by_level": by_level,
        "by_type": {row[0]: int(row[1]) for row in types},
    }
