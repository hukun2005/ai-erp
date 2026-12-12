"""持久化任务执行引擎。

只做一件事：把「自动化任务」变成可恢复、可审计、幂等的数据库记录。

设计要点：
- 状态机 + 租约：领取任务时写租约与心跳，进程崩溃后租约过期会被回收重试；
- 幂等键：同一业务事实只能入队一次，重复调用返回既有任务；
- 步骤留痕：每个步骤的开始/完成/失败都落库，前端据此展示进度；
- 失败分类：可重试错误按退避重试，不可重试错误直接 FAILED，需要人处理则 BLOCKED；
- 事务性 Outbox：业务提交与事件写入同一事务，投递失败可重试，不会「订单已建、工作流丢失」。

业务处理器通过 `register_handler(task_type)` 注册，处理器只做业务编排，
不允许直接改正式单据状态机之外的数据；所有正式业务动作仍走既有 ERP 服务。
"""
from __future__ import annotations
from typing import Callable, Dict, List, Optional, Tuple

import json
import logging
import time
import uuid
from datetime import datetime, timedelta

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...config import settings
from ...models import (
    AutonomousOutbox,
    AutonomousTask,
    AutonomousTaskAttempt,
    AutonomousTaskEvent,
    AutonomousTaskMetric,
    AutonomousTaskStep,
)

logger = logging.getLogger(__name__)

# ---------------- 状态机 ----------------
CREATED = "CREATED"
QUEUED = "QUEUED"
RUNNING = "RUNNING"
WAITING_CONFIRMATION = "WAITING_CONFIRMATION"
WAITING_APPROVAL = "WAITING_APPROVAL"
RETRYING = "RETRYING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
BLOCKED = "BLOCKED"

TERMINAL_STATUSES = (COMPLETED, FAILED, CANCELLED)
WAITING_STATUSES = (WAITING_CONFIRMATION, WAITING_APPROVAL)
RUNNABLE_STATUSES = (QUEUED, RETRYING)

STATUS_LABELS = {
    CREATED: "已创建",
    QUEUED: "排队中",
    RUNNING: "执行中",
    WAITING_CONFIRMATION: "待人工确认",
    WAITING_APPROVAL: "待审批",
    RETRYING: "等待重试",
    COMPLETED: "已完成",
    FAILED: "失败",
    CANCELLED: "已取消",
    BLOCKED: "需人工处理",
}

# 允许的状态迁移：任何状态都可以被取消；重试只允许从失败类状态发起
ALLOWED_TRANSITIONS = {
    CREATED: (QUEUED, WAITING_CONFIRMATION, CANCELLED, BLOCKED),
    QUEUED: (RUNNING, CANCELLED, BLOCKED, COMPLETED),
    RUNNING: (COMPLETED, FAILED, RETRYING, BLOCKED, WAITING_CONFIRMATION, WAITING_APPROVAL, CANCELLED),
    RETRYING: (RUNNING, CANCELLED, FAILED, BLOCKED),
    WAITING_CONFIRMATION: (QUEUED, RUNNING, CANCELLED, BLOCKED),
    WAITING_APPROVAL: (QUEUED, RUNNING, CANCELLED, BLOCKED),
    BLOCKED: (QUEUED, RUNNING, CANCELLED, FAILED),
    FAILED: (QUEUED, RETRYING, CANCELLED),
    CANCELLED: (),
    COMPLETED: (),
}

LEVELS = {
    "L1": "AI 辅助（只给建议）",
    "L2": "AI 自动处理（识别/匹配/校验/建草稿）",
    "L3": "AI 授权执行（低风险自动执行）",
    "L4": "AI 自主运营（授权范围内持续执行）",
}


class TaskError(Exception):
    """任务执行失败；kind 会写入尝试记录，便于按错误类型统计。"""

    kind = "task_error"
    retryable = False


class RetryableError(TaskError):
    """可重试错误：网络抖动、临时锁冲突、下游暂不可用。"""

    kind = "retryable"
    retryable = True


class BlockedError(TaskError):
    """需要人工处理：数据不完整、映射缺失、规则不允许自动执行。"""

    kind = "blocked"
    retryable = False


class WaitingError(TaskError):
    """任务需要暂停等待确认或审批；由业务动作或审批结果重新入队。"""

    kind = "waiting"
    retryable = False

    def __init__(self, status: str, message: str = "") -> None:
        super().__init__(message or STATUS_LABELS.get(status, status))
        self.status = status if status in WAITING_STATUSES else WAITING_CONFIRMATION


# ---------------- 处理器注册表 ----------------
Handler = Callable[[Session, AutonomousTask], Optional[dict]]

HANDLERS: Dict[str, Handler] = {}
TOPIC_HANDLERS: Dict[str, Handler] = {}


def register_handler(task_type: str, handler: Optional[Handler] = None):
    """注册任务处理器；可作为装饰器使用。"""

    def _decorate(func: Handler) -> Handler:
        HANDLERS[task_type] = func
        return func

    return _decorate(handler) if handler is not None else _decorate


def register_topic(topic: str, handler: Optional[Handler] = None):
    """注册 Outbox 主题处理器；处理器必须幂等。"""

    def _decorate(func: Handler) -> Handler:
        TOPIC_HANDLERS[topic] = func
        return func

    return _decorate(handler) if handler is not None else _decorate


# ---------------- 基础工具 ----------------
def _dumps(value) -> str:
    try:
        return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "{}"


