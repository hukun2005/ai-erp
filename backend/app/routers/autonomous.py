"""AI 自动工作中心的自动化任务接口。

只读接口给所有能进入工作中心的角色，写操作（取消/重试/接管/手动调度）要求
`autonomous:manage`。任务本身来自后台调度器与业务动作，接口不提供「手工造任务」，
避免把任务引擎当成绕过业务规则的入口。
"""
from __future__ import annotations
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record
from ..config import settings
from ..database import get_db
from ..deps import require_perm
from ..models import AutonomousOutbox, AutonomousTask, User
from ..ai_models import service as ai_model_service
from ..services.autonomous import anomaly, engine, planner, policy

router = APIRouter(prefix="/api/autonomous", tags=["AI 自动工作中心"])

TASK_TYPES = [
    {"key": "sales.order.followup", "label": "销售订单确认后跨模块推进"},
    {"key": "sales.order.track", "label": "销售订单交付跟踪"},
    {"key": "order.intake.extract", "label": "客户订单文件识别"},
    {"key": "order.intake.validate", "label": "客户订单业务校验"},
    {"key": "autonomous.plan", "label": "AI 任务规划"},
]


def _tenant(user: User) -> str:
    """当前用户所属租户；缺省视为 default，避免老账号读不到历史任务。"""
    return (getattr(user, "tenant_id", "") or "default")[:40]


