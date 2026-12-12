"""模板中心桥接接口：两套模板的统一只读列表与旧模板迁移草案。

不删除旧模板、不改变旧接口行为；转换只是「按确认字段新建一个字段级打印模板」。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services import template_bridge

router = APIRouter(prefix="/api/template-center", tags=["模板中心桥接"])


@router.get("/templates", summary="两套模板的统一列表（旧模板 + 字段级打印模板）")
def list_unified_templates(
    module_key: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    return template_bridge.unified_templates(db, user, module_key)


@router.get("/migration/draft", summary="旧模板迁移草案（字段标签匹配，不落库）")
def migration_draft(
    template_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        return template_bridge.migration_draft(db, user, template_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.post("/migration/convert", summary="按确认字段把旧模板转换为字段级打印模板")
def convert_template(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:print")),
):
    try:
        result = template_bridge.convert_legacy_template(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    saved = result["template"]
    record(
        username=user.username,
        role=user.role,
        action="旧模板转换为打印模板",
        resource=f"{saved.get('module_key')}:{saved.get('name')}",
        detail="来源模板 #%s，放弃字段 %d 个"
        % (result["source"]["id"], len(result.get("dropped_fields") or [])),
        request=request,
    )
    return result
