"""统一业务创建中心 API：只返回当前账号最终有效权限可创建的真实动作。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_any_perm
from ..models import User
from ..services import creation_center as service

router = APIRouter(prefix="/api/creation-center", tags=["统一创建中心"])


@router.get(
    "/actions",
    summary="当前账号可用的创建动作（手动新建 / 智能文档导入）",
    dependencies=[Depends(require_any_perm(*service.CREATION_CENTER_ENTRY_PERMISSIONS))],
)
def list_creation_actions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # require_any_perm 只声明入口权限（任一与创建相关的现有权限或 document:view）；
    # 具体返回哪些动作仍由 build_payload 按最终有效权限逐项计算并过滤。
    return service.build_payload(db, user)