def _get_task(db: Session, task_id: int, tenant_id: str = "") -> AutonomousTask:
    task = db.get(AutonomousTask, task_id)
    # 跨租户一律按「不存在」处理，不泄露其他企业是否存在该任务
    if task is None or (tenant_id and task.tenant_id != tenant_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


def _model_status(db: Session) -> dict:
    """模型状态只做展示：模型不可用时工作中心仍可正常使用。"""
    try:
        return {
            "has_model": ai_model_service.has_enabled_model(db),
            "blocking_reasons": ai_model_service.blocking_reasons(db),
        }
    except Exception:  # noqa: BLE001 模型状态不可用时不影响工作中心展示
        return {"has_model": False, "blocking_reasons": ["模型状态读取失败"]}


@router.get("/overview", summary="工作总览指标")
def overview(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    tenant = _tenant(user)
    data = engine.summary(db, tenant)
    data["metrics"] = engine.metrics_history(db, 14, tenant)
    data["ai"] = _model_status(db)
    data["task_types"] = TASK_TYPES
    return data


@router.get("/tasks", summary="自动化任务列表")
def list_tasks(
    status: str = Query("", description="按状态筛选，多个用逗号分隔"),
    task_type: str = Query(""),
    biz_type: str = Query(""),
    keyword: str = Query(""),
    owner: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    stmt = select(AutonomousTask).where(AutonomousTask.tenant_id == _tenant(user))
    if status:
        values = [item.strip().upper() for item in status.split(",") if item.strip()]
        if values:
            stmt = stmt.where(AutonomousTask.status.in_(values))
    if task_type:
        stmt = stmt.where(AutonomousTask.task_type == task_type)
    if biz_type:
        stmt = stmt.where(AutonomousTask.biz_type == biz_type)
    if owner:
        stmt = stmt.where(AutonomousTask.owner == owner)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                AutonomousTask.task_no.like(like),
                AutonomousTask.title.like(like),
                AutonomousTask.biz_no.like(like),
                AutonomousTask.error_message.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AutonomousTask.priority.desc(), AutonomousTask.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [engine.serialize_task(row) for row in rows],
        "status_labels": engine.STATUS_LABELS,
        "task_types": TASK_TYPES,
    }


@router.get("/tasks/{task_id}", summary="任务详情（步骤/事件/尝试）")
def get_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    task = _get_task(db, task_id, _tenant(user))
    data = engine.serialize_task(task, with_steps=True, with_events=True)
    data["attempts"] = engine.attempt_rows(db, task.id)
    return data


def _audit(db: Session, user: User, request: Request, action: str, task: AutonomousTask, detail: str) -> None:
    record(
        username=user.username,
        role=user.role,
        action=action,
        resource=f"自动化任务 {task.task_no}"[:100],
        detail=detail,
        request=request,
    )


@router.post("/tasks/{task_id}/cancel", summary="取消任务")
def cancel_task(
    task_id: int,
    request: Request,
    comment: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    task = _get_task(db, task_id, _tenant(user))
    try:
        engine.cancel(db, task, actor=user.username, reason=comment or "人工取消")
    except engine.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(task)
    _audit(db, user, request, "取消自动化任务", task, comment or "人工取消")
    return engine.serialize_task(task, with_steps=True, with_events=True)


@router.post("/tasks/{task_id}/retry", summary="重试任务")
def retry_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    task = _get_task(db, task_id, _tenant(user))
    try:
        engine.retry(db, task, actor=user.username)
    except engine.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(task)
    _audit(db, user, request, "重试自动化任务", task, "人工重新入队")
    return engine.serialize_task(task, with_steps=True, with_events=True)


@router.post("/tasks/{task_id}/resume", summary="人工确认后继续执行")
def resume_task(
    task_id: int,
    request: Request,
    comment: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    task = _get_task(db, task_id, _tenant(user))
    try:
        engine.renew_waiting(db, task, actor=user.username, reason=comment or "人工确认继续执行")
    except engine.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(task)
    _audit(db, user, request, "确认继续自动化任务", task, comment or "人工确认继续执行")
    return engine.serialize_task(task, with_steps=True, with_events=True)


@router.post("/tasks/{task_id}/takeover", summary="人工接管任务")
def takeover_task(
    task_id: int,
    request: Request,
    comment: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    task = _get_task(db, task_id, _tenant(user))
    try:
        engine.takeover(db, task, actor=user.username, note=comment)
    except engine.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    db.commit()
    db.refresh(task)
    _audit(db, user, request, "人工接管自动化任务", task, comment or "人工接管")
    return engine.serialize_task(task, with_steps=True, with_events=True)


@router.post("/tick", summary="立即执行一次调度（回收超时、投递事件、执行到期任务）")
def tick(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    recovered = engine.recover_stale(db)
    outbox = engine.dispatch(db, settings.AUTONOMOUS_MAX_OUTBOX_PER_TICK)
    outcomes = engine.run_due(db, limit=settings.AUTONOMOUS_MAX_TASKS_PER_TICK)
    record(
        username=user.username,
        role=user.role,
        action="手动触发自动化调度",
        resource="AI 自动工作中心",
        detail="回收 %d 条，投递 %d 条，执行 %d 条" % (recovered, len(outbox), len(outcomes)),
        request=request,
    )
    return {"recovered": recovered, "outbox": outbox, "tasks": outcomes}


@router.get("/outbox", summary="事件投递记录")
def list_outbox(
    status: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    stmt = select(AutonomousOutbox).where(AutonomousOutbox.tenant_id == _tenant(user))
    if status:
        stmt = stmt.where(AutonomousOutbox.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AutonomousOutbox.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": row.id,
                "event_key": row.event_key,
                "topic": row.topic,
                "status": row.status,
                "attempts": row.attempts,
                "next_run_at": row.next_run_at,
                "last_error": row.last_error,
                "created_at": row.created_at,
                "dispatched_at": row.dispatched_at,
                "payload": engine._loads(row.payload_json, {}),
            }
            for row in rows
        ],
    }


@router.get("/metrics", summary="任务指标趋势")
def metrics(
    days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return {"items": engine.metrics_history(db, days, _tenant(user))}


@router.get("/health", summary="调度健康度（队列积压/超时执行者/死信）")
def scheduling_health(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return engine.health(db, _tenant(user))


@router.get("/dead-letters", summary="死信列表（失败任务与投递失败事件）")
def dead_letters(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return engine.dead_letters(db, _tenant(user), page=page, page_size=page_size)


@router.get("/policies", summary="L1-L4 自动化等级与任务策略")
def policies(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return policy.describe()


@router.get("/anomalies", summary="异常处理中心")
def list_anomalies(
    category: str = Query(""),
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return anomaly.list_anomalies(
        db,
        category=category,
        keyword=keyword,
        page=page,
        page_size=page_size,
        tenant_id=_tenant(user),
    )


@router.post("/anomalies/repair", summary="处理异常（重试/恢复/重新校验）")
def repair_anomaly(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    action = str((payload or {}).get("action") or "").strip()
    note = str((payload or {}).get("note") or "")
    task_id = int((payload or {}).get("task_id") or 0)
    intake_id = int((payload or {}).get("intake_id") or 0)
    try:
        if task_id:
            task = _get_task(db, task_id, _tenant(user))
            data = anomaly.repair_task(db, task, action, user.username, note)
            label = "任务 %s" % task.task_no
        elif intake_id:
            from ..models import OrderIntake

            intake = db.get(OrderIntake, intake_id)
            if intake is None:
                raise HTTPException(status_code=404, detail="待确认订单不存在")
            data = anomaly.repair_intake(db, intake, action, user.username, note)
            label = "待确认订单 %s" % intake.intake_no
        else:
            raise HTTPException(status_code=400, detail="需要提供 task_id 或 intake_id")
    except engine.TaskError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    record(
        username=user.username,
        role=user.role,
        action="处理自动化异常",
        resource=label[:100],
        detail="动作 %s，%s" % (action, note),
        request=request,
    )
    return data


@router.post("/anomalies/auto-heal", summary="低风险自动修复（仅重试失败任务）")
def auto_heal(
    request: Request,
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    result = anomaly.auto_heal(db, limit=limit, actor=user.username)
    record(
        username=user.username,
        role=user.role,
        action="触发低风险自动修复",
        resource="异常处理中心",
        detail="重试 %d 条失败任务" % result["count"],
        request=request,
    )
    return result


@router.get("/repairs", summary="修复记录（含前后快照）")
def list_repairs(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return {"items": anomaly.repairs(db, limit)}


@router.post("/plans", summary="生成 AI 执行计划（仅预览，不执行）")
def build_plan(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:view")),
):
    return planner.build_plan(
        db,
        goal=str((payload or {}).get("goal") or ""),
        context=(payload or {}).get("context") or {},
        actor=user.username,
    )


@router.post("/plans/tasks", summary="把 AI 计划固化为待确认任务")
def create_plan_task(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    plan = planner.build_plan(
        db,
        goal=str((payload or {}).get("goal") or ""),
        context=(payload or {}).get("context") or {},
        actor=user.username,
    )
    if not plan.get("steps"):
        raise HTTPException(status_code=400, detail="计划为空（模型不可用或目标不明确），未创建任务")
    task = planner.create_plan_task(db, plan, user.username)
    db.commit()
    db.refresh(task)
    record(
        username=user.username,
        role=user.role,
        action="创建 AI 执行计划",
        resource=f"自动化任务 {task.task_no}",
        detail="步骤 %d 条" % len(plan["steps"]),
        request=request,
    )
    return engine.serialize_task(task, with_steps=True, with_events=True)


@router.post("/plans/{task_id}/approve", summary="批准 AI 计划并开始执行")
def approve_plan(
    task_id: int,
    request: Request,
    comment: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("autonomous:manage")),
):
    task = _get_task(db, task_id, _tenant(user))
    if task.task_type != "autonomous.plan":
        raise HTTPException(status_code=400, detail="该任务不是 AI 计划任务")
    planner.approve_plan(db, task, user.username)
    db.commit()
    db.refresh(task)
    record(
        username=user.username,
        role=user.role,
        action="批准 AI 执行计划",
        resource=f"自动化任务 {task.task_no}",
        detail=comment or "批准执行",
        request=request,
    )
    return engine.serialize_task(task, with_steps=True, with_events=True)
