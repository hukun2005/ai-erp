"""企业初始化中心接口：22 步向导状态、人工确认与正式启用。

- 读：具备系统管理/财务/看板任一权限即可查看进度；
- 写：系统管理或财务管理权限，写入审计；
- 期初库存/应收/应付未确认时，正式启用会被拒绝（不是前端隐藏按钮）。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_any_perm
from ..models import User
from ..services import setup_center

router = APIRouter(prefix="/api/setup", tags=["企业初始化"])

VIEW = require_any_perm("user:manage", "finance:manage", "dashboard:view")
MANAGE = require_any_perm("user:manage", "finance:manage")


class StepIn(BaseModel):
    status: str = Field("done", description="done / skipped / pending")
    note: str = Field("", max_length=200)


@router.get("/status", summary="初始化向导进度")
def status(
    db: Session = Depends(get_db),
    _user: User = Depends(VIEW),
):
    payload = setup_center.status_payload(db)
    payload["activation_required"] = list(setup_center.ACTIVATION_REQUIRED)
    return payload


@router.post("/steps/{step_key}", summary="确认/跳过/重置初始化步骤")
def mark_step(
    step_key: str,
    payload: StepIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(MANAGE),
):
    result = setup_center.mark_step(db, step_key, payload.status, user.username, payload.note)
    record(
        username=user.username,
        role=user.role,
        action="企业初始化步骤更新",
        resource=step_key,
        detail=f"状态={payload.status} 备注={payload.note or '-'}",
        request=request,
    )
    result["activation_required"] = list(setup_center.ACTIVATION_REQUIRED)
    return result
