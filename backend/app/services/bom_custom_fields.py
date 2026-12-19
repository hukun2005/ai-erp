"""BOM 企业自定义字段与表格列视图服务。

职责：
- 字段定义 CRUD：类型/默认值/选项校验、核心字段保留字保护、删除前引用检查、审计；
- 字段值读写：按权限过滤字段定义与值，类型与必填校验，JSON 文本存储；
- 表格视图：个人/角色/公共范围、默认/复制/重命名/删除/设为默认、按最终读权限裁剪列状态。

权限统一复用 ``services.access_control`` 的有效权限与多角色解析，不重复实现权限计算。
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Set

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import record_change
from ..bom_custom_models import BomCustomField, BomCustomValue, BomGridView
from ..models import BillOfMaterials, BomItem, RoleTemplate, User, now
from ..permissions import ROLE_DEFINITIONS
from . import access_control

TENANT_DEFAULT = "default"
ALLOWED_FIELD_TYPES = ("text", "textarea", "number", "decimal", "date", "select", "multiselect", "bool")
FIELD_TYPE_LABELS = {
    "text": "单行文本",
    "textarea": "多行文本",
    "number": "整数",
    "decimal": "小数",
    "date": "日期",
    "select": "单选",
    "multiselect": "多选",
    "bool": "是/否",
}
FIELD_STATUSES = ("active", "disabled")
VIEW_SCOPES = ("personal", "role", "common")
VIEW_SCOPE_LABELS = {"personal": "个人视图", "role": "角色视图", "common": "企业公共视图"}
CUSTOM_COLUMN_PREFIX = "cf_"
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# BOM 子件明细当前真实返回/可编辑的字段（serialize_item + BomItemIn）。
CORE_BOM_ITEM_KEYS: Set[str] = {
    "id", "seq", "product_id", "product_name", "product_sku", "product_type", "product_spec",
    "unit", "quantity", "loss_rate", "usage_ratio", "is_customer_supplied",
    "customer_product_code", "customer_product_name", "customer_product_spec", "process_name",
    "unit_price", "price_source", "amount", "tax_rate", "tax_price", "tax_amount",
    "work_amount", "cost_price", "stock_qty", "default_warehouse_id", "default_location_id",
    "substitutes", "remark",
}
# BOM 表头字段也禁止被自定义字段 code 覆盖。
CORE_BOM_HEADER_KEYS: Set[str] = {
    "bom_no", "name", "version", "base_qty", "status", "bom_type", "bom_type_label", "bom_group",
    "customer_id", "customer_name", "order_no", "effective_date", "expiry_date", "yield_rate",
    "level_count", "material_cost", "labor_cost", "energy_cost", "manufacturing_cost",
    "total_cost", "cost_source", "cost_source_label", "cost_calculated_at", "cost_complete",
    "audit_status", "audit_status_label", "auditor", "audited_at", "previous_bom_id",
    "change_reason", "item_count", "items", "created_by", "created_at", "versioned",
}
RESERVED_FIELD_CODES: Set[str] = CORE_BOM_ITEM_KEYS | CORE_BOM_HEADER_KEYS | {
    "key", "_key", "row", "index", "custom", "custom_values", "field", "fields", "values",
    "type", "label", "code", "default", "hidden", "fixed", "widths", "order",
}
# 业务关键列不可隐藏（列配置里 required 或 protected 都为保护列）。
PROTECTED_COLUMN_KEYS: Set[str] = {"product_sku", "quantity"}
MAX_STATE_WIDTH = 800
MIN_STATE_WIDTH = 40


class BomCustomError(Exception):
    """可映射为 HTTP 4xx 的 BOM 自定义字段业务错误。"""

    status_code = 400


class BomCustomPermissionError(BomCustomError):
    status_code = 403


class BomCustomNotFoundError(BomCustomError):
    status_code = 404


class BomCustomConflictError(BomCustomError):
    status_code = 409


# ---------------- 基础工具 ----------------
def tenant_of(user: Optional[User]) -> str:
    return getattr(user, "tenant_id", "") or TENANT_DEFAULT


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat(timespec="seconds") if value else None


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise BomCustomError("布尔配置值不合法")


def _as_int(value: Any, default: int = 0, minimum: int = -100000, maximum: int = 100000) -> int:
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise BomCustomError("配置值必须为整数") from error
    return max(minimum, min(maximum, number))


def _decode_json(text: Optional[str], default: Any = None) -> Any:
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def is_bom_admin(db: Session, user: User) -> bool:
    """管理员（或拥有字段/视图配置管理权限的角色）可维护字段与公共视图。"""
    if getattr(user, "role", "") == "admin":
        return True
    return access_control.has_permission(db, user, "field:permission:manage") or access_control.has_permission(
        db, user, "view:config:manage"
    )


def _has_perm(db: Session, user: User, permission: str) -> bool:
    return access_control.has_permission(db, user, permission)


def _require_bom_view(db: Session, user: User) -> None:
    if not _has_perm(db, user, "bom:view"):
        raise BomCustomPermissionError("当前账号无 BOM 查看权限（bom:view）")


def _require_bom_edit(db: Session, user: User) -> None:
    if not _has_perm(db, user, "bom:manage"):
        raise BomCustomPermissionError("当前账号无 BOM 编辑权限（bom:manage）")


def _require_admin(db: Session, user: User) -> None:
    if not is_bom_admin(db, user):
        raise BomCustomPermissionError("仅管理员可维护 BOM 自定义字段与公共视图")


def _role_keys(db: Session, user: User) -> List[str]:
    return access_control.role_keys_for_user(db, user)


def _valid_role_keys(db: Session) -> Set[str]:
    keys = set(ROLE_DEFINITIONS.keys())
    for row in db.scalars(select(RoleTemplate)).all():
        if row.role_key:
            keys.add(row.role_key)
    return keys


# ---------------- 字段定义 ----------------
def _field_visible_to(db: Session, user: User, row: BomCustomField) -> bool:
    """仅字段/视图配置管理员可见全部；其余用户按 visible_to_staff 与角色范围过滤。

    拥有 ``bom:manage`` 的业务角色可以编辑可见字段值，但不能绕过企业字段的
    「普通员工不可见」与角色范围配置。
    """
    if is_bom_admin(db, user):
        return True
    if not _has_perm(db, user, "bom:view"):
        return False
    if not row.visible_to_staff:
        return False
    roles = set(row.visible_roles or [])
    if not roles:
        return True
    return bool(roles.intersection(_role_keys(db, user)))


def field_to_dict(row: BomCustomField) -> dict:
    default_value = None
    if row.default_value_json:
        default_value = _decode_json(row.default_value_json, None)
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "code": row.code,
        "column_key": CUSTOM_COLUMN_PREFIX + row.code,
        "label": row.label,
        "field_type": row.field_type,
        "field_type_label": FIELD_TYPE_LABELS.get(row.field_type, row.field_type),
        "description": row.description or "",
        "options": list(row.options or []),
        "default_value": default_value,
        "required": bool(row.required),
        "editable": bool(row.editable),
        "filterable": bool(row.filterable),
        "exportable": bool(row.exportable),
        "importable": bool(row.importable),
        "visible_to_staff": bool(row.visible_to_staff),
        "visible_roles": list(row.visible_roles or []),
        "business_scope": row.business_scope or "bom_items",
        "status": row.status,
        "sort_order": row.sort_order or 0,
        "created_by": row.created_by or "",
        "updated_by": row.updated_by or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _normalize_options(field_type: str, raw: Any) -> List[str]:
    if field_type not in ("select", "multiselect"):
        return []
    if not isinstance(raw, (list, tuple)):
        raise BomCustomError("选择型字段必须配置选项列表")
    options: List[str] = []
    for entry in raw:
        if isinstance(entry, dict):
            entry = entry.get("value", entry.get("label", ""))
        text = str(entry or "").strip()
        if not text:
            continue
        if len(text) > 80:
            raise BomCustomError("选项文本不能超过 80 个字符")
        if text not in options:
            options.append(text)
    if not options:
        raise BomCustomError("选择型字段至少需要一个选项")
    if len(options) > 100:
        raise BomCustomError("选项数量不能超过 100 个")
    return options


def normalize_value(field_type: str, options: Iterable[str], raw: Any) -> Any:
    """按字段类型把输入规范化为存储值；空值统一返回 None。"""
    options_list = list(options or [])
    if raw is None:
        return None
    if field_type in ("text", "textarea"):
        if not isinstance(raw, str):
            raise BomCustomError("必须为文本")
        text = raw.strip()
        if text == "":
            return None
        limit = 1000 if field_type == "text" else 10000
        if len(text) > limit:
            raise BomCustomError(f"文本长度不能超过 {limit} 个字符")
        return text
    if field_type == "number":
        if isinstance(raw, bool):
            raise BomCustomError("必须为整数")
        if isinstance(raw, str):
            text = raw.strip()
            if text == "":
                return None
            if not re.match(r"^[+-]?\d+$", text):
                raise BomCustomError("必须为整数")
            return int(text)
        if isinstance(raw, int):
            return raw
        if isinstance(raw, float):
            if not math.isfinite(raw) or not raw.is_integer():
                raise BomCustomError("必须为整数")
            return int(raw)
        raise BomCustomError("必须为整数")
    if field_type == "decimal":
        if isinstance(raw, bool):
            raise BomCustomError("必须为数字")
        if isinstance(raw, str):
            text = raw.strip()
            if text == "":
                return None
        elif isinstance(raw, (int, float)):
            text = str(raw)
        else:
            raise BomCustomError("必须为数字")
        try:
            dec = Decimal(text)
        except (InvalidOperation, ValueError) as error:
            raise BomCustomError("必须为数字") from error
        if not dec.is_finite():
            raise BomCustomError("必须为有限数字")
        number = float(dec)
        if abs(number) > 1e15:
            raise BomCustomError("数字超出允许范围")
        return number
    if field_type == "date":
        if not isinstance(raw, str):
            raise BomCustomError("必须为 YYYY-MM-DD 日期字符串")
        text = raw.strip()
        if text == "":
            return None
        if not DATE_RE.match(text):
            raise BomCustomError("日期格式必须为 YYYY-MM-DD")
        try:
            parsed = date.fromisoformat(text)
        except ValueError as error:
            raise BomCustomError("日期不存在") from error
        return parsed.isoformat()
    if field_type == "select":
        if not isinstance(raw, str):
            raise BomCustomError("必须选择一个选项")
        text = raw.strip()
        if text == "":
            return None
        if text not in options_list:
            raise BomCustomError("选项不在允许范围内")
        return text
    if field_type == "multiselect":
        if not isinstance(raw, (list, tuple)):
            raise BomCustomError("多选字段必须为选项数组")
        values: List[str] = []
        for entry in raw:
            if not isinstance(entry, str) or entry.strip() not in options_list:
                raise BomCustomError("选项不在允许范围内")
            text = entry.strip()
            if text not in values:
                values.append(text)
        if len(values) > len(options_list):
            raise BomCustomError("选项数量超出允许范围")
        return values or None
    if field_type == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, int) and raw in (0, 1):
            return bool(raw)
        if isinstance(raw, str):
            text = raw.strip().lower()
            if text in ("true", "1", "是", "yes"):
                return True
            if text in ("false", "0", "否", "no"):
                return False
        raise BomCustomError("必须为布尔值（true/false）")
    raise BomCustomError("不支持的字段类型")


def _empty_value(value: Any) -> bool:
    return value is None or value == "" or value == []


def _normalize_default(field_type: str, options: Iterable[str], raw: Any) -> Any:
    value = normalize_value(field_type, options, raw)
    return None if _empty_value(value) else value


def _build_field_payload(db: Session, user: User, payload: dict, existing: Optional[BomCustomField] = None) -> dict:
    tenant = tenant_of(user)
    data: dict = {}
    code = payload.get("code") if "code" in payload else (existing.code if existing else "")
    code = str(code or "").strip().lower()
    if not code:
        raise BomCustomError("字段编码不能为空")
    if not CODE_RE.match(code):
        raise BomCustomError("字段编码须以小写字母开头，仅含小写字母、数字、下划线，长度 2-48")
    if code in RESERVED_FIELD_CODES or code.startswith(CUSTOM_COLUMN_PREFIX):
        raise BomCustomError(f"字段编码 {code} 与 BOM 核心/保留字段冲突，禁止覆盖核心字段")
    if existing is None:
        duplicate = db.scalar(
            select(BomCustomField).where(BomCustomField.tenant_id == tenant, BomCustomField.code == code)
        )
        if duplicate:
            raise BomCustomConflictError(f"字段编码 {code} 已存在")
    elif code != existing.code:
        raise BomCustomError("字段编码创建后不可修改（稳定 code）")
    data["code"] = code

    label = payload.get("label") if "label" in payload else (existing.label if existing else "")
    label = str(label or "").strip()
    if not label:
        raise BomCustomError("字段名称不能为空")
    if len(label) > 80:
        raise BomCustomError("字段名称不能超过 80 个字符")
    data["label"] = label

    field_type = payload.get("field_type") if "field_type" in payload else (existing.field_type if existing else "text")
    field_type = str(field_type or "").strip()
    if field_type not in ALLOWED_FIELD_TYPES:
        raise BomCustomError(f"不支持的字段类型：{field_type}")
    data["field_type"] = field_type

    options = _normalize_options(field_type, payload.get("options") if "options" in payload else (existing.options if existing else []))
    data["options"] = options

    default_raw = payload.get("default_value") if "default_value" in payload else _decode_json(existing.default_value_json, None) if existing else None
    default_value = _normalize_default(field_type, options, default_raw)
    data["default_value_json"] = "" if default_value is None else _encode_json(default_value)

    description = payload.get("description") if "description" in payload else (existing.description if existing else "")
    description = str(description or "").strip()
    if len(description) > 300:
        raise BomCustomError("字段说明不能超过 300 个字符")
    data["description"] = description

    for key, default in (
        ("required", False), ("editable", True), ("filterable", True), ("exportable", True),
        ("importable", True), ("visible_to_staff", True),
    ):
        if key in payload:
            data[key] = _as_bool(payload.get(key), default)
        elif existing is not None:
            data[key] = bool(getattr(existing, key))
        else:
            data[key] = default

    visible_roles = payload.get("visible_roles") if "visible_roles" in payload else (existing.visible_roles if existing else [])
    if not isinstance(visible_roles, (list, tuple)):
        raise BomCustomError("可见角色必须为数组")
    valid_roles = _valid_role_keys(db)
    cleaned_roles: List[str] = []
    for entry in visible_roles:
        text = str(entry or "").strip()
        if not text:
            continue
        if text not in valid_roles:
            raise BomCustomError(f"未知角色：{text}")
        if text not in cleaned_roles:
            cleaned_roles.append(text)
    data["visible_roles"] = cleaned_roles

    business_scope = payload.get("business_scope") if "business_scope" in payload else (existing.business_scope if existing else "bom_items")
    business_scope = str(business_scope or "bom_items").strip() or "bom_items"
    if len(business_scope) > 60:
        raise BomCustomError("业务范围不能超过 60 个字符")
    data["business_scope"] = business_scope

    status = payload.get("status") if "status" in payload else (existing.status if existing else "active")
    if status not in FIELD_STATUSES:
        raise BomCustomError("字段状态只支持 active / disabled")
    data["status"] = status
    data["sort_order"] = _as_int(
        payload.get("sort_order") if "sort_order" in payload else (existing.sort_order if existing else 0),
        0, -100000, 100000,
    )

    if existing is not None:
        if field_type != existing.field_type or options != list(existing.options or []):
            if _existing_values_compatible(db, existing, field_type, options) is False:
                raise BomCustomError("已有字段值与新类型/选项不兼容，请先清理或停用字段")
    return data


def _existing_values_compatible(db: Session, row: BomCustomField, field_type: str, options: List[str]) -> bool:
    values = db.scalars(select(BomCustomValue).where(BomCustomValue.field_id == row.id)).all()
    for value in values:
        raw = _decode_json(value.value_json, None)
        try:
            normalize_value(field_type, options, raw)
        except BomCustomError:
            return False
    return True


def create_field(db: Session, user: User, payload: dict) -> dict:
    _require_admin(db, user)
    data = _build_field_payload(db, user, payload, None)
    row = BomCustomField(
        tenant_id=tenant_of(user),
        code=data["code"], label=data["label"], field_type=data["field_type"],
        description=data["description"], options=data["options"],
        default_value_json=data["default_value_json"], required=data["required"],
        editable=data["editable"], filterable=data["filterable"], exportable=data["exportable"],
        importable=data["importable"], visible_to_staff=data["visible_to_staff"],
        visible_roles=data["visible_roles"], business_scope=data["business_scope"],
        status=data["status"], sort_order=data["sort_order"],
        created_by=user.username, updated_by=user.username,
    )
    db.add(row)
    db.flush()
    result = field_to_dict(row)
    db.commit()
    record_change(
        username=user.username, role=user.role, module="bom",
        action="新建 BOM 自定义字段", action_type="create",
        doc_type="bom_custom_field", doc_id=row.id, doc_no=row.code,
        after=result, reason=str(payload.get("reason") or "新建 BOM 自定义字段"),
    )
    return field_to_dict(row)


def get_field(db: Session, field_id: int) -> BomCustomField:
    row = db.get(BomCustomField, field_id)
    if not row:
        raise BomCustomNotFoundError("自定义字段不存在")
    return row


def update_field(db: Session, user: User, field_id: int, payload: dict) -> dict:
    _require_admin(db, user)
    row = get_field(db, field_id)
    if row.tenant_id != tenant_of(user):
        raise BomCustomNotFoundError("自定义字段不存在")
    before = field_to_dict(row)
    old_status = row.status
    data = _build_field_payload(db, user, payload, row)
    for key, value in data.items():
        setattr(row, key, value)
    row.updated_by = user.username
    row.updated_at = now()
    db.flush()
    result = field_to_dict(row)
    db.commit()
    if old_status != "disabled" and row.status == "disabled":
        action = "停用 BOM 自定义字段"
    elif old_status == "disabled" and row.status == "active":
        action = "启用 BOM 自定义字段"
    else:
        action = "更新 BOM 自定义字段"
    record_change(
        username=user.username, role=user.role, module="bom",
        action=action, action_type="update",
        doc_type="bom_custom_field", doc_id=row.id, doc_no=row.code,
        before=before, after=field_to_dict(row),
        reason=str(payload.get("reason") or action),
    )
    return field_to_dict(row)


def delete_field(db: Session, user: User, field_id: int) -> dict:
    _require_admin(db, user)
    row = get_field(db, field_id)
    if row.tenant_id != tenant_of(user):
        raise BomCustomNotFoundError("自定义字段不存在")
    used = int(db.scalar(select(func.count()).select_from(BomCustomValue).where(BomCustomValue.field_id == row.id)) or 0)
    if used > 0:
        raise BomCustomConflictError(f"该字段已有 {used} 条 BOM 值，禁止删除；请改为停用字段")
    before = field_to_dict(row)
    code = row.code
    field_id_value = row.id
    db.delete(row)
    db.commit()
    record_change(
        username=user.username, role=user.role, module="bom",
        action="删除 BOM 自定义字段", action_type="delete",
        doc_type="bom_custom_field", doc_id=field_id_value, doc_no=code,
        before=before, after=None, reason="删除未被使用的 BOM 自定义字段",
    )
    return {"deleted": True, "id": field_id_value, "code": code}


def list_fields(db: Session, user: User, include_disabled: bool = False) -> List[dict]:
    _require_bom_view(db, user)
    rows = db.scalars(
        select(BomCustomField)
        .where(BomCustomField.tenant_id == tenant_of(user))
        .order_by(BomCustomField.sort_order.asc(), BomCustomField.id.asc())
    ).all()
    manager = is_bom_admin(db, user)
    result: List[dict] = []
    for row in rows:
        if row.status != "active" and not (include_disabled and manager):
            continue
        if not _field_visible_to(db, user, row):
            continue
        item = field_to_dict(row)
        item["can_edit"] = bool(row.editable and _has_perm(db, user, "bom:manage"))
        result.append(item)
    return result


# ---------------- 字段值 ----------------
def _bom_or_404(db: Session, bom_id: int) -> BillOfMaterials:
    bom = db.get(BillOfMaterials, bom_id)
    if not bom:
        raise BomCustomNotFoundError("BOM 不存在")
    return bom


def _bom_item_ids(db: Session, bom_id: int) -> Set[int]:
    return set(db.scalars(select(BomItem.id).where(BomItem.bom_id == bom_id)).all())


def _parse_value_rows(rows: Iterable[BomCustomValue]) -> Dict[int, Dict[str, Any]]:
    result: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        value = _decode_json(row.value_json, None)
        if value is None:
            continue
        result.setdefault(row.bom_item_id, {})[row.field_code] = value
    return result


def read_values(db: Session, user: User, bom_id: int) -> dict:
    _require_bom_view(db, user)
    bom = _bom_or_404(db, bom_id)
    fields = list_fields(db, user, include_disabled=False)
    field_by_code = {field["code"]: field for field in fields}
    item_ids = _bom_item_ids(db, bom_id)
    values_by_item: Dict[int, Dict[str, Any]] = {item_id: {} for item_id in item_ids}
    if field_by_code:
        field_ids = [field["id"] for field in fields]
        rows = db.scalars(
            select(BomCustomValue).where(
                BomCustomValue.tenant_id == tenant_of(user),
                BomCustomValue.bom_id == bom_id,
                BomCustomValue.field_id.in_(field_ids),
            )
        ).all()
        for item_id, values in _parse_value_rows(rows).items():
            if item_id not in item_ids:
                continue
            values_by_item.setdefault(item_id, {}).update(
                {code: value for code, value in values.items() if code in field_by_code}
            )
    return {
        "bom_id": bom.id,
        "bom_no": bom.bom_no,
        "fields": fields,
        "values": {str(item_id): values for item_id, values in values_by_item.items()},
        "items": [{"item_id": item_id, "values": values} for item_id, values in values_by_item.items()],
    }


def save_values(db: Session, user: User, bom_id: int, payload: dict) -> dict:
    _require_bom_edit(db, user)
    bom = _bom_or_404(db, bom_id)
    tenant = tenant_of(user)
    item_ids = _bom_item_ids(db, bom_id)
    entries = payload.get("items")
    if entries is None and isinstance(payload.get("values"), dict):
        entries = [
            {"item_id": int(key), "values": value}
            for key, value in payload["values"].items()
        ]
    if not isinstance(entries, list):
        raise BomCustomError("items 必须为数组")

    all_fields = db.scalars(
        select(BomCustomField).where(BomCustomField.tenant_id == tenant).order_by(BomCustomField.sort_order.asc(), BomCustomField.id.asc())
    ).all()
    visible_fields = [row for row in all_fields if _field_visible_to(db, user, row)]
    by_code = {row.code: row for row in visible_fields}
    active_by_code = {row.code: row for row in visible_fields if row.status == "active"}

    existing_rows = db.scalars(
        select(BomCustomValue).where(BomCustomValue.tenant_id == tenant, BomCustomValue.bom_id == bom_id)
    ).all()
    existing_by_key = {(row.bom_item_id, row.field_code): row for row in existing_rows}
    before_snapshot = {
        str(item_id): {code: value for code, value in values.items() if code in active_by_code}
        for item_id, values in _parse_value_rows(existing_rows).items()
    }

    pending: List[tuple] = []
    seen_items: Set[int] = set()
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise BomCustomError(f"第 {position + 1} 行数据格式不正确")
        try:
            item_id = int(entry.get("item_id"))
        except (TypeError, ValueError) as error:
            raise BomCustomError(f"第 {position + 1} 行缺少合法 item_id") from error
        if item_id not in item_ids:
            raise BomCustomError(f"第 {position + 1} 行子件不属于该 BOM")
        if item_id in seen_items:
            raise BomCustomError(f"第 {position + 1} 行子件重复提交")
        seen_items.add(item_id)
        values = entry.get("values") or {}
        if not isinstance(values, dict):
            raise BomCustomError(f"第 {position + 1} 行 values 必须为对象")
        submitted: Dict[str, Any] = {}
        for code, raw in values.items():
            field = by_code.get(code)
            if not field:
                raise BomCustomError(f"未知或无权使用的自定义字段：{code}")
            if field.status != "active":
                raise BomCustomError(f"自定义字段「{field.label}」已停用，不能保存")
            if not field.editable:
                raise BomCustomError(f"自定义字段「{field.label}」为只读，不能修改")
            if not _has_perm(db, user, "bom:manage"):
                raise BomCustomPermissionError("当前账号无权修改 BOM 自定义字段值")
            normalized = normalize_value(field.field_type, field.options or [], raw)
            if _empty_value(normalized):
                normalized = None
            if field.required and normalized is None:
                raise BomCustomError(f"第 {position + 1} 行「{field.label}」为必填项")
            submitted[code] = normalized
            pending.append((item_id, field, normalized))

        # 必填校验：可编辑且可见的必填字段，在提交值或已有值里必须非空。
        for field in visible_fields:
            if field.status != "active" or not field.required or not field.editable:
                continue
            if field.code in submitted:
                continue
            existing = existing_by_key.get((item_id, field.code))
            existing_value = _decode_json(existing.value_json, None) if existing else None
            if _empty_value(existing_value):
                raise BomCustomError(f"第 {position + 1} 行「{field.label}」为必填项")

    changed = 0
    for item_id, field, normalized in pending:
        existing = existing_by_key.get((item_id, field.code))
        if normalized is None:
            if existing is not None:
                db.delete(existing)
                existing_by_key.pop((item_id, field.code), None)
                changed += 1
            continue
        if existing is None:
            existing = BomCustomValue(
                tenant_id=tenant, field_id=field.id, field_code=field.code, bom_id=bom_id,
                bom_item_id=item_id, value_json=_encode_json(normalized), updated_by=user.username,
            )
            db.add(existing)
            existing_by_key[(item_id, field.code)] = existing
            changed += 1
        elif existing.value_json != _encode_json(normalized):
            existing.value_json = _encode_json(normalized)
            existing.updated_by = user.username
            existing.updated_at = now()
            changed += 1

    db.commit()

    after_rows = db.scalars(
        select(BomCustomValue).where(BomCustomValue.tenant_id == tenant, BomCustomValue.bom_id == bom_id)
    ).all()
    after_snapshot = {
        str(item_id): {code: value for code, value in values.items() if code in active_by_code}
        for item_id, values in _parse_value_rows(after_rows).items()
    }
    if changed:
        record_change(
            username=user.username, role=user.role, module="bom",
            action="保存 BOM 自定义字段值", action_type="update",
            doc_type="bom", doc_id=bom.id, doc_no=bom.bom_no,
            before=before_snapshot, after=after_snapshot,
            reason=f"保存 {len(seen_items)} 行子件的自定义字段值（变更 {changed} 项）",
        )
    result = read_values(db, user, bom_id)
    result["saved"] = changed
    result["received_items"] = len(seen_items)
    return result


# ---------------- 视图 ----------------
def _allowed_view_keys(db: Session, user: User) -> Set[str]:
    fields = list_fields(db, user, include_disabled=False)
    return set(CORE_BOM_ITEM_KEYS) | {CUSTOM_COLUMN_PREFIX + field["code"] for field in fields}


def sanitize_view_state(state: Any, allowed_keys: Iterable[str]) -> dict:
    """裁剪视图列状态：仅保留当前用户可见列，保护列不会被隐藏。"""
    allowed = set(allowed_keys)
    state = state if isinstance(state, dict) else {}
    order: List[str] = []
    raw_order = state.get("order")
    if isinstance(raw_order, (list, tuple)):
        for key in raw_order:
            text = str(key)
            if text in allowed and text not in order:
                order.append(text)
    hidden: List[str] = []
    raw_hidden = state.get("hidden")
    if isinstance(raw_hidden, (list, tuple)):
        for key in raw_hidden:
            text = str(key)
            if text in allowed and text not in PROTECTED_COLUMN_KEYS and text not in hidden:
                hidden.append(text)
    widths: Dict[str, int] = {}
    raw_widths = state.get("widths")
    if isinstance(raw_widths, dict):
        for key, width in raw_widths.items():
            text = str(key)
            if text not in allowed:
                continue
            try:
                number = float(width)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(number):
                continue
            widths[text] = int(max(MIN_STATE_WIDTH, min(MAX_STATE_WIDTH, round(number))))
    fixed: List[str] = []
    raw_fixed = state.get("fixed")
    if isinstance(raw_fixed, (list, tuple)):
        for key in raw_fixed:
            text = str(key)
            if text in allowed and text not in fixed:
                fixed.append(text)
    return {"version": 1, "order": order, "hidden": hidden, "widths": widths, "fixed": fixed}


def _view_to_dict(db: Session, user: User, row: BomGridView, allowed_keys: Optional[Set[str]] = None) -> dict:
    allowed = allowed_keys if allowed_keys is not None else _allowed_view_keys(db, user)
    state = sanitize_view_state(_decode_json(row.state_json, {}), allowed)
    admin = is_bom_admin(db, user)
    if row.scope == "personal":
        can_edit = row.owner_id == user.id
    else:
        can_edit = admin
    return {
        "id": row.id,
        "name": row.name,
        "scope": row.scope,
        "scope_label": VIEW_SCOPE_LABELS.get(row.scope, row.scope),
        "owner_id": row.owner_id,
        "role_key": row.role_key or "",
        "state": state,
        "is_default": bool(row.is_default),
        "created_by": row.created_by or "",
        "updated_by": row.updated_by or "",
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "can_edit": bool(can_edit),
        "can_delete": bool(can_edit),
        "can_duplicate": True,
        "can_set_default": bool(can_edit),
        "is_owner": row.scope == "personal" and row.owner_id == user.id,
    }


def _accessible_rows(db: Session, user: User) -> List[BomGridView]:
    tenant = tenant_of(user)
    roles = set(_role_keys(db, user))
    admin = is_bom_admin(db, user)
    rows = db.scalars(
        select(BomGridView).where(BomGridView.tenant_id == tenant).order_by(BomGridView.id.asc())
    ).all()
    result: List[BomGridView] = []
    for row in rows:
        if row.scope == "personal":
            if row.owner_id == user.id:
                result.append(row)
        elif row.scope == "role":
            if row.role_key in roles or admin:
                result.append(row)
        elif row.scope == "common":
            result.append(row)
    scope_rank = {"personal": 0, "role": 1, "common": 2}
    result.sort(key=lambda item: (scope_rank.get(item.scope, 9), item.name or "", item.id))
    return result


def _effective_default_id(db: Session, user: User, rows: List[BomGridView]) -> Optional[int]:
    roles_order = _role_keys(db, user)
    personal = [row for row in rows if row.scope == "personal" and row.owner_id == user.id and row.is_default]
    if personal:
        return personal[0].id
    for role_key in roles_order:
        role_defaults = [row for row in rows if row.scope == "role" and row.role_key == role_key and row.is_default]
        if role_defaults:
            return role_defaults[0].id
    common = [row for row in rows if row.scope == "common" and row.is_default]
    if common:
        return common[0].id
    return None


def list_views(db: Session, user: User) -> dict:
    _require_bom_view(db, user)
    allowed = _allowed_view_keys(db, user)
    rows = _accessible_rows(db, user)
    return {
        "items": [_view_to_dict(db, user, row, allowed) for row in rows],
        "default_view_id": _effective_default_id(db, user, rows),
        "can_manage": is_bom_admin(db, user),
        "scopes": [
            {"value": key, "label": VIEW_SCOPE_LABELS[key]} for key in VIEW_SCOPES
        ],
    }


def _get_view(db: Session, user: User, view_id: int) -> BomGridView:
    row = db.get(BomGridView, view_id)
    if not row or row.tenant_id != tenant_of(user):
        raise BomCustomNotFoundError("视图不存在")
    return row


def _require_view_edit(db: Session, user: User, row: BomGridView) -> None:
    if row.scope == "personal":
        if row.owner_id != user.id:
            raise BomCustomPermissionError("只能修改自己的个人视图")
        return
    _require_admin(db, user)


def _clear_other_defaults(db: Session, row: BomGridView, exclude_id: Optional[int] = None) -> None:
    stmt = select(BomGridView).where(
        BomGridView.tenant_id == row.tenant_id,
        BomGridView.scope == row.scope,
        BomGridView.owner_key == row.owner_key,
        BomGridView.is_default.is_(True),
    )
    for other in db.scalars(stmt).all():
        if other.id != exclude_id:
            other.is_default = False


def _validate_view_name(db: Session, user: User, name: Any) -> str:
    text = str(name or "").strip()
    if not text:
        raise BomCustomError("视图名称不能为空")
    if len(text) > 80:
        raise BomCustomError("视图名称不能超过 80 个字符")
    return text


def _validate_role_key(db: Session, role_key: Any) -> str:
    key = str(role_key or "").strip()
    if not key:
        raise BomCustomError("角色视图必须指定目标角色")
    if key not in _valid_role_keys(db):
        raise BomCustomError(f"未知角色：{key}")
    return key


def _view_state_payload(payload: dict) -> Any:
    if "state" in payload:
        return payload.get("state")
    if "config" in payload:
        return payload.get("config")
    if "layout" in payload:
        return payload.get("layout")
    return None


def create_view(db: Session, user: User, payload: dict) -> dict:
    _require_bom_view(db, user)
    tenant = tenant_of(user)
    scope = str(payload.get("scope") or "personal").strip()
    if scope not in VIEW_SCOPES:
        raise BomCustomError("共享范围只支持 personal / role / common")
    if scope in ("role", "common"):
        _require_admin(db, user)
    name = _validate_view_name(db, user, payload.get("name"))
    if scope == "personal":
        owner_key = str(user.id)
        owner_id: Optional[int] = user.id
        role_key = ""
    elif scope == "role":
        role_key = _validate_role_key(db, payload.get("role_key"))
        owner_key = role_key
        owner_id = None
    else:
        role_key = ""
        owner_key = "common"
        owner_id = None
    duplicate = db.scalar(
        select(BomGridView).where(
            BomGridView.tenant_id == tenant,
            BomGridView.scope == scope,
            BomGridView.owner_key == owner_key,
            BomGridView.name == name,
        )
    )
    if duplicate:
        raise BomCustomConflictError(f"同名视图已存在：{name}")
    allowed = _allowed_view_keys(db, user)
    state = sanitize_view_state(_view_state_payload(payload), allowed)
    is_default = _as_bool(payload.get("is_default"), False)
    row = BomGridView(
        tenant_id=tenant, name=name, scope=scope, owner_key=owner_key, owner_id=owner_id,
        role_key=role_key, state_json=_encode_json(state), is_default=is_default,
        created_by=user.username, updated_by=user.username,
    )
    db.add(row)
    db.flush()
    if is_default:
        _clear_other_defaults(db, row, exclude_id=row.id)
    db.commit()
    result = _view_to_dict(db, user, row, allowed)
    record_change(
        username=user.username, role=user.role, module="bom",
        action="新建 BOM 列视图", action_type="create",
        doc_type="bom_grid_view", doc_id=row.id, doc_no=row.name,
        after=result, reason=str(payload.get("reason") or f"新建{VIEW_SCOPE_LABELS.get(scope, scope)}"),
    )
    return result


def update_view(db: Session, user: User, view_id: int, payload: dict) -> dict:
    _require_bom_view(db, user)
    row = _get_view(db, user, view_id)
    _require_view_edit(db, user, row)
    before = _view_to_dict(db, user, row)
    if "scope" in payload and payload.get("scope") not in (None, "", row.scope):
        raise BomCustomError("共享范围不可修改，请另存为新视图")
    if "code" in payload:
        raise BomCustomError("视图不支持 code 字段")
    if "name" in payload:
        name = _validate_view_name(db, user, payload.get("name"))
        duplicate = db.scalar(
            select(BomGridView).where(
                BomGridView.tenant_id == row.tenant_id, BomGridView.scope == row.scope,
                BomGridView.owner_key == row.owner_key, BomGridView.name == name,
                BomGridView.id != row.id,
            )
        )
        if duplicate:
            raise BomCustomConflictError(f"同名视图已存在：{name}")
        row.name = name
    if row.scope == "role" and "role_key" in payload and payload.get("role_key") != row.role_key:
        _require_admin(db, user)
        new_role = _validate_role_key(db, payload.get("role_key"))
        duplicate = db.scalar(
            select(BomGridView).where(
                BomGridView.tenant_id == row.tenant_id, BomGridView.scope == "role",
                BomGridView.owner_key == new_role, BomGridView.name == row.name,
                BomGridView.id != row.id,
            )
        )
        if duplicate:
            raise BomCustomConflictError(f"目标角色下已存在同名视图：{row.name}")
        row.role_key = new_role
        row.owner_key = new_role
    if any(key in payload for key in ("state", "config", "layout")):
        allowed = _allowed_view_keys(db, user)
        state = sanitize_view_state(_view_state_payload(payload), allowed)
        row.state_json = _encode_json(state)
    if "is_default" in payload:
        desired = _as_bool(payload.get("is_default"), False)
        row.is_default = desired
    row.updated_by = user.username
    row.updated_at = now()
    db.flush()
    if row.is_default:
        _clear_other_defaults(db, row, exclude_id=row.id)
    result = _view_to_dict(db, user, row)
    db.commit()
    action = "重命名 BOM 列视图" if set(payload.keys()) == {"name"} else "更新 BOM 列视图"
    record_change(
        username=user.username, role=user.role, module="bom",
        action=action, action_type="update",
        doc_type="bom_grid_view", doc_id=row.id, doc_no=row.name,
        before=before, after=result,
        reason=str(payload.get("reason") or action),
    )
    return _view_to_dict(db, user, row)


def delete_view(db: Session, user: User, view_id: int) -> dict:
    _require_bom_view(db, user)
    row = _get_view(db, user, view_id)
    _require_view_edit(db, user, row)
    before = _view_to_dict(db, user, row)
    row_id = row.id
    name = row.name
    db.delete(row)
    db.commit()
    record_change(
        username=user.username, role=user.role, module="bom",
        action="删除 BOM 列视图", action_type="delete",
        doc_type="bom_grid_view", doc_id=row_id, doc_no=name,
        before=before, after=None, reason="删除 BOM 列视图",
    )
    return {"deleted": True, "id": row_id, "name": name}


def duplicate_view(db: Session, user: User, view_id: int) -> dict:
    _require_bom_view(db, user)
    row = _get_view(db, user, view_id)
    # 只有可访问的视图才能复制：个人仅本人；角色仅本角色或管理员；公共全员。
    roles = set(_role_keys(db, user))
    allowed_access = (
        (row.scope == "personal" and row.owner_id == user.id)
        or (row.scope == "role" and (row.role_key in roles or is_bom_admin(db, user)))
        or row.scope == "common"
    )
    if not allowed_access:
        raise BomCustomNotFoundError("视图不存在")
    tenant = tenant_of(user)
    base_name = f"{row.name} 副本"[:76]
    existing_names = set(
        db.scalars(
            select(BomGridView.name).where(
                BomGridView.tenant_id == tenant, BomGridView.scope == "personal",
                BomGridView.owner_key == str(user.id),
            )
        ).all()
    )
    name = base_name
    counter = 2
    while name in existing_names:
        suffix = f" ({counter})"
        name = base_name[: 80 - len(suffix)] + suffix
        counter += 1
    allowed = _allowed_view_keys(db, user)
    state = sanitize_view_state(_decode_json(row.state_json, {}), allowed)
    new_row = BomGridView(
        tenant_id=tenant, name=name, scope="personal", owner_key=str(user.id), owner_id=user.id,
        role_key="", state_json=_encode_json(state), is_default=False,
        created_by=user.username, updated_by=user.username,
    )
    db.add(new_row)
    db.flush()
    db.commit()
    result = _view_to_dict(db, user, new_row, allowed)
    record_change(
        username=user.username, role=user.role, module="bom",
        action="复制 BOM 列视图", action_type="create",
        doc_type="bom_grid_view", doc_id=new_row.id, doc_no=new_row.name,
        after={**result, "source_view_id": row.id}, reason=f"复制视图 {row.name} 为个人视图",
    )
    return result


def set_default_view(db: Session, user: User, view_id: int, is_default: bool = True) -> dict:
    _require_bom_view(db, user)
    row = _get_view(db, user, view_id)
    _require_view_edit(db, user, row)
    if row.scope == "role" and not is_bom_admin(db, user):
        raise BomCustomPermissionError("仅管理员可设置角色视图默认")
    if row.scope == "common" and not is_bom_admin(db, user):
        raise BomCustomPermissionError("仅管理员可设置公共视图默认")
    before = _view_to_dict(db, user, row)
    row.is_default = bool(is_default)
    row.updated_by = user.username
    row.updated_at = now()
    db.flush()
    if row.is_default:
        _clear_other_defaults(db, row, exclude_id=row.id)
    db.commit()
    result = _view_to_dict(db, user, row)
    record_change(
        username=user.username, role=user.role, module="bom",
        action="设置 BOM 列视图默认" if is_default else "取消 BOM 列视图默认",
        action_type="update", doc_type="bom_grid_view", doc_id=row.id, doc_no=row.name,
        before=before, after=result, reason="设置/取消默认列视图",
    )
    return result
