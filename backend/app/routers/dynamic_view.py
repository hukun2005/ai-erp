"""动态业务列表与详情接口。"""
from __future__ import annotations

from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services.dynamic_view import service as dynamic_service

router = APIRouter(prefix="/api/dynamic-view", tags=["动态业务视图"])


@router.get("/{module_key}", summary="按生效视图返回业务列表")
def list_rows(
    module_key: str,
    keyword: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    view_id: Optional[int] = Query(None),
    tag: str = Query("", description="按标签筛选：系统标签 key 或企业自定义标签 key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return dynamic_service.fetch_rows(
            db, user, module_key, keyword=keyword, page=page, page_size=page_size,
            view_id=view_id, tag=tag,
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/{module_key}/export", summary="按字段导出权限导出 xlsx")
def export_rows(
    module_key: str,
    keyword: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        content, filename = dynamic_service.export_xlsx(db, user, module_key, keyword)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{module_key}/preview", summary="字段配置器示例数据（真实记录 + 字段权限）")
def preview(
    module_key: str,
    biz_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return dynamic_service.preview_values(db, user, module_key, biz_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/{module_key}/{biz_id}", summary="按生效视图返回单据详情")
def get_detail(
    module_key: str,
    biz_id: int,
    view_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return dynamic_service.fetch_detail(db, user, module_key, biz_id, view_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
