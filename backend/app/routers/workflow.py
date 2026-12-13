from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services import workflow_center

router = APIRouter(prefix="/api/workflow", tags=["业务流程首页"])


@router.get("/overview", summary="业务流程节点：数量、待办与异常（真实单据）")
def workflow_overview(
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("dashboard:view")),
):
    return workflow_center.overview(db)
