"""BOM 企业自定义字段与列视图接口（独立路由，不改 bom.py 核心逻辑）。

挂载前缀 ``/api/bom-custom``；查询复用 ``bom:view``，写值与管理员维护
在服务层继续校验 ``bom:manage`` 与字段/视图配置权限。
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services import bom_custom_fields as service
from ..services.bom_custom_fields import (
    ALLOWED_FIELD_TYPES,
    FIELD_TYPE_LABELS,
    VIEW_SCOPE_LABELS,
    VIEW_SCOPES,
    BomCustomError,
)

router = APIRouter(prefix="/api/bom-custom", tags=["BOM 自定义字段"])


def _run(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """把服务层业务错误映射为对应的 HTTP 状态码。"""
    try:
        return func(*args, **kwargs)
    except BomCustomError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error


@router.get("/fields", summary="BOM 自定义字段定义（按当前用户最终权限裁剪）")
def list_fields(
    include_disabled: bool = Query(False, description="管理员可附带已停用字段"),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    items = _run(service.list_fields, db, user, include_disabled)
    return {
        "items": items,
        "can_manage": service.is_bom_admin(db, user),
        "can_edit_values": service._has_perm(db, user, "bom:manage"),
        "field_types": [
            {"value": key, "label": FIELD_TYPE_LABELS[key]} for key in ALLOWED_FIELD_TYPES
        ],
        "scopes": [{"value": key, "label": VIEW_SCOPE_LABELS[key]} for key in VIEW_SCOPES],
    }


@router.post("/fields", summary="新建 BOM 企业自定义字段（管理员）")
def create_field(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.create_field, db, user, payload)


@router.put("/fields/{field_id}", summary="修改/停用/启用 BOM 自定义字段（管理员，留审计）")
def update_field(
    field_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.update_field, db, user, field_id, payload)


@router.delete("/fields/{field_id}", summary="删除未被任何 BOM 值引用的自定义字段（管理员）")
def delete_field(
    field_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.delete_field, db, user, field_id)


@router.get("/values", summary="按 BOM 读取自定义字段值（权限过滤）")
def read_values_query(
    bom_id: int = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.read_values, db, user, bom_id)


@router.get("/values/{bom_id}", summary="按 BOM 读取自定义字段值（权限过滤）")
def read_values(
    bom_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.read_values, db, user, bom_id)


@router.put("/values/{bom_id}", summary="保存 BOM 子件行自定义字段值（类型与必填校验）")
def save_values(
    bom_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:manage")),
):
    return _run(service.save_values, db, user, bom_id, payload)


@router.get("/views", summary="可访问的 BOM 列视图（按当前用户最终权限裁剪）")
def list_views(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.list_views, db, user)


@router.get("/views/effective", summary="当前用户可访问视图与生效默认视图")
def list_effective_views(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.list_views, db, user)


@router.post("/views", summary="新建 BOM 列视图（个人/角色/企业公共）")
def create_view(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.create_view, db, user, payload)


@router.put("/views/{view_id}", summary="更新/重命名/设置默认 BOM 列视图")
def update_view(
    view_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.update_view, db, user, view_id, payload)


@router.delete("/views/{view_id}", summary="删除 BOM 列视图")
def delete_view(
    view_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.delete_view, db, user, view_id)


@router.post("/views/{view_id}/duplicate", summary="复制视图为当前用户的个人视图")
def duplicate_view(
    view_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    return _run(service.duplicate_view, db, user, view_id)


@router.post("/views/{view_id}/default", summary="设为/取消默认视图")
def default_view(
    view_id: int,
    payload: Optional[dict] = Body(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("bom:view")),
):
    is_default = True if payload is None else bool(payload.get("is_default", True))
    return _run(service.set_default_view, db, user, view_id, is_default)
