"""独立打印配置中心：打印字段选择、模板版本、快照与 PDF 输出。

与页面视图完全解耦：
- 页面隐藏的字段，只要用户有打印权限就能打印；
- 页面显示的字段，用户没有打印权限也不会出现在打印数据里；
- 打印数据由正式业务服务重新读取，不复用前端已加载的数据；
- 每次正式打印都留历史与快照，业务数据后续变化不影响已归档内容。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import (
    BusinessPrintHistory,
    BusinessPrintSnapshot,
    BusinessPrintTemplate,
    BusinessPrintTemplateVersion,
    User,
)
from ...permissions import user_has_permission
from .. import pdf_render
from ..dynamic_view import service as dynamic_service
from ..field_registry import catalog, service as field_service

LEVEL_NAMES = {
    "enterprise": "企业",
    "department": "部门",
    "position": "岗位",
    "personal": "个人",
}
DEFAULT_SIGNS = ["制单", "审核", "客户签收"]
DEFAULT_OPTIONS = {
    "paper": "A4",
    "orientation": "portrait",
    "copies": 1,
    "watermark": "",
    "font_size": 9,
    "company": "",
    "title": "",
    "footer": "",
    "signs": DEFAULT_SIGNS,
    "show_barcode": True,
    "show_tags": True,
    "logo": "",
}
PAPER_MM = {"A4": (210, 297), "A5": (148, 210)}


def _template_dict(row: BusinessPrintTemplate) -> dict:
    return {
        "id": row.id,
        "module_key": row.module_key,
        "name": row.name,
        "level_type": row.level_type,
        "level_key": row.level_key,
        "level_name": LEVEL_NAMES.get(row.level_type, row.level_type),
        "fields": row.fields_json or {},
        "layout": row.layout_json or {},
        "options": {**DEFAULT_OPTIONS, **(row.options_json or {})},
        "is_default": bool(row.is_default),
        "shared": bool(row.shared),
        "status": row.status,
        "version": row.version,
        "created_by": row.created_by,
        "updated_by": row.updated_by,
        "created_at": row.created_at.strftime("%Y-%m-%d %H:%M:%S") if row.created_at else "",
        "updated_at": row.updated_at.strftime("%Y-%m-%d %H:%M:%S") if row.updated_at else "",
    }


def _printable_map(db: Session, user: User, module_key: str) -> Dict[str, dict]:
    return {item["field_key"]: item for item in field_service.user_fields(db, user, module_key, capability="print")}


def _sanitize_fields(db: Session, user: User, module_key: str, payload: dict) -> dict:
    """只保留已注册、且当前用户有打印权限的字段；越权字段直接拒绝。"""
    allowed = _printable_map(db, user, module_key)
    header = []
    items = []
    denied = []
    for key in payload.get("header") or []:
        field = allowed.get(key)
        if not field:
            denied.append(key)
            continue
        if field["scope"] != "header":
            denied.append(key)
            continue
        if key not in header:
            header.append(key)
    for key in payload.get("items") or []:
        field = allowed.get(key)
        if not field:
            denied.append(key)
            continue
        if field["scope"] != "item":
            denied.append(key)
            continue
        if key not in items:
            items.append(key)
    if denied:
        raise PermissionError(f"以下字段无打印权限或未注册：{', '.join(sorted(set(denied)))}")
    return {"header": header, "items": items}


def _sanitize_options(payload: dict) -> dict:
    options = dict(DEFAULT_OPTIONS)
    if not isinstance(payload, dict):
        return options
    paper = str(payload.get("paper") or "A4").upper()
    options["paper"] = paper if paper in PAPER_MM else "A4"
    orientation = str(payload.get("orientation") or "portrait")
    options["orientation"] = "landscape" if orientation == "landscape" else "portrait"
    try:
        options["copies"] = max(1, min(int(payload.get("copies") or 1), 8))
    except (TypeError, ValueError):
        options["copies"] = 1
    try:
        options["font_size"] = max(7.0, min(float(payload.get("font_size") or 9), 14.0))
    except (TypeError, ValueError):
        options["font_size"] = 9.0
    options["watermark"] = str(payload.get("watermark") or "")[:20]
    options["company"] = str(payload.get("company") or "")[:60]
    options["title"] = str(payload.get("title") or "")[:60]
    options["footer"] = str(payload.get("footer") or "")[:300]
    signs = [str(item)[:20] for item in (payload.get("signs") or DEFAULT_SIGNS) if str(item).strip()]
    options["signs"] = signs[:6] or DEFAULT_SIGNS
    options["show_barcode"] = bool(payload.get("show_barcode", True))
    options["show_tags"] = bool(payload.get("show_tags", True))
    options["logo"] = _safe_logo(payload.get("logo"))
    # 从旧单据模板迁移时保留来源信息，便于追溯；不是模板排版参数，只在存在时写入
    legacy_id = payload.get("legacy_template_id")
    if legacy_id:
        try:
            options["legacy_template_id"] = int(legacy_id)
        except (TypeError, ValueError):
            pass
    legacy_doc_type = str(payload.get("legacy_doc_type") or "")[:30]
    if legacy_doc_type:
        options["legacy_doc_type"] = legacy_doc_type
    legacy_name = str(payload.get("legacy_template_name") or "")[:80]
    if legacy_name:
        options["legacy_template_name"] = legacy_name
    return options


def _safe_logo(value) -> str:
    """Logo 只接受上传目录内的相对路径，防止任意文件读取。"""
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return ""
    if raw.startswith("/uploads/"):
        raw = raw[len("/uploads/"):]
    candidate = (Path(settings.UPLOAD_DIR) / raw).resolve()
    try:
        base = Path(settings.UPLOAD_DIR).resolve()
    except OSError:
        return ""
    if base not in candidate.parents or not candidate.is_file():
        return ""
    return str(candidate)


def _sanitize_layout(payload: dict) -> dict:
    layout = payload if isinstance(payload, dict) else {}
    widths = {}
    for key, value in (layout.get("widths") or {}).items():
        try:
            widths[str(key)] = max(0.4, min(float(value), 6.0))
        except (TypeError, ValueError):
            continue
    titles = {str(key): str(value)[:40] for key, value in (layout.get("titles") or {}).items()}
    align = {
        str(key): (value if value in ("left", "center", "right") else "left")
        for key, value in (layout.get("align") or {}).items()
    }
    return {"widths": widths, "titles": titles, "align": align}


def _resolve_level(user: User, payload: dict) -> tuple:
    level_type = str(payload.get("level_type") or "personal")
    if level_type not in LEVEL_NAMES:
        raise ValueError("level_type 只能是 enterprise / department / position / personal")
    if level_type == "personal":
        return level_type, user.username
    is_admin = user_has_permission(user, "user:manage")
    if level_type == "enterprise":
        if not is_admin:
            raise PermissionError("只有企业管理员可以维护企业级打印模板")
        return level_type, ""
    if not user_has_permission(user, "view:config:manage") and not is_admin:
        raise PermissionError("当前角色不能维护部门/岗位打印模板")
    level_key = str(payload.get("level_key") or "").strip()
    if not level_key:
        level_key = (user.department if level_type == "department" else user.position) or ""
    if not level_key:
        raise ValueError("请填写部门或岗位名称")
    if not is_admin:
        own = user.department if level_type == "department" else user.position
        if own != level_key:
            raise PermissionError("只能维护自己所属部门/岗位的打印模板")
    return level_type, level_key


def _can_edit(user: User, level_type: str, level_key: str) -> bool:
    if level_type == "personal":
        return level_key == user.username
    if user_has_permission(user, "user:manage"):
        return True
    if not user_has_permission(user, "view:config:manage"):
        return False
    own = user.department if level_type == "department" else user.position
    return own == level_key


def list_templates(db: Session, user: User, module_key: str = "") -> List[dict]:
    tenant = field_service.tenant_of(user)
    stmt = (
        select(BusinessPrintTemplate)
        .where(BusinessPrintTemplate.tenant_id == tenant)
        .where(BusinessPrintTemplate.status == "active")
        .order_by(BusinessPrintTemplate.module_key, BusinessPrintTemplate.id)
    )
    if module_key:
        stmt = stmt.where(BusinessPrintTemplate.module_key == module_key)
    result = []
    for row in db.scalars(stmt).all():
        visible = (
            row.level_type == "enterprise"
            or row.level_type == "personal" and row.level_key == user.username
            or row.level_type == "department" and row.level_key == (user.department or "")
            or row.level_type == "position" and row.level_key == (user.position or "")
            or (row.shared and row.level_type in ("department", "position"))
        )
        if not visible:
            continue
        item = _template_dict(row)
        item["editable"] = _can_edit(user, row.level_type, row.level_key)
        result.append(item)
    return result


def save_template(db: Session, user: User, payload: dict) -> dict:
    module_key = str(payload.get("module_key") or "")
    module = catalog.module_of(module_key)
    if not module:
        raise ValueError("业务模块未注册")
    if not field_service.module_access(user, module_key):
        raise PermissionError(f"当前角色无此业务模块权限（{module['permission']}）")
    level_type, level_key = _resolve_level(user, payload)
    tenant = field_service.tenant_of(user)
    fields = _sanitize_fields(db, user, module_key, payload.get("fields") or {})
    if not fields["header"] and not fields["items"]:
        raise ValueError("请至少选择一个打印字段")
    layout = _sanitize_layout(payload.get("layout") or {})
    options = _sanitize_options(payload.get("options") or {})

    template_id = payload.get("id")
    row = None
    if template_id:
        row = db.get(BusinessPrintTemplate, int(template_id))
        if not row or row.tenant_id != tenant:
            raise LookupError("打印模板不存在")
        if not _can_edit(user, row.level_type, row.level_key):
            raise PermissionError("无权修改该打印模板")
        db.add(
            BusinessPrintTemplateVersion(
                tenant_id=tenant,
                template_id=row.id,
                version=row.version,
                snapshot_json=_template_dict(row),
                change_reason=str(payload.get("reason") or "保存前快照"),
                changed_by=user.username,
            )
        )
        row.fields_json = fields
        row.layout_json = layout
        row.options_json = options
        row.name = str(payload.get("name") or row.name)[:80]
        if "shared" in payload:
            row.shared = bool(payload.get("shared")) and row.level_type != "personal"
        row.version = int(row.version or 1) + 1
        row.updated_by = user.username
    else:
        row = BusinessPrintTemplate(
            tenant_id=tenant,
            module_key=module_key,
            name=str(payload.get("name") or f"{module['name']}打印模板")[:80],
            level_type=level_type,
            level_key=level_key,
            fields_json=fields,
            layout_json=layout,
            options_json=options,
            is_default=bool(payload.get("is_default")),
            shared=bool(payload.get("shared")) and level_type != "personal",
            created_by=user.username,
            updated_by=user.username,
            version=1,
        )
        db.add(row)
        db.flush()
        db.add(
            BusinessPrintTemplateVersion(
                tenant_id=tenant,
                template_id=row.id,
                version=1,
                snapshot_json=_template_dict(row),
                change_reason=str(payload.get("reason") or "创建打印模板"),
                changed_by=user.username,
            )
        )
    if payload.get("is_default"):
        _clear_default(db, tenant, row.module_key, row.level_type, row.level_key, row.id)
        row.is_default = True
    db.commit()
    return _template_dict(row)


def _clear_default(
    db: Session, tenant: str, module_key: str, level_type: str, level_key: str, keep_id: int
) -> None:
    rows = db.scalars(
        select(BusinessPrintTemplate)
        .where(BusinessPrintTemplate.tenant_id == tenant)
        .where(BusinessPrintTemplate.module_key == module_key)
        .where(BusinessPrintTemplate.level_type == level_type)
        .where(BusinessPrintTemplate.level_key == level_key)
    ).all()
    for row in rows:
        if row.id != keep_id and row.is_default:
            row.is_default = False


def delete_template(db: Session, user: User, template_id: int) -> bool:
    row = db.get(BusinessPrintTemplate, template_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        return False
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权删除该打印模板")
    row.status = "deleted"
    row.is_default = False
    row.updated_by = user.username
    db.commit()
    return True


def set_default(db: Session, user: User, template_id: int) -> dict:
    row = db.get(BusinessPrintTemplate, template_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        raise LookupError("打印模板不存在")
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权设置该模板为默认")
    _clear_default(db, row.tenant_id, row.module_key, row.level_type, row.level_key, row.id)
    row.is_default = True
    row.updated_by = user.username
    db.commit()
    return _template_dict(row)


def duplicate_template(db: Session, user: User, template_id: int, name: str = "") -> dict:
    source = db.get(BusinessPrintTemplate, template_id)
    if not source or source.tenant_id != field_service.tenant_of(user):
        raise LookupError("打印模板不存在")
    payload = {
        "module_key": source.module_key,
        "level_type": "personal",
        "name": name or f"{source.name} 副本",
        "fields": source.fields_json or {},
        "layout": source.layout_json or {},
        "options": source.options_json or {},
    }
    return save_template(db, user, payload)


def list_versions(db: Session, user: User, template_id: int) -> List[dict]:
    row = db.get(BusinessPrintTemplate, template_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        return []
    rows = db.scalars(
        select(BusinessPrintTemplateVersion)
        .where(BusinessPrintTemplateVersion.template_id == template_id)
        .order_by(BusinessPrintTemplateVersion.id.desc())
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
    version = db.get(BusinessPrintTemplateVersion, version_id)
    if not version or version.tenant_id != field_service.tenant_of(user):
        raise LookupError("模板版本不存在")
    row = db.get(BusinessPrintTemplate, version.template_id)
    if not row:
        raise LookupError("打印模板不存在")
    if not _can_edit(user, row.level_type, row.level_key):
        raise PermissionError("无权恢复该模板")
    snapshot = version.snapshot_json or {}
    db.add(
        BusinessPrintTemplateVersion(
            tenant_id=row.tenant_id,
            template_id=row.id,
            version=row.version,
            snapshot_json=_template_dict(row),
            change_reason=f"恢复到版本 {version.version} 前的快照",
            changed_by=user.username,
        )
    )
    row.fields_json = snapshot.get("fields") or {}
    row.layout_json = snapshot.get("layout") or {}
    row.options_json = snapshot.get("options") or {}
    row.name = snapshot.get("name") or row.name
    row.version = int(row.version or 1) + 1
    row.updated_by = user.username
    db.commit()
    return _template_dict(row)


def resolve_template(
    db: Session, user: User, module_key: str, template_id: Optional[int] = None
) -> Optional[dict]:
    """优先指定模板，其次该模块当前用户可见的默认模板。"""
    tenant = field_service.tenant_of(user)
    if template_id:
        row = db.get(BusinessPrintTemplate, template_id)
        if not row or row.tenant_id != tenant or row.status != "active":
            raise LookupError("打印模板不存在")
        if not _can_edit(user, row.level_type, row.level_key):
            visible = (
                row.level_type == "enterprise"
                or row.level_type == "personal" and row.level_key == user.username
                or row.level_type == "department" and row.level_key == (user.department or "")
                or row.level_type == "position" and row.level_key == (user.position or "")
                or row.shared
            )
            if not visible:
                raise PermissionError("无权使用该打印模板")
        return _template_dict(row)
    candidates = [
        item
        for item in list_templates(db, user, module_key)
        if item["is_default"]
    ]
    if not candidates:
        return None
    # 个人默认优先于岗位/部门/企业
    order = {"personal": 0, "position": 1, "department": 2, "enterprise": 3}
    candidates.sort(key=lambda item: order.get(item["level_type"], 9))
    return candidates[0]


def build_print_data(
    db: Session,
    user: User,
    module_key: str,
    biz_id: int,
    field_keys: Optional[dict] = None,
    template_id: Optional[int] = None,
    options: Optional[dict] = None,
) -> dict:
    if not catalog.module_of(module_key):
        raise ValueError("业务模块未注册")
    if not user_has_permission(user, "view:print"):
        raise PermissionError("当前角色无打印权限（view:print）")
    template = resolve_template(db, user, module_key, template_id)
    fields = field_keys or (template or {}).get("fields") or {}
    merged_options = _sanitize_options({**((template or {}).get("options") or {}), **(options or {})})
    layout = (template or {}).get("layout") or {}

    allowed = _printable_map(db, user, module_key)
    header_keys = [key for key in (fields.get("header") or []) if key in allowed]
    item_keys = [key for key in (fields.get("items") or []) if key in allowed]
    denied = [
        key
        for key in (fields.get("header") or []) + (fields.get("items") or [])
        if key not in allowed
    ]
    if not header_keys and not item_keys:
        # 没有模板/临时选择时，打印当前用户全部可打印字段，行为与原打印一致
        header_keys = [key for key, field in allowed.items() if field["scope"] == "header"]
        item_keys = [key for key, field in allowed.items() if field["scope"] == "item"]
    if denied:
        raise PermissionError(f"以下字段无打印权限或未注册：{', '.join(sorted(set(denied)))}")

    record = dynamic_service.load_record(db, module_key, biz_id)
    header = [
        {
            "field_key": key,
            "label": allowed[key]["label"],
            "display": dynamic_service.format_value(allowed[key], record.get(key)),
            "raw": _raw(record.get(key)),
        }
        for key in header_keys
    ]
    item_columns = [
        {
            "key": key,
            "label": layout.get("titles", {}).get(key) or allowed[key]["label"],
            "format": allowed[key]["format"],
            "align": layout.get("align", {}).get(key) or allowed[key]["align"],
            "width": layout.get("widths", {}).get(key) or _default_weight(allowed[key]["format"]),
        }
        for key in item_keys
    ]
    items = record.get("items") or record.get("materials") or []
    item_rows = []
    for line in items:
        row = {}
        for column in item_columns:
            raw = line.get(column["key"])
            if column["format"] == "money":
                try:
                    row[column["key"]] = float(raw or 0)
                except (TypeError, ValueError):
                    row[column["key"]] = 0.0
            else:
                row[column["key"]] = dynamic_service.format_value(allowed[column["key"]], raw)
        item_rows.append(row)

    totals = []
    for column in item_columns:
        field = allowed[column["key"]]
        if field["format"] != "money" or not field["aggregatable"]:
            continue
        total = sum(float(row.get(column["key"]) or 0) for row in item_rows)
        totals.append((f"{column['label']}合计", f"¥ {total:,.2f}", False))

    module = catalog.module_of(module_key)
    record_tags = []
    if merged_options.get("show_tags"):
        try:
            from .. import tags as tag_service

            record_tags = tag_service.record_tags(db, user, module_key, record)
        except Exception:  # noqa: BLE001 标签失败不影响打印主流程
            record_tags = []
    print_title = (
        str(merged_options.get("title") or "").strip()
        or f"{merged_options.get('company') or ''}{module['name']}打印单".strip()
    )
    return {
        "module_key": module_key,
        "module_name": module["name"],
        "biz_id": biz_id,
        "title": print_title,
        "tags": record_tags,
        "doc_no": str(record.get("bom_no") or record.get("order_no") or record.get("sku") or ""),
        "header": header,
        "item_columns": item_columns,
        "item_rows": item_rows,
        "totals": totals,
        "remark": str(record.get("remark") or ""),
        "signs": merged_options.get("signs") or DEFAULT_SIGNS,
        "options": merged_options,
        "fields": {"header": header_keys, "items": item_keys},
        "template": {
            "id": (template or {}).get("id"),
            "name": (template or {}).get("name", ""),
            "version": (template or {}).get("version", 0),
        },
        "status": str(record.get("status") or ""),
        "is_draft": str(record.get("status") or "") in ("draft", ""),
        "record_version": str(record.get("version") or record.get("status") or ""),
        "printed_at": datetime.now(),
    }


def _raw(value):
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return value


def _default_weight(fmt: str) -> float:
    return 1.2 if fmt == "money" else 1.0


def render_pdf(db: Session, user: User, payload: dict) -> tuple:
    """生成 PDF，并写入打印历史与快照。返回 (PDF 字节, 数据, 历史记录)。"""
    data = build_print_data(
        db,
        user,
        str(payload.get("module_key") or ""),
        int(payload.get("biz_id") or 0),
        field_keys=payload.get("fields"),
        template_id=payload.get("template_id"),
        options=payload.get("options") or {},
    )
    options = data["options"]
    paper_width, paper_height = PAPER_MM.get(options["paper"], PAPER_MM["A4"])
    if options["orientation"] == "landscape":
        paper_width, paper_height = paper_height, paper_width
    print_options = pdf_render.PrintOptions(
        paper=options["paper"],
        width_mm=paper_width,
        height_mm=paper_height,
        copies=options["copies"],
        watermark=options["watermark"],
        font_size=options["font_size"],
        barcode=options["show_barcode"],
    )
    spec = {
        "title": options.get("title") or f"{data['module_name']}打印",
        "doc_no": data["doc_no"],
        "company": options["company"],
        "meta": [(item["label"], item["display"]) for item in data["header"]]
        + ([("标签", "、".join(tag["name"] for tag in data.get("tags") or []))] if data.get("tags") else []),
        "columns": [
            {
                "key": column["key"],
                "label": column["label"],
                "width": column["width"],
                "align": column["align"],
                "format": "money" if column["format"] == "money" else "text",
            }
            for column in data["item_columns"]
        ],
        "rows": data["item_rows"],
        "totals": data["totals"],
        "remark": data["remark"],
        "signs": data["signs"],
        "terms": options["footer"],
        "logo_path": options["logo"],
    }
    content = pdf_render.render_document(spec, print_options, None)
    history = record_print(db, user, data)
    return content, data, history


def record_print(db: Session, user: User, data: dict, is_draft: Optional[bool] = None) -> dict:
    snapshot = {
        "module_key": data["module_key"],
        "biz_id": data["biz_id"],
        "doc_no": data["doc_no"],
        "title": data.get("title") or "",
        "options": data.get("options") or {},
        "tags": [tag["name"] for tag in data.get("tags") or []],
        "header": [
            {"field_key": item["field_key"], "label": item["label"], "display": item["display"]}
            for item in data["header"]
        ],
        "item_columns": [column["label"] for column in data["item_columns"]],
        "item_rows": data["item_rows"],
        "totals": data["totals"],
        "remark": data["remark"],
        "status": data["status"],
        "template": data["template"],
        "printed_at": data["printed_at"].strftime("%Y-%m-%d %H:%M:%S"),
    }
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    row = BusinessPrintHistory(
        tenant_id=field_service.tenant_of(user),
        module_key=data["module_key"],
        biz_id=int(data["biz_id"]),
        biz_no=data["doc_no"],
        biz_version=data.get("record_version") or "",
        template_id=data["template"].get("id"),
        template_version=int(data["template"].get("version") or 0),
        template_name=str(data["template"].get("name") or ""),
        operator=user.username,
        data_hash=digest,
        is_draft=bool(data["is_draft"] if is_draft is None else is_draft),
        fields_json=[
            {"field_key": item["field_key"], "label": item["label"]} for item in data["header"]
        ]
        + [
            {"field_key": column["key"], "label": column["label"]} for column in data["item_columns"]
        ],
    )
    db.add(row)
    db.flush()
    db.add(
        BusinessPrintSnapshot(
            tenant_id=row.tenant_id,
            history_id=row.id,
            snapshot_json=snapshot,
        )
    )
    db.commit()
    return {
        "id": row.id,
        "module_key": row.module_key,
        "biz_id": row.biz_id,
        "biz_no": row.biz_no,
        "template_id": row.template_id,
        "template_version": row.template_version,
        "data_hash": row.data_hash,
        "is_draft": bool(row.is_draft),
        "created_at": row.created_at,
    }


def list_history(db: Session, user: User, module_key: str = "", limit: int = 50) -> List[dict]:
    stmt = (
        select(BusinessPrintHistory)
        .where(BusinessPrintHistory.tenant_id == field_service.tenant_of(user))
        .order_by(BusinessPrintHistory.id.desc())
        .limit(limit)
    )
    if module_key:
        stmt = stmt.where(BusinessPrintHistory.module_key == module_key)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "module_key": row.module_key,
            "module_name": (catalog.module_of(row.module_key) or {}).get("name", row.module_key),
            "biz_id": row.biz_id,
            "biz_no": row.biz_no,
            "biz_version": row.biz_version,
            "template_id": row.template_id,
            "template_name": row.template_name,
            "template_version": row.template_version,
            "operator": row.operator,
            "data_hash": row.data_hash,
            "is_draft": bool(row.is_draft),
            "created_at": row.created_at,
        }
        for row in rows
    ]


def history_detail(db: Session, user: User, history_id: int) -> dict:
    row = db.get(BusinessPrintHistory, history_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        raise LookupError("打印记录不存在")
    snapshot = db.scalar(
        select(BusinessPrintSnapshot).where(BusinessPrintSnapshot.history_id == history_id)
    )
    return {
        "id": row.id,
        "module_key": row.module_key,
        "biz_no": row.biz_no,
        "operator": row.operator,
        "is_draft": bool(row.is_draft),
        "data_hash": row.data_hash,
        "created_at": row.created_at,
        "fields": row.fields_json or [],
        "snapshot": (snapshot.snapshot_json if snapshot else {}),
    }
