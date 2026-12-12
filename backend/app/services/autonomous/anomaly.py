"""异常处理中心与低风险自动纠错。

异常来源：失败/阻塞的自动化任务、需人工处理的待确认订单。
自纠范围严格限制为「重试、恢复、重新校验」这类不修改正式单据金额与库存的动作；
每次修复都写 `autonomous_repairs`，保留修复前后快照与执行人，禁止静默修改。
"""
from __future__ import annotations
from typing import List, Optional

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import AutonomousRepair, AutonomousTask, OrderIntake
from . import engine

ANOMALY_LABELS = {
    "task_failed": "任务执行失败",
    "task_blocked": "任务需人工处理",
    "intake_blocked": "待确认订单需人工处理",
}

TASK_ACTIONS = {
    "retry_task": {"label": "重新入队", "risk": "low"},
    "resume_task": {"label": "确认继续", "risk": "low"},
    "takeover_task": {"label": "转人工接管", "risk": "medium"},
}
INTAKE_ACTIONS = {
    "revalidate_intake": {"label": "重新校验", "risk": "low"},
}
AUTO_RETRYABLE = ("unexpected", "retryable", "lease_expired")


def _task_item(task: AutonomousTask) -> dict:
    return {
        "category": "task_failed" if task.status == "FAILED" else "task_blocked",
        "category_label": ANOMALY_LABELS["task_failed" if task.status == "FAILED" else "task_blocked"],
        "task_id": task.id,
        "task_no": task.task_no,
        "task_type": task.task_type,
        "title": task.title,
        "status": task.status,
        "error_kind": task.error_kind,
        "error_message": task.error_message,
        "attempt_count": task.attempt_count,
        "max_attempts": task.max_attempts,
        "biz_type": task.biz_type,
        "biz_no": task.biz_no,
        "owner": task.owner,
        "updated_at": task.updated_at,
        "actions": list(TASK_ACTIONS.keys()),
    }


def _intake_item(intake: OrderIntake) -> dict:
    issues = engine._loads(intake.issues_json, [])
    return {
        "category": "intake_blocked",
        "category_label": ANOMALY_LABELS["intake_blocked"],
        "intake_id": intake.id,
        "intake_no": intake.intake_no,
        "title": "待确认订单 %s（%s）" % (intake.intake_no, intake.doc_kind),
        "status": intake.status,
        "error_kind": intake.doc_kind,
        "error_message": "；".join(row.get("message", "") for row in issues[:3]),
        "risk_level": intake.risk_level,
        "customer_name": intake.customer_name_raw,
        "updated_at": intake.updated_at,
        "actions": list(INTAKE_ACTIONS.keys()),
    }


def list_anomalies(
    db: Session,
    *,
    category: str = "",
    keyword: str = "",
    page: int = 1,
    page_size: int = 20,
    tenant_id: str = "",
) -> dict:
    """异常列表：任务失败/阻塞 + 待确认订单阻塞，按更新时间倒序。"""
    items: List[dict] = []
    if category in ("", "task_failed", "task_blocked"):
        statuses = []
        if category in ("", "task_failed"):
            statuses.append("FAILED")
        if category in ("", "task_blocked"):
            statuses.append("BLOCKED")
        stmt = select(AutonomousTask).where(AutonomousTask.status.in_(statuses))
        if tenant_id:
            stmt = stmt.where(AutonomousTask.tenant_id == tenant_id)
        tasks = db.scalars(
            stmt.order_by(AutonomousTask.updated_at.desc(), AutonomousTask.id.desc()).limit(500)
        ).all()
        items.extend(_task_item(task) for task in tasks)
    if category in ("", "intake_blocked"):
        intakes = db.scalars(
            select(OrderIntake)
            .where(OrderIntake.status == "BLOCKED")
            .order_by(OrderIntake.updated_at.desc(), OrderIntake.id.desc())
            .limit(500)
        ).all()
        items.extend(_intake_item(intake) for intake in intakes)

    if keyword:
        needle = keyword.lower()
        items = [
            row
            for row in items
            if needle in (row.get("title") or "").lower()
            or needle in (row.get("error_message") or "").lower()
            or needle in (row.get("task_no") or "").lower()
            or needle in (row.get("intake_no") or "").lower()
        ]
    items.sort(key=lambda row: row.get("updated_at") or datetime.min, reverse=True)
    total = len(items)
    start = (max(page, 1) - 1) * page_size
    return {
        "total": total,
        "items": items[start : start + page_size],
        "categories": [{"key": key, "label": label} for key, label in ANOMALY_LABELS.items()],
        "task_actions": TASK_ACTIONS,
        "intake_actions": INTAKE_ACTIONS,
    }


