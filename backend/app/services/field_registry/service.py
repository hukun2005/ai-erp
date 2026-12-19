"""字段注册中心服务：同步目录、按用户权限裁剪字段、维护字段权限。

设计要点：
1. 目录来自 `catalog.py`（代码），数据库只保存「已审核的发布结果」；
2. 同步是幂等的，且不会覆盖管理员改过的标签/说明/启停状态；
3. 六维权限 = 字段默认能力 ∩ 角色权限行 ∩ 用户权限行，敏感字段还要先过系统基线；
4. 定义与权限结果都有短 TTL 进程缓存，写入即失效，避免每个字段查一次库。
"""
from __future__ import annotations

import time
from typing import Dict, Iterable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    BusinessFieldAlias,
    BusinessFieldDefinition,
    BusinessFieldPermission,
    BusinessFieldRegistryVersion,
    User,
)
from ...permissions import (
    can_manage_view_config,
    effective_role_keys,
    has_permission,
    sensitive_baseline_ok,
    sensitive_baseline_ok_for_user,
    user_has_permission,
)
from . import catalog

TENANT_DEFAULT = "default"
CAP_KEYS = ("view", "edit", "print", "export", "filter", "sort")
CAP_COLUMNS = {
    "view": "can_view",
    "edit": "can_edit",
    "print": "can_print",
    "export": "can_export",
    "filter": "can_filter",
    "sort": "can_sort",
}
# 同步时覆盖的「结构型」属性；label / description / enabled 属于管理员可改内容，不覆盖
STRUCTURAL_KEYS = (
    "business_object",
    "field_type",
    "group_key",
    "group_label",
    "source",
    "scope",
    "sensitive",
    "sensitive_group",
    "listable",
    "detailable",
    "printable",
    "exportable",
    "filterable",
    "sortable",
    "searchable",
    "aggregatable",
    "editable",
    "is_custom_field",
    "is_required",
    "permission_code",
    "status",
    "unavailable_reason",
    "format",
    "enum_options",
    "default_width",
    "align",
    "sort_order",
)

CACHE_TTL = 30.0
_DEF_CACHE: Dict[tuple, tuple] = {}
_PERM_CACHE: Dict[tuple, tuple] = {}
_ALIAS_CACHE: Dict[tuple, tuple] = {}


def tenant_of(user: Optional[User]) -> str:
    return getattr(user, "tenant_id", "") or TENANT_DEFAULT


def invalidate_cache() -> None:
    _DEF_CACHE.clear()
    _PERM_CACHE.clear()
    _ALIAS_CACHE.clear()
    # 字段权限变化会改变「生效视图」的可见列，顺带清掉视图缓存；
    # 延迟导入避免与 view_config 形成循环依赖。
    try:
        from ..view_config import service as view_service

        view_service.invalidate_cache()
    except Exception:  # noqa: BLE001 缓存清理失败不影响主流程
        pass


def _cache_get(cache: Dict[tuple, tuple], key: tuple):
    hit = cache.get(key)
    if not hit:
        return None
    if time.time() - hit[0] > CACHE_TTL:
        cache.pop(key, None)
        return None
    return hit[1]


def _cache_set(cache: Dict[tuple, tuple], key: tuple, value):
    cache[key] = (time.time(), value)
    return value


