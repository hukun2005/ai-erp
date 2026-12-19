"""四级业务视图配置：企业 / 部门 / 岗位 / 个人。

继承规则：系统默认 → 企业 → 部门 → 岗位 → 个人，逐层合并（不是整份覆盖）。
- 每层只描述「自己关心的字段顺序、隐藏项、宽度、筛选、排序、详情分组」；
- 高层显式列出的字段会排到前面并把低层的隐藏取消；
- 企业可以在企业级配置里锁定必需字段，个人配置不能把它们隐藏掉；
- 最终结果还要按当前用户的字段权限再裁一遍，页面配置永远不能提权。
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import BusinessViewConfig, BusinessViewVersion, User
from ...permissions import user_has_permission
from ..field_registry import catalog, service as field_service

LEVELS = ("enterprise", "department", "position", "personal")
LEVEL_NAMES = {
    "enterprise": "企业",
    "department": "部门",
    "position": "岗位",
    "personal": "个人",
}
BASE_LEVEL = "system"

# 任意视图配置变更都会递增，用于让「生效视图」缓存失效
_CONFIG_VERSION = int(time.time())
_EFFECTIVE_CACHE: Dict[tuple, tuple] = {}
_CACHE_TTL = 30.0


def bump_config_version() -> None:
    global _CONFIG_VERSION
    _CONFIG_VERSION += 1
    _EFFECTIVE_CACHE.clear()


def config_version() -> str:
    return f"{_CONFIG_VERSION}-{catalog.field_catalog_version()}"


def invalidate_cache() -> None:
    _EFFECTIVE_CACHE.clear()


def is_enterprise_admin(user: User) -> bool:
    return user_has_permission(user, "user:manage")


def _view_dict(row: BusinessViewConfig) -> dict:
    return {
        "id": row.id,
        "module_key": row.module_key,
        "level_type": row.level_type,
        "level_key": row.level_key,
        "level_name": LEVEL_NAMES.get(row.level_type, row.level_type),
        "name": row.name,
        "columns": row.columns_json or {},
        "detail": row.detail_json or {},
        "filters": row.filters_json or {},
        "sorts": row.sorts_json or [],
        "locked_fields": row.locked_fields_json or [],
        "is_default": bool(row.is_default),
        "is_shared": bool(row.is_shared),
        "status": row.status,
        "version": row.version,
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "created_at": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
        "updated_at": row.updated_at.strftime("%Y-%m-%d %H:%M:%S") if row.updated_at else "",
    }


def system_default(db: Session, user: User, module_key: str) -> dict:
    """系统默认视图：注册表里可列表字段按目录顺序，确保没有配置时页面照旧可用。

    销售订单等模块在目录里声明了「任务书默认字段顺序」（`catalog.DEFAULT_LIST`），
    系统默认列按该顺序生成，等于把 24 个指定字段里的可用项作为初始示范视图。
    """
    fields = field_service.user_fields(db, user, module_key, scope="header")
    by_key = {field["field_key"]: field for field in fields}
    if module_key in catalog.DEFAULT_LIST:
        columns = [
            key
            for key in catalog.DEFAULT_LIST[module_key]
            if key in by_key and by_key[key]["listable"]
        ]
    else:
        columns = [field["field_key"] for field in fields if field["listable"]]
    widths = {field["field_key"]: field["default_width"] for field in fields}
    groups: List[dict] = []
    seen = {}
    for field in fields:
        if not field["detailable"]:
            continue
        key = field["group_key"]
        if key not in seen:
            seen[key] = {"key": key, "name": field["group_label"], "fields": [], "collapsed": False}
            groups.append(seen[key])
        seen[key]["fields"].append(field["field_key"])
    return {
        "id": None,
        "module_key": module_key,
        "level_type": BASE_LEVEL,
        "level_key": "",
        "level_name": "系统默认",
        "name": "系统默认视图",
        "columns": {"columns": columns, "hidden": [], "widths": widths},
        "detail": {"groups": groups},
        "filters": {},
        "sorts": [],
        "locked_fields": [],
        "is_default": True,
        "is_shared": False,
        "status": "active",
        "version": 1,
    }


def _clean_keys(keys, allowed: set) -> List[str]:
    result = []
    for key in keys or []:
        if isinstance(key, str) and key in allowed and key not in result:
            result.append(key)
    return result


def _sanitize_payload(payload: dict, module_key: str) -> dict:
    """只保留已注册字段，未知字段一律丢弃（前端传什么都不用信）。"""
    known = {field["field_key"]: field for field in catalog.fields_of(module_key)}
    allowed = set(known)
    columns = payload.get("columns") or {}
    raw_columns = columns.get("columns") or []
    widths = {
        key: int(value)
        for key, value in (columns.get("widths") or {}).items()
        if key in allowed and isinstance(value, (int, float)) and 60 <= int(value) <= 600
    }
    fixed = {
        key: str(value)
        for key, value in (columns.get("fixed") or {}).items()
        if key in allowed and str(value) in ("left", "right")
    }
    aligns = {
        key: str(value)
        for key, value in (columns.get("align") or {}).items()
        if key in allowed and str(value) in ("left", "center", "right")
    }
    detail = payload.get("detail") or {}
    groups = []
    for group in detail.get("groups") or []:
        if not isinstance(group, dict):
            continue
        fields = _clean_keys(group.get("fields"), allowed)
        if not fields:
            continue
        groups.append(
            {
                "key": str(group.get("key") or "")[:40] or f"group{len(groups) + 1}",
                "name": str(group.get("name") or "自定义分组")[:40],
                "fields": fields,
                "collapsed": bool(group.get("collapsed")),
            }
        )
    filters = {}
    for key, value in (payload.get("filters") or {}).items():
        if key in allowed and isinstance(value, (str, int, float, bool)):
            filters[key] = value
    sorts = []
    for item in payload.get("sorts") or []:
        if not isinstance(item, dict):
            continue
        key = item.get("field")
        if key in allowed and known[key]["sortable"]:
            sorts.append({"field": key, "order": "asc" if item.get("order") == "asc" else "desc"})
    locked = [
        key
        for key in _clean_keys(payload.get("locked_fields"), allowed)
        if known[key]["listable"]
    ]
    return {
        "columns": {
            "columns": _clean_keys(raw_columns, allowed),
            "hidden": _clean_keys(columns.get("hidden"), allowed),
            "widths": widths,
            "fixed": fixed,
            "align": aligns,
        },
        "detail": {"groups": groups},
        "filters": filters,
        "sorts": sorts,
        "locked_fields": locked,
    }


def _resolve_level(user: User, payload: dict) -> tuple:
    level_type = str(payload.get("level_type") or "personal")
    if level_type not in LEVELS:
        raise ValueError("level_type 只能是 enterprise / department / position / personal")
    if level_type == "personal":
        return level_type, user.username
    level_key = str(payload.get("level_key") or "").strip()
    if level_type == "enterprise":
        if not is_enterprise_admin(user):
            raise PermissionError("只有企业管理员可以维护企业级视图")
        return level_type, ""
    if not user_has_permission(user, "view:config:manage") and not is_enterprise_admin(user):
        raise PermissionError("当前角色不能维护部门/岗位视图")
    if not level_key:
        if level_type == "department":
            level_key = user.department or ""
        elif level_type == "position":
            level_key = user.position or ""
    if not level_key:
        raise ValueError("请填写部门或岗位名称")
    if not is_enterprise_admin(user):
        own = user.department if level_type == "department" else user.position
        if own != level_key:
            raise PermissionError("只能维护自己所属部门/岗位的视图")
    return level_type, level_key


def list_views(db: Session, user: User, module_key: str) -> List[dict]:
    tenant = field_service.tenant_of(user)
    rows = db.scalars(
        select(BusinessViewConfig)
        .where(BusinessViewConfig.tenant_id == tenant)
        .where(BusinessViewConfig.module_key == module_key)
        .where(BusinessViewConfig.status == "active")
        .order_by(BusinessViewConfig.level_type, BusinessViewConfig.id)
    ).all()
    result = []
    for row in rows:
        visible = (
            row.level_type == "enterprise"
            or row.level_type == "personal" and row.level_key == user.username
            or row.level_type == "department" and row.level_key == (user.department or "")
            or row.level_type == "position" and row.level_key == (user.position or "")
            or (row.is_shared and row.level_type in ("department", "position"))
        )
        if not visible:
            continue
        item = _view_dict(row)
        item["mine"] = (
            row.level_type == "personal" and row.level_key == user.username
        ) or (row.created_by == user.username)
        item["editable"] = _can_edit(user, row.level_type, row.level_key)
        result.append(item)
    return result


def _can_edit(user: User, level_type: str, level_key: str) -> bool:
    if level_type == "personal":
        return level_key == user.username
    if level_type == "enterprise":
        return is_enterprise_admin(user)
    if not user_has_permission(user, "view:config:manage") and not is_enterprise_admin(user):
        return False
    if is_enterprise_admin(user):
        return True
    own = user.department if level_type == "department" else user.position
    return own == level_key


def save_view(db: Session, user: User, payload: dict) -> dict:
    module_key = str(payload.get("module_key") or "")
    module = catalog.module_of(module_key)
    if not module:
        raise ValueError("业务模块未注册")
    if not field_service.module_access(user, module_key):
        raise PermissionError(f"当前角色无此业务模块权限（{module['permission']}）")

    level_type, level_key = _resolve_level(user, payload)
    tenant = field_service.tenant_of(user)
    clean = _sanitize_payload(payload, module_key)
    if level_type != "enterprise" and clean["locked_fields"]:
        # 锁定只允许企业管理员做，避免部门/个人把字段锁成自己看不见
        clean["locked_fields"] = []

    view_id = payload.get("id")
    row = None
    if view_id:
        row = db.get(BusinessViewConfig, int(view_id))
        if not row or row.tenant_id != tenant:
            raise LookupError("视图不存在")
        if row.module_key != module_key:
            raise ValueError("视图所属模块不匹配")
        if not _can_edit(user, row.level_type, row.level_key):
            raise PermissionError("无权修改该视图")
        db.add(
            BusinessViewVersion(
                tenant_id=tenant,
                view_id=row.id,
                version=row.version,
                snapshot_json=_view_dict(row),
                change_reason=str(payload.get("reason") or "保存前快照"),
                changed_by=user.username,
            )
        )
        row.columns_json = clean["columns"]
        row.detail_json = clean["detail"]
        row.filters_json = clean["filters"]
        row.sorts_json = clean["sorts"]
        row.locked_fields_json = clean["locked_fields"] or row.locked_fields_json
        row.name = str(payload.get("name") or row.name)[:80]
        if "is_shared" in payload:
            row.is_shared = bool(payload.get("is_shared"))
        row.version = int(row.version or 1) + 1
        row.updated_by = user.username
    else:
        row = BusinessViewConfig(
            tenant_id=tenant,
            module_key=module_key,
            level_type=level_type,
            level_key=level_key,
            name=str(payload.get("name") or f"{LEVEL_NAMES[level_type]}视图")[:80],
            columns_json=clean["columns"],
            detail_json=clean["detail"],
            filters_json=clean["filters"],
            sorts_json=clean["sorts"],
            locked_fields_json=clean["locked_fields"],
            is_default=bool(payload.get("is_default")),
            is_shared=bool(payload.get("is_shared")) and level_type != "personal",
            created_by=user.username,
            updated_by=user.username,
            version=1,
        )
        db.add(row)
        db.flush()
        db.add(
            BusinessViewVersion(
                tenant_id=tenant,
                view_id=row.id,
                version=1,
                snapshot_json=_view_dict(row),
                change_reason=str(payload.get("reason") or "创建视图"),
                changed_by=user.username,
            )
        )
    if payload.get("is_default"):
        _clear_default(db, tenant, module_key, row.level_type, row.level_key, row.id)
        row.is_default = True
    db.commit()
    bump_config_version()
    return _view_dict(row)


def _clear_default(
    db: Session, tenant: str, module_key: str, level_type: str, level_key: str, keep_id: int
) -> None:
    rows = db.scalars(
        select(BusinessViewConfig)
        .where(BusinessViewConfig.tenant_id == tenant)
        .where(BusinessViewConfig.module_key == module_key)
        .where(BusinessViewConfig.level_type == level_type)
        .where(BusinessViewConfig.level_key == level_key)
    ).all()
    for row in rows:
        if row.id != keep_id and row.is_default:
            row.is_default = False


def set_default(db: Session, user: User, view_id: int) -> dict:
    row = db.get(BusinessViewConfig, view_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        raise LookupError("视图不存在")
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权设置该视图为默认")
    _clear_default(db, row.tenant_id, row.module_key, row.level_type, row.level_key, row.id)
    row.is_default = True
    row.updated_by = user.username
    db.commit()
    bump_config_version()
    return _view_dict(row)


def delete_view(db: Session, user: User, view_id: int) -> bool:
    row = db.get(BusinessViewConfig, view_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        return False
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权删除该视图")
    row.status = "deleted"
    row.is_default = False
    row.updated_by = user.username
    db.commit()
    bump_config_version()
    return True


def duplicate_view(db: Session, user: User, view_id: int, name: str = "") -> dict:
    source = db.get(BusinessViewConfig, view_id)
    if not source or source.tenant_id != field_service.tenant_of(user):
        raise LookupError("视图不存在")
    payload = {
        "module_key": source.module_key,
        "level_type": "personal",
        "name": name or f"{source.name} 副本",
        "columns": source.columns_json or {},
        "detail": source.detail_json or {},
        "filters": source.filters_json or {},
        "sorts": source.sorts_json or [],
        "is_default": False,
    }
    return save_view(db, user, payload)


def restore_personal_default(db: Session, user: User, module_key: str) -> dict:
    """恢复默认：取消个人视图的默认标记，回到岗位/部门/企业继承结果。"""
    tenant = field_service.tenant_of(user)
    rows = db.scalars(
        select(BusinessViewConfig)
        .where(BusinessViewConfig.tenant_id == tenant)
        .where(BusinessViewConfig.module_key == module_key)
        .where(BusinessViewConfig.level_type == "personal")
        .where(BusinessViewConfig.level_key == user.username)
    ).all()
    for row in rows:
        row.is_default = False
    db.commit()
    bump_config_version()
    return effective_view(db, user, module_key)


def _merge_columns(base: List[str], spec: dict) -> tuple:
    """合并一层配置：显式列出的字段按该层顺序提前，并取消其隐藏状态。"""
    explicit = [key for key in (spec.get("columns") or []) if isinstance(key, str)]
    hidden = [key for key in (spec.get("hidden") or []) if isinstance(key, str)]
    widths = {
        key: int(value)
        for key, value in (spec.get("widths") or {}).items()
        if isinstance(value, (int, float))
    }
    return explicit, hidden, widths


def _merge_detail(base_groups: List[dict], spec: dict) -> List[dict]:
    groups: List[dict] = [dict(group) for group in base_groups]
    index = {group["key"]: position for position, group in enumerate(groups)}
    for group in spec.get("groups") or []:
        key = group.get("key")
        if key in index:
            current = groups[index[key]]
            current["name"] = group.get("name") or current.get("name")
            current["fields"] = list(group.get("fields") or current.get("fields") or [])
            if "collapsed" in group:
                current["collapsed"] = bool(group.get("collapsed"))
        else:
            index[key] = len(groups)
            groups.append(
                {
                    "key": key,
                    "name": group.get("name") or "自定义分组",
                    "fields": list(group.get("fields") or []),
                    "collapsed": bool(group.get("collapsed")),
                }
            )
    return groups


def _chain(db: Session, user: User, module_key: str, view_id: Optional[int]) -> List[dict]:
    tenant = field_service.tenant_of(user)
    rows = db.scalars(
        select(BusinessViewConfig)
        .where(BusinessViewConfig.tenant_id == tenant)
        .where(BusinessViewConfig.module_key == module_key)
        .where(BusinessViewConfig.status == "active")
    ).all()
    chosen: Dict[str, dict] = {}
    for row in rows:
        item = _view_dict(row)
        if row.level_type == "enterprise" and row.is_default:
            chosen["enterprise"] = item
        elif row.level_type == "department" and row.level_key == (user.department or "") and row.is_default:
            chosen["department"] = item
        elif row.level_type == "position" and row.level_key == (user.position or "") and row.is_default:
            chosen["position"] = item
        elif row.level_type == "personal" and row.level_key == user.username and row.is_default:
            chosen["personal"] = item
    if view_id:
        target = next((row for row in rows if row.id == view_id), None)
        if target:
            allowed = (
                target.level_type == "enterprise"
                or target.level_type == "personal" and target.level_key == user.username
                or target.level_type == "department"
                and (target.level_key == (user.department or "") or target.is_shared)
                or target.level_type == "position"
                and (target.level_key == (user.position or "") or target.is_shared)
            )
            if allowed:
                # 显式切到某个视图时，以该视图为准，只保留企业默认作为打底，
                # 避免个人默认视图把用户刚选的视图盖掉。
                kept: Dict[str, dict] = {}
                if target.level_type != "enterprise" and "enterprise" in chosen:
                    kept["enterprise"] = chosen["enterprise"]
                kept[target.level_type] = _view_dict(target)
                chosen = kept
    return [chosen[level] for level in LEVELS if level in chosen]


def effective_view(
    db: Session, user: User, module_key: str, view_id: Optional[int] = None
) -> dict:
    signature = config_version()
    key = (field_service.tenant_of(user), user.username, module_key, view_id or 0, signature)
    hit = _EFFECTIVE_CACHE.get(key)
    if hit and time.time() - hit[0] <= _CACHE_TTL:
        return hit[1]

    base = system_default(db, user, module_key)
    columns = list(base["columns"]["columns"])
    hidden: List[str] = []
    widths: Dict[str, int] = dict(base["columns"]["widths"])
    fixed: Dict[str, str] = {}
    aligns: Dict[str, str] = {}
    groups = list(base["detail"]["groups"])
    filters = dict(base["filters"])
    sorts = list(base["sorts"])
    locked: List[str] = []
    chain = _chain(db, user, module_key, view_id)

    for layer in chain:
        spec = layer.get("columns") or {}
        explicit, layer_hidden, layer_widths = _merge_columns(columns, spec)
        hidden = [key for key in hidden if key not in explicit]
        for key in layer_hidden:
            if key not in hidden:
                hidden.append(key)
        order = [key for key in explicit if key not in hidden]
        columns = order + [key for key in columns if key not in order and key not in hidden]
        columns = [key for key in columns if key not in hidden]
        merged_widths = dict(widths)
        merged_widths.update(layer_widths)
        widths = merged_widths
        if spec.get("fixed"):
            merged_fixed = dict(fixed)
            merged_fixed.update(spec["fixed"])
            fixed = merged_fixed
        if spec.get("align"):
            merged_aligns = dict(aligns)
            merged_aligns.update(spec["align"])
            aligns = merged_aligns
        groups = _merge_detail(groups, layer.get("detail") or {})
        filters.update(layer.get("filters") or {})
        if layer.get("sorts"):
            sorts = list(layer.get("sorts"))
        for field_key in layer.get("locked_fields") or []:
            if field_key not in locked:
                locked.append(field_key)

    visible = field_service.user_field_map(db, user, module_key)
    columns = [key for key in columns if key in visible and visible[key]["listable"]]
    # 锁定字段必须在最终列里（企业要求必须展示），但依然受字段权限约束
    for key in locked:
        if key in visible and visible[key]["listable"] and key not in columns:
            columns.insert(0, key)
    locked = [key for key in locked if key in columns]

    detail_groups = []
    for group in groups:
        fields = [
            key
            for key in group.get("fields") or []
            if key in visible and visible[key]["detailable"]
        ]
        if not fields:
            continue
        detail_groups.append(
            {
                "key": group["key"],
                "name": group.get("name") or "",
                "collapsed": bool(group.get("collapsed")),
                "fields": fields,
            }
        )

    result = {
        "module_key": module_key,
        "module_name": catalog.module_of(module_key)["name"],
        "columns": [
            {
                "field_key": key,
                "label": visible[key]["label"],
                "field_type": visible[key]["field_type"],
                "format": visible[key]["format"],
                "align": aligns.get(key, visible[key]["align"]),
                "width": widths.get(key, visible[key]["default_width"]),
                "fixed": fixed.get(key, ""),
                "sortable": visible[key]["sortable"],
                "filterable": visible[key]["filterable"],
                "group_key": visible[key]["group_key"],
                "group_label": visible[key]["group_label"],
                "sensitive": visible[key]["sensitive"],
            }
            for key in columns
        ],
        "item_columns": [
            {
                "field_key": field["field_key"],
                "label": field["label"],
                "field_type": field["field_type"],
                "format": field["format"],
                "align": field["align"],
                "width": field["default_width"],
            }
            for field in field_service.user_fields(db, user, module_key, scope="item")
            if field["detailable"]
        ],
        "detail_groups": detail_groups,
        "filters": filters,
        "sorts": sorts,
        "locked_fields": locked,
        "layers": [
            {
                "id": layer["id"],
                "level_type": layer["level_type"],
                "level_key": layer["level_key"],
                "name": layer["name"],
                "version": layer["version"],
            }
            for layer in chain
        ],
        "view_ids": {
            level: next((layer["id"] for layer in chain if layer["level_type"] == level), None)
            for level in LEVELS
        },
        "config_version": signature,
        "degraded": False,
    }
    _EFFECTIVE_CACHE[key] = (time.time(), result)
    return result


def list_versions(db: Session, user: User, view_id: int) -> List[dict]:
    row = db.get(BusinessViewConfig, view_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        return []
    rows = db.scalars(
        select(BusinessViewVersion)
        .where(BusinessViewVersion.view_id == view_id)
        .order_by(BusinessViewVersion.id.desc())
        .limit(50)
    ).all()
    return [
        {
            "id": item.id,
            "version": item.version,
            "change_reason": item.change_reason,
            "changed_by": item.changed_by,
            "created_at": item.created_at,
            "snapshot": item.snapshot_json,
        }
        for item in rows
    ]


def restore_version(db: Session, user: User, version_id: int) -> dict:
    version = db.get(BusinessViewVersion, version_id)
    if not version or version.tenant_id != field_service.tenant_of(user):
        raise LookupError("版本不存在")
    row = db.get(BusinessViewConfig, version.view_id)
    if not row:
        raise LookupError("视图不存在")
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权恢复该视图")
    snapshot = version.snapshot_json or {}
    db.add(
        BusinessViewVersion(
            tenant_id=row.tenant_id,
            view_id=row.id,
            version=row.version,
            snapshot_json=_view_dict(row),
            change_reason=f"恢复到版本 {version.version} 前的快照",
            changed_by=user.username,
        )
    )
    row.columns_json = snapshot.get("columns") or {}
    row.detail_json = snapshot.get("detail") or {}
    row.filters_json = snapshot.get("filters") or {}
    row.sorts_json = snapshot.get("sorts") or []
    row.locked_fields_json = snapshot.get("locked_fields") or []
    row.name = snapshot.get("name") or row.name
    row.version = int(row.version or 1) + 1
    row.updated_by = user.username
    db.commit()
    bump_config_version()
    return _view_dict(row)
