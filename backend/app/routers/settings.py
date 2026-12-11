from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..schemas import SystemSettingIn
from ..services import settings_service

router = APIRouter(prefix="/api/settings", tags=["系统设置"])


def _payload(db: Session) -> dict:
    row = settings_service.get(db)
    return {
        "cost_method": row.cost_method,
        "cost_method_label": settings_service.COST_METHOD_LABELS.get(row.cost_method, row.cost_method),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
    }


@router.get("", summary="读取系统设置", dependencies=[Depends(require_perm("notify:manage"))])
def get_settings(db: Session = Depends(get_db)):
    return _payload(db)


@router.put("", summary="保存系统设置")
def update_settings(
    payload: SystemSettingIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("notify:manage")),
):
    settings_service.update(db, payload.cost_method, user.username)
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource="system_setting",
        detail=(
            "成本核算方式切换为 "
            f"{settings_service.COST_METHOD_LABELS.get(payload.cost_method, payload.cost_method)}"
        ),
    )
    return _payload(db)