def _definition_dict(row: BusinessFieldDefinition) -> dict:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "module_key": row.module_key,
        "business_object": row.business_object,
        "field_key": row.field_key,
        "label": row.label,
        "field_type": row.field_type,
        "group_key": row.group_key,
        "group_label": row.group_label,
        "source": row.source,
        "description": row.description,
        "scope": row.scope,
        "sensitive": bool(row.sensitive),
        "sensitive_group": row.sensitive_group,
        "listable": bool(row.listable),
        "detailable": bool(row.detailable),
        "printable": bool(row.printable),
        "exportable": bool(row.exportable),
        "filterable": bool(row.filterable),
        "sortable": bool(row.sortable),
        "searchable": bool(row.searchable),
        "aggregatable": bool(row.aggregatable),
        "editable": bool(row.editable),
        "is_custom_field": bool(row.is_custom_field),
        "is_required": bool(row.is_required),
        "permission_code": row.permission_code,
        "status": row.status,
        "unavailable_reason": row.unavailable_reason,
        "format": row.format,
        "enum_options": list(row.enum_options or []),
        "default_width": row.default_width,
        "align": row.align,
        "sort_order": row.sort_order,
        "enabled": bool(row.enabled),
        "registry_version": row.registry_version,
        "catalog_version": catalog.field_catalog_version(),
    }


def sync_registry(
    db: Session, operator: str = "system", tenant_id: str = TENANT_DEFAULT
) -> dict:
    """把代码目录同步进注册表：新增入库、结构变化更新、目录已删除的字段停用。"""
    latest = db.scalar(
        select(func.max(BusinessFieldRegistryVersion.version)).where(
            BusinessFieldRegistryVersion.tenant_id == tenant_id
        )
    )
    version = int(latest or 0) + 1
    existing = {
        (row.module_key, row.field_key): row
        for row in db.scalars(
            select(BusinessFieldDefinition).where(BusinessFieldDefinition.tenant_id == tenant_id)
        ).all()
    }
    created = updated = unchanged = 0
    for index, item in enumerate(catalog.FIELDS):
        key = (item["module_key"], item["field_key"])
        row = existing.get(key)
        payload = dict(item)
        payload["sort_order"] = index
        if row is None:
            db.add(
                BusinessFieldDefinition(
                    tenant_id=tenant_id,
                    enabled=True,
                    registry_version=version,
                    **{
                        k: v
                        for k, v in payload.items()
                        if k not in ("label", "description")
                    },
                    label=payload["label"],
                    description=payload["description"],
                )
            )
            created += 1
            continue
        changed = False
        for name in STRUCTURAL_KEYS:
            if getattr(row, name) != payload[name]:
                setattr(row, name, payload[name])
                changed = True
        if changed:
            row.registry_version = version
            updated += 1
        else:
            unchanged += 1

    catalog_keys = {(item["module_key"], item["field_key"]) for item in catalog.FIELDS}
    for key, row in existing.items():
        if key not in catalog_keys and row.enabled:
            row.enabled = False
            row.registry_version = version
            updated += 1

    if created or updated:
        db.add(
            BusinessFieldRegistryVersion(
                tenant_id=tenant_id,
                version=version,
                action="sync",
                detail=f"新增 {created} 个字段，更新 {updated} 个，未变 {unchanged} 个",
                operator=operator,
            )
        )
    db.commit()
    invalidate_cache()
    return {
        "version": version,
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "total": len(catalog.FIELDS),
    }


def ensure_registry(db: Session, tenant_id: str = TENANT_DEFAULT) -> int:
    """启动时调用：注册表为空则同步一次，返回已启用字段数。"""
    count = db.scalar(
        select(func.count()).select_from(BusinessFieldDefinition).where(
            BusinessFieldDefinition.tenant_id == tenant_id
        )
    ) or 0
    if not count:
        sync_registry(db, operator="startup", tenant_id=tenant_id)
        count = db.scalar(
            select(func.count()).select_from(BusinessFieldDefinition).where(
                BusinessFieldDefinition.tenant_id == tenant_id
            )
        ) or 0
    return int(count)


def _ensure_seeded(db: Session, tenant_id: str) -> None:
    """注册表为空时按代码目录建一次；不覆盖任何已有记录。"""
    count = db.scalar(
        select(func.count()).select_from(BusinessFieldDefinition).where(
            BusinessFieldDefinition.tenant_id == tenant_id
        )
    ) or 0
    if not count:
        sync_registry(db, operator="lazy", tenant_id=tenant_id)


