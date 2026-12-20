"""账号角色与标签权限管理接口（仅 user:manage）。

路由前缀 /api/access：
- 角色模板 CRUD（15 类初始角色可编辑，也支持自定义角色）；
- 用户多角色、单独授权/回收、临时授权与权限有效期；
- 标签权限树与当前账号有效权限快照；
- 所有变更立即写入权限版本并留痕，下一次请求即生效。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import nav, nav_mapping
from ..audit import record
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import PermissionChangeLog, RoleTemplate, User, UserPermissionGrant, UserRoleBinding
from ..permissions import ALL_PERMISSIONS
from ..services import access_control

router = APIRouter(
    prefix="/api/access",
    tags=["账号与权限"],
    dependencies=[Depends(require_perm("user:manage"))],
)


class RoleIn(BaseModel):
    role_key: str = ""
    name: str
    description: str = ""
    color: str = "#6366f1"
    permissions: List[str] = Field(default_factory=list)
    data_scope: str = "own"


class RolePatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    permissions: Optional[List[str]] = None
    data_scope: Optional[str] = None
    is_active: Optional[bool] = None


class UserRolesIn(BaseModel):
    role_keys: List[str] = Field(default_factory=list)


class GrantIn(BaseModel):
    permission: str
    effect: str = "allow"
    expires_at: Optional[datetime] = None
    reason: str = ""


class UserGrantsIn(BaseModel):
    grants: List[GrantIn] = Field(default_factory=list)


def _validate_scope(scope: str) -> str:
    scope = (scope or "own").strip()
    if scope not in ("all", "own"):
        raise HTTPException(status_code=400, detail="数据范围只能是 all 或 own")
    return scope


def _log(db: Session, user: User, action: str, resource: str, detail: str, request: Request) -> None:
    record(
        username=user.username,
        role=user.role,
        action=action,
        resource=resource,
        detail=detail,
        request=request,
    )


def _invalidate_field_cache() -> None:
    """权限/角色变更后清理字段权限进程缓存，保证 narrow_record 立即按新权限裁剪。"""
    try:
        from ..services.field_registry import service as field_service

        field_service.invalidate_cache()
    except Exception:  # noqa: BLE001 缓存清理失败不阻断授权主流程
        pass


@router.get("/catalog", summary="标签权限树与操作权限目录")
def catalog():
    groups = nav.catalog()
    total_pages = sum(len(group["pages"]) for group in groups)
    total_actions = sum(
        len(page["operations"]) for group in groups for page in group["pages"]
    )
    return {
        "groups": groups,
        "permission_labels": nav.PERMISSION_LABELS,
        "centers": nav_mapping.centers_catalog(),
        "permission_map": nav_mapping.mapping_entries(),
        "mapping_audit": nav_mapping.audit_mapping(ALL_PERMISSIONS),
        "summary": {"group_count": len(groups), "page_count": total_pages, "action_count": total_actions},
    }


@router.get("/roles", summary="角色模板列表")
def list_roles(db: Session = Depends(get_db)):
    rows = access_control.ensure_templates(db)
    return {"items": [access_control.role_payload(db, row) for row in rows]}


@router.post("/roles", summary="新建自定义角色")
def create_role(
    payload: RoleIn,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    access_control.ensure_templates(db)
    role_key = (payload.role_key or "").strip()
    if not role_key:
        raise HTTPException(status_code=400, detail="请填写角色标识（英文/数字/下划线）")
    if not role_key.replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="角色标识只能包含英文、数字和下划线")
    if access_control.role_row(db, role_key):
        raise HTTPException(status_code=400, detail="角色标识已存在")
    permissions = access_control.validate_permissions(payload.permissions)
    if "*" in permissions:
        raise HTTPException(status_code=400, detail="仅系统管理员角色可以使用全部权限")
    row = RoleTemplate(
        role_key=role_key,
        name=payload.name.strip() or role_key,
        description=payload.description,
        color=payload.color,
        permissions=permissions,
        data_scope=_validate_scope(payload.data_scope),
        is_system=False,
        is_active=True,
        updated_by=current.username,
    )
    db.add(row)
    access_control.log_change(
        db, current.username, "role", role_key, "新建自定义角色",
        after=json.dumps({"name": row.name, "permissions": permissions, "data_scope": row.data_scope}, ensure_ascii=False),
    )
    db.commit()
    db.refresh(row)
    _invalidate_field_cache()
    _log(db, current, "新建角色", f"角色 {row.name}", f"权限 {len(permissions)} 项", request)
    return access_control.role_payload(db, row)


@router.put("/roles/{role_key}", summary="修改角色模板（菜单与操作权限独立）")
def update_role(
    role_key: str,
    payload: RolePatch,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    access_control.ensure_templates(db)
    row = access_control.role_row(db, role_key)
    if not row:
        raise HTTPException(status_code=404, detail="角色不存在")
    before = json.dumps(access_control.role_payload(db, row), ensure_ascii=False, default=str)
    if row.role_key == "admin":
        # 系统管理员必须保留全部权限，避免企业把自己锁在系统外
        if payload.is_active is False:
            raise HTTPException(status_code=400, detail="系统管理员角色不能停用")
        if payload.permissions is not None and "*" not in payload.permissions:
            raise HTTPException(status_code=400, detail="系统管理员角色必须保留全部权限")
    if payload.name is not None:
        row.name = payload.name.strip() or row.name
    if payload.description is not None:
        row.description = payload.description
    if payload.color is not None:
        row.color = payload.color
    if payload.permissions is not None:
        permissions = access_control.validate_permissions(payload.permissions)
        # 与新建角色一致：通配权限只能属于系统管理员角色，不能通过编辑赋给其它角色
        if "*" in permissions and row.role_key != "admin":
            raise HTTPException(status_code=400, detail="仅系统管理员角色可以使用全部权限")
        row.permissions = ["*"] if row.role_key == "admin" else permissions
    if payload.data_scope is not None:
        row.data_scope = _validate_scope(payload.data_scope)
    if payload.is_active is not None:
        row.is_active = payload.is_active
    row.updated_by = current.username
    access_control.refresh_overrides(db)
    affected = access_control.users_with_role(db, role_key)
    access_control.bump_versions(db, affected)
    access_control.log_change(
        db, current.username, "role", role_key, "修改角色权限",
        before=before,
        after=json.dumps(access_control.role_payload(db, row), ensure_ascii=False, default=str),
    )
    db.commit()
    db.refresh(row)
    _invalidate_field_cache()
    _log(
        db,
        current,
        "修改角色权限",
        f"角色 {row.name}",
        f"权限 {len(row.permissions or [])} 项，影响账号 {len(affected)} 个",
        request,
    )
    data = access_control.role_payload(db, row)
    data["affected_users"] = len(affected)
    return data


@router.delete("/roles/{role_key}", summary="删除自定义角色")
def delete_role(
    role_key: str,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    access_control.ensure_templates(db)
    row = access_control.role_row(db, role_key)
    if not row:
        raise HTTPException(status_code=404, detail="角色不存在")
    if row.is_system:
        raise HTTPException(status_code=400, detail="系统内置角色不能删除，可停用或调整权限")
    used = access_control.users_with_role(db, role_key)
    if used:
        raise HTTPException(status_code=400, detail=f"仍有 {len(used)} 个账号使用该角色，请先调整账号角色")
    db.delete(row)
    access_control.log_change(db, current.username, "role", role_key, "删除自定义角色")
    db.commit()
    _invalidate_field_cache()
    _log(db, current, "删除角色", f"角色 {row.name}", "自定义角色已删除", request)
    return {"ok": True}


@router.get("/users/{user_id}", summary="账号有效权限与授权明细")
def user_access(
    user_id: int,
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    data = access_control.access_snapshot(db, user)
    data["roles"] = [
        access_control.role_payload(db, row)
        for row in access_control.ensure_templates(db)
        if row.role_key in data["role_keys"]
    ]
    return data


@router.get("/users/{user_id}/preview", summary="预览指定账号的最终有效权限与菜单（只读）")
def preview_user_access(
    user_id: int,
    db: Session = Depends(get_db),
):
    """管理员查看指定账号「如果以该身份请求」会得到的有效权限与菜单。

    只读取并返回计算结果：不签发令牌、不改变当前登录身份、不绕过任何真实权限校验；
    真正的接口访问仍由该账号自己的凭证按同一套 access_control 规则判定。
    """
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    access_control.ensure_templates(db)
    snapshot = access_control.access_snapshot(db, user)
    perms = set(snapshot["permissions"])

    def allowed(permission: str) -> bool:
        return "*" in perms or permission in perms

    pages = []
    for group in snapshot["menu"]:
        for page in group["pages"]:
            allowed_actions = [
                action for action in page.get("actions", []) if allowed(action["permission"])
            ]
            pages.append(
                {
                    "name": page["name"],
                    "title": page["title"],
                    "group": group["name"],
                    "perm": page.get("perm", ""),
                    "perms_any": page.get("perms_any", []),
                    "allowed_actions": allowed_actions,
                }
            )
    grants = snapshot["grants"]
    expiry = access_control.next_grant_expiry(db, user.id)
    return {
        "preview": True,
        "readonly": True,
        "impersonation": False,
        "generated_at": datetime.now().isoformat(),
        "user_id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "is_active": bool(user.is_active),
        "role_keys": snapshot["role_keys"],
        "primary_role": snapshot["primary_role"],
        "permissions": snapshot["permissions"],
        "data_scope": snapshot["data_scope"],
        "perm_version": snapshot["perm_version"],
        "menu": snapshot["menu"],
        "centers": snapshot.get("centers", []),
        "pages": pages,
        "page_count": len(pages),
        "group_count": len(snapshot["menu"]),
        "grants": grants,
        "denied_permissions": [
            row["permission"] for row in grants if row["effect"] == "deny" and not row["expired"]
        ],
        "expired_grants": [row for row in grants if row.get("expired")],
        "next_expiry": expiry.isoformat() if expiry else None,
    }


@router.put("/users/{user_id}/roles", summary="分配多角色")
def update_user_roles(
    user_id: int,
    payload: UserRolesIn,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    access_control.ensure_templates(db)
    keys = [key for key in dict.fromkeys(payload.role_keys) if key and key != user.role]
    for key in keys:
        if not access_control.role_row(db, key):
            raise HTTPException(status_code=400, detail=f"角色 {key} 不存在")
    before = access_control.role_keys_for_user(db, user)
    for binding in db.scalars(select(UserRoleBinding).where(UserRoleBinding.user_id == user.id)).all():
        db.delete(binding)
    # 先落库删除旧绑定，再插入新绑定：同一事务里 SQLAlchemy 可能先 INSERT 后 DELETE，
    # 重新分配已存在的角色时会触发 (user_id, role_key) 唯一约束。
    db.flush()
    for key in keys:
        db.add(UserRoleBinding(user_id=user.id, role_key=key, created_by=current.username))
    access_control.bump_versions(db, [user])
    access_control.log_change(
        db, current.username, "user", user.username, "分配多角色",
        before=",".join(before), after=",".join([user.role] + keys),
    )
    db.commit()
    _invalidate_field_cache()
    _log(db, current, "分配多角色", f"用户 {user.username}", "角色：" + "、".join([user.role] + keys), request)
    return access_control.access_snapshot(db, user)


@router.put("/users/{user_id}/grants", summary="用户单独授权/回收（支持有效期）")
def update_user_grants(
    user_id: int,
    payload: UserGrantsIn,
    request: Request,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    before = access_control.grants_payload(db, user.id)
    checked = []
    for grant in payload.grants:
        permission = access_control.validate_permissions([grant.permission])
        if not permission:
            continue
        if "*" in permission:
            raise HTTPException(status_code=400, detail="不能对账号直接授予全部权限")
        effect = (grant.effect or "allow").strip()
        if effect not in ("allow", "deny"):
            raise HTTPException(status_code=400, detail="授权类型只能是 allow 或 deny")
        checked.append((permission[0], effect, grant.expires_at, grant.reason))
    for row in db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == user.id)).all():
        db.delete(row)
    for permission, effect, expires_at, reason in checked:
        db.add(
            UserPermissionGrant(
                user_id=user.id,
                permission=permission,
                effect=effect,
                expires_at=expires_at,
                reason=reason,
                granted_by=current.username,
            )
        )
    access_control.bump_versions(db, [user])
    access_control.log_change(
        db, current.username, "user", user.username, "调整账号单独授权",
        before=json.dumps(before, ensure_ascii=False, default=str),
        after=json.dumps(
            [{"permission": p, "effect": e, "expires_at": str(x or "")} for p, e, x, _ in checked],
            ensure_ascii=False,
        ),
    )
    db.commit()
    _invalidate_field_cache()
    _log(db, current, "调整单独授权", f"用户 {user.username}", f"共 {len(checked)} 条用户级授权", request)
    return access_control.access_snapshot(db, user)


@router.get("/change-logs", summary="权限变更记录")
def change_logs(
    target: str = Query(""),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    stmt = select(PermissionChangeLog).order_by(PermissionChangeLog.id.desc()).limit(limit)
    if target:
        stmt = stmt.where(PermissionChangeLog.target == target)
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": row.id,
                "actor": row.actor,
                "target_type": row.target_type,
                "target": row.target,
                "change": row.change,
                "before": row.before_json,
                "after": row.after_json,
                "reason": row.reason,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    }