def _loads(text: str, default):
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def gen_task_no() -> str:
    return "AT%s%s" % (datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex[:6].upper())


def worker_id(prefix: str = "worker") -> str:
    return "%s:%s" % (prefix, uuid.uuid4().hex[:8])


def retry_delay(attempt: int) -> timedelta:
    base = max(int(settings.AUTONOMOUS_RETRY_BASE_SECONDS), 1)
    return timedelta(seconds=min(base * (2 ** max(attempt - 1, 0)), 1800))


def _event(
    db: Session,
    task: AutonomousTask,
    event: str,
    message: str = "",
    *,
    level: str = "info",
    data=None,
    actor: str = "",
) -> AutonomousTaskEvent:
    row = AutonomousTaskEvent(
        task_id=task.id,
        event=event,
        level=level,
        message=(message or "")[:500],
        data_json=_dumps(data or {}),
        actor=actor or "",
    )
    db.add(row)
    return row


def _attempt(
    db: Session,
    task: AutonomousTask,
    *,
    status: str,
    step_key: str = "",
    error_kind: str = "",
    error_message: str = "",
    duration_ms: int = 0,
    started_at: Optional[datetime] = None,
) -> AutonomousTaskAttempt:
    row = AutonomousTaskAttempt(
        task_id=task.id,
        step_key=step_key or task.current_step or "",
        attempt=task.attempt_count,
        status=status,
        error_kind=error_kind,
        error_message=(error_message or "")[:2000],
        duration_ms=duration_ms,
        started_at=started_at,
        finished_at=datetime.now(),
    )
    db.add(row)
    return row


def allowed(current: str, target: str) -> bool:
    return target in ALLOWED_TRANSITIONS.get(current, ())


def _set_status(db: Session, task: AutonomousTask, status: str, *, actor: str = "", reason: str = "") -> None:
    """变更状态：不做强校验以免阻塞补偿动作，但事件里记录原状态。"""
    previous = task.status
    task.status = status
    if status in TERMINAL_STATUSES:
        task.finished_at = task.finished_at or datetime.now()
        task.lease_owner = ""
        task.lease_expires_at = None
    if status != RUNNING:
        task.lease_owner = ""
        task.lease_expires_at = None
    _event(
        db,
        task,
        "status",
        reason or ("%s → %s" % (STATUS_LABELS.get(previous, previous), STATUS_LABELS.get(status, status))),
        data={"from": previous, "to": status},
        actor=actor,
    )


# ---------------- 任务创建 ----------------
def create_task(
    db: Session,
    *,
    task_type: str,
    title: str = "",
    payload: Optional[dict] = None,
    biz_type: str = "",
    biz_id: int = 0,
    biz_no: str = "",
    idempotency_key: str = "",
    actor: str = "",
    owner: str = "",
    level: str = "L2",
    priority: int = 50,
    requires_confirmation: bool = False,
    max_attempts: int = 0,
    status: str = QUEUED,
    next_run_at: Optional[datetime] = None,
    tenant_id: str = "default",
) -> Tuple[AutonomousTask, bool]:
    """创建任务；命中幂等键时返回既有任务（created=False）。

    注意：幂等键冲突会回滚当前事务后重新查询。因此调用方应先把业务数据 flush
    到同一事务里再调用本函数；本函数只作为「业务提交 + 任务入队」的最后一步。
    """
    tenant = (tenant_id or "default")[:40]
    key = (idempotency_key or "").strip()[:160] or None
    # 幂等键在库里全局唯一：非默认租户加前缀，避免两个租户用同一业务键互相覆盖
    if key and tenant != "default":
        key = ("%s:%s" % (tenant, key))[:160]
    if key:
        existing = db.scalar(select(AutonomousTask).where(AutonomousTask.idempotency_key == key))
        if existing is not None:
            return existing, False

    task = AutonomousTask(
        tenant_id=tenant,
        task_no=gen_task_no(),
        task_type=task_type,
        title=(title or task_type)[:160],
        status=status,
        priority=int(priority),
        automation_level=level if level in LEVELS else "L2",
        requires_confirmation=bool(requires_confirmation),
        biz_type=biz_type or "",
        biz_id=int(biz_id or 0),
        biz_no=(biz_no or "")[:60],
        idempotency_key=key,
        payload_json=_dumps(payload or {}),
        current_step="",
        attempt_count=0,
        max_attempts=max(int(max_attempts or settings.AUTONOMOUS_MAX_ATTEMPTS), 1),
        next_run_at=next_run_at or (datetime.now() if status == QUEUED else None),
        owner=owner or actor or "",
        created_by=actor or "",
    )
    db.add(task)
    try:
        db.flush()
    except IntegrityError:
        # 并发下另一个进程先写入了同一幂等键：回滚后返回已存在任务。
        db.rollback()
        existing = db.scalar(select(AutonomousTask).where(AutonomousTask.idempotency_key == key))
        if existing is not None:
            return existing, False
        raise
    _event(db, task, "created", "任务已创建", actor=actor, data={"task_type": task_type})
    if task.status == WAITING_CONFIRMATION:
        _event(db, task, "waiting", "等待人工确认后才能继续", actor=actor)
    return task, True


