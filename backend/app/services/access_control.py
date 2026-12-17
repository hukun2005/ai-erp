"""账号角色与细粒度权限：可编辑角色模板、多角色、用户级授权与即时生效。

设计原则：
- 不新建第二套 RBAC：仍使用 `resource:action` 权限键与既有 `require_perm`；
- 代码内置角色只作为初始化与兜底，运行期以 `role_templates` 表为准；
- 用户级 allow/deny 可覆盖角色权限，deny 优先级最高，支持有效期（临时授权）；
- 所有授权判断都读数据库，不做进程内用户缓存，因此撤销权限后下一次请求立即生效；
- 每次变更同时写 `permission_change_logs` 并递增受影响用户的 `perm_version`，
  前端据此刷新菜单缓存，不依赖用户退出重新登录。
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import nav
from ..models import PermissionChangeLog, RoleTemplate, User, UserPermissionGrant, UserRoleBinding
from ..permissions import (
    ALL_PERMISSIONS,
    ROLE_DEFINITIONS,
    permissions_for,
    replace_role_overrides,
)

SYSTEM_ADMIN_ROLE = "admin"

# 15 类初始角色模板；只是初始配置，企业管理员可以继续修改或新增自定义角色
DEFAULT_ROLE_TEMPLATES: Dict[str, dict] = {
    "admin": {
        "name": "系统管理员",
        "color": "#6366f1",
        "description": "系统配置、用户权限与全部业务模块",
        "permissions": ["*"],
        "data_scope": "all",
    },
    "owner": {
        "name": "企业负责人",
        "color": "#7c3aed",
        "description": "查看全部经营数据并审批关键业务",
        "permissions": ["*"],
        "data_scope": "all",
    },
    "sales_manager": {
        "name": "销售经理",
        "color": "#0284c7",
        "description": "销售团队、客户与订单审核",
        "permissions": sorted(
            set(ROLE_DEFINITIONS["sales"]["permissions"])
            | {"sales:approve", "outbound:approve", "report:view", "inventory:view", "consistency:view"}
        ),
        "data_scope": "all",
    },
    "sales": {
        "name": "销售人员",
        "color": "#0ea5e9",
        "description": "客户跟进、报价与销售订单",
        "permissions": list(ROLE_DEFINITIONS["sales"]["permissions"]),
        "data_scope": "own",
    },
    "purchase_manager": {
        "name": "采购经理",
        "color": "#d97706",
        "description": "采购团队、供应商与采购审核",
        "permissions": sorted(
            set(ROLE_DEFINITIONS["purchaser"]["permissions"])
            | {"purchase:approve", "requisition:approve", "report:view", "consistency:view"}
        ),
        "data_scope": "all",
    },
    "purchaser": {
        "name": "采购人员",
        "color": "#f59e0b",
        "description": "采购申请、下单与到货跟进",
        "permissions": list(ROLE_DEFINITIONS["purchaser"]["permissions"]),
        "data_scope": "own",
    },
    "warehouse_manager": {
        "name": "仓库管理员",
        "color": "#059669",
        "description": "仓库作业管理、盘点审核与调拨",
        "permissions": sorted(
            set(ROLE_DEFINITIONS["warehouse"]["permissions"])
            | {"stocktake:approve", "warehouse:manage", "report:view"}
        ),
        "data_scope": "all",
    },
    "warehouse": {
        "name": "仓库操作员",
        "color": "#10b981",
        "description": "收货、上架、出库、调拨与盘点执行",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "inbound:view",
            "inbound:manage",
            "outbound:view",
            "outbound:manage",
            "transfer:view",
            "transfer:manage",
            "stocktake:view",
            "stocktake:manage",
            "bom:view",
            "production:view",
            "document:view",
            "document:print",
            "view:config:view",
            "ai:assist",
        ],
        "data_scope": "all",
    },
    "production_manager": {
        "name": "生产经理",
        "color": "#0f766e",
        "description": "生产计划、排程、领料与生产审批",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "bom:view",
            "bom:manage",
            "production:view",
            "production:manage",
            "production:schedule",
            "production:issue",
            "production:approve",
            "quality:view",
            "consistency:view",
            "report:view",
            "document:view",
            "document:print",
            "view:config:view",
            "ai:assist",
            "ai:insight",
        ],
        "data_scope": "all",
    },
    "production_staff": {
        "name": "生产人员",
        "color": "#14b8a6",
        "description": "生产工单执行、领料、报工与完工",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "bom:view",
            "production:view",
            "production:manage",
            "production:issue",
            "document:view",
            "view:config:view",
        ],
        "data_scope": "own",
    },
    "quality_manager": {
        "name": "质量经理",
        "color": "#0d9488",
        "description": "质量放行、让步接收、报废与 CAPA 审批",
        "permissions": sorted(
            set(ROLE_DEFINITIONS["quality_manager"]["permissions"])
            | {"quality:approve", "report:view", "consistency:manage"}
        ),
        "data_scope": "all",
    },
    "quality": {
        "name": "质检人员",
        "color": "#2dd4bf",
        "description": "来料、过程、成品与出货检验",
        "permissions": list(ROLE_DEFINITIONS["quality"]["permissions"]),
        "data_scope": "all",
    },
    "finance_manager": {
        "name": "财务经理",
        "color": "#8b5cf6",
        "description": "财务核算、资金、发票与财务审批",
        "permissions": sorted(
            set(ROLE_DEFINITIONS["finance"]["permissions"])
            | {"ledger:manage", "period:manage", "bank:manage", "report:view"}
        ),
        "data_scope": "all",
    },
    "finance": {
        "name": "财务人员",
        "color": "#a78bfa",
        "description": "应收应付、发票、资金与总账",
        "permissions": list(ROLE_DEFINITIONS["finance"]["permissions"]),
        "data_scope": "all",
    },
    "staff": {
        "name": "普通员工",
        "color": "#6b7280",
        "description": "查看工作台、商品与库存等基础信息",
        "permissions": [
            "dashboard:view",
            "product:view",
            "inventory:view",
            "document:view",
            "view:config:view",
            "ai:assist",
        ],
        "data_scope": "own",
    },
}


def _template_row(key: str, payload: dict) -> RoleTemplate:
    return RoleTemplate(
        role_key=key,
        name=payload["name"],
        color=payload.get("color", "#6366f1"),
        description=payload.get("description", ""),
        permissions=list(payload.get("permissions", [])),
        data_scope=payload.get("data_scope", "own"),
        is_system=key in ("admin", "owner"),
        is_active=True,
        updated_by="system",
    )


_OVERRIDE_SIGNATURE: Optional[tuple] = None


def _rows_signature(rows: Iterable[RoleTemplate]) -> tuple:
    items = list(rows)
    latest = max((row.updated_at for row in items if row.updated_at), default=None)
    max_id = max((row.id or 0 for row in items), default=0)
    return len(items), max_id, latest.isoformat() if latest else None


def _db_signature(db: Session) -> tuple:
    count, max_id, latest = db.execute(
        select(func.count(RoleTemplate.id), func.max(RoleTemplate.id), func.max(RoleTemplate.updated_at))
    ).one()
    return int(count or 0), int(max_id or 0), latest.isoformat() if latest else None


def _install_overrides(rows: Iterable[RoleTemplate]) -> None:
    """一次性替换全部角色覆盖；inactive/已删除角色不进入覆盖表，避免残留权限。"""
    global _OVERRIDE_SIGNATURE
    items = list(rows)
    active = [row for row in items if row.is_active]
    replace_role_overrides(
        {row.role_key: list(row.permissions or []) for row in active},
        {row.role_key: row.data_scope or "own" for row in active},
    )
    _OVERRIDE_SIGNATURE = _rows_signature(items)


def ensure_templates(db: Session) -> List[RoleTemplate]:
    """首次使用时把代码内置角色写入可编辑模板表；已有记录不覆盖。"""
    rows = list(db.scalars(select(RoleTemplate).order_by(RoleTemplate.id)).all())
    existing = {row.role_key for row in rows}
    created = []
    for key, payload in DEFAULT_ROLE_TEMPLATES.items():
        if key in existing:
            continue
        row = _template_row(key, payload)
        db.add(row)
        created.append(row)
    # 代码里有但模板表缺的历史角色也补进来，避免账号角色无法配置
    for key, payload in ROLE_DEFINITIONS.items():
        if key in existing or key in DEFAULT_ROLE_TEMPLATES:
            continue
        row = _template_row(
            key,
            {
                "name": payload.get("name", key),
                "color": payload.get("color", "#6366f1"),
                "description": payload.get("description", ""),
                "permissions": list(payload.get("permissions", [])),
                "data_scope": payload.get("data_scope", "own"),
            },
        )
        db.add(row)
        created.append(row)
    if created:
        db.commit()
        rows = list(db.scalars(select(RoleTemplate).order_by(RoleTemplate.id)).all())
    _install_overrides(rows)
    return rows


def refresh_overrides(db: Session) -> None:
    """把数据库角色模板同步到进程内权限覆盖表，供历史 has_permission 调用使用。"""
    _install_overrides(db.scalars(select(RoleTemplate)).all())


def refresh_overrides_if_changed(db: Session) -> bool:
    """每个认证请求检查角色模板版本；发现其他实例修改过则重载本进程覆盖。

    返回 True 表示重新加载过。权限路由本身仍直读数据库；这里保证 AI 工具、
    数据范围字段判断等历史 ``has_permission(role)`` 调用也能立即看到新权限。
    """
    if _db_signature(db) == _OVERRIDE_SIGNATURE:
        return False
    refresh_overrides(db)
    return True


def role_row(db: Session, role_key: str) -> Optional[RoleTemplate]:
    return db.scalar(select(RoleTemplate).where(RoleTemplate.role_key == role_key))


def role_permissions(db: Session, role_key: str) -> List[str]:
    row = role_row(db, role_key)
    if row is not None:
        return list(row.permissions or []) if row.is_active else []
    return permissions_for(role_key)


def role_scope(db: Session, role_key: str) -> str:
    row = role_row(db, role_key)
    if row is not None:
        return row.data_scope or "own"
    return ROLE_DEFINITIONS.get(role_key, {}).get("data_scope", "own")


def role_keys_for_user(db: Session, user: User) -> List[str]:
    keys = [user.role] if user.role else []
    for binding in db.scalars(select(UserRoleBinding).where(UserRoleBinding.user_id == user.id)).all():
        if binding.role_key and binding.role_key not in keys:
            keys.append(binding.role_key)
    return keys


def _active_grants(db: Session, user_id: int) -> List[UserPermissionGrant]:
    now = datetime.now()
    rows = db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == user_id)).all()
    return [row for row in rows if row.expires_at is None or row.expires_at > now]


def effective_permissions(db: Session, user: User) -> List[str]:
    """角色权限并集 + 用户级 allow − 用户级 deny；deny 永远优先。"""
    perms: set[str] = set()
    for key in role_keys_for_user(db, user):
        role_perms = role_permissions(db, key)
        if "*" in role_perms:
            return ["*"]
        perms.update(role_perms)
    allow: set[str] = set()
    deny: set[str] = set()
    for grant in _active_grants(db, user.id):
        if grant.effect == "deny":
            deny.add(grant.permission)
        else:
            allow.add(grant.permission)
    if "*" in deny:
        return []
    return sorted((perms | allow) - deny)


def has_permission(db: Session, user: User, permission: str) -> bool:
    perms = effective_permissions(db, user)
    return "*" in perms or permission in perms


def effective_data_scope(db: Session, user: User) -> str:
    scopes = [role_scope(db, key) for key in role_keys_for_user(db, user)]
    return "all" if "all" in scopes else "own"


def menu_for_user(db: Session, user: User) -> List[dict]:
    perms = effective_permissions(db, user)
    if "*" in perms:
        return nav.menu_for(lambda _perm: True)
    allowed = set(perms)
    return nav.menu_for(lambda perm: perm in allowed)


def grants_payload(db: Session, user_id: int) -> List[dict]:
    return [
        {
            "id": row.id,
            "permission": row.permission,
            "effect": row.effect,
            "expires_at": row.expires_at,
            "expired": bool(row.expires_at and row.expires_at <= datetime.now()),
            "reason": row.reason,
            "granted_by": row.granted_by,
            "created_at": row.created_at,
            "label": nav.PERMISSION_LABELS.get(row.permission, row.permission),
        }
        for row in db.scalars(
            select(UserPermissionGrant)
            .where(UserPermissionGrant.user_id == user_id)
            .order_by(UserPermissionGrant.id.desc())
        ).all()
    ]


def access_snapshot(db: Session, user: User) -> dict:
    keys = role_keys_for_user(db, user)
    perms = effective_permissions(db, user)
    return {
        "user_id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role_keys": keys,
        "primary_role": user.role,
        "department": user.department or "",
        "position": user.position or "",
        "permissions": perms,
        "data_scope": effective_data_scope(db, user),
        "perm_version": int(user.perm_version or 1),
        "grants": grants_payload(db, user.id),
        "menu": menu_for_user(db, user),
    }


def log_change(
    db: Session,
    actor: str,
    target_type: str,
    target: str,
    change: str,
    before: str = "",
    after: str = "",
    reason: str = "",
) -> None:
    db.add(
        PermissionChangeLog(
            actor=actor,
            target_type=target_type,
            target=target,
            change=change[:200],
            before_json=before[:2000],
            after_json=after[:2000],
            reason=reason[:200],
        )
    )


def bump_versions(db: Session, users: Iterable[User]) -> None:
    for user in users:
        user.perm_version = int(user.perm_version or 1) + 1


def users_with_role(db: Session, role_key: str) -> List[User]:
    primary = list(db.scalars(select(User).where(User.role == role_key)).all())
    bindings = db.scalars(select(UserRoleBinding).where(UserRoleBinding.role_key == role_key)).all()
    ids = {user.id for user in primary} | {row.user_id for row in bindings}
    if not ids:
        return []
    return list(db.scalars(select(User).where(User.id.in_(ids))).all())


def validate_permissions(permissions: List[str]) -> List[str]:
    """权限键必须存在于系统权限表，`*` 仅允许系统管理员角色使用。"""
    allowed = set(ALL_PERMISSIONS)
    result: List[str] = []
    for perm in permissions or []:
        perm = str(perm or "").strip()
        if not perm:
            continue
        if perm != "*" and perm not in allowed:
            raise HTTPException(status_code=400, detail=f"未知权限键：{perm}")
        if perm not in result:
            result.append(perm)
    return result


def role_payload(db: Session, row: RoleTemplate) -> dict:
    from ..permissions import role_meta

    meta = role_meta(row.role_key)
    return {
        "role": row.role_key,  # 兼容旧页面字段
        "role_key": row.role_key,
        "name": row.name,
        "color": row.color,
        "description": row.description,
        "permissions": list(row.permissions or []),
        "data_scope": row.data_scope,
        "data_scope_name": "全部数据" if row.data_scope == "all" else "仅本人数据",
        "ai_prompts": meta.get("ai_prompts", []),
        "is_system": bool(row.is_system),
        "is_active": bool(row.is_active),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at,
        "user_count": len(users_with_role(db, row.role_key)),
    }
