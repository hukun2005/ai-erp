"""待审批单据列表与审批轨迹查询（支持任意单据类型）。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import User
from ..permissions import user_has_permission
from ..services import approval_flow, approval_sla, approval_snapshot, approvals

router = APIRouter(prefix="/api/approvals", tags=["订单审批"])


def _can_approve(user: User, order_type: str) -> bool:
    """按单据类型取默认审批权限；规则里也可覆盖成自定义权限。"""
    perm = approval_flow.DEFAULT_PERMISSIONS.get(order_type, "")
    return bool(perm) and user_has_permission(user, perm)


@router.get("/pending", summary="待审批单据列表")
def list_pending(
    type: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # 有该单据类型审批权限的人，或作为某笔委托的代理人，都能看到待办
    raw = approvals.pending_orders(db)
    types = {row["order_type"] for row in raw}
    # is_delegatee 只依赖单据类型，按类型预计算一次，避免逐行查询 N+1
    delegatee_types = {t for t in types if approval_flow.is_delegatee(db, t, user.username)}
    items = [
        row for row in raw
        if _can_approve(user, row["order_type"]) or row["order_type"] in delegatee_types
    ]
    if type:
        items = [row for row in items if row["order_type"] == type]
    # 补上「已等待多久 / 是否超时」，前端据此打标签
    approval_sla.overdue_rows(db, items)

    stats = {
        "sales": sum(1 for row in items if row["order_type"] == "sales"),
        "purchase": sum(1 for row in items if row["order_type"] == "purchase"),
        "requisition": sum(1 for row in items if row["order_type"] == "requisition"),
        "overdue": sum(1 for row in items if row.get("overdue")),
    }
    total = len(items)
    start = (page - 1) * page_size
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "stats": stats,
        "items": items[start : start + page_size],
    }


@router.get("/{order_type}/{order_id}/snapshots", summary="审批版本快照历史")
def list_snapshots(
    order_type: str,
    order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if order_type not in approval_snapshot.DOC_MODELS:
        raise HTTPException(status_code=400, detail="单据类型不支持")
    if not _can_approve(user, order_type) and not approval_flow.is_delegatee(
        db, order_type, user.username
    ):
        raise HTTPException(status_code=403, detail="当前角色无此单据的审批权限")
    rows = approval_snapshot.history(db, order_type, order_id)
    return {
        "total": len(rows),
        "items": [
            {
                "id": row.id,
                "version": row.version,
                "status": row.status,
                "amount": row.amount,
                "reason": row.reason,
                "flow": json.loads(row.flow or "{}"),
                "business": json.loads(row.business or "{}"),
                "created_by": row.created_by,
                "created_at": row.created_at,
                "closed_at": row.closed_at,
            }
            for row in rows
        ],
    }


class ChangeImpactRequest(BaseModel):
    changes: dict = Field(default_factory=dict, description="拟修改字段：{字段: 新值}")


@router.post("/{order_type}/{order_id}/change-impact", summary="关键变更是否触发重新审批")
def change_impact(
    order_type: str,
    order_id: int,
    payload: ChangeImpactRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("approval:manage")),
):
    if order_type not in approval_snapshot.DOC_MODELS:
        raise HTTPException(status_code=400, detail="单据类型不支持")
    snapshot = approval_snapshot.latest(db, order_type, order_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="该单据没有审批快照，无需重新审批判定")
    reasons = approval_snapshot.critical_changes(order_type, snapshot, payload.changes)
    return {
        "required": bool(reasons),
        "reasons": reasons,
        "snapshot_version": snapshot.version,
        "critical_fields": list(approval_snapshot.CRITICAL_FIELDS.get(order_type, ())),
    }


class ReopenRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


@router.post("/{order_type}/{order_id}/reopen", summary="关键变更后重新进入审批")
def reopen_for_approval(
    order_type: str,
    order_id: int,
    payload: ReopenRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("approval:manage")),
):
    """把已审批通过的单据重新挂起审批：旧快照置 superseded，新版本重新冻结流程。"""
    if order_type not in approval_snapshot.DOC_MODELS:
        raise HTTPException(status_code=400, detail="单据类型不支持")
    model = approval_snapshot.DOC_MODELS[order_type]
    order = db.get(model, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="单据不存在")
    if getattr(order, "status", "") not in approval_snapshot.FINAL_STATUSES:
        raise HTTPException(status_code=400, detail="只有已审批通过的单据才需要重新审批")

    approval_snapshot.close(db, order_type, order_id, "superseded")
    order.status = "pending"
    order.approval_approved = 0
    amount = approval_snapshot._amount(order)
    order.approval_required = approval_flow.required_levels(
        db, order_type, amount, approval_flow.context_for(db, order_type, order)
    )
    approvals.log_action(db, order_type, order_id, "submit", user, payload.reason)
    # log_action 已写入新版本快照，这里补记重审原因（同一行，不重复建版本）
    snapshot = approval_snapshot.latest(db, order_type, order_id)
    if snapshot is not None:
        snapshot.reason = f"reapproval:{payload.reason}"
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="重新发起审批",
        resource=f"{approval_flow.DOC_LABELS.get(order_type, order_type)} {order_id}",
        detail=payload.reason,
        request=request,
    )
    return {"ok": True, "status": order.status, "required_levels": order.approval_required}


@router.get("/{order_type}/{order_id}/logs", summary="单据审批轨迹")
def list_logs(
    order_type: str,
    order_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if order_type not in approval_flow.DOC_LABELS:
        raise HTTPException(status_code=400, detail="单据类型不支持")
    if not _can_approve(user, order_type) and not approval_flow.is_delegatee(
        db, order_type, user.username
    ):
        raise HTTPException(status_code=403, detail="当前角色无此单据的审批权限")
    rows = approvals.order_logs(db, order_type, order_id)
    total = len(rows)
    start = (page - 1) * page_size
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": row.id,
                "order_type": row.order_type,
                "order_id": row.order_id,
                "action": row.action,
                "operator": row.operator,
                "principal": row.principal or row.operator,
                "role": row.role,
                "level": row.level,
                "comment": row.comment,
                "created_at": row.created_at,
            }
            for row in rows[start : start + page_size]
        ],
    }
