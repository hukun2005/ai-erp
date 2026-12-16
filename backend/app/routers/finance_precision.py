"""金额精度体检与历史尾差规整。

- 读接口（finance:view）：列出所有金额语义列的行数、合计与超分位行数；
- 写接口（finance:manage）：默认 dry-run，只有显式 confirm 才把超分位值四舍五入，
  并写审计日志；不会重算业务金额，也不删除任何历史记录。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services import money_audit

router = APIRouter(prefix="/api/finance/precision", tags=["金额精度"])


class NormalizeIn(BaseModel):
    confirm: bool = False


@router.get("/audit", summary="金额列精度体检")
def audit(
    only_issues: bool = Query(False, description="只返回存在超分位值的列"),
    limit: int = Query(0, ge=0, le=500, description="明细条数上限，0 表示全部"),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("finance:view")),
):
    return money_audit.audit(db, only_issues=only_issues, limit=limit)


@router.post("/normalize", summary="历史尾差规整（默认 dry-run）")
def normalize(
    payload: NormalizeIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("finance:manage")),
):
    result = money_audit.normalize(db, dry_run=not payload.confirm)
    record(
        username=user.username,
        role=user.role,
        action="金额尾差规整",
        resource="全部金额列",
        detail=f"dry_run={result['dry_run']} 列={result['columns']} 行={result['rows']}",
        request=request,
    )
    return result