def _record(
    db: Session,
    *,
    anomaly_type: str,
    action: str,
    before: dict,
    after: dict,
    actor: str,
    rule: str = "manual",
    risk: str = "low",
    result: str = "",
    task_id: Optional[int] = None,
    intake_id: Optional[int] = None,
) -> AutonomousRepair:
    row = AutonomousRepair(
        task_id=task_id,
        intake_id=intake_id,
        anomaly_type=anomaly_type,
        action=action,
        rule=rule,
        risk=risk,
        before_json=engine._dumps(before),
        after_json=engine._dumps(after),
        status="applied",
        result=(result or "")[:1000],
        actor=actor,
    )
    db.add(row)
    db.flush()
    return row


def repair_task(
    db: Session,
    task: AutonomousTask,
    action: str,
    actor: str,
    note: str = "",
    *,
    rule: str = "manual",
) -> dict:
    """对任务执行一次低风险修复，并记录修复前后快照。"""
    if action not in TASK_ACTIONS:
        raise engine.TaskError("不支持的处理动作：%s" % action)
    before = engine.serialize_task(task)
    if action == "retry_task":
        engine.retry(db, task, actor=actor)
    elif action == "resume_task":
        engine.renew_waiting(db, task, actor=actor, reason=note or "人工确认继续")
    else:
        engine.takeover(db, task, actor=actor, note=note or "人工接管")
    after = engine.serialize_task(task)
    row = _record(
        db,
        anomaly_type="task_failed" if before.get("status") == "FAILED" else "task_blocked",
        action=action,
        before=before,
        after=after,
        actor=actor,
        rule=rule,
        risk=TASK_ACTIONS[action]["risk"],
        result="%s → %s" % (before.get("status"), after.get("status")),
        task_id=task.id,
    )
    db.commit()
    return {"repair_id": row.id, "task": after}


def repair_intake(
    db: Session,
    intake: OrderIntake,
    action: str,
    actor: str,
    note: str = "",
    *,
    rule: str = "manual",
) -> dict:
    """对待确认订单重新校验；不修改正式销售订单。"""
    if action not in INTAKE_ACTIONS:
        raise engine.TaskError("不支持的处理动作：%s" % action)
    from ..order_intake import service as intake_service

    before = {
        "intake_no": intake.intake_no,
        "status": intake.status,
        "risk_level": intake.risk_level,
        "issues": engine._loads(intake.issues_json, []),
    }
    data = intake_service.revalidate(db, intake, _system_user(actor))
    after = {
        "intake_no": intake.intake_no,
        "status": intake.status,
        "risk_level": intake.risk_level,
        "issues": engine._loads(intake.issues_json, []),
    }
    row = _record(
        db,
        anomaly_type="intake_blocked",
        action=action,
        before=before,
        after=after,
        actor=actor,
        rule=rule,
        risk="low",
        result="问题 %d 条 → %d 条" % (len(before["issues"]), len(after["issues"])),
        intake_id=intake.id,
    )
    db.commit()
    return {"repair_id": row.id, "intake": data}


def _system_user(actor: str):
    from types import SimpleNamespace

    return SimpleNamespace(username=actor or "系统自愈", role="admin", id=0)


def auto_heal(db: Session, limit: int = 5, actor: str = "系统自愈") -> dict:
    """只自动重试「可重试且还有次数」的失败任务；其余一律留人工。"""
    rows = db.scalars(
        select(AutonomousTask)
        .where(AutonomousTask.status == "FAILED")
        .where(AutonomousTask.error_kind.in_(AUTO_RETRYABLE))
        .where(AutonomousTask.attempt_count < AutonomousTask.max_attempts)
        .order_by(AutonomousTask.updated_at)
        .limit(max(int(limit), 1))
    ).all()
    healed = []
    for task in rows:
        try:
            repair_task(db, task, "retry_task", actor, note="低风险自动重试", rule="auto_retry")
            healed.append({"task_no": task.task_no, "status": task.status})
        except engine.TaskError:
            continue
    return {"healed": healed, "count": len(healed)}


def repairs(db: Session, limit: int = 50) -> List[dict]:
    rows = db.scalars(
        select(AutonomousRepair).order_by(AutonomousRepair.id.desc()).limit(max(int(limit), 1))
    ).all()
    return [
        {
            "id": row.id,
            "task_id": row.task_id,
            "intake_id": row.intake_id,
            "anomaly_type": row.anomaly_type,
            "action": row.action,
            "rule": row.rule,
            "risk": row.risk,
            "before": engine._loads(row.before_json, {}),
            "after": engine._loads(row.after_json, {}),
            "status": row.status,
            "result": row.result,
            "actor": row.actor,
            "created_at": row.created_at,
        }
        for row in rows
    ]