def add_step(
    db: Session,
    task: AutonomousTask,
    step_key: str,
    title: str = "",
    *,
    seq: Optional[int] = None,
    input_payload: Optional[dict] = None,
) -> AutonomousTaskStep:
    existing = db.scalar(
        select(AutonomousTaskStep)
        .where(AutonomousTaskStep.task_id == task.id)
        .where(AutonomousTaskStep.step_key == step_key)
    )
    if existing is not None:
        return existing
    if seq is None:
        seq = (
            db.scalar(
                select(func.coalesce(func.max(AutonomousTaskStep.seq), 0)).where(
                    AutonomousTaskStep.task_id == task.id
                )
            )
            or 0
        ) + 1
    row = AutonomousTaskStep(
        task_id=task.id,
        seq=int(seq),
        step_key=step_key,
        title=(title or step_key)[:120],
        input_json=_dumps(input_payload or {}),
    )
    db.add(row)
    db.flush()
    task.step_total = (
        db.scalar(
            select(func.count()).select_from(AutonomousTaskStep).where(AutonomousTaskStep.task_id == task.id)
        )
        or 0
    )
    return row


def start_step(
    db: Session,
    task: AutonomousTask,
    step_key: str,
    *,
    title: str = "",
    input_payload: Optional[dict] = None,
) -> AutonomousTaskStep:
    step = add_step(db, task, step_key, title, input_payload=input_payload)
    step.status = "RUNNING"
    step.attempt = int(step.attempt) + 1
    step.started_at = datetime.now()
    step.finished_at = None
    step.error = ""
    if input_payload is not None:
        step.input_json = _dumps(input_payload)
    task.current_step = step_key
    done = db.scalar(
        select(func.count())
        .select_from(AutonomousTaskStep)
        .where(AutonomousTaskStep.task_id == task.id)
        .where(AutonomousTaskStep.status.in_(("COMPLETED", "SKIPPED")))
    ) or 0
    total = max(int(task.step_total or 0), 1)
    task.progress = min(int(done * 100 / total), 99)
    db.flush()
    return step


def finish_step(
    db: Session,
    task: AutonomousTask,
    step_key: str,
    output_payload: Optional[dict] = None,
    *,
    status: str = "COMPLETED",
) -> None:
    step = db.scalar(
        select(AutonomousTaskStep)
        .where(AutonomousTaskStep.task_id == task.id)
        .where(AutonomousTaskStep.step_key == step_key)
    )
    if step is None:
        return
    step.status = status
    step.finished_at = datetime.now()
    if output_payload is not None:
        step.output_json = _dumps(output_payload)
    done = db.scalar(
        select(func.count())
        .select_from(AutonomousTaskStep)
        .where(AutonomousTaskStep.task_id == task.id)
        .where(AutonomousTaskStep.status.in_(("COMPLETED", "SKIPPED")))
    ) or 0
    total = max(int(task.step_total or 0), 1)
    task.progress = min(int(done * 100 / total), 100)
    db.flush()


def fail_step(db: Session, task: AutonomousTask, step_key: str, message: str) -> None:
    step = db.scalar(
        select(AutonomousTaskStep)
        .where(AutonomousTaskStep.task_id == task.id)
        .where(AutonomousTaskStep.step_key == step_key)
    )
    if step is None:
        return
    step.status = "FAILED"
    step.error = (message or "")[:2000]
    step.finished_at = datetime.now()
    db.flush()


# ---------------- 领取与执行 ----------------
def claim(
    db: Session,
    worker: str,
    limit: int = 5,
    *,
    now: Optional[datetime] = None,
) -> List[AutonomousTask]:
    """领取到期任务：原子地把状态改成 RUNNING 并写租约，避免多进程重复领取。"""
    now = now or datetime.now()
    lease = timedelta(seconds=max(int(settings.AUTONOMOUS_LEASE_SECONDS), 30))
    candidates = db.scalars(
        select(AutonomousTask)
        .where(AutonomousTask.status.in_(RUNNABLE_STATUSES))
        .where(or_(AutonomousTask.next_run_at == None, AutonomousTask.next_run_at <= now))  # noqa: E712
        .where(
            or_(
                AutonomousTask.lease_expires_at == None,  # noqa: E712
                AutonomousTask.lease_expires_at <= now,
            )
        )
        .order_by(AutonomousTask.priority.desc(), AutonomousTask.id)
        .limit(max(int(limit), 1) * 3)
    ).all()

    claimed: List[AutonomousTask] = []
    for row in candidates:
        if len(claimed) >= limit:
            break
        result = db.execute(
            update(AutonomousTask)
            .where(AutonomousTask.id == row.id)
            .where(AutonomousTask.status.in_(RUNNABLE_STATUSES))
            .where(
                or_(
                    AutonomousTask.lease_expires_at == None,  # noqa: E712
                    AutonomousTask.lease_expires_at <= now,
                )
            )
            .values(
                status=RUNNING,
                lease_owner=worker,
                lease_expires_at=now + lease,
                heartbeat_at=now,
                attempt_count=AutonomousTask.attempt_count + 1,
                next_run_at=None,
                started_at=case(
                    (AutonomousTask.started_at.is_(None), now), else_=AutonomousTask.started_at
                ),
            )
        )
        if not result.rowcount:
            continue
        db.refresh(row)
        _event(db, row, "claimed", "任务被领取执行", actor=worker)
        claimed.append(row)
    if claimed:
        db.commit()
    return claimed


def heartbeat(db: Session, task: AutonomousTask, worker: str) -> bool:
    """续租：长任务执行过程中定期调用，避免被别的 worker 判定超时。"""
    if task.status != RUNNING or task.lease_owner != worker:
        return False
    now = datetime.now()
    task.heartbeat_at = now
    task.lease_expires_at = now + timedelta(seconds=max(int(settings.AUTONOMOUS_LEASE_SECONDS), 30))
    db.flush()
    return True


