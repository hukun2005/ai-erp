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

from .. import nav, nav_mapping
from ..models import (
    DataScopeRule,
    PermissionChangeLog,
    RoleTemplate,
    User,
    UserPermissionGrant,
    UserRoleBinding,
)
from ..permissions import (
    ALL_PERMISSIONS,
    ROLE_DEFINITIONS,
    permissions_for,
    replace_role_overrides,
)

SYSTEM_ADMIN_ROLE = "admin"

# 数据范围资源；与 permissions/scoping 的角色默认范围共同构成「最终有效数据范围」。
SCOPE_RESOURCES = ("sales", "purchase", "inventory", "customer", "supplier", "bom")
# 新纳入数据范围的资源默认仍为全部可见，只有管理员显式配置后才收紧，
# 避免给既有角色（销售/生产等已有 bom:view）带来不可见回归。
RESOURCE_DEFAULT_SCOPE = {"bom": "all", "supplier": "all"}
SCOPE_TYPES = ("all", "own", "department", "warehouse", "customer", "supplier")
# 多角色且多个角色都配置了显式规则时，取最宽松的一条（与角色权限并集保持一致）；
# all 最宽，own 最窄，部门/指定对象介于两者之间。
_SCOPE_RANK = {"all": 0, "department": 1, "warehouse": 2, "customer": 2, "supplier": 2, "own": 3}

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


def cleanup_orphan_grants(db: Session) -> None:
    """清理历史版本删除账号时可能残留的授权行（SQLite 主键复用会把这些权限
    错误继承给新账号）；只删除孤儿行，绝不触碰现存用户的授权。

    只在启动初始化时调用一次（账号删除接口自身已同步清理授权行）。禁止放回
    ensure_templates 这类请求热路径：无条件 DELETE 会让每次 /auth/menus、/auth/me
    都去抢写锁，SQLite 并发下直接触发 database is locked，PostgreSQL 也会产生
    无意义写放大与行锁竞争。
    """
    from sqlalchemy import delete

    db.execute(delete(UserRoleBinding).where(~UserRoleBinding.user_id.in_(select(User.id))))
    db.execute(delete(UserPermissionGrant).where(~UserPermissionGrant.user_id.in_(select(User.id))))


def ensure_templates(db: Session) -> List[RoleTemplate]:
    """首次使用时把代码内置角色写入可编辑模板表；已有记录不覆盖（只读热路径）。"""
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
    """最终有效权限：多角色权限并集 + 用户级 allow − 用户级 deny。

    - deny 永远优先：即使账号拥有通配权限（admin/owner），用户级 deny 也会收回对应权限；
    - 通配角色在没有任何 deny 时返回 ``["*"]``（兼容既有调用方），
      存在 deny 时枚举为「全部已知权限 − deny」，避免 ``"*"`` 绕过用户级限制；
    - effect 只认 ``allow`` / ``deny``，其他脏值按 deny 处理（失败关闭）；
    - 每次调用直读数据库并过滤过期授权，授权到期后下一次请求立即失效。
    """
    perms: set[str] = set()
    wildcard = False
    for key in role_keys_for_user(db, user):
        role_perms = role_permissions(db, key)
        if "*" in role_perms:
            wildcard = True
            continue
        perms.update(p for p in role_perms if p)
    allow: set[str] = set()
    deny: set[str] = set()
    for grant in _active_grants(db, user.id):
        permission = (grant.permission or "").strip()
        if not permission:
            continue
        if grant.effect == "allow":
            allow.add(permission)
        else:
            deny.add(permission)
    if "*" in allow:
        wildcard = True
    if "*" in deny:
        return []
    if wildcard:
        if not deny:
            return ["*"]
        return sorted(set(ALL_PERMISSIONS) - deny)
    return sorted((perms | {p for p in allow if p != "*"}) - deny)


def has_permission(db: Session, user: User, permission: str) -> bool:
    perms = effective_permissions(db, user)
    return "*" in perms or permission in perms


def effective_data_scope(db: Session, user: User) -> str:
    """兼容旧接口的粗粒度范围：以销售资源最终范围折算为 all/own。

    细粒度（部门/仓库/客户/供应商）范围请使用 ``effective_resource_scope``；
    ``effective_data_scope`` 与 ``scoping.scope_owner`` 共用同一份解析结果，避免
    /auth/me 声明的范围与实际 SQL 过滤不一致。
    """
    rule = effective_resource_scope(db, user, "sales")
    return "all" if rule.get("scope_type") == "all" else "own"


