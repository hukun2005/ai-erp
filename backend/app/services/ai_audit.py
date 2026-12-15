"""AI 操作分级、审计与幂等控制。

安全边界：
- L1 只读分析自动执行；
- L2 只允许生成业务草稿，正式提交仍走原有审批；
- L3 高风险操作（付款、转账、改凭证、删数据、改权限）必须人工审批，
  服务层直接拒绝执行，不存在「模型说可以就执行」的路径。

每次调用都写 ai_action_logs：用户、角色、模型、工具、参数、数据范围、
操作前后数据、审批状态与结果。idempotency_key 相同且已成功时直接返回
duplicated，避免 AI 重复建单。
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AiActionLog, User
from ..scoping import data_scope

L1_ACTIONS = {
    "query",
    "analyze",
    "report",
    "forecast",
    "detect_anomaly",
    "notify_internal",
    "create_reminder",
}
L2_ACTIONS = {
    "draft_purchase_order",
    "draft_sales_order",
    "payment_suggestion",
    "collection_task",
    "transfer_draft",
    "production_plan_draft",
    "customer_follow_up",
}
L3_ACTIONS = {
    "execute_payment",
    "bank_transfer",
    "update_voucher",
    "delete_business_data",
    "modify_closed_period",
    "submit_major_purchase",
    "change_product_cost",
    "change_supplier_account",
    "change_user_permission",
}
ACTION_LABELS = {
    "L1": "自动执行（只读）",
    "L2": "生成草稿（不提交）",
    "L3": "高风险（必须人工审批）",
}


def classify(action_type: str) -> str:
    """未知动作按 L3 处理：宁可多一道审批，也不放开未知能力。"""
    if action_type in L1_ACTIONS:
        return "L1"
    if action_type in L2_ACTIONS:
        return "L2"
    return "L3"


def _find_success(db: Session, key: str) -> AiActionLog | None:
    if not key:
        return None
    return db.scalar(
        select(AiActionLog)
        .where(
            AiActionLog.idempotency_key == key,
            AiActionLog.status.in_(("success", "pending_approval")),
            AiActionLog.created_at >= datetime.now() - timedelta(days=1),
        )
        .order_by(AiActionLog.id.desc())
    )


def log_action(
    db: Session,
    user: User,
    action_type: str,
    *,
    tool_name: str = "",
    model: str = "",
    params: dict | None = None,
    before_data: dict | None = None,
    after_data: dict | None = None,
    idempotency_key: str = "",
    result: str = "",
) -> dict:
    """记录一次 AI 操作并返回是否允许执行。

    L1/L2 直接 success；L3 一律 pending_approval，调用方不得继续执行业务写入。
    """
    level = classify(action_type)
    if idempotency_key:
        existing = _find_success(db, idempotency_key)
        if existing is not None:
            db.add(
                AiActionLog(
                    username=user.username,
                    role=user.role,
                    model=model,
                    action_level=level,
                    action_type=action_type,
                    tool_name=tool_name,
                    idempotency_key=idempotency_key,
                    data_scope=data_scope(user.role),
                    params=params or {},
                    status="duplicated",
                    result=f"检测到重复请求，已阻断；原操作 #{existing.id} 状态 {existing.status}",
                )
            )
            db.commit()
            return {
                "allowed": False,
                "duplicated": True,
                "action_level": level,
                "approval_required": False,
                "status": "duplicated",
                "log_id": existing.id,
                "message": "重复请求已阻断，不会重复创建业务单据",
            }

    approval_required = level == "L3"
    log = AiActionLog(
        username=user.username,
        role=user.role,
        model=model,
        action_level=level,
        action_type=action_type,
        tool_name=tool_name,
        idempotency_key=idempotency_key or "",
        data_scope=data_scope(user.role),
        params=params or {},
        before_data=before_data,
        after_data=after_data,
        approval_required=approval_required,
        approval_status="pending" if approval_required else "not_required",
        status="pending_approval" if approval_required else "success",
        result=result
        or ("高风险操作已进入人工审批，AI 不会直接执行" if approval_required else "允许执行"),
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return {
        "allowed": not approval_required,
        "duplicated": False,
        "action_level": level,
        "action_level_label": ACTION_LABELS[level],
        "approval_required": approval_required,
        "status": log.status,
        "log_id": log.id,
        "message": log.result,
    }


def log_denied(db: Session, user: User, tool_name: str, reason: str, *, model: str = "") -> int:
    """记录一次被拒绝的 AI 工具调用。

    越权查询不执行业务逻辑，但必须留痕：谁、什么角色、调用了哪个工具、缺什么。
    返回日志 ID；写日志失败不能影响拒绝本身，所以调用方需自行兜底。
    """
    log = AiActionLog(
        username=user.username,
        role=user.role,
        model=model,
        action_level="L1",
        action_type="query",
        tool_name=tool_name[:50],
        data_scope=data_scope(user.role),
        params={},
        approval_required=False,
        approval_status="not_required",
        status="denied",
        result=reason[:500],
    )
    db.add(log)
    db.commit()
    db.refresh(log)
    return log.id


def decide(
    db: Session, log_id: int, user: User, approve: bool, comment: str = ""
) -> dict:
    """人工审批 L3 操作；只有审批通过后业务侧才允许继续执行。"""
    log = db.get(AiActionLog, log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="AI 操作记录不存在")
    if log.action_level != "L3":
        raise HTTPException(status_code=400, detail="只有 L3 高风险操作需要审批")
    if log.approval_status != "pending":
        raise HTTPException(status_code=400, detail=f"该操作已处理：{log.approval_status}")
    if not user.role or data_scope(user.role) != "all":
        raise HTTPException(status_code=403, detail="只有管理角色可以审批 AI 高风险操作")
    log.approval_status = "approved" if approve else "rejected"
    log.status = "approved" if approve else "rejected"
    log.result = ("审批通过：" if approve else "审批驳回：") + (comment or "人工复核")
    db.commit()
    return {
        "log_id": log.id,
        "approval_status": log.approval_status,
        "status": log.status,
        "allowed": approve,
    }


def list_logs(db: Session, limit: int = 50, level: str | None = None) -> list[dict]:
    stmt = select(AiActionLog).order_by(AiActionLog.id.desc()).limit(max(1, min(limit, 200)))
    if level:
        stmt = stmt.where(AiActionLog.action_level == level)
    return [
        {
            "id": log.id,
            "username": log.username,
            "role": log.role,
            "model": log.model,
            "action_level": log.action_level,
            "action_type": log.action_type,
            "tool_name": log.tool_name,
            "approval_required": log.approval_required,
            "approval_status": log.approval_status,
            "status": log.status,
            "params": log.params,
            "result": log.result,
            "created_at": log.created_at.isoformat(timespec="seconds") if log.created_at else None,
        }
        for log in db.scalars(stmt).all()
    ]