def check_cancelled(task: AutonomousTask) -> None:
    """处理器在每次有副作用的操作前调用，及时响应取消。"""
    if task.cancel_requested:
        raise TaskError("任务已被取消")


def wait_for(db: Session, task: AutonomousTask, status: str, message: str = "", *, actor: str = "") -> None:
    """暂停任务等待确认/审批；确认或审批通过后由业务动作重新入队。"""
    status = status if status in WAITING_STATUSES else WAITING_CONFIRMATION
    _set_status(db, task, status, actor=actor, reason=message)
    task.next_run_at = None
    db.flush()


def block(db: Session, task: AutonomousTask, message: str, *, actor: str = "") -> None:
    _set_status(db, task, BLOCKED, actor=actor, reason=message)
    task.error_kind = "blocked"
    task.error_message = (message or "")[:2000]
    task.next_run_at = None
    _event(db, task, "blocked", message, level="warn", actor=actor)


def complete(
    db: Session,
    task: AutonomousTask,
    result: Optional[dict] = None,
    *,
    actor: str = "",
) -> None:
    if task.status == COMPLETED:
        return
    task.result_json = _dumps(result or {})
    task.progress = 100
    task.error_kind = ""
    task.error_message = ""
    _set_status(db, task, COMPLETED, actor=actor, reason="任务执行完成")
    _event(db, task, "completed", "任务执行完成", actor=actor, data=result or {})
    db.flush()


def fail(
    db: Session,
    task: AutonomousTask,
    kind: str,
    message: str,
    *,
    retryable: bool = True,
    actor: str = "",
) -> None:
    """记录一次失败：可重试且还有次数就进入 RETRYING，否则 FAILED。"""
    _attempt(db, task, status="failed", error_kind=kind, error_message=message)
    task.error_kind = (kind or "")[:40]
    task.error_message = (message or "")[:2000]
    if retryable and int(task.attempt_count) < int(task.max_attempts or 1):
        _set_status(db, task, RETRYING, actor=actor, reason=message)
        task.next_run_at = datetime.now() + retry_delay(task.attempt_count)
        _event(
            db,
            task,
            "retry_scheduled",
            "第 %d 次失败，%s 后重试" % (task.attempt_count, task.next_run_at.strftime("%H:%M:%S")),
            level="warn",
            actor=actor,
        )
    else:
        _set_status(db, task, FAILED, actor=actor, reason=message)
        task.next_run_at = None
        _event(db, task, "failed", message, level="error", actor=actor)
    db.flush()


def cancel(db: Session, task: AutonomousTask, actor: str = "", reason: str = "") -> None:
    if task.status in TERMINAL_STATUSES:
        raise TaskError("任务已结束，不能取消")
    task.cancel_requested = True
    _set_status(db, task, CANCELLED, actor=actor, reason=reason or "人工取消")
    _event(db, task, "cancelled", reason or "任务已被取消", level="warn", actor=actor)
    db.flush()


def retry(db: Session, task: AutonomousTask, actor: str = "") -> None:
    """人工重试：把失败/阻塞/取消的任务重新放回队列。"""
    if task.status in (RUNNING, COMPLETED):
        raise TaskError("执行中或已完成的任务不能重试")
    task.cancel_requested = False
    task.attempt_count = 0
    task.error_kind = ""
    task.error_message = ""
    task.finished_at = None
    task.next_run_at = datetime.now()
    _set_status(db, task, QUEUED, actor=actor, reason="人工重新入队")
    _event(db, task, "requeued", "任务已重新入队", actor=actor)
    db.flush()


def takeover(db: Session, task: AutonomousTask, actor: str, note: str = "") -> None:
    """人工接管：停止自动执行并转人工，保留全部上下文与历史。"""
    if task.status in TERMINAL_STATUSES:
        raise TaskError("任务已结束，无需接管")
    task.cancel_requested = False
    task.owner = actor or task.owner
    _set_status(db, task, BLOCKED, actor=actor, reason=note or "人工接管，暂停自动执行")
    task.next_run_at = None
    _event(db, task, "takeover", note or "人工接管", level="warn", actor=actor)
    db.flush()


def renew_waiting(db: Session, task: AutonomousTask, actor: str = "", reason: str = "") -> None:
    """确认/审批完成后继续执行。"""
    if task.status not in WAITING_STATUSES and task.status != BLOCKED:
        return
    task.cancel_requested = False
    task.next_run_at = datetime.now()
    _set_status(db, task, QUEUED, actor=actor, reason=reason or "确认完成，继续执行")
    db.flush()


