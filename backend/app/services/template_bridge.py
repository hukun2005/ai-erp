"""智能单据模板中心与打印配置中心的统一只读视图与迁移草案。

两套体系都保留：
- `DocumentTemplate` 负责原始 Word/Excel/PDF 版式与解析结果，没有租户列；
- `BusinessPrintTemplate` 负责字段级打印、四级共享、版本与快照。

本模块只做三件事，不改任何一张表：
1. 把两套模板聚合成一个列表，让用户知道同一单据有哪几套版式；
2. 按旧模板解析出的字段标签，与字段注册表做匹配，生成迁移草案（不落库）；
3. 用户确认草案后，用打印配置中心的既有 `save_template` 落库，旧模板原样保留。

匹配不上的字段明确返回 `unmatched`，不猜测、不补造字段。
"""
from __future__ import annotations

import re
from typing import Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DocumentTemplate, User
from .document_center.registry import get_spec
from .field_registry import catalog
from .print_center import service as print_service

# 旧单据类型 → 字段注册表模块。只映射两边都真实存在的业务对象；
# 未列出的单据类型（报价单、对账单、收付款单、发票、库存调整单）目前只有
# 单据中心版式，不强行生成字段级模板。
LEGACY_DOC_TO_MODULE: Dict[str, str] = {
    "sales_order": "sales_order",
    "purchase_order": "purchase_order",
    "inbound": "purchase_inbound",
    "outbound": "sales_outbound",
    "sales_return": "sales_return",
    "purchase_return": "purchase_return",
    "transfer": "transfer",
    "stocktake": "stocktake",
    "production_order": "production_order",
    "bom": "bom",
}


def _normalize(text: str) -> str:
    """字段标签归一化：去空白与常见标点，忽略大小写，保留中文与字母数字。"""
    return re.sub(r"[\s:：,，。.、/\\_\-（）()\[\]]+", "", str(text or "")).lower()


def _legacy_dict(row: DocumentTemplate, module_key: str) -> dict:
    spec = get_spec(row.doc_type)
    module = catalog.module_of(module_key) if module_key else None
    updated_at = row.updated_at.isoformat(timespec="seconds") if row.updated_at else ""
    return {
        "source": "document_center",
        "source_label": "智能单据中心（原始版式）",
        "id": row.id,
        "module_key": module_key,
        "module_name": module.get("name", "") if module else "",
        "doc_type": row.doc_type,
        "doc_type_label": spec.label if spec else row.doc_type,
        "name": row.name or row.title or (spec.label if spec else row.doc_type),
        "version": int(row.template_version or 1),
        "is_default": bool(row.is_default),
        "enabled": bool(row.enabled),
        "scope_type": row.scope_type or "global",
        "source_format": row.source_format or "config",
        "updated_at": updated_at,
        "created_by": row.created_by,
        "print_ready": bool(module_key),
        "migration_note": (
            "可生成字段级打印模板草案"
            if module_key
            else "该单据类型暂未接入字段注册表，仅保留原始版式"
        ),
        "tenant_scope": "shared",
        "editable": False,
    }


def unified_templates(db: Session, user: User, module_key: str = "") -> dict:
    """聚合两套模板；打印模板按租户与层级可见性过滤，旧模板全库共享。"""
    items: List[dict] = []

    legacy_stmt = select(DocumentTemplate).order_by(DocumentTemplate.doc_type, DocumentTemplate.id)
    legacy_rows = db.scalars(legacy_stmt.limit(1000)).all()
    for row in legacy_rows:
        mapped = LEGACY_DOC_TO_MODULE.get(row.doc_type, "")
        if module_key and mapped != module_key:
            continue
        items.append(_legacy_dict(row, mapped))

    for row in print_service.list_templates(db, user, module_key):
        item = dict(row)
        item.update(
            {
                "source": "print_center",
                "source_label": "打印配置中心（字段级）",
                "enabled": row.get("status", "active") == "active",
                "print_ready": True,
                "migration_note": "字段级模板，可独立调整打印字段",
                "tenant_scope": "tenant",
            }
        )
        items.append(item)

    legacy = [item for item in items if item["source"] == "document_center"]
    print_items = [item for item in items if item["source"] == "print_center"]
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "document_center": len(legacy),
            "print_center": len(print_items),
            "legacy_print_ready": len([item for item in legacy if item["print_ready"]]),
            "legacy_not_ready": len([item for item in legacy if not item["print_ready"]]),
            "modules": sorted({item["module_key"] for item in items if item.get("module_key")}),
        },
        "mapping": [
            {"doc_type": doc_type, "module_key": module_key}
            for doc_type, module_key in LEGACY_DOC_TO_MODULE.items()
        ],
    }