def definitions(
    db: Session, tenant_id: str, module_key: Optional[str] = None, only_enabled: bool = True
) -> List[dict]:
    signature = catalog.field_catalog_version()
    key = ("defs", tenant_id, module_key or "*", int(only_enabled), signature)
    cached = _cache_get(_DEF_CACHE, key)
    if cached is not None:
        return cached
    # 空库惰性初始化：保证「没有任何配置」时页面/打印仍能按目录默认值工作
    _ensure_seeded(db, tenant_id)
    stmt = select(BusinessFieldDefinition).where(BusinessFieldDefinition.tenant_id == tenant_id)
    if module_key:
        stmt = stmt.where(BusinessFieldDefinition.module_key == module_key)
    if only_enabled:
        stmt = stmt.where(BusinessFieldDefinition.enabled == True)  # noqa: E712
    rows = db.scalars(
        stmt.order_by(
            BusinessFieldDefinition.module_key,
            BusinessFieldDefinition.sort_order,
            BusinessFieldDefinition.id,
        )
    ).all()
    return _cache_set(_DEF_CACHE, key, [_definition_dict(row) for row in rows])


def permission_rows(db: Session, tenant_id: str) -> Dict[tuple, dict]:
    # 权限行签名为变化检测键：其它进程/管理员修改字段权限后缓存立即失效，
    # 不再依赖 30 秒 TTL 才能生效。
    count, max_id, latest = db.execute(
        select(
            func.count(BusinessFieldPermission.id),
            func.max(BusinessFieldPermission.id),
            func.max(BusinessFieldPermission.updated_at),
        ).where(BusinessFieldPermission.tenant_id == tenant_id)
    ).one()
    key = (
        "perms",
        tenant_id,
        catalog.field_catalog_version(),
        int(count or 0),
        int(max_id or 0),
        latest.isoformat() if latest else None,
    )
    cached = _cache_get(_PERM_CACHE, key)
    if cached is not None:
        return cached
    rows = db.scalars(
        select(BusinessFieldPermission).where(BusinessFieldPermission.tenant_id == tenant_id)
    ).all()
    data: Dict[tuple, dict] = {}
    for row in rows:
        data[(row.module_key, row.field_key, row.subject_type, row.subject)] = {
            "can_view": bool(row.can_view),
            "can_edit": bool(row.can_edit),
            "can_print": bool(row.can_print),
            "can_export": bool(row.can_export),
            "can_filter": bool(row.can_filter),
            "can_sort": bool(row.can_sort),
            "locked": bool(row.locked),
        }
    return _cache_set(_PERM_CACHE, key, data)


def _find_row(rows: Dict[tuple, dict], module_key: str, field_key: str, subject_type: str, subject: str):
    for candidate in (
        (module_key, field_key),
        (module_key, ""),
        ("", field_key),
        ("", ""),
    ):
        hit = rows.get((candidate[0], candidate[1], subject_type, subject))
        if hit is not None:
            return hit
    return None