def recover_stale(
    db: Session,
    now: Optional[datetime] = None,
    *,
    timeout_seconds: int = 0,
) -> int:
    """回收异常任务：租约过期（进程崩溃）与执行超时（任务卡死）两种。

    - 租约过期：执行者心跳中断，任务重新排队或按次数判定失败；
    - 执行超时：即使执行者仍在续租，任务从开始执行起超过 `timeout_seconds`
      也不再无限占用，按失败处理并写事件，避免「看起来在跑、实际永远不结束」。

    返回被回收的任务数。
    """
    now = now or datetime.now()
    recovered = 0
    handled: set = set()
    rows = db.scalars(
        select(AutonomousTask)
        .where(AutonomousTask.status == RUNNING)
        .where(AutonomousTask.lease_expires_at != None)  # noqa: E711
        .where(AutonomousTask.lease_expires_at < now)
    ).all()
    for task in rows:
        _event(db, task, "lease_expired", "执行者心跳超时，任务被回收", level="warn")
        if int(task.attempt_count) >= int(task.max_attempts or 1):
            fail(db, task, "lease_expired", "执行超时且已用完重试次数", retryable=False)
        else:
            _set_status(db, task, RETRYING, reason="执行者失联，重新排队")
            task.next_run_at = now + retry_delay(task.attempt_count)
        handled.add(task.id)
        recovered += 1

    timeout = int(timeout_seconds or settings.AUTONOMOUS_TASK_TIMEOUT_SECONDS)
    timed_out = 0
    if timeout > 0:
        deadline = now - timedelta(seconds=timeout)
        stmt = (
            select(AutonomousTask)
            .where(AutonomousTask.status == RUNNING)
            .where(AutonomousTask.started_at != None)  # noqa: E711
            .where(AutonomousTask.started_at < deadline)
        )
        if handled:
            stmt = stmt.where(AutonomousTask.id.notin_(handled))
        stuck = db.scalars(stmt).all()
        for task in stuck:
            _event(
                db,
                task,
                "task_timeout",
                "任务执行超过 %d 秒，判定超时" % timeout,
                level="error",
            )
            if int(task.attempt_count) < int(task.max_attempts or 1):
                _set_status(db, task, RETRYING, reason="执行超时，重新排队")
                task.next_run_at = now + retry_delay(task.attempt_count)
            else:
                fail(
                    db,
                    task,
                    "task_timeout",
                    "任务执行超过 %d 秒且已用完重试次数" % timeout,
                    retryable=False,
                )
            timed_out += 1
        recovered += timed_out

    if recovered:
        db.commit()
    return recovered


def _execute_task(db: Session, task: AutonomousTask, worker: str) -> dict:
    """执行一个已领取的任务，并把结果写回状态机。异常按可重试处理。"""
    started = time.perf_counter()
    handler = HANDLERS.get(task.task_type)
    if handler is None:
        block(db, task, "没有注册该任务类型的处理器：%s" % task.task_type)
        db.commit()
        return {"task_no": task.task_no, "status": task.status, "reason": "no_handler"}
    try:
        result = handler(db, task)
        if task.status == RUNNING:
            complete(db, task, result if isinstance(result, dict) else {"result": result})
    except WaitingError as exc:
        wait_for(db, task, exc.status, str(exc), actor=worker)
    except BlockedError as exc:
        block(db, task, str(exc), actor=worker)
    except (RetryableError, TaskError) as exc:
        fail(
            db,
            task,
            getattr(exc, "kind", "task_error"),
            str(exc),
            retryable=bool(getattr(exc, "retryable", False)),
            actor=worker,
        )
    except Exception as exc:  # noqa: BLE001 未预期异常不能让任务静默丢失
        logger.exception("自动化任务执行异常：%s", task.task_no)
        fail(db, task, "unexpected", "%s: %s" % (type(exc).__name__, exc), retryable=True, actor=worker)
    duration = int((time.perf_counter() - started) * 1000)
    _attempt(
        db,
        task,
        status="completed" if task.status == COMPLETED else task.status.lower(),
        duration_ms=duration,
        started_at=datetime.now(),
    )
    db.commit()
    return {
        "task_no": task.task_no,
        "status": task.status,
        "duration_ms": duration,
        "error": task.error_message,
    }


def run_task(db: Session, task: AutonomousTask, worker: str = "inline") -> dict:
    """立即执行指定任务（上传后即时处理用）；失败仍按状态机记录并可稍后重试。"""
    now = datetime.now()
    lease = timedelta(seconds=max(int(settings.AUTONOMOUS_LEASE_SECONDS), 30))
    result = db.execute(
        update(AutonomousTask)
        .where(AutonomousTask.id == task.id)
        .where(AutonomousTask.status.in_(RUNNABLE_STATUSES + (CREATED,)))
        .values(
            status=RUNNING,
            lease_owner=worker,
            lease_expires_at=now + lease,
            heartbeat_at=now,
            attempt_count=AutonomousTask.attempt_count + 1,
            next_run_at=None,
            started_at=case((AutonomousTask.started_at.is_(None), now), else_=AutonomousTask.started_at),
        )
    )
    if not result.rowcount:
        raise TaskError("任务当前状态不可执行：%s" % STATUS_LABELS.get(task.status, task.status))
    db.refresh(task)
    _event(db, task, "claimed", "任务被即时执行", actor=worker)
    db.commit()
    return _execute_task(db, task, worker)


def run_due(
    db: Session,
    *,
    worker: str = "",
    limit: int = 5,
) -> List[dict]:
    """领取并执行一批到期任务；返回每个任务的执行结论，便于日志与测试。"""
    worker = worker or worker_id("scheduler")
    claimed = claim(db, worker, limit)
    return [_execute_task(db, task, worker) for task in claimed]


# ---------------- Outbox ----------------
def emit(
    db: Session,
    topic: str,
    payload: Optional[dict] = None,
    *,
    event_key: str = "",
    tenant_id: str = "default",
) -> Tuple[AutonomousOutbox, bool]:
    """在同一事务里登记一个待投递事件；相同 event_key 只登记一次。"""
    key = (event_key or "").strip()[:160] or ("evt-%s" % uuid.uuid4().hex)
    existing = db.scalar(select(AutonomousOutbox).where(AutonomousOutbox.event_key == key))
    if existing is not None:
        return existing, False
    row = AutonomousOutbox(
        tenant_id=(tenant_id or "default")[:40],
        event_key=key,
        topic=(topic or "")[:60],
        payload_json=_dumps(payload or {}),
        status="pending",
        next_run_at=datetime.now(),
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(AutonomousOutbox).where(AutonomousOutbox.event_key == key))
        if existing is not None:
            return existing, False
        raise
    return row, True


