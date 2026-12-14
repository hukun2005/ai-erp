"""数据范围权限配置接口：按角色/用户设置各资源的可见数据边界。

- 配置本身只能由 user:manage 角色修改，且每次变更都写变更历史（前后值 + 原因）；
- 生效范围由后端在查询层强制，配置只收紧、不放宽 RBAC；
- `effective` 面向所有登录用户，用于前端展示「我现在能看到哪些数据」。
"""
from __future__ import annotations

import json
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import DataScopeChangeLog, DataScopeRule, User
from ..services import data_scope as data_scope_service

router = APIRouter(prefix="/api/data-scope", tags=["数据范围权限"])


class DataScopeItem(BaseModel):
    resource: str = Field(min_length=1, max_length=20)
    scope_type: str = Field(default="", max_length=20, description="空字符串表示清除配置、沿用角色默认")
    warehouse_ids: List[int] = Field(default_factory=list)
    customer_ids: List[int] = Field(default_factory=list)
    supplier_ids: List[int] = Field(default_factory=list)


class DataScopeUpdate(BaseModel):
    subject_type: Literal["role", "user"] = "role"
    subject: str = Field(min_length=1, max_length=50)
    reason: str = Field(default="", max_length=200)
    items: List[DataScopeItem] = Field(default_factory=list)


def _row(db: Session, tenant: str, subject_type: str, subject: str, resource: str):
    return db.scalar(
        select(DataScopeRule)
        .where(DataScopeRule.tenant_id == tenant)
        .where(DataScopeRule.subject_type == subject_type)
        .where(DataScopeRule.subject == subject)
        .where(DataScopeRule.resource == resource)
    )


@router.get("/effective", summary="当前用户在各资源上的有效数据范围")
def effective(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return {
        "username": user.username,
        "role": user.role,
        "department": user.department or "",
        "items": data_scope_service.effective(db, user),
    }


@router.get("/rules", summary="按角色/用户读取数据范围配置")
def read_rules(
    subject_type: Literal["role", "user"] = Query("role"),
    subject: str = Query(..., min_length=1, max_length=50),
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("user:manage")),
):
    tenant = getattr(_user, "tenant_id", "") or "default"
    items = []
    for resource in data_scope_service.SUPPORTED_SCOPES:
        row = _row(db, tenant, subject_type, subject, resource)
        payload = data_scope_service.as_payload(row, resource)
        payload["supported_scopes"] = list(data_scope_service.SUPPORTED_SCOPES[resource])
        items.append(payload)
    return {
        "subject_type": subject_type,
        "subject": subject,
        "scope_labels": data_scope_service.SCOPE_LABELS,
        "items": items,
    }


@router.put("/rules", summary="保存数据范围配置（记录变更历史）")
def save_rules(
    payload: DataScopeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("user:manage")),
):
    if payload.subject_type == "role":
        from ..permissions import ROLE_DEFINITIONS

        if payload.subject not in ROLE_DEFINITIONS:
            raise HTTPException(status_code=400, detail="角色不存在")
    else:
        exists = db.scalar(select(User.id).where(User.username == payload.subject))
        if exists is None:
            raise HTTPException(status_code=400, detail="用户不存在")

    tenant = getattr(user, "tenant_id", "") or "default"
    changed = []
    for item in payload.items:
        if item.scope_type:
            data_scope_service.validate_scope(item.resource, item.scope_type)
        row = _row(db, tenant, payload.subject_type, payload.subject, item.resource)
        before = json.dumps(data_scope_service.as_payload(row, item.resource), ensure_ascii=False)
        if not item.scope_type:
            if row is not None:
                db.delete(row)
        else:
            if row is None:
                row = DataScopeRule(
                    tenant_id=tenant,
                    subject_type=payload.subject_type,
                    subject=payload.subject,
                    resource=item.resource,
                )
                db.add(row)
            row.scope_type = item.scope_type
            row.warehouse_ids = data_scope_service.dump_ids(item.warehouse_ids)
            row.customer_ids = data_scope_service.dump_ids(item.customer_ids)
            row.supplier_ids = data_scope_service.dump_ids(item.supplier_ids)
            row.updated_by = user.username
        after = json.dumps(
            {
                "resource": item.resource,
                "scope_type": item.scope_type,
                "warehouse_ids": item.warehouse_ids,
                "customer_ids": item.customer_ids,
                "supplier_ids": item.supplier_ids,
            },
            ensure_ascii=False,
        )
        if before != after:
            db.add(
                DataScopeChangeLog(
                    tenant_id=tenant,
                    subject_type=payload.subject_type,
                    subject=payload.subject,
                    resource=item.resource,
                    before=before,
                    after=after,
                    reason=payload.reason,
                    operator=user.username,
                )
            )
            changed.append(item.resource)
    db.commit()
    record(
        username=user.username,
        role=user.role,
        action="调整数据范围",
        resource="数据范围权限",
        detail=f"{payload.subject_type}:{payload.subject} 变更 {','.join(changed) or '无'}；原因：{payload.reason}",
        request=request,
    )
    return {"ok": True, "changed": changed}


@router.get("/logs", summary="数据范围变更历史")
def change_logs(
    subject_type: str = Query(""),
    subject: str = Query(""),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _user: User = Depends(require_perm("user:manage")),
):
    tenant = getattr(_user, "tenant_id", "") or "default"
    stmt = select(DataScopeChangeLog).where(DataScopeChangeLog.tenant_id == tenant)
    if subject_type:
        stmt = stmt.where(DataScopeChangeLog.subject_type == subject_type)
    if subject:
        stmt = stmt.where(DataScopeChangeLog.subject == subject)
    rows = db.scalars(stmt.order_by(DataScopeChangeLog.id.desc()).limit(limit)).all()
    return {
        "items": [
            {
                "id": row.id,
                "subject_type": row.subject_type,
                "subject": row.subject,
                "resource": row.resource,
                "before": row.before,
                "after": row.after,
                "reason": row.reason,
                "operator": row.operator,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    }
