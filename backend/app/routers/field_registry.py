"""字段注册中心接口：目录查询、字段维护、字段权限配置。

所有查询都按当前用户权限裁剪；未注册字段一律不可见，也不会被打印/导出接口接受。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import User
from ..services.field_registry import catalog, service

router = APIRouter(prefix="/api/field-registry", tags=["字段注册中心"])


@router.get("/modules", summary="可配置的业务模块")
def list_modules(
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {
        "catalog_version": catalog.field_catalog_version(),
        "modules": service.modules_for_user(db, user),
    }


@router.get("/fields", summary="字段目录（按当前用户权限裁剪）")
def list_fields(
    module_key: str = Query(""),
    scope: str = Query("", description="header / item，留空返回全部"),
    capability: str = Query("view", description="view / print / export / filter / sort / edit"),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    if module_key and not catalog.module_of(module_key):
        raise HTTPException(status_code=404, detail="业务模块未注册")
    if capability not in service.CAP_KEYS:
        raise HTTPException(status_code=400, detail="不支持的能力类型")
    fields = service.user_fields(
        db, user, module_key, scope=scope or None, capability=capability
    )
    if not module_key:
        # 全模块查询时按模块分组返回，前端字段选择器直接可用
        grouped: dict = {}
        for field in fields:
            grouped.setdefault(field["module_key"], []).append(field)
        return {"catalog_version": catalog.field_catalog_version(), "modules": grouped}
    return {
        "catalog_version": catalog.field_catalog_version(),
        "module_key": module_key,
        "fields": fields,
    }


@router.get("/pending", summary="待接入字段清单（数据源暂缺，附原因）")
def list_pending(
    module_key: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {
        "module_key": module_key,
        "items": service.pending_fields(db, module_key, service.tenant_of(user)),
    }


@router.get("/aliases", summary="字段显示名称配置与解析结果")
def list_aliases(
    module_key: str = Query(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    if not catalog.module_of(module_key):
        raise HTTPException(status_code=404, detail="业务模块未注册")
    return {
        "module_key": module_key,
        "items": service.list_aliases(db, user, module_key),
        "resolved": service.alias_map(db, user, module_key),
    }


@router.put("/aliases", summary="设置字段显示名称（四级，alias 传空即恢复默认）")
def save_alias(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    try:
        result = service.set_alias(db, user, payload)
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="修改字段显示名称",
        resource=f"{payload.get('module_key')}.{payload.get('field_key')}",
        detail=f"{payload.get('level_type')} → {payload.get('alias') or '(恢复默认)'}",
        request=request,
    )
    return result


@router.get("/permissions", summary="字段权限配置列表")
def list_permissions(
    module_key: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("field:permission:manage")),
):
    return {"items": service.list_permission_rows(db, service.tenant_of(user), module_key)}


@router.put("/permissions", summary="新增/更新字段权限")
def save_permission(
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("field:permission:manage")),
):
    try:
        result = service.upsert_permission(
            db, payload, operator=user.username, tenant_id=service.tenant_of(user)
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="配置字段权限",
        resource=f"{result['module_key'] or '*'}.{result['field_key'] or '*'}",
        detail=f"{result['subject_type']}:{result['subject']}",
        request=request,
    )
    return result


@router.delete("/permissions/{permission_id}", summary="删除字段权限配置")
def delete_permission(
    permission_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("field:permission:manage")),
):
    if not service.delete_permission(db, permission_id, user.username, service.tenant_of(user)):
        raise HTTPException(status_code=404, detail="字段权限配置不存在")
    record(
        username=user.username,
        role=user.role,
        action="删除字段权限",
        resource=f"field_permission:{permission_id}",
        request=request,
    )
    return {"ok": True}


@router.put("/fields/{module_key}/{field_key}", summary="维护字段标签/说明/启停")
def update_field(
    module_key: str,
    field_key: str,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("field:permission:manage")),
):
    try:
        result = service.update_field(
            db, module_key, field_key, payload, user.username, service.tenant_of(user)
        )
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record(
        username=user.username,
        role=user.role,
        action="维护字段注册",
        resource=f"{module_key}.{field_key}",
        request=request,
    )
    return result


@router.post("/sync", summary="同步代码字段目录到注册表")
def sync_registry(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("field:permission:manage")),
):
    result = service.sync_registry(db, operator=user.username, tenant_id=service.tenant_of(user))
    record(
        username=user.username,
        role=user.role,
        action="同步字段注册表",
        resource="business_field_definitions",
        detail=f"新增 {result['created']}，更新 {result['updated']}",
        request=request,
    )
    return result


@router.get("/versions", summary="字段注册表变更记录")
def list_versions(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("view:config:view")),
):
    return {"items": service.registry_versions(db, service.tenant_of(user), limit)}