def dispatch(db: Session, limit: int = 20, *, now: Optional[datetime] = None) -> List[dict]:
    """投递到期事件；处理器必须幂等，失败按退避重试，超过 5 次标记 failed。"""
    now = now or datetime.now()
    rows = db.scalars(
        select(AutonomousOutbox)
        .where(AutonomousOutbox.status == "pending")
        .where(or_(AutonomousOutbox.next_run_at == None, AutonomousOutbox.next_run_at <= now))  # noqa: E712
        .order_by(AutonomousOutbox.id)
        .limit(max(int(limit), 1))
    ).all()
    outcomes: List[dict] = []
    for row in rows:
        handler = TOPIC_HANDLERS.get(row.topic)
        if handler is None:
            row.attempts = int(row.attempts) + 1
            row.last_error = "没有注册该主题的处理器：%s" % row.topic
            row.next_run_at = now + retry_delay(row.attempts)
            if row.attempts >= 5:
                row.status = "failed"
            outcomes.append({"event_key": row.event_key, "status": row.status, "error": row.last_error})
            continue
        try:
            handler(db, row)
            row.status = "dispatched"
            row.dispatched_at = datetime.now()
            row.last_error = ""
            outcomes.append({"event_key": row.event_key, "status": "dispatched"})
        except Exception as exc:  # noqa: BLE001 单个事件失败不影响其他事件
            logger.exception("Outbox 投递失败：%s", row.event_key)
            row.attempts = int(row.attempts) + 1
            row.last_error = ("%s: %s" % (type(exc).__name__, exc))[:300]
            row.next_run_at = now + retry_delay(row.attempts)
            if row.attempts >= 5:
                row.status = "failed"
            outcomes.append({"event_key": row.event_key, "status": row.status, "error": row.last_error})
    if rows:
        db.commit()
    return outcomes


# ---------------- 统计 ----------------
def _scoped(stmt, tenant_id: str, column):
    """按租户过滤查询；tenant_id 为空表示不做限制（后台调度/内部统计）。"""
    return stmt.where(column == tenant_id) if tenant_id else stmt


def summary(db: Session, tenant_id: str = "") -> dict:
    """工作总览指标；全部按数据库真实记录计算，不做估算。"""
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    counts: Dict[str, int] = {}
    for status in (QUEUED, RUNNING, RETRYING, WAITING_CONFIRMATION, WAITING_APPROVAL, COMPLETED, FAILED, CANCELLED, BLOCKED):
        stmt = select(func.count()).select_from(AutonomousTask).where(AutonomousTask.status == status)
        counts[status] = db.scalar(_scoped(stmt, tenant_id, AutonomousTask.tenant_id)) or 0
    created_today = (
        db.scalar(
            _scoped(
                select(func.count())
                .select_from(AutonomousTask)
                .where(AutonomousTask.created_at >= today),
                tenant_id,
                AutonomousTask.tenant_id,
            )
        )
        or 0
    )
    completed_today = (
        db.scalar(
            _scoped(
                select(func.count())
                .select_from(AutonomousTask)
                .where(AutonomousTask.status == COMPLETED)
                .where(AutonomousTask.finished_at >= today),
                tenant_id,
                AutonomousTask.tenant_id,
            )
        )
        or 0
    )
    failed_today = (
        db.scalar(
            _scoped(
                select(func.count())
                .select_from(AutonomousTask)
                .where(AutonomousTask.status == FAILED)
                .where(AutonomousTask.finished_at >= today),
                tenant_id,
                AutonomousTask.tenant_id,
            )
        )
        or 0
    )
    manual_today = (
        db.scalar(
            _scoped(
                select(func.count())
                .select_from(AutonomousTask)
                .where(AutonomousTask.status == BLOCKED)
                .where(AutonomousTask.updated_at >= today),
                tenant_id,
                AutonomousTask.tenant_id,
            )
        )
        or 0
    )
    finished_today = completed_today + failed_today
    auto_rate = round(completed_today * 100.0 / finished_today, 1) if finished_today else 0.0
    fail_rate = round(failed_today * 100.0 / finished_today, 1) if finished_today else 0.0
    saved_minutes = completed_today * max(int(settings.AUTONOMOUS_SAVED_MINUTES_PER_TASK), 0)
    pending_outbox = (
        db.scalar(
            _scoped(
                select(func.count()).select_from(AutonomousOutbox).where(AutonomousOutbox.status == "pending"),
                tenant_id,
                AutonomousOutbox.tenant_id,
            )
        )
        or 0
    )
    return {
        "counts": counts,
        "active": counts[QUEUED] + counts[RUNNING] + counts[RETRYING],
        "waiting_confirmation": counts[WAITING_CONFIRMATION],
        "waiting_approval": counts[WAITING_APPROVAL],
        "anomalies": counts[FAILED] + counts[BLOCKED],
        "created_today": created_today,
        "completed_today": completed_today,
        "failed_today": failed_today,
        "manual_today": manual_today,
        "auto_rate": auto_rate,
        "fail_rate": fail_rate,
        "saved_minutes": saved_minutes,
        "pending_outbox": pending_outbox,
        "status_labels": STATUS_LABELS,
        "levels": LEVELS,
    }


