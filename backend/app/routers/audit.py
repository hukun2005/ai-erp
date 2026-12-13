"""经营审计中心查询接口（仅具备 audit:view 的角色可见）。

- 列表支持按用户、角色、模块、动作、单据、日期、结果筛选；
- 导出 CSV 会计入审计日志本身（谁导出了审计报告）；
- 哈希链校验用于发现日志被修改或删除（数据库层同时禁止 UPDATE/DELETE）。
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record, verify_chain
from ..database import get_db
from ..deps import require_perm
from ..models import AuditLog, User
from ..permissions import ROLE_DEFINITIONS

router = APIRouter(
    prefix="/api/audit-logs",
    tags=["审计日志"],
    dependencies=[Depends(require_perm("audit:view"))],
)

ACTION_OPTIONS = [
    "登录成功",
    "登录失败",
    "越权访问",
    "未授权访问",
    "新建用户",
    "更新用户",
    "重置密码",
    "删除用户",
    "创建销售订单",
    "销售订单状态变更",
    "删除销售订单",
    "创建采购订单",
    "采购单状态变更",
    "删除采购单",
    "库存调整",
    "创建调拨单",
    "调拨单状态变更",
    "删除调拨单",
    "导出库存报表",
    "导出库存分布",
    "下载期初模板",
    "期初导入商品",
    "期初导入客户",
    "期初导入供应商",
    "期末导出",
    "发送飞书通知",
    "飞书通知测试",
    "保存飞书配置",
    "清除飞书配置",
    "保存预警规则",
    "库存自动预警",
    "新建仓库",
    "更新仓库",
    "删除仓库",
    "新建库位",
    "更新库位",
    "删除库位",
    "建立单据关联",
    "撤销单据关联",
    "执行一致性检测",
    "处理一致性异常",
    "导出审计报告",
]

USER_CHANGE_ACTIONS = ("新建用户", "更新用户", "重置密码", "删除用户")


def _parse_date(value: str, field: str) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail=f"{field} 格式应为 YYYY-MM-DD")


def _build_query(
    *,
    keyword: str = "",
    action: str = "",
    result: str = "",
    role: str = "",
    module: str = "",
    action_type: str = "",
    doc_type: str = "",
    doc_no: str = "",
    username: str = "",
    start_date: str = "",
    end_date: str = "",
):
    stmt = select(AuditLog)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                AuditLog.username.like(like),
                AuditLog.action.like(like),
                AuditLog.resource.like(like),
                AuditLog.detail.like(like),
                AuditLog.doc_no.like(like),
            )
        )
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if result:
        stmt = stmt.where(AuditLog.result == result)
    if role:
        stmt = stmt.where(AuditLog.role == role)
    if module:
        stmt = stmt.where(AuditLog.module == module)
    if action_type:
        stmt = stmt.where(AuditLog.action_type == action_type)
    if doc_type:
        stmt = stmt.where(AuditLog.doc_type == doc_type)
    if doc_no:
        stmt = stmt.where(AuditLog.doc_no == doc_no)
    if username:
        stmt = stmt.where(AuditLog.username == username)
    start = _parse_date(start_date, "开始日期")
    end = _parse_date(end_date, "结束日期")
    if start:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(start, datetime.min.time()))
    if end:
        end_exclusive = datetime.combine(end + timedelta(days=1), datetime.min.time())
        stmt = stmt.where(AuditLog.created_at < end_exclusive)
    return stmt


def _json_or_none(value: str):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _out(log: AuditLog) -> dict:
    return {
        "id": log.id,
        "username": log.username,
        "role": log.role,
        "role_name": ROLE_DEFINITIONS.get(log.role, {}).get("name", log.role or "-"),
        "module": log.module,
        "action_type": log.action_type,
        "action": log.action,
        "doc_type": log.doc_type,
        "doc_id": log.doc_id,
        "doc_no": log.doc_no,
        "before": _json_or_none(log.before_json),
        "after": _json_or_none(log.after_json),
        "reason": log.reason,
        "request_id": log.request_id,
        "resource": log.resource,
        "detail": log.detail,
        "result": log.result,
        "method": log.method,
        "path": log.path,
        "status_code": log.status_code,
        "ip": log.ip,
        "hash": log.hash,
        "created_at": log.created_at,
    }


@router.get("/summary", summary="审计日志概览")
def summary(db: Session = Depends(get_db)):
    today_start = datetime.combine(date.today(), datetime.min.time())
    total = db.scalar(select(func.count()).select_from(AuditLog)) or 0
    today_total = db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= today_start)
    ) or 0
    denied_today = db.scalar(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.created_at >= today_start)
        .where(AuditLog.result == "denied")
    ) or 0
    login_failed_today = db.scalar(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.created_at >= today_start)
        .where(AuditLog.action == "登录失败")
    ) or 0
    user_changes_today = db.scalar(
        select(func.count()).select_from(AuditLog)
        .where(AuditLog.created_at >= today_start)
        .where(AuditLog.action.in_(USER_CHANGE_ACTIONS))
    ) or 0
    return {
        "total": total,
        "today_total": today_total,
        "denied_today": denied_today,
        "login_failed_today": login_failed_today,
        "user_changes_today": user_changes_today,
    }


@router.get("/actions", summary="可筛选的动作类型")
def action_options():
    return ACTION_OPTIONS


@router.get("/verify", summary="校验审计日志哈希链")
def verify(limit: int = Query(5000, ge=1, le=20000), db: Session = Depends(get_db)):
    return verify_chain(db, limit=limit)


@router.get("", summary="审计日志列表")
def list_logs(
    keyword: str = Query(""),
    action: str = Query(""),
    result: str = Query(""),
    role: str = Query(""),
    module: str = Query(""),
    action_type: str = Query(""),
    doc_type: str = Query(""),
    doc_no: str = Query(""),
    username: str = Query(""),
    start_date: str = Query(""),
    end_date: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = _build_query(
        keyword=keyword,
        action=action,
        result=result,
        role=role,
        module=module,
        action_type=action_type,
        doc_type=doc_type,
        doc_no=doc_no,
        username=username,
        start_date=start_date,
        end_date=end_date,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "items": [_out(log) for log in rows]}


@router.get("/export", summary="导出审计报告（CSV）")
def export_logs(
    request: Request,
    keyword: str = Query(""),
    action: str = Query(""),
    result: str = Query(""),
    module: str = Query(""),
    action_type: str = Query(""),
    doc_type: str = Query(""),
    doc_no: str = Query(""),
    username: str = Query(""),
    start_date: str = Query(""),
    end_date: str = Query(""),
    limit: int = Query(5000, ge=1, le=20000),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("audit:view")),
):
    stmt = _build_query(
        keyword=keyword,
        action=action,
        result=result,
        module=module,
        action_type=action_type,
        doc_type=doc_type,
        doc_no=doc_no,
        username=username,
        start_date=start_date,
        end_date=end_date,
    )
    rows: List[AuditLog] = db.scalars(
        stmt.order_by(AuditLog.id.desc()).limit(limit)
    ).all()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "时间",
            "操作人",
            "角色",
            "模块",
            "动作类型",
            "动作",
            "单据类型",
            "单号",
            "结果",
            "修改前",
            "修改后",
            "原因",
            "IP",
            "方法",
            "路径",
        ]
    )
    for log in rows:
        writer.writerow(
            [
                log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else "",
                log.username,
                ROLE_DEFINITIONS.get(log.role, {}).get("name", log.role or ""),
                log.module,
                log.action_type,
                log.action,
                log.doc_type,
                log.doc_no,
                log.result,
                log.before_json or "",
                log.after_json or "",
                log.reason,
                log.ip,
                log.method,
                log.path,
            ]
        )
    record(
        username=user.username,
        role=user.role,
        action="导出审计报告",
        module="audit",
        action_type="export",
        detail=f"导出 {len(rows)} 条审计记录",
        request=request,
    )
    filename = f"audit-{datetime.now().strftime('%Y%m%d%H%M%S')}.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
