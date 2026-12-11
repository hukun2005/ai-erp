"""生产分析：总览指标、计划实际对比与基于真实结果的改进建议。"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict, List

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionChangeRequest,
    ProductionDamageRecord,
    ProductionLine,
    ProductionMaterialLedger,
    ProductionOrder,
    ProductionOverissue,
    ProductionReport,
)
from . import exceptions, lines, mrp
from .common import LINE_STATUS_LABELS, money, round_qty


def overview(db: Session) -> dict:
    """生产总览：全部指标来自真实单据与流水，没有数据的指标返回 0 而不是估值。"""
    now = datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = today + timedelta(days=1)

    today_orders = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.plan_start.is_not(None))
        .where(ProductionOrder.plan_start >= today)
        .where(ProductionOrder.plan_start < tomorrow)
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress", "completed"]))
    ).all()
    planned_qty = sum(float(order.quantity or 0) for order in today_orders)

    today_input = db.scalar(
        select(func.coalesce(func.sum(ProductionReport.input_qty), 0))
        .where(ProductionReport.reported_at >= today)
        .where(ProductionReport.reported_at < tomorrow)
    ) or 0
    achievement = round(float(today_input) / planned_qty * 100, 1) if planned_qty else 0.0

    active = mrp.active_orders(db)
    readiness_values = [mrp.order_readiness(db, order)["readiness_rate"] for order in active]
    readiness = round(sum(readiness_values) / len(readiness_values), 1) if readiness_values else 100.0

    line_rows = lines.list_lines(db)
    utilizations = [lines.utilization(db, line, days=7)["rate"] for line in line_rows]
    utilization = round(sum(utilizations) / len(utilizations), 1) if utilizations else 0.0

    completed = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.status == "completed")
        .where(ProductionOrder.completed_at.is_not(None))
        .where(ProductionOrder.completed_at >= now - timedelta(days=30))
    ).all()
    with_due = [order for order in completed if order.plan_end and order.completed_at]
    on_time = [order for order in with_due if order.completed_at <= order.plan_end]
    on_time_rate = round(len(on_time) / len(with_due) * 100, 1) if with_due else None

    shortage_rows = mrp.shortages(db)
    shortage_items = sum(len(row["shortages"]) for row in shortage_rows)

    pending_requests = db.scalar(
        select(func.count())
        .select_from(ProductionChangeRequest)
        .where(ProductionChangeRequest.status == "pending")
    ) or 0
    pending_overissue = db.scalar(
        select(func.count())
        .select_from(ProductionOverissue)
        .where(ProductionOverissue.status.in_(["submitted", "warehouse_review"]))
    ) or 0

    overissue_today = db.scalar(
        select(func.coalesce(func.sum(ProductionMaterialLedger.quantity), 0))
        .where(ProductionMaterialLedger.event_type == "overissue_issue")
        .where(ProductionMaterialLedger.created_at >= today)
    ) or 0
    damage_today = db.scalar(
        select(func.coalesce(func.sum(ProductionDamageRecord.quantity), 0))
        .where(ProductionDamageRecord.occurred_at >= today)
    ) or 0

    exception_stats = exceptions.exception_stats(db)
    return {
        "date": today.date().isoformat(),
        "today_plan_qty": round_qty(planned_qty),
        "today_actual_qty": round_qty(today_input),
        "plan_achievement": achievement,
        "material_readiness": readiness,
        "line_utilization": utilization,
        "on_time_rate": on_time_rate,
        "shortage_orders": len(shortage_rows),
        "shortage_items": shortage_items,
        "pending_approvals": int(pending_requests) + int(pending_overissue),
        "overissue_today": round_qty(overissue_today),
        "damage_today": round_qty(damage_today),
        "active_work_orders": len(active),
        "exceptions": exception_stats,
        "lines": [
            {
                "id": line.id,
                "name": line.name,
                "status": line.status,
                "status_label": LINE_STATUS_LABELS.get(line.status, line.status),
                "utilization": lines.utilization(db, line, days=7)["rate"],
            }
            for line in line_rows
        ],
        "note": "未产生真实报工/损坏/超领时对应指标为 0，不做估算填充",
    }


def today_schedule(db: Session) -> List[dict]:
    from . import scheduling

    board = scheduling.board(db, days=1)
    result: List[dict] = []
    for line in board["lines"]:
        for block in line["blocks"]:
            if block["type"] != "work_order":
                continue
            order = db.get(ProductionOrder, block["order_id"])
            if not order:
                continue
            readiness = mrp.order_readiness(db, order)
            result.append(
                {
                    "line_name": line["line_name"],
                    "order_id": order.id,
                    "order_no": order.order_no,
                    "product_name": block["product_name"],
                    "quantity": block["quantity"],
                    "plan_start": block["start_at"],
                    "plan_end": block["end_at"],
                    "status": order.status,
                    "status_label": block["status_label"],
                    "readiness_rate": readiness["readiness_rate"],
                    "material_ready": readiness["ready"],
                }
            )
    result.sort(key=lambda row: row["plan_start"])
    return result


def minimal_learning(db: Session) -> List[dict]:
    """完工工单的计划实际对比记录（供 AI 学习与追溯）。"""
    orders = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.materials))
        .where(ProductionOrder.status == "completed")
        .order_by(ProductionOrder.completed_at.desc())
        .limit(100)
    ).all()
    result: List[dict] = []
    for order in orders:
        plan_hours = None
        if order.plan_start and order.plan_end:
            plan_hours = round((order.plan_end - order.plan_start).total_seconds() / 3600, 2)
        actual_hours = None
        if order.started_at and order.completed_at:
            actual_hours = round((order.completed_at - order.started_at).total_seconds() / 3600, 2)
        issued = sum(
            float(row.issued_qty or 0) + float(row.overissue_issued_qty or 0)
            for row in order.materials
        )
        required = sum(float(row.required_qty or 0) for row in order.materials)
        result.append(
            {
                "order_id": order.id,
                "order_no": order.order_no,
                "product_id": order.product_id,
                "product_name": order.product.name if order.product else "",
                "line_id": order.line_id,
                "line_name": order.line.name if order.line else "",
                "planned_qty": float(order.quantity or 0),
                "actual_qty": round_qty(order.good_qty),
                "yield_rate": round(float(order.good_qty or 0) / order.reported_qty * 100, 1)
                if float(order.reported_qty or 0)
                else None,
                "plan_hours": plan_hours,
                "actual_hours": actual_hours,
                "material_required": round_qty(required),
                "material_issued": round_qty(issued),
                "material_diff_ratio": round((issued - required) / required * 100, 1)
                if required
                else None,
                "total_cost": money(order.total_cost),
                "completed_at": order.completed_at,
            }
        )
    return result


def learning(db: Session) -> dict:
    """基于真实生产结果的统计与建议；样本不足时降低置信度并明确说明。"""
    records = minimal_learning(db)
    products: Dict[int, dict] = {}
    line_stats: Dict[int, dict] = {}
    for row in records:
        product = products.setdefault(
            row["product_id"],
            {
                "product_id": row["product_id"],
                "product_name": row["product_name"],
                "samples": 0,
                "yield_sum": 0.0,
                "yield_n": 0,
                "material_ratio_sum": 0.0,
                "material_n": 0,
                "cost_sum": 0.0,
            },
        )
        product["samples"] += 1
        if row["yield_rate"] is not None:
            product["yield_sum"] += row["yield_rate"]
            product["yield_n"] += 1
        if row["material_diff_ratio"] is not None:
            product["material_ratio_sum"] += row["material_diff_ratio"]
            product["material_n"] += 1
        product["cost_sum"] += row["total_cost"]
        if row["line_id"]:
            line = line_stats.setdefault(
                row["line_id"],
                {
                    "line_id": row["line_id"],
                    "line_name": row["line_name"],
                    "samples": 0,
                    "hours_sum": 0.0,
                    "qty_sum": 0.0,
                    "yield_sum": 0.0,
                    "yield_n": 0,
                },
            )
            line["samples"] += 1
            if row["actual_hours"] is not None and row["actual_qty"] > 0:
                line["hours_sum"] += row["actual_hours"]
                line["qty_sum"] += row["actual_qty"]
            if row["yield_rate"] is not None:
                line["yield_sum"] += row["yield_rate"]
                line["yield_n"] += 1

    product_rows = []
    suggestions: List[dict] = []
    for row in products.values():
        avg_yield = round(row["yield_sum"] / row["yield_n"], 1) if row["yield_n"] else None
        avg_material = (
            round(row["material_ratio_sum"] / row["material_n"], 1) if row["material_n"] else None
        )
        confidence = "high" if row["samples"] >= 5 else ("medium" if row["samples"] >= 3 else "low")
        product_rows.append(
            {
                **row,
                "avg_yield": avg_yield,
                "avg_material_diff": avg_material,
                "avg_cost": money(row["cost_sum"] / row["samples"]) if row["samples"] else 0,
                "confidence": confidence,
                "basis": f"{row['samples']} 个已完工工单",
            }
        )
        if avg_material is not None and avg_material > 5 and row["samples"] >= 2:
            suggestions.append(
                {
                    "type": "bom_usage",
                    "product_id": row["product_id"],
                    "product_name": row["product_name"],
                    "title": "建议复核 BOM 标准用量",
                    "detail": f"实际领料比 BOM 需求平均高 {avg_material}%",
                    "confidence": confidence,
                    "action": "仅建议，不自动修改 BOM",
                }
            )
        if avg_yield is not None and avg_yield < 95 and row["samples"] >= 2:
            suggestions.append(
                {
                    "type": "quality",
                    "product_id": row["product_id"],
                    "product_name": row["product_name"],
                    "title": "良品率偏低，建议排查工艺与来料质量",
                    "detail": f"平均良品率 {avg_yield}%",
                    "confidence": confidence,
                    "action": "建议质检与工艺负责人复核，不自动改工艺",
                }
            )

    line_rows = []
    for row in line_stats.values():
        avg_yield = round(row["yield_sum"] / row["yield_n"], 1) if row["yield_n"] else None
        hours_per_unit = round(row["hours_sum"] / row["qty_sum"], 3) if row["qty_sum"] else None
        line_rows.append(
            {
                **row,
                "avg_yield": avg_yield,
                "hours_per_unit": hours_per_unit,
                "confidence": "high" if row["samples"] >= 5 else ("medium" if row["samples"] >= 3 else "low"),
            }
        )

    return {
        "samples": len(records),
        "products": sorted(product_rows, key=lambda row: -row["samples"]),
        "lines": sorted(line_rows, key=lambda row: -row["samples"]),
        "suggestions": suggestions,
        "note": "建议只基于已完工工单的真实结果；样本少于 3 个时置信度为低，不编造历史规律",
        "records": records[:50],
    }