def snapshot_metrics(
    db: Session, day: Optional[str] = None, tenant_id: str = "default"
) -> AutonomousTaskMetric:
    """把当天的任务指标固化一行，供趋势图与「节省工时」累计。"""
    day = day or datetime.now().strftime("%Y-%m-%d")
    tenant_id = (tenant_id or "default")[:40]
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start + timedelta(days=1)
    created = db.scalar(
        select(func.count())
        .select_from(AutonomousTask)
        .where(AutonomousTask.tenant_id == tenant_id)
        .where(AutonomousTask.created_at >= start)
        .where(AutonomousTask.created_at < end)
    ) or 0
    completed = db.scalar(
        select(func.count())
        .select_from(AutonomousTask)
        .where(AutonomousTask.tenant_id == tenant_id)
        .where(AutonomousTask.status == COMPLETED)
        .where(AutonomousTask.finished_at >= start)
        .where(AutonomousTask.finished_at < end)
    ) or 0
    failed = db.scalar(
        select(func.count())
        .select_from(AutonomousTask)
        .where(AutonomousTask.tenant_id == tenant_id)
        .where(AutonomousTask.status == FAILED)
        .where(AutonomousTask.finished_at >= start)
        .where(AutonomousTask.finished_at < end)
    ) or 0
    manual = db.scalar(
        select(func.count())
        .select_from(AutonomousTask)
        .where(AutonomousTask.tenant_id == tenant_id)
        .where(AutonomousTask.status == BLOCKED)
        .where(AutonomousTask.updated_at >= start)
        .where(AutonomousTask.updated_at < end)
    ) or 0
    saved = completed * max(int(settings.AUTONOMOUS_SAVED_MINUTES_PER_TASK), 0)
    row = db.scalar(
        select(AutonomousTaskMetric)
        .where(AutonomousTaskMetric.stat_date == day)
        .where(AutonomousTaskMetric.tenant_id == tenant_id)
    )
    if row is None:
        row = AutonomousTaskMetric(tenant_id=tenant_id, stat_date=day)
        db.add(row)
    row.created_count = created
    row.completed_count = completed
    row.failed_count = failed
    row.manual_count = manual
    row.saved_minutes = saved
    db.flush()
    return row


def metrics_history(db: Session, days: int = 14, tenant_id: str = "") -> List[dict]:
    stmt = select(AutonomousTaskMetric)
    stmt = _scoped(stmt, tenant_id, AutonomousTaskMetric.tenant_id)
    rows = db.scalars(
        stmt.order_by(AutonomousTaskMetric.stat_date.desc()).limit(max(int(days), 1))
    ).all()
    return [
        {
            "stat_date": row.stat_date,
            "created_count": row.created_count,
            "completed_count": row.completed_count,
            "failed_count": row.failed_count,
            "manual_count": row.manual_count,
            "saved_minutes": row.saved_minutes,
        }
        for row in reversed(rows)
    ]


