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
    mode = settings_service.effective_oqc_mode(db)
    policy = settings_service.effective_over_receipt_policy(db)
    hold_mode = settings_service.effective_iqc_hold_mode(db)
    return {
        "cost_method": row.cost_method,
        "cost_method_label": settings_service.COST_METHOD_LABELS.get(row.cost_method, row.cost_method),
        "oqc_enforce_mode": mode,
        "oqc_enforce_label": settings_service.OQC_MODE_LABELS.get(mode, mode),
        "oqc_modes": [
            {"value": value, "label": settings_service.OQC_MODE_LABELS[value]}
            for value in settings_service.OQC_MODES
        ],
        "over_receipt_policy": policy,
        "over_receipt_label": settings_service.OVER_RECEIPT_LABELS.get(policy, policy),
        "over_receipt_policies": [
            {"value": value, "label": settings_service.OVER_RECEIPT_LABELS[value]}
            for value in settings_service.OVER_RECEIPT_POLICIES
        ],
        "iqc_hold_mode": hold_mode,
        "iqc_hold_label": settings_service.IQC_HOLD_LABELS.get(hold_mode, hold_mode),
        "iqc_hold_modes": [
            {"value": value, "label": settings_service.IQC_HOLD_LABELS[value]}
            for value in settings_service.IQC_HOLD_MODES
        ],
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
    detail = (
        "成本核算方式切换为 "
        f"{settings_service.COST_METHOD_LABELS.get(payload.cost_method, payload.cost_method)}"
    )
    if payload.oqc_enforce_mode is not None:
        settings_service.update_oqc_mode(db, payload.oqc_enforce_mode, user.username)
        detail += (
            "；OQC 出库策略调整为 "
            f"{settings_service.OQC_MODE_LABELS.get(payload.oqc_enforce_mode, payload.oqc_enforce_mode)}"
        )
    if payload.over_receipt_policy is not None:
        settings_service.update_over_receipt_policy(db, payload.over_receipt_policy, user.username)
        detail += (
            "；采购超收策略调整为 "
            f"{settings_service.OVER_RECEIPT_LABELS.get(payload.over_receipt_policy, payload.over_receipt_policy)}"
        )
    if payload.iqc_hold_mode is not None:
        settings_service.update_iqc_hold_mode(db, payload.iqc_hold_mode, user.username)
        detail += (
            "；IQC 待检库存策略调整为 "
            f"{settings_service.IQC_HOLD_LABELS.get(payload.iqc_hold_mode, payload.iqc_hold_mode)}"
        )
    record(
        username=user.username,
        role=user.role,
        action="update",
        resource="system_setting",
        detail=detail,
    )
    return _payload(db)