def caps_for(user: User, field: dict, rows: Dict[tuple, dict]) -> dict:
    """计算当前用户对某字段的六维权限；敏感字段先过系统基线，失败关闭。

    - 敏感字段基线按「最终有效权限」判定（用户级 deny / 多角色授权同样生效）；
    - 多角色：逐角色用各自字段配置收紧后取并集（与角色权限并集一致）；
    - 用户级字段配置再在此基础上收紧（只能收紧，不能放宽）；
    - 任一角色或用户级配置 locked 时该字段保持锁定。
    """
    caps = {
        "view": bool(field.get("listable") or field.get("detailable") or field.get("printable")),
        "print": bool(field.get("printable")),
        "export": bool(field.get("exportable")),
        "filter": bool(field.get("filterable")),
        "sort": bool(field.get("sortable")),
        "edit": bool(field.get("editable")),
        "locked": False,
    }

    if field.get("sensitive") and not sensitive_baseline_ok_for_user(
        user, field.get("sensitive_group", "")
    ):
        closed = {name: False for name in CAP_KEYS}
        closed["locked"] = False
        return closed

    role_keys = effective_role_keys(user)
    merged = {name: False for name in CAP_KEYS}
    locked = False
    for role_key in role_keys:
        role_row = _find_row(rows, field["module_key"], field["field_key"], "role", role_key)
        role_caps = dict(caps)
        if role_row is not None:
            for name in CAP_KEYS:
                role_caps[name] = role_caps[name] and bool(role_row[CAP_COLUMNS[name]])
            locked = locked or bool(role_row["locked"])
        for name in CAP_KEYS:
            merged[name] = merged[name] or role_caps[name]
    if not role_keys:
        merged = dict(caps)
    user_row = _find_row(rows, field["module_key"], field["field_key"], "user", user.username)
    if user_row is not None:
        for name in CAP_KEYS:
            merged[name] = merged[name] and bool(user_row[CAP_COLUMNS[name]])
        locked = locked or bool(user_row["locked"])
    merged["locked"] = locked
    return merged


ALIAS_LEVELS = ("enterprise", "department", "position", "personal")


def alias_map(db: Session, user: User, module_key: str) -> Dict[str, str]:
    """字段显示名称：按 企业 → 部门 → 岗位 → 个人 逐层覆盖，返回 field_key → 显示名。

    只覆盖 label 文案，field_key / source / 权限完全不变，改名不能成为提权通道。
    """
    tenant = tenant_of(user)
    key = (
        "alias",
        tenant,
        user.username,
        user.department or "",
        user.position or "",
        module_key,
        catalog.field_catalog_version(),
    )
    cached = _cache_get(_ALIAS_CACHE, key)
    if cached is not None:
        return cached
    rows = db.scalars(
        select(BusinessFieldAlias)
        .where(BusinessFieldAlias.tenant_id == tenant)
        .where(BusinessFieldAlias.module_key == module_key)
    ).all()
    result: Dict[str, str] = {}
    chain = (
        ("enterprise", ""),
        ("department", user.department or ""),
        ("position", user.position or ""),
        ("personal", user.username),
    )
    for level_type, level_key in chain:
        for row in rows:
            if row.level_type != level_type:
                continue
            if (row.level_key or "") != level_key:
                continue
            alias = (row.alias or "").strip()
            if alias:
                result[row.field_key] = alias
    return _cache_set(_ALIAS_CACHE, key, result)


def user_fields(
    db: Session,
    user: User,
    module_key: str,
    scope: Optional[str] = None,
    capability: str = "view",
) -> List[dict]:
    """当前用户在某模块下可见（且具备指定能力）的字段。"""
    _ensure_effective_context(db, user)
    rows = permission_rows(db, tenant_of(user))
    aliases = alias_map(db, user, module_key)
    result = []
    for field in definitions(db, tenant_of(user), module_key):
        if scope and field["scope"] != scope:
            continue
        if field["status"] != "available":
            # 待接入字段永远不进入可用字段列表（界面另有待接入清单）
            continue
        caps = caps_for(user, field, rows)
        if not caps.get(capability):
            continue
        alias = aliases.get(field["field_key"], "")
        result.append(
            {
                **field,
                "default_label": field["label"],
                "label": alias or field["label"],
                "alias": alias,
                "permissions": caps,
                "locked": caps["locked"],
            }
        )
    return result


def _ensure_effective_context(db: Session, user: User) -> None:
    """按需把最终有效权限/角色快照挂到用户对象，兼容未经 get_current_user 的直接调用。"""
    if getattr(user, "_effective_permissions", None) is not None:
        return
    try:
        from .. import access_control

        access_control.attach_effective_context(db, user)
    except Exception:  # noqa: BLE001 上下文解析失败时保留按主角色判定的旧行为
        pass


