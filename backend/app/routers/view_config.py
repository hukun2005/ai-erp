"""动态视图配置接口：生效视图、视图 CRUD、复制、共享、默认与版本恢复。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services.field_registry import catalog, service as field_service
from ..services.view_config import service as view_service

router = APIRouter(prefix="/api/view-config", tags=["动态视图配置"])


@router.get("/modules", summary="可配置视图的业务模块")
def list_modules(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {"modules": field_service.modules_for_user(db, user)}


@router.get("/effective", summary="当前用户在某模块的生效视图")
def effective_view(
    module_key: str = Query(...),
    view_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return view_service.effective_view(db, user, module_key, view_id)
    except KeyError:
        if not catalog.module_of(module_key):
            raise HTTPException(status_code=404, detail="业务模块未注册")
        raise


@router.get("/views", summary="可访问的视图列表")
def list_views(
    module_key: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    if not catalog.module_of(module_key):
        raise HTTPException(status_code=404, detail="业务模块未注册")
    return {"items": view_service.list_views(db, user, module_key)}


@router.post("/views", summary="新建视图（企业/部门/岗位/个人）")
def create_view(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = view_service.save_view(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="新建业务视图",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"{result['level_name']} {result['level_key']}",
        request=request,
    )
    return result


@router.put("/views/{view_id}", summary="修改视图")
def update_view(
    view_id: int,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    payload = {**payload, "id": view_id}
    try:
        result = view_service.save_view(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="修改业务视图",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"v{result['version']}",
        request=request,
    )
    return result


@router.delete("/views/{view_id}", summary="删除视图")
def delete_view(
    view_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        ok = view_service.delete_view(db, user, view_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    if not ok:
        raise HTTPException(status_code=404, detail="视图不存在")
    record(
        username=user.username,
        role=user.role,
        action="删除业务视图",
        resource=f"view:{view_id}",
        request=request,
    )
    return {"ok": True}


@router.post("/views/{view_id}/duplicate", summary="复制视图为个人视图")
def duplicate_view(
    view_id: int,
    payload: Optional[dict] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        return view_service.duplicate_view(db, user, view_id, str((payload or {}).get("name") or ""))
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/views/{view_id}/default", summary="设为该层级默认视图")
def set_default(
    view_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = view_service.set_default(db, user, view_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="设置默认视图",
        resource=f"{result['module_key']}:{result['name']}",
        request=request,
    )
    return result


@router.post("/restore", summary="恢复默认视图（取消个人默认，回到上级继承）")
def restore_default(
    module_key: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    if not catalog.module_of(module_key):
        raise HTTPException(status_code=404, detail="业务模块未注册")
    return view_service.restore_personal_default(db, user, module_key)


@router.post("/ai/draft", summary="AI 生成视图/打印模板草稿（只返回草稿，不落库）")
def ai_draft(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    from ..services.view_config import ai_assist

    try:
        result = ai_assist.generate_draft(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not result.get("ok"):
        # AI 不可用不是错误：返回可读原因，前端继续提供手工配置
        return {**result, "manual_fallback": True}
    return result


@router.get("/recommend", summary="岗位智能字段推荐（规则优先，AI 可选润色）")
def recommend(
    module_key: str = Query(...),
    position: str = Query(""),
    use_ai: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    from ..services.view_config import recommend as recommend_service

    try:
        return recommend_service.recommend(db, user, module_key, position, use_ai)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@router.get("/positions", summary="推荐可用的岗位选项")
def positions(
    user: User = Depends(require_perm("view:config:view")),
):
    from ..services.view_config import recommend as recommend_service

    return {"items": recommend_service.position_options()}


@router.get("/views/{view_id}/versions", summary="视图历史版本")
def list_versions(
    view_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {"items": view_service.list_versions(db, user, view_id)}


@router.post("/versions/{version_id}/restore", summary="恢复视图历史版本")
def restore_version(
    version_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = view_service.restore_version(db, user, version_id)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="恢复视图版本",
        resource=f"{result['module_key']}:{result['name']}",
        detail=f"version {result['version']}",
        request=request,
    )
    return result
