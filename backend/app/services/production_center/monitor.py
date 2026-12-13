"""生产动态监控与自我纠错：进度偏差识别、原因分析、分级重排与审批。

低风险：仅调整未开工、未冻结、无客户承诺的工单计划时间，自动执行并留痕。
中 / 高风险：生成生产变更审批请求，AI 不得绕过审批，也不得改动已开工工单。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ...models import (
    ProductionAiDecision,
    ProductionAutomationRun,
    ProductionChangeRequest,
    ProductionEquipmentFault,
    ProductionException,
    ProductionOrder,
    ProductionReport,
)
from ...utils import gen_order_no
from . import knowledge, mrp, prediction, scheduling
from .common import get_settings
from .lines import candidate_capabilities

DEVIATION_TYPES = {
    "behind_schedule": "生产进度落后",
    "possibly_delayed": "工单可能延期",
    "material_shortage": "原料缺失",
    "line_downtime": "产线设备停机",
    "efficiency_drop": "实际效率下降",
    "reporting_delay": "生产报工延迟",
}


def _json_safe(value):
    """把 datetime 转成字符串，保证可写入 JSON 列。"""
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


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
        return None
    row = ProductionException(fingerprint=fingerprint, **payload)
    db.add(row)
    return row


def _last_report_at(db: Session, order_id: int) -> Optional[datetime]:
    rows = db.scalars(
        select(ProductionReport.reported_at)
        .where(ProductionReport.production_id == order_id)
        .order_by(ProductionReport.reported_at.desc())
        .limit(1)
    ).all()
    return rows[0] if rows else None


def _order_speed(db: Session, order: ProductionOrder) -> Optional[dict]:
    if not order.line_id:
        return None
    for capability in candidate_capabilities(db, order.product_id):
        if capability.line_id == order.line_id and capability.line:
            return knowledge.effective_speed(
                db,
                order.product_id,
                capability.line,
                capability,
                bom_version=order.bom_version or "",
            )
    return None


def _project_finish(db: Session, order: ProductionOrder, remaining: float) -> dict:
    """按当前剩余数量与已有产线负荷，推算真实可完成时间。"""
    if not order.line_id or remaining <= 0:
        return {"finish": None, "reason": "缺少产线或剩余数量"}
    speed = _order_speed(db, order)
    if not speed or float(speed.get("speed_per_hour") or 0) <= 0:
        return {"finish": None, "reason": "产能未知（无学习模型与标准产能）"}
    capability = next(
        (row for row in candidate_capabilities(db, order.product_id) if row.line_id == order.line_id),
        None,
    )
    line = capability.line if capability else order.line
    if not line:
        return {"finish": None, "reason": "产线不存在"}
    settings = get_settings(db)
    setup = float(line.changeover_minutes or 0)
    minutes = setup + remaining / float(speed["speed_per_hour"]) * 60
    placed = prediction.place_forward(
        db, line, max(datetime.now(), order.plan_start or datetime.now()), round(minutes, 2), shift_hours=settings.shift_hours
    )
    return {
        "finish": placed["end"],
        "speed": speed,
        "minutes": round(minutes, 2),
        "complete": placed["complete"],
    }


def scan(db: Session, user=None) -> dict:
    """扫描在制与待产工单，识别进度、物料、设备与效率偏差（去重入异常中心）。"""
    now = datetime.now()
    settings = get_settings(db)
    orders = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.product), selectinload(ProductionOrder.line))
        .where(ProductionOrder.status.in_(["planned", "released", "in_progress"]))
        .order_by(ProductionOrder.priority.desc(), ProductionOrder.id)
    ).all()
    created = 0
    findings: List[dict] = []

    for order in orders:
        quantity = float(order.quantity or 0)
        reported = float(order.reported_qty or 0)
        remaining = max(quantity - reported, 0.0)
        # 1) 进度落后：按计划时间比例判断，只对有明确计划窗口的工单生效
        if order.plan_start and order.plan_end and order.plan_end > order.plan_start:
            window = (order.plan_end - order.plan_start).total_seconds()
            elapsed = (now - order.plan_start).total_seconds()
            ratio = max(min(elapsed / window, 1.0), 0.0) if window > 0 else 0.0
            expected = quantity * ratio
            gap = expected - reported
            if now > order.plan_start and gap > max(quantity * 0.15, 1) and remaining > 0:
                level = "high" if ratio > 0.7 else "medium"
                row = _upsert(
                    db,
                    f"knowledge_behind:{order.id}",
                    {
                        "production_id": order.id,
                        "line_id": order.line_id,
                        "exception_type": "behind_schedule",
                        "level": level,
                        "title": f"工单 {order.order_no} 进度落后约 {gap:.0f}",
                        "detail": (
                            f"按计划窗口已进行 {ratio * 100:.0f}%，应完成 {expected:.0f}，"
                            f"实际累计投产 {reported:.0f}，剩余 {remaining:.0f}"
                        ),
                        "suggestion": "按真实产能重新预测完工日期；未开工工单可自动顺延，已开工需负责人确认",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                created += 1 if row else 0
                findings.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "type": "behind_schedule",
                        "level": level,
                        "gap": round(gap, 1),
                        "detail": f"进度偏差 {gap:.0f}（应完成 {expected:.0f} / 实际 {reported:.0f}）",
                    }
                )

        # 2) 可能延期：用真实产能推算完工时间与计划完工比较
        projected = _project_finish(db, order, remaining)
        finish = projected.get("finish")
        if finish and order.plan_end:
            delay_days = (finish - order.plan_end).total_seconds() / 86400
            if delay_days > 0.5:
                level = "high" if delay_days > 3 or order.source_order_id else "medium"
                row = _upsert(
                    db,
                    f"knowledge_delay:{order.id}",
                    {
                        "production_id": order.id,
                        "line_id": order.line_id,
                        "exception_type": "possibly_delayed",
                        "level": level,
                        "title": f"工单 {order.order_no} 可能延期 {delay_days:.1f} 天",
                        "detail": (
                            f"按当前产能与产线负荷推算完工 {finish:%Y-%m-%d %H:%M}，"
                            f"计划完工 {order.plan_end:%Y-%m-%d %H:%M}"
                        ),
                        "suggestion": "可模拟加班 / 换线 / 调整顺序；影响客户交期的变更需审批",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                created += 1 if row else 0
                findings.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "type": "possibly_delayed",
                        "level": level,
                        "delay_days": round(delay_days, 1),
                        "detail": f"预计完工 {finish:%Y-%m-%d %H:%M} 晚于计划",
                    }
                )

        # 3) 原料缺失：计划开工在冻结窗口内但仍缺料
        if remaining > 0:
            readiness = mrp.order_readiness(db, order)
            if not readiness["ready"] and order.plan_start and order.plan_start <= now + timedelta(days=2):
                row = _upsert(
                    db,
                    f"knowledge_material:{order.id}",
                    {
                        "production_id": order.id,
                        "line_id": order.line_id,
                        "exception_type": "material_shortage",
                        "level": "high",
                        "title": f"工单 {order.order_no} 临近开工仍缺料",
                        "detail": "；".join(
                            f"{item['product_name']} 缺 {item['shortage']:g}"
                            for item in readiness["shortages"][:5]
                        ),
                        "suggestion": "先采购到货或审批替代料，缺料工单不得直接开工",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                created += 1 if row else 0
                findings.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "type": "material_shortage",
                        "level": "high",
                        "detail": f"共 {len(readiness['shortages'])} 项原料缺口",
                    }
                )

        # 4) 设备 / 产线停机
        if order.line_id:
            open_fault = db.scalar(
                select(ProductionEquipmentFault)
                .where(ProductionEquipmentFault.line_id == order.line_id)
                .where(ProductionEquipmentFault.status == "open")
                .order_by(ProductionEquipmentFault.id.desc())
            )
            if open_fault:
                row = _upsert(
                    db,
                    f"knowledge_fault:{order.id}:{open_fault.id}",
                    {
                        "production_id": order.id,
                        "line_id": order.line_id,
                        "exception_type": "line_downtime",
                        "level": "high",
                        "title": f"工单 {order.order_no} 所在产线设备故障",
                        "detail": f"故障：{open_fault.fault_type or '未分类'} {open_fault.reason}",
                        "suggestion": "按设备故障影响分析转线或顺延，已开工工单需负责人确认",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                created += 1 if row else 0
                findings.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "type": "line_downtime",
                        "level": "high",
                        "detail": open_fault.reason or open_fault.fault_type,
                    }
                )

        # 5) 实际效率下降（仅生产中的工单）
        if order.status == "in_progress" and order.started_at and reported > 0:
            elapsed_hours = (now - order.started_at).total_seconds() / 3600
            speed = _order_speed(db, order)
            if elapsed_hours > 0.5 and speed and float(speed.get("speed_per_hour") or 0) > 0:
                actual = reported / elapsed_hours
                expected = float(speed["speed_per_hour"])
                if actual < expected * 0.7:
                    row = _upsert(
                        db,
                        f"knowledge_efficiency:{order.id}",
                        {
                            "production_id": order.id,
                            "line_id": order.line_id,
                            "exception_type": "efficiency_drop",
                            "level": "medium",
                            "title": f"工单 {order.order_no} 实际效率低于模型",
                            "detail": (
                                f"实际 {actual:.1f} 件/小时，模型 {expected:.1f} 件/小时，"
                                f"已生产 {elapsed_hours:.1f} 小时"
                            ),
                            "suggestion": "检查停机、人员、物料等待与报工是否完整；原因不明时不要直接下调模型",
                            "status": "open",
                            "detected_at": now,
                        },
                    )
                    created += 1 if row else 0
                    findings.append(
                        {
                            "order_id": order.id,
                            "order_no": order.order_no,
                            "type": "efficiency_drop",
                            "level": "medium",
                            "detail": f"实际效率为模型的 {actual / expected * 100:.0f}%",
                        }
                    )

        # 6) 报工延迟
        if order.status == "in_progress" and remaining > 0:
            last = _last_report_at(db, order.id)
            if last and (now - last) > timedelta(hours=settings.shift_hours * 3):
                row = _upsert(
                    db,
                    f"knowledge_report:{order.id}",
                    {
                        "production_id": order.id,
                        "line_id": order.line_id,
                        "exception_type": "reporting_delay",
                        "level": "low",
                        "title": f"工单 {order.order_no} 超过 {settings.shift_hours * 3:.0f} 小时未报工",
                        "detail": f"最近报工时间 {last:%Y-%m-%d %H:%M}，进度数据可能不完整",
                        "suggestion": "提醒班组补录报工，避免进度与产能模型失真",
                        "status": "open",
                        "detected_at": now,
                    },
                )
                created += 1 if row else 0
                findings.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "type": "reporting_delay",
                        "level": "low",
                        "detail": f"最近报工 {last:%Y-%m-%d %H:%M}",
                    }
                )
    db.commit()
    by_type: dict = {}
    for row in findings:
        by_type[row["type"]] = by_type.get(row["type"], 0) + 1
    return {
        "created": created,
        "findings": findings,
        "by_type": by_type,
        "types": DEVIATION_TYPES,
        "scanned_at": now,
        "note": "偏差全部基于正式计划、报工、库存与设备记录；无法确认原因时不下结论",
    }


def cause_analysis(db: Session, order: ProductionOrder) -> dict:
    """按真实业务数据逐项核查偏差原因；证据不足时明确标记未知。"""
    now = datetime.now()
    checks: List[dict] = []
    readiness = mrp.order_readiness(db, order)
    checks.append(
        {
            "check": "物料齐套",
            "result": "齐套" if readiness["ready"] else "缺料",
            "evidence": "；".join(
                f"{item['product_name']} 缺 {item['shortage']:g}" for item in readiness["shortages"][:5]
            )
            or f"齐套率 {readiness['readiness_rate']}%",
            "source": "production_order_materials + 库存",
        }
    )
    if order.line_id:
        fault = db.scalar(
            select(ProductionEquipmentFault)
            .where(ProductionEquipmentFault.line_id == order.line_id)
            .where(ProductionEquipmentFault.occurred_at <= now)
            .order_by(ProductionEquipmentFault.id.desc())
        )
        checks.append(
            {
                "check": "设备与产线停机",
                "result": "存在停机记录" if fault else "无停机记录",
                "evidence": (
                    f"{fault.occurred_at:%Y-%m-%d %H:%M} {fault.fault_type} {fault.reason}"
                    if fault
                    else "未登记设备故障"
                ),
                "source": "production_equipment_faults",
            }
        )
    started = order.started_at
    elapsed_hours = (now - started).total_seconds() / 3600 if started else 0
    checks.append(
        {
            "check": "实际运行时间",
            "result": f"{elapsed_hours:.1f} 小时" if started else "尚未开工",
            "evidence": f"开工时间 {started:%Y-%m-%d %H:%M}" if started else "没有实际开工时间",
            "source": "production_orders.started_at",
        }
    )
    last = _last_report_at(db, order.id)
    checks.append(
        {
            "check": "报工完整性",
            "result": "有报工" if last else "缺少报工",
            "evidence": f"最近报工 {last:%Y-%m-%d %H:%M}" if last else "工单没有报工记录",
            "source": "production_reports",
        }
    )
    if order.line_id:
        others = db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.line_id == order.line_id)
            .where(ProductionOrder.id != order.id)
            .where(ProductionOrder.status.in_(["in_progress", "released"]))
        ).all()
        checks.append(
            {
                "check": "同产线资源占用",
                "result": f"{len(others)} 个工单占用同产线",
                "evidence": "、".join(row.order_no for row in others[:5]) or "无其他占用",
                "source": "production_orders",
            }
        )
    conclusive = [row for row in checks if row["result"] not in ("齐套", "无停机记录", "无其他占用")]
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "checks": checks,
        "possible_causes": [row["check"] for row in conclusive],
        "conclusion": (
            "存在可核实的影响因素：" + "、".join(row["check"] for row in conclusive)
            if conclusive
            else "未发现可核实的异常证据，原因未知；不要据此下调产能模型"
        ),
        "note": "相关不等于因果，只有存在正式业务记录时才列为原因",
    }


def _risk_for(order: ProductionOrder, delay_days: float) -> str:
    if order.status in ("in_progress", "released") or order.started_at:
        return "high"
    if order.source_order_id or delay_days > 3:
        return "high"
    if order.frozen:
        return "medium"
    if delay_days > 1.5:
        return "medium"
    return "low"


def correct(db: Session, user, *, dry_run: bool = True, order_ids: Optional[List[int]] = None) -> dict:
    """分级自我纠错：低风险自动重算计划时间，中高风险提交审批请求。"""
    now = datetime.now()
    scan_result = scan(db, user)
    open_rows = db.scalars(
        select(ProductionException)
        .where(ProductionException.status == "open")
        .where(ProductionException.exception_type.in_(list(DEVIATION_TYPES.keys())))
    ).all()
    if order_ids:
        wanted = {int(value) for value in order_ids}
        open_rows = [row for row in open_rows if row.production_id in wanted]
    handled: List[dict] = []
    skipped: List[dict] = []
    for exception in open_rows:
        if not exception.production_id:
            continue
        order = db.scalar(
            select(ProductionOrder)
            .options(selectinload(ProductionOrder.product), selectinload(ProductionOrder.line))
            .where(ProductionOrder.id == exception.production_id)
        )
        if not order or order.status in ("completed", "cancelled"):
            skipped.append({"order_id": exception.production_id, "reason": "工单已结束"})
            continue
        # 幂等保护：同一工单 30 分钟内已自动纠错成功，重复触发不再重排计划。
        # 之前只按「预计完成时间的小时数」做键，跨小时后会重复执行，导致重复顺延。
        if not dry_run:
            recent_correction = db.scalar(
                select(ProductionAiDecision.id)
                .where(ProductionAiDecision.decision_type == "self_correction")
                .where(ProductionAiDecision.production_id == order.id)
                .where(ProductionAiDecision.auto_executed.is_(True))
                .where(ProductionAiDecision.created_at >= now - timedelta(minutes=30))
                .limit(1)
            )
            if recent_correction:
                skipped.append(
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "reason": "同一目标时间的纠错已执行过（幂等保护）",
                    }
                )
                continue
        remaining = max(float(order.quantity or 0) - float(order.good_qty or 0), 0.0)
        projected = _project_finish(db, order, remaining)
        finish = projected.get("finish")
        delay_days = 0.0
        if finish and order.plan_end:
            delay_days = max((finish - order.plan_end).total_seconds() / 86400, 0.0)
        risk = _risk_for(order, delay_days)
        key = f"self-correct:{order.id}:{finish:%Y%m%d%H}" if finish else f"self-correct:{order.id}"
        existing = db.scalar(
            select(ProductionAutomationRun).where(ProductionAutomationRun.idempotency_key == key)
        )
        if existing and existing.status == "success":
            skipped.append(
                {
                    "order_id": order.id,
                    "order_no": order.order_no,
                    "reason": "同一目标时间的纠错已执行过（幂等保护）",
                }
            )
            continue
        item = {
            "order_id": order.id,
            "order_no": order.order_no,
            "risk_level": risk,
            "current_plan_end": order.plan_end,
            "projected_finish": finish,
            "delay_days": round(delay_days, 2),
            "dry_run": dry_run,
        }
        if risk == "low" and finish and not dry_run:
            order.plan_start = max(now, order.plan_start or now)
            order.plan_end = finish
            order.ai_reason = "AI 自我纠错：按真实产能重算计划完成时间（低风险，未开工且无客户承诺）"[:300]
            scheduling._save_version(  # noqa: SLF001 - 同包内复用计划版本服务
                db,
                scheduling._next_version(db),
                "self_correction",
                f"工单 {order.order_no} 低风险顺延至 {finish:%Y-%m-%d %H:%M}",
                [
                    {
                        "order_id": order.id,
                        "order_no": order.order_no,
                        "product_id": order.product_id,
                        "product_name": order.product.name if order.product else "",
                        "quantity": float(order.quantity or 0),
                        "line_id": order.line_id,
                        "line_name": order.line.name if order.line else "",
                        "plan_start": order.plan_start,
                        "plan_end": order.plan_end,
                        "duration_minutes": int(delay_days * 24 * 60) or 1,
                        "priority": int(order.priority or 5),
                    }
                ],
                user,
            )
            scheduling._log_decision(  # noqa: SLF001 - 复用 AI 决策留痕
                db,
                "self_correction",
                order.id,
                {"from": exception.level, "to": "low", "finish": finish.isoformat(timespec="minutes")},
                "low",
                True,
                False,
                "低风险：未开工、无客户承诺、延期不超过阈值，自动重算计划时间",
                user,
            )
            exception.status = "resolved"
            exception.auto_handled = True
            exception.resolved_at = now
            exception.resolved_by = user.username if user else "system"
            exception.resolve_note = f"已自动顺延至 {finish:%Y-%m-%d %H:%M}"
            item["action"] = "auto_rescheduled"
        elif not dry_run:
            payload = {
                "order_no": order.order_no,
                "current_plan_end": order.plan_end.isoformat(timespec="minutes") if order.plan_end else None,
                "projected_finish": finish.isoformat(timespec="minutes") if finish else None,
                "delay_days": round(delay_days, 2),
                "remaining_qty": remaining,
                "exception_type": exception.exception_type,
                "cause": cause_analysis(db, order)["conclusion"],
            }
            change = db.scalar(
                select(ProductionChangeRequest)
                .where(ProductionChangeRequest.production_id == order.id)
                .where(ProductionChangeRequest.status == "pending")
                .where(ProductionChangeRequest.change_type == "plan_adjust")
            )
            if not change:
                change = ProductionChangeRequest(
                    request_no=gen_order_no(db, ProductionChangeRequest, "PCR", field="request_no"),
                    change_type="plan_adjust",
                    production_id=order.id,
                    plan_version_from=int(order.plan_version or 0),
                    payload=payload,
                    reason=f"AI 偏差纠错需要调整计划（{DEVIATION_TYPES.get(exception.exception_type, exception.exception_type)}）",
                    risk_level=risk,
                    status="pending",
                    requested_by=user.username if user else "",
                )
                db.add(change)
                db.flush()
            scheduling._log_decision(  # noqa: SLF001
                db,
                "self_correction_approval",
                order.id,
                payload,
                risk,
                False,
                True,
                "中高风险：涉及已开工工单或客户交期，必须负责人审批",
                user,
            )
            item["action"] = "approval_requested"
            item["request_id"] = change.id
            item["request_no"] = change.request_no
        else:
            item["action"] = "would_adjust" if risk == "low" else "would_request_approval"
        if not dry_run:
            db.add(
                ProductionAiDecision(
                    decision_type="self_correction",
                    production_id=order.id,
                    payload=_json_safe(item),
                    risk_level=risk,
                    auto_executed=item.get("action") == "auto_rescheduled",
                    approval_required=item.get("action") == "approval_requested",
                    reason="AI 自我纠错分级处理",
                    operator=user.username if user else "",
                )
            )
            from . import automation

            automation.execute(
                db,
                task_type="self_correction",
                idempotency_key=key,
                user=user,
                risk_level=risk,
                auto_executed=item.get("action") == "auto_rescheduled",
                result=_json_safe(item),
            )
        handled.append(item)
    if not dry_run:
        # 重复触发且偏差已被上次纠错消除时，也要明确告知「幂等跳过」，
        # 不能返回空 skipped 让人误以为没有执行过。
        handled_ids = {row.get("order_id") for row in handled}
        skipped_ids = {row.get("order_id") for row in skipped}
        recent_rows = db.execute(
            select(ProductionAiDecision.production_id)
            .where(ProductionAiDecision.decision_type == "self_correction")
            .where(ProductionAiDecision.auto_executed.is_(True))
            .where(ProductionAiDecision.created_at >= now - timedelta(minutes=30))
        ).all()
        for (production_id,) in recent_rows:
            if not production_id or production_id in handled_ids or production_id in skipped_ids:
                continue
            order = db.get(ProductionOrder, production_id)
            if not order or order.status in ("completed", "cancelled"):
                continue
            if order.plan_end and order.plan_end <= now:
                continue
            skipped.append(
                {
                    "order_id": order.id,
                    "order_no": order.order_no,
                    "reason": "同一目标时间的纠错已执行过（幂等保护）",
                }
            )
        db.commit()
    return {
        "dry_run": dry_run,
        "handled": handled,
        "skipped": skipped,
        "auto_rescheduled": sum(1 for row in handled if row.get("action") == "auto_rescheduled"),
        "approval_requested": sum(1 for row in handled if row.get("action") == "approval_requested"),
        "scanned": scan_result["created"],
        "note": "低风险仅调整未开工且无客户承诺的工单；已开工与客户交期变更一律走审批",
    }


def feedback(db: Session, user, *, limit: int = 200) -> dict:
    """计划与实际反馈：把完工工单的偏差沉淀为学习结论并更新模型。"""
    from . import automation

    collected = knowledge.collect_samples(db, user, days=365, limit=limit)
    trained = knowledge.learn(db, user, reason="完工工单计划与实际差异反馈")
    completed = db.scalars(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.product))
        .where(ProductionOrder.status == "completed")
        .order_by(ProductionOrder.completed_at.desc())
        .limit(limit)
    ).all()
    rows = []
    for order in completed:
        variance = prediction.plan_vs_actual(db, order)
        if not variance["speed"]["actual_speed_per_hour"]:
            continue
        rows.append(
            {
                "order_no": order.order_no,
                "product_name": order.product.name if order.product else "",
                "plan_qty": variance["quantity"]["plan"],
                "actual_qty": variance["quantity"]["actual"],
                "plan_days": variance["plan"]["plan_days"],
                "actual_days": variance["actual"]["actual_days"],
                "actual_speed_per_hour": variance["speed"]["actual_speed_per_hour"],
                "planned_speed_per_hour": variance["speed"]["planned_speed_per_hour"],
                "speed_gap_ratio": variance["speed"]["gap_ratio"],
            }
        )
    automation.execute(
        db,
        task_type="knowledge_feedback",
        idempotency_key=f"knowledge-feedback:{datetime.now():%Y%m%d}",
        user=user,
        risk_level="low",
        auto_executed=True,
        result={"collected": collected["collected"], "models": trained["updated"], "rows": len(rows)},
    )
    return {
        "collected": collected["collected"],
        "rejected": collected["rejected"],
        "models_updated": trained["updated"],
        "rows": rows,
        "note": "只有完整完工且时间可追溯的工单参与学习；未完工工单不进入模型",
    }