def _parse_ids(raw: str) -> List[int]:
    result: List[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            value = int(part)
        except ValueError:
            continue
        if value > 0 and value not in result:
            result.append(value)
    return result


def _scope_row(db: Session, user: User, subject_type: str, subject: str, resource: str):
    return db.scalar(
        select(DataScopeRule)
        .where(DataScopeRule.tenant_id == (user.tenant_id or "default"))
        .where(DataScopeRule.subject_type == subject_type)
        .where(DataScopeRule.subject == subject)
        .where(DataScopeRule.resource == resource)
    )


def _scope_payload(row: DataScopeRule, source: str) -> dict:
    scope_type = (row.scope_type or "").strip()
    if scope_type not in SCOPE_TYPES:
        # 脏配置失败关闭：按本人负责处理，不能落回 all
        scope_type = "own"
    return {
        "scope_type": scope_type,
        "warehouse_ids": _parse_ids(row.warehouse_ids),
        "customer_ids": _parse_ids(row.customer_ids),
        "supplier_ids": _parse_ids(row.supplier_ids),
        "source": source,
        "subject": row.subject,
    }


def effective_resource_scope(db: Session, user: User, resource: str) -> dict:
    """某资源上的最终有效数据范围（唯一权威实现）。

    优先级：用户级规则（显式配置覆盖） > 角色级规则（多角色取最宽松） >
    角色模板 data_scope 默认值（任一角色 all 即 all）；``bom`` 未显式配置时默认 all。
    """
    user_row = _scope_row(db, user, "user", user.username, resource)
    if user_row is not None:
        return _scope_payload(user_row, "user")
    keys = role_keys_for_user(db, user)
    role_rows = []
    for key in keys:
        row = _scope_row(db, user, "role", key, resource)
        if row is not None:
            role_rows.append(row)
    if role_rows:
        best = min(
            role_rows,
            key=lambda row: _SCOPE_RANK.get((row.scope_type or "").strip(), 99),
        )
        return _scope_payload(best, "role")
    default = RESOURCE_DEFAULT_SCOPE.get(resource)
    if default is None:
        scopes = [role_scope(db, key) for key in keys]
        default = "all" if "all" in scopes else "own"
    return {
        "scope_type": default,
        "warehouse_ids": [],
        "customer_ids": [],
        "supplier_ids": [],
        "source": "default",
        "subject": user.role,
    }


def attach_effective_context(db: Session, user: User) -> None:
    """把当前请求的最终有效权限/范围挂到 User 实例上（非持久化属性）。

    ``get_current_user`` 每次请求调用，供历史 ``user_has_permission(user, ...)``、
    ``scoping.scope_owner(user)``、字段权限基线等内联判断复用，保证与
    ``require_perm`` 的数据库判定一致（多角色 + 用户级授权/回收 + 模板）。
    """
    keys = role_keys_for_user(db, user)
    perms = effective_permissions(db, user)
    user._effective_role_keys = keys
    user._effective_permissions = perms
    user._effective_data_scope = effective_data_scope(db, user)


def next_grant_expiry(db: Session, user_id: int) -> Optional[datetime]:
    """当前仍生效的临时授权中最近的一个到期时间；前端据此安排权限刷新。"""
    now = datetime.now()
    rows = db.scalars(select(UserPermissionGrant).where(UserPermissionGrant.user_id == user_id)).all()
    pending = [row.expires_at for row in rows if row.expires_at is not None and row.expires_at > now]
    return min(pending) if pending else None

def has_explicit_deny(db: Session, user: User, permission: str) -> bool:
    """账号是否存在针对该权限的生效中用户级收回（deny 优先，且不受通配影响）。"""
    now = datetime.now()
    rows = db.scalars(
        select(UserPermissionGrant).where(
            UserPermissionGrant.user_id == user.id,
            UserPermissionGrant.permission == permission,
            UserPermissionGrant.effect == "deny",
        )
    ).all()
    return any(row.expires_at is None or row.expires_at > now for row in rows)


def menu_for_user(db: Session, user: User) -> List[dict]:
    perms = effective_permissions(db, user)
    if "*" in perms:
        return nav.menu_for(lambda _perm: True)
    allowed = set(perms)
    return nav.menu_for(lambda perm: perm in allowed)


def centers_for_user(db: Session, user: User) -> List[dict]:
    """按最终有效权限自动计算业务中心 / 菜单单元可见性与触发权限。

    业务中心标签不再由管理员单独授权：只要拥有该中心映射的任意一项有效业务操作权限
    （含查看权限）即自动显示；权限撤销或临时授权到期后下一次计算立即隐藏。
    """
    perms = effective_permissions(db, user)
    denied = {
        (grant.permission or "").strip()
        for grant in _active_grants(db, user.id)
        if grant.effect != "allow" and (grant.permission or "").strip()
    }
    if "*" in perms:
        return nav_mapping.center_visibility(lambda _perm: True, lambda perm: perm in denied)
    allowed = set(perms)
    return nav_mapping.center_visibility(lambda perm: perm in allowed, lambda perm: perm in denied)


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
        "centers": centers_for_user(db, user),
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