def pending_fields(
    db: Session, module_key: str = "", tenant_id: str = TENANT_DEFAULT
) -> List[dict]:
    """待接入字段：数据源暂缺，界面展示原因，不参与任何页面/打印/导出。"""
    _ensure_seeded(db, tenant_id)
    rows = definitions(db, tenant_id, module_key or None, only_enabled=False)
    return [row for row in rows if row["status"] != "available"]


def list_aliases(db: Session, user: User, module_key: str) -> List[dict]:
    """当前租户某模块的别名配置 + 解析后的最终显示名。"""
    tenant = tenant_of(user)
    resolved = alias_map(db, user, module_key)
    rows = db.scalars(
        select(BusinessFieldAlias)
        .where(BusinessFieldAlias.tenant_id == tenant)
        .where(BusinessFieldAlias.module_key == module_key)
        .order_by(BusinessFieldAlias.field_key, BusinessFieldAlias.id)
    ).all()
    return [
        {
            "id": row.id,
            "module_key": row.module_key,
            "field_key": row.field_key,
            "level_type": row.level_type,
            "level_key": row.level_key,
            "alias": row.alias,
            "display_label": resolved.get(row.field_key, ""),
            "updated_by": row.updated_by,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


def set_alias(db: Session, user: User, payload: dict) -> dict:
    """设置/恢复字段显示名；alias 传空即删除该层配置（恢复上级或系统名称）。"""
    module_key = str(payload.get("module_key") or "")
    field_key = str(payload.get("field_key") or "")
    if not catalog.field_of(module_key, field_key):
        raise ValueError("字段未注册，不能改名")
    level_type = str(payload.get("level_type") or "personal")
    if level_type not in ALIAS_LEVELS:
        raise ValueError("level_type 只能是 enterprise / department / position / personal")
    level_key = str(payload.get("level_key") or "").strip()
    tenant = tenant_of(user)
    if level_type == "personal":
        level_key = user.username
    elif level_type == "enterprise":
        if not user_has_permission(user, "field:permission:manage") and not user_has_permission(
            user, "user:manage"
        ):
            raise PermissionError("只有企业管理员可以维护企业级字段名称")
        level_key = ""
    else:
        if not user_has_permission(user, "view:config:manage") and not user_has_permission(
            user, "user:manage"
        ):
            raise PermissionError("当前角色不能维护部门/岗位字段名称")
        if not level_key:
            level_key = (user.department if level_type == "department" else user.position) or ""
        if not level_key:
            raise ValueError("请填写部门或岗位名称")
        if not user_has_permission(user, "user:manage"):
            own = user.department if level_type == "department" else user.position
            if own != level_key:
                raise PermissionError("只能维护自己所属部门/岗位的字段名称")
    alias = str(payload.get("alias") or "").strip()[:40]
    row = db.scalar(
        select(BusinessFieldAlias)
        .where(BusinessFieldAlias.tenant_id == tenant)
        .where(BusinessFieldAlias.module_key == module_key)
        .where(BusinessFieldAlias.field_key == field_key)
        .where(BusinessFieldAlias.level_type == level_type)
        .where(BusinessFieldAlias.level_key == level_key)
    )
    if not alias:
        if row:
            db.delete(row)
            db.commit()
            invalidate_cache()
        return {"module_key": module_key, "field_key": field_key, "alias": "", "reset": True}
    if row is None:
        row = BusinessFieldAlias(
            tenant_id=tenant,
            module_key=module_key,
            field_key=field_key,
            level_type=level_type,
            level_key=level_key,
        )
        db.add(row)
    row.alias = alias
    row.updated_by = user.username
    db.commit()
    invalidate_cache()
    return {
        "module_key": module_key,
        "field_key": field_key,
        "level_type": level_type,
        "level_key": level_key,
        "alias": alias,
        "reset": False,
    }


def user_field_map(db: Session, user: User, module_key: str) -> Dict[str, dict]:
    return {item["field_key"]: item for item in user_fields(db, user, module_key)}


def module_access(user: User, module_key: str) -> bool:
    module = catalog.module_of(module_key)
    if not module:
        return False
    return user_has_permission(user, module["permission"])


def narrow_record(
    db: Session,
    user: User,
    module_key: str,
    record: dict,
    item_field: str = "items",
) -> dict:
    """按字段查看权限裁剪一条已序列化的业务记录。

    既有列表/详情接口也要走这里：页面隐藏字段只是表象，后端不能把无权字段
    返回给前端。`id` / `product_id` 这类关联主键始终保留，避免前端操作失联。
    """
    allowed = user_field_map(db, user, module_key)
    result = {
        key: value
        for key, value in record.items()
        if key in ("id", "product_id") or (key in allowed and allowed[key]["permissions"]["view"])
    }
    if item_field in record and isinstance(record.get(item_field), list):
        items = []
        for line in record[item_field]:
            cleaned = {
                key: value
                for key, value in line.items()
                if key in ("id", "product_id", "bom_id", "order_id")
            }
            for key, value in line.items():
                field = allowed.get("item." + key)
                if field and field["permissions"]["view"]:
                    cleaned[key] = value
            items.append(cleaned)
        result[item_field] = items
    return result


def modules_for_user(db: Session, user: User) -> List[dict]:
    result = []
    _ensure_effective_context(db, user)
    for module in catalog.MODULES:
        if not user_has_permission(user, module["permission"]):
            continue
        fields = user_fields(db, user, module["key"])
        if not fields:
            continue
        item_groups = []
        for field in fields:
            label = field["group_label"]
            if label not in item_groups:
                item_groups.append(label)
        result.append(
            {
                **module,
                "field_count": len(fields),
                "listable_count": len([f for f in fields if f["listable"]]),
                "printable_count": len([f for f in fields if f["printable"]]),
                "pending_count": len(
                    [
                        item
                        for item in catalog.pending_fields(module["key"])
                    ]
                ),
                "item_scope": bool(module.get("item_scope")),
                "groups": item_groups,
            }
        )
    return result


def update_field(
    db: Session,
    module_key: str,
    field_key: str,
    payload: dict,
    operator: str,
    tenant_id: str = TENANT_DEFAULT,
) -> dict:
    row = db.scalar(
        select(BusinessFieldDefinition)
        .where(BusinessFieldDefinition.tenant_id == tenant_id)
        .where(BusinessFieldDefinition.module_key == module_key)
        .where(BusinessFieldDefinition.field_key == field_key)
    )
    if not row:
        raise KeyError("字段不存在或未注册")
    editable = {
        "label",
        "description",
        "enabled",
        "default_width",
        "align",
        "listable",
        "detailable",
        "printable",
        "exportable",
        "filterable",
        "sortable",
        "aggregatable",
    }
    changed = []
    for name, value in payload.items():
        if name not in editable:
            continue
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed.append(name)
    if changed:
        db.add(
            BusinessFieldRegistryVersion(
                tenant_id=tenant_id,
                version=int(row.registry_version or 1) + 1,
                action="update_field",
                detail=f"{module_key}.{field_key} 修改 {', '.join(changed)}",
                operator=operator,
            )
        )
        row.registry_version = int(row.registry_version or 1) + 1
        db.commit()
        invalidate_cache()
    return _definition_dict(row)


def list_permission_rows(
    db: Session, tenant_id: str = TENANT_DEFAULT, module_key: str = ""
) -> List[dict]:
    stmt = select(BusinessFieldPermission).where(BusinessFieldPermission.tenant_id == tenant_id)
    if module_key:
        stmt = stmt.where(BusinessFieldPermission.module_key == module_key)
    rows = db.scalars(stmt.order_by(BusinessFieldPermission.module_key, BusinessFieldPermission.field_key)).all()
    return [
        {
            "id": row.id,
            "module_key": row.module_key,
            "field_key": row.field_key,
            "subject_type": row.subject_type,
            "subject": row.subject,
            "can_view": bool(row.can_view),
            "can_edit": bool(row.can_edit),
            "can_print": bool(row.can_print),
            "can_export": bool(row.can_export),
            "can_filter": bool(row.can_filter),
            "can_sort": bool(row.can_sort),
            "locked": bool(row.locked),
            "updated_by": row.updated_by,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


def upsert_permission(
    db: Session,
    payload: dict,
    operator: str,
    tenant_id: str = TENANT_DEFAULT,
) -> dict:
    module_key = str(payload.get("module_key") or "")
    field_key = str(payload.get("field_key") or "")
    subject_type = str(payload.get("subject_type") or "role")
    subject = str(payload.get("subject") or "")
    if subject_type not in ("role", "user"):
        raise ValueError("subject_type 只能是 role 或 user")
    if not subject:
        raise ValueError("请指定角色或用户")
    if field_key:
        module = module_key or ""
        if not module:
            for item in catalog.FIELDS:
                if item["field_key"] == field_key:
                    module = item["module_key"]
                    break
        if not catalog.field_of(module, field_key):
            raise ValueError("字段未注册，不能配置权限")
        module_key = module
    row = db.scalar(
        select(BusinessFieldPermission)
        .where(BusinessFieldPermission.tenant_id == tenant_id)
        .where(BusinessFieldPermission.module_key == module_key)
        .where(BusinessFieldPermission.field_key == field_key)
        .where(BusinessFieldPermission.subject_type == subject_type)
        .where(BusinessFieldPermission.subject == subject)
    )
    if row is None:
        row = BusinessFieldPermission(
            tenant_id=tenant_id,
            module_key=module_key,
            field_key=field_key,
            subject_type=subject_type,
            subject=subject,
        )
        db.add(row)
    for name in ("can_view", "can_edit", "can_print", "can_export", "can_filter", "can_sort", "locked"):
        if name in payload and payload[name] is not None:
            setattr(row, name, bool(payload[name]))
    row.updated_by = operator
    db.add(
        BusinessFieldRegistryVersion(
            tenant_id=tenant_id,
            version=int(time.time() * 1000),
            action="field_permission",
            detail=f"{module_key or '*'}.{field_key or '*'} → {subject_type}:{subject}",
            operator=operator,
        )
    )
    db.commit()
    invalidate_cache()
    return {
        "module_key": row.module_key,
        "field_key": row.field_key,
        "subject_type": row.subject_type,
        "subject": row.subject,
        "can_view": bool(row.can_view),
        "can_print": bool(row.can_print),
        "can_export": bool(row.can_export),
        "can_filter": bool(row.can_filter),
        "can_sort": bool(row.can_sort),
        "can_edit": bool(row.can_edit),
        "locked": bool(row.locked),
    }


def delete_permission(
    db: Session,
    permission_id: int,
    operator: str,
    tenant_id: str = TENANT_DEFAULT,
) -> bool:
    row = db.get(BusinessFieldPermission, permission_id)
    if not row or row.tenant_id != tenant_id:
        return False
    db.delete(row)
    db.add(
        BusinessFieldRegistryVersion(
            tenant_id=tenant_id,
            version=int(time.time() * 1000),
            action="field_permission_delete",
            detail=f"{row.module_key or '*'}.{row.field_key or '*'} ← {row.subject_type}:{row.subject}",
            operator=operator,
        )
    )
    db.commit()
    invalidate_cache()
    return True


def registry_versions(db: Session, tenant_id: str = TENANT_DEFAULT, limit: int = 50) -> List[dict]:
    rows = db.scalars(
        select(BusinessFieldRegistryVersion)
        .where(BusinessFieldRegistryVersion.tenant_id == tenant_id)
        .order_by(BusinessFieldRegistryVersion.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "version": row.version,
            "action": row.action,
            "detail": row.detail,
            "operator": row.operator,
            "created_at": row.created_at,
        }
        for row in rows
    ]