def dead_letters(
    db: Session,
    tenant_id: str = "",
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """死信列表：失败/需人工处理的任务，以及投递彻底失败的 Outbox 事件。

    这些记录不会自动消失，必须能在界面上看到并人工重试或接管；
    接口只读，重试仍走既有的 `/tasks/{id}/retry`。
    """
    base = select(AutonomousTask).where(AutonomousTask.status.in_((FAILED, BLOCKED)))
    base = _scoped(base, tenant_id, AutonomousTask.tenant_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.scalars(
        base.order_by(AutonomousTask.updated_at.desc())
        .offset((max(int(page), 1) - 1) * max(int(page_size), 1))
        .limit(max(int(page_size), 1))
    ).all()
    items = []
    for row in rows:
        attempts = (
            db.scalar(
                select(func.count())
                .select_from(AutonomousTaskAttempt)
                .where(AutonomousTaskAttempt.task_id == row.id)
            )
            or 0
        )
        item = serialize_task(row)
        item["attempt_total"] = attempts
        item["dead_letter_kind"] = "task"
        items.append(item)

    outbox_stmt = select(AutonomousOutbox).where(AutonomousOutbox.status == "failed")
    outbox_stmt = _scoped(outbox_stmt, tenant_id, AutonomousOutbox.tenant_id)
    outbox_total = db.scalar(select(func.count()).select_from(outbox_stmt.subquery())) or 0
    outbox_rows = db.scalars(outbox_stmt.order_by(AutonomousOutbox.id.desc()).limit(20)).all()
    outbox_items = [
        {
            "id": row.id,
            "dead_letter_kind": "outbox",
            "event_key": row.event_key,
            "topic": row.topic,
            "status": row.status,
            "attempts": row.attempts,
            "last_error": row.last_error,
            "next_run_at": row.next_run_at,
            "created_at": row.created_at,
            "payload": _loads(row.payload_json, {}),
        }
        for row in outbox_rows
    ]
    return {
        "total": int(total) + int(outbox_total),
        "task_total": total,
        "outbox_total": outbox_total,
        "items": items,
        "outbox_items": outbox_items,
    }


def health(db: Session, tenant_id: str = "") -> dict:
    """调度健康度：队列积压、超时执行者、死信与 Outbox 积压。

    指标全部来自数据库真实记录；`healthy` 只代表「没有卡死或死信」，
    不代表业务数据正确。
    """
    now = datetime.now()
    counts = summary(db, tenant_id)["counts"]
    queue_stmt = select(func.min(AutonomousTask.created_at)).where(
        AutonomousTask.status.in_(RUNNABLE_STATUSES)
    )
    queue_stmt = _scoped(queue_stmt, tenant_id, AutonomousTask.tenant_id)
    oldest_queued = db.scalar(queue_stmt)
    oldest_queued_seconds = int((now - oldest_queued).total_seconds()) if oldest_queued else 0

    stale_stmt = (
        select(func.count())
        .select_from(AutonomousTask)
        .where(AutonomousTask.status == RUNNING)
        .where(AutonomousTask.lease_expires_at != None)  # noqa: E711
        .where(AutonomousTask.lease_expires_at < now)
    )
    stale_running = db.scalar(_scoped(stale_stmt, tenant_id, AutonomousTask.tenant_id)) or 0

    worker_stmt = (
        select(AutonomousTask.lease_owner)
        .where(AutonomousTask.status == RUNNING)
        .where(AutonomousTask.lease_owner != "")
        .where(AutonomousTask.lease_expires_at > now)
        .distinct()
    )
    worker_stmt = _scoped(worker_stmt, tenant_id, AutonomousTask.tenant_id)
    workers = [item for item in db.scalars(worker_stmt).all() if item]

    outbox_failed_stmt = select(func.count()).select_from(AutonomousOutbox).where(
        AutonomousOutbox.status == "failed"
    )
    outbox_failed = db.scalar(_scoped(outbox_failed_stmt, tenant_id, AutonomousOutbox.tenant_id)) or 0
    outbox_pending_stmt = select(func.count()).select_from(AutonomousOutbox).where(
        AutonomousOutbox.status == "pending"
    )
    outbox_pending = db.scalar(_scoped(outbox_pending_stmt, tenant_id, AutonomousOutbox.tenant_id)) or 0

    dead_letter_tasks = counts[FAILED] + counts[BLOCKED]
    return {
        "generated_at": now,
        "tenant_id": tenant_id or "*",
        "queue": {
            "queued": counts[QUEUED],
            "retrying": counts[RETRYING],
            "running": counts[RUNNING],
            "waiting": counts[WAITING_CONFIRMATION] + counts[WAITING_APPROVAL],
            "oldest_queued_seconds": oldest_queued_seconds,
        },
        "workers": {"active": workers, "count": len(workers), "stale_running": int(stale_running)},
        "dead_letters": {"tasks": dead_letter_tasks, "outbox": int(outbox_failed)},
        "outbox": {"pending": int(outbox_pending), "failed": int(outbox_failed)},
        "healthy": bool(stale_running == 0 and outbox_failed == 0),
        "timeout_seconds": int(settings.AUTONOMOUS_TASK_TIMEOUT_SECONDS),
    }


# ---------------- 序列化 ----------------
def serialize_step(step: AutonomousTaskStep) -> dict:
    return {
        "id": step.id,
        "seq": step.seq,
        "step_key": step.step_key,
        "title": step.title,
        "status": step.status,
        "attempt": step.attempt,
        "input": _loads(step.input_json, {}),
        "output": _loads(step.output_json, {}),
        "error": step.error,
        "started_at": step.started_at,
        "finished_at": step.finished_at,
    }


def serialize_event(event: AutonomousTaskEvent) -> dict:
    return {
        "id": event.id,
        "event": event.event,
        "level": event.level,
        "message": event.message,
        "data": _loads(event.data_json, {}),
        "actor": event.actor,
        "created_at": event.created_at,
    }


def serialize_task(task: AutonomousTask, *, with_steps: bool = False, with_events: bool = False) -> dict:
    data = {
        "id": task.id,
        "task_no": task.task_no,
        "task_type": task.task_type,
        "title": task.title,
        "status": task.status,
        "status_label": STATUS_LABELS.get(task.status, task.status),
        "priority": task.priority,
        "automation_level": task.automation_level,
        "level_label": LEVELS.get(task.automation_level, task.automation_level),
        "requires_confirmation": task.requires_confirmation,
        "biz_type": task.biz_type,
        "biz_id": task.biz_id,
        "biz_no": task.biz_no,
        "payload": _loads(task.payload_json, {}),
        "result": _loads(task.result_json, {}),
        "current_step": task.current_step,
        "step_total": task.step_total,
        "progress": task.progress,
        "attempt_count": task.attempt_count,
        "max_attempts": task.max_attempts,
        "next_run_at": task.next_run_at,
        "lease_owner": task.lease_owner,
        "heartbeat_at": task.heartbeat_at,
        "cancel_requested": task.cancel_requested,
        "error_kind": task.error_kind,
        "error_message": task.error_message,
        "owner": task.owner,
        "created_by": task.created_by,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
    }
    if with_steps:
        data["steps"] = [serialize_step(step) for step in task.steps]
    if with_events:
        data["events"] = [serialize_event(event) for event in task.events]
    return data


def attempt_rows(db: Session, task_id: int, limit: int = 50) -> List[dict]:
    rows = db.scalars(
        select(AutonomousTaskAttempt)
        .where(AutonomousTaskAttempt.task_id == task_id)
        .order_by(AutonomousTaskAttempt.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "step_key": row.step_key,
            "attempt": row.attempt,
            "status": row.status,
            "error_kind": row.error_kind,
            "error_message": row.error_message,
            "duration_ms": row.duration_ms,
            "started_at": row.started_at,
            "finished_at": row.finished_at,
        }
        for row in rows
    ]