def migration_draft(db: Session, user: User, template_id: int) -> dict:
    """把旧模板解析出的字段标签匹配到字段注册表，返回可编辑草案（不落库）。"""
    template = db.get(DocumentTemplate, template_id)
    if template is None:
        raise LookupError("单据模板不存在")
    module_key = LEGACY_DOC_TO_MODULE.get(template.doc_type, "")
    if not module_key:
        raise ValueError("该单据类型尚未接入字段注册表，无法生成字段级打印模板")
    module = catalog.module_of(module_key)
    fields = catalog.fields_of(module_key)
    printable = [field for field in fields if field.get("printable")]
    label_index: Dict[str, dict] = {}
    for field in printable:
        for text in (field.get("label"), field.get("field_key")):
            key = _normalize(text)
            if key and key not in label_index:
                label_index[key] = field

    header: List[str] = []
    items: List[str] = []
    matched_labels: Dict[str, str] = {}
    unmatched: List[str] = []
    analysis_fields = (template.analysis or {}).get("fields") or []
    for raw in analysis_fields:
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or "")
        if not label:
            continue
        normalized = _normalize(label)
        hit = label_index.get(normalized)
        if hit is None:
            # 只在双向包含且长度 >= 2 时匹配，避免「号」「价」这类单字误匹配
            for key, field in label_index.items():
                if len(key) >= 2 and (key in normalized or normalized in key) and normalized:
                    hit = field
                    break
        if hit is None:
            unmatched.append(label)
            continue
        field_key = hit["field_key"]
        matched_labels[field_key] = label
        target = items if hit.get("scope") == "items" else header
        if field_key not in target:
            target.append(field_key)

    notes = []
    if not header and not items:
        notes.append("旧模板没有可识别的字段标签，请在字段选择器里手工选择后再保存")
    if unmatched:
        notes.append("有 %d 个旧模板字段无法匹配到注册表，已列入未匹配清单，不会自动补字段" % len(unmatched))

    spec = get_spec(template.doc_type)
    return {
        "template": _legacy_dict(template, module_key),
        "module_key": module_key,
        "module_name": module.get("name", "") if module else "",
        "name": "%s（字段级打印）" % (template.name or (spec.label if spec else template.doc_type)),
        "header": header,
        "items": items,
        "matched_labels": matched_labels,
        "unmatched": unmatched,
        "notes": notes,
    }


def convert_legacy_template(db: Session, user: User, payload: dict) -> dict:
    """按用户确认的字段，把旧模板转换为打印配置中心的字段级模板。

    旧模板不删除、不改动；转换结果记录来源模板 id，便于追溯。
    """
    template_id = int(payload.get("template_id") or 0)
    template = db.get(DocumentTemplate, template_id)
    if template is None:
        raise LookupError("单据模板不存在")
    module_key = LEGACY_DOC_TO_MODULE.get(template.doc_type, "")
    if not module_key:
        raise ValueError("该单据类型尚未接入字段注册表，无法转换")

    known = {field["field_key"]: field for field in catalog.fields_of(module_key) if field.get("printable")}
    header = [key for key in payload.get("header") or [] if key in known]
    items = [key for key in payload.get("items") or [] if key in known]
    dropped = [
        key
        for key in list(payload.get("header") or []) + list(payload.get("items") or [])
        if key not in known
    ]
    if not header and not items:
        raise ValueError("请至少选择一个可打印字段")

    options = dict(payload.get("options") or {})
    options["legacy_template_id"] = template.id
    options["legacy_doc_type"] = template.doc_type
    options["legacy_template_name"] = template.name or template.title

    saved = print_service.save_template(
        db,
        user,
        {
            "module_key": module_key,
            "name": str(payload.get("name") or "%s（字段级打印）" % (template.name or template.doc_type)),
            "level_type": str(payload.get("level_type") or "personal"),
            "level_key": str(payload.get("level_key") or ""),
            "fields": {"header": header, "items": items},
            "layout": payload.get("layout") or {},
            "options": options,
            "is_default": bool(payload.get("is_default")),
            "shared": bool(payload.get("shared")),
            "reason": "从智能单据模板 #%d 转换" % template.id,
        },
    )
    return {
        "template": saved,
        "source": _legacy_dict(template, module_key),
        "dropped_fields": sorted(set(dropped)),
    }


