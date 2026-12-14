"""数据一致性监控中心接口。

检测与处理分离：检测只登记异常，处理必须由具备 consistency:manage 的角色
人工确认并填写原因/结果；系统不会自动修改任何库存、财务或历史单据。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import ConsistencyCheck, ConsistencyIssue, User
from ..services import consistency as consistency_service

router = APIRouter(prefix="/api/consistency", tags=["数据一致性"])


class CheckIn(BaseModel):
    scope_type: str = Field(default="all", pattern="^(all|module|document)$")
    scope_key: str = ""


class AsyncRunIn(BaseModel):
    scope_type: str = Field(default="all", pattern="^(all|module|document)$")
    scope_key: str = ""
    timeout_seconds: int = Field(default=600, ge=30, le=3600)


class IssueStatusIn(BaseModel):
    status: str = Field(pattern="^(pending|processing|resolved|ignored)$")
    resolution: str = ""
    reason: str = ""


@router.get(
    "/summary",
    summary="监控工作台指标",
    dependencies=[Depends(require_perm("consistency:view"))],
)
def summary(days: int = Query(7, ge=1, le=30), db: Session = Depends(get_db)):
    return consistency_service.summary(db, days=days)


@router.post(
    "/checks",
    summary="执行一致性检测（只登记异常，不修改业务数据）",
)
def run_check(
    payload: CheckIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("consistency:manage")),
):
    result = consistency_service.run_check(
        db, scope_type=payload.scope_type, scope_key=payload.scope_key, username=user.username
    )
    record(
        username=user.username,
        role=user.role,
        action="执行一致性检测",
        resource=f"范围 {payload.scope_type}:{payload.scope_key or '全部'}",
        detail=(
            f"检查 {result['checked_count']} 项，发现 {result['issue_count']} 个异常"
            f"（高风险 {result['high_count']}）"
        ),
        request=request,
    )
    return result


@router.post("/runs", summary="创建异步一致性检测任务（后台执行，可轮询进度）")
def start_run(
    payload: AsyncRunIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("consistency:manage")),
):
    result = consistency_service.start_async_check(
        db,
        scope_type=payload.scope_type,
        scope_key=payload.scope_key,
        username=user.username,
        timeout_seconds=payload.timeout_seconds,
    )
    record(
        username=user.username,
        role=user.role,
        action="创建异步一致性检测",
        resource=f"任务 {result['check']['id']}",
        detail=(
            f"范围 {payload.scope_type}:{payload.scope_key or '全部'}"
            f"，复用已有任务={result['reused']}"
        ),
        request=request,
    )
    return result


@router.get("/runs/{check_id}", summary="查询异步检测任务进度")
def get_run(
    check_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("consistency:view")),
):
    row = db.get(ConsistencyCheck, check_id)
    if row is None:
        raise HTTPException(status_code=404, detail="检测任务不存在")
    return consistency_service.serialize_check(row)


@router.post("/runs/{check_id}/retry", summary="重试失败的一致性检测任务")
def retry_run(
    check_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("consistency:manage")),
):
    result = consistency_service.retry_check(db, check_id, user.username)
    record(
        username=user.username,
        role=user.role,
        action="重试一致性检测",
        resource=f"原任务 {check_id}",
        detail=f"新任务 {result['check']['id']}，重试次数 {result['check']['retry_count']}",
        request=request,
    )
    return result


@router.get(
    "/checks",
    summary="检测历史",
    dependencies=[Depends(require_perm("consistency:view"))],
)
def list_checks(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    scope_type: str = Query(""),
    db: Session = Depends(get_db),
):
    stmt = select(ConsistencyCheck)
    if scope_type:
        stmt = stmt.where(ConsistencyCheck.scope_type == scope_type)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(ConsistencyCheck.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [consistency_service.serialize_check(row) for row in rows],
    }


@router.get(
    "/issues",
    summary="异常列表",
    dependencies=[Depends(require_perm("consistency:view"))],
)
def list_issues(
    module: str = Query(""),
    severity: str = Query(""),
    status: str = Query(""),
    keyword: str = Query(""),
    doc_type: str = Query(""),
    doc_id: int = Query(0, ge=0),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(ConsistencyIssue)
    if module:
        stmt = stmt.where(ConsistencyIssue.module == module)
    if severity:
        stmt = stmt.where(ConsistencyIssue.severity == severity)
    if status:
        stmt = stmt.where(ConsistencyIssue.status == status)
    if doc_type:
        stmt = stmt.where(ConsistencyIssue.doc_type == doc_type)
    if doc_id:
        stmt = stmt.where(ConsistencyIssue.doc_id == doc_id)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ConsistencyIssue.issue_no.like(like),
                ConsistencyIssue.doc_no.like(like),
                ConsistencyIssue.summary.like(like),
                ConsistencyIssue.product_sku.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(ConsistencyIssue.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [consistency_service.serialize_issue(row) for row in rows],
    }


@router.get(
    "/issues/{issue_id}",
    summary="异常详情与修复建议",
    dependencies=[Depends(require_perm("consistency:view"))],
)
def get_issue(issue_id: int, db: Session = Depends(get_db)):
    row = db.get(ConsistencyIssue, issue_id)
    if row is None:
        raise HTTPException(status_code=404, detail="异常记录不存在")
    return consistency_service.serialize_issue(row)


@router.post("/issues/{issue_id}/status", summary="处理异常（解决/忽略/重新打开）")
def change_issue_status(
    issue_id: int,
    payload: IssueStatusIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("consistency:manage")),
):
    row = consistency_service.update_issue_status(
        db,
        issue_id,
        payload.status,
        user.username,
        resolution=payload.resolution,
        reason=payload.reason,
    )
    record(
        username=user.username,
        role=user.role,
        action="处理一致性异常",
        resource=f"{row.issue_no} {row.summary}",
        detail=f"状态={row.status} 结果={row.resolution or ''} 原因={row.ignore_reason or ''}",
        request=request,
    )
    return consistency_service.serialize_issue(row)
