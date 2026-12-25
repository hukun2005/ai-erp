"""模板记忆：同一往来单位 + 文件格式 + 表格结构复用已确认的识别方案。

模板记录列映射、表头行、明细起止行、表尾元数据位置与特殊格式（合并单元格、隐藏列）；
结构变化时只提示人工确认，不把旧模板强行套到新表格上。人工修正映射后升级模板版本。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import DocumentImportTask, DocumentImportTemplate
from ..matching import partner_key as normalize_partner_key
from . import mapping, registry


def _loads(text: str, default):
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _norm_header(text: str) -> str:
    return mapping.normalize_header(text)


def partner_info(module: str, segment: dict) -> Dict[str, str]:
    """从片段上下文识别往来单位（供应商/客户），用于模板与别名作用域。"""
    kind = ""
    if module in ("purchase_order", "inbound"):
        kind = "supplier"
    elif module in ("sales_order", "quotation"):
        kind = "customer"
    if not kind:
        return {"key": "", "name": "", "kind": ""}
    field = "supplier_name" if kind == "supplier" else "customer_name"
    aliases = registry.CONTEXT_ALIASES.get(module, {}).get(field) or registry.ALIASES.get(
        "%s.%s" % (module, field), []
    )
    alias_keys = {_norm_header(name) for name in aliases if name}
    sources = [segment.get("context") or {}, segment.get("metadata_context") or {}]
    for source in sources:
        for label, value in source.items():
            text = str(value or "").strip()
            if not text:
                continue
            key = _norm_header(str(label))
            if key in alias_keys or any(a and (a in key or key in a) for a in alias_keys):
                return {"key": normalize_partner_key(text), "name": text, "kind": kind}
    return {"key": "", "name": "", "kind": kind}


def layout_of(segment: dict) -> dict:
    layout = dict(segment.get("layout") or {})
    layout.setdefault("header_row", segment.get("header_row") or 1)
    layout.setdefault("headers", [str(h) for h in segment.get("headers") or []])
    metadata_context = segment.get("metadata_context") or {}
    if metadata_context:
        layout.setdefault("metadata_labels", list(metadata_context.keys()))
    return layout


def structure_key(module: str, segment: dict) -> str:
    """模板结构指纹：列名集合 + 表头/明细/表尾位置 + 特殊格式。"""
    layout = layout_of(segment)
    # 明细结束行/表尾起始行随明细行数变化，不参与结构指纹；表头行、明细起始行、
    # 元数据标签、合并单元格与隐藏列才是模板是否变化的依据。
    payload = {
        "module": module,
        "headers": sorted(_norm_header(h) for h in (segment.get("headers") or []) if h),
        "header_row": layout.get("header_row"),
        "detail_start_row": layout.get("detail_start_row"),
        "metadata_labels": sorted(layout.get("metadata_labels") or []),
        "merged_range_count": layout.get("merged_range_count", 0),
        "hidden_columns": sorted(layout.get("hidden_columns") or []),
    }
    return hashlib.sha1(_dumps(payload).encode("utf-8")).hexdigest()


def _conversions_of(module: str) -> dict:
    result = {}
    for field in registry.allowed_fields(module):
        field_type = registry.module_meta(module).get("fields", {}).get(field, {}).get("type", "text")
        if field_type != "text":
            result[field] = field_type
    return result


def find_template(
    db: Session, module: str, file_type: str, partner_key: str, structure: str
) -> Optional[DocumentImportTemplate]:
    return db.scalar(
        select(DocumentImportTemplate)
        .where(DocumentImportTemplate.module == module)
        .where(DocumentImportTemplate.file_type == file_type)
        .where(DocumentImportTemplate.partner_key == partner_key)
        .where(DocumentImportTemplate.structure_key == structure)
        .where(DocumentImportTemplate.status == "active")
    )


def find_changed_template(
    db: Session, module: str, file_type: str, partner_key: str, structure: str
) -> Optional[DocumentImportTemplate]:
    """同往来单位 + 同格式存在模板，但结构指纹已变化。"""
    if not partner_key:
        return None
    return db.scalar(
        select(DocumentImportTemplate)
        .where(DocumentImportTemplate.module == module)
        .where(DocumentImportTemplate.file_type == file_type)
        .where(DocumentImportTemplate.partner_key == partner_key)
        .where(DocumentImportTemplate.structure_key != structure)
        .where(DocumentImportTemplate.status == "active")
        .order_by(DocumentImportTemplate.version.desc(), DocumentImportTemplate.id.desc())
    )


def _columns_from_template(template: DocumentImportTemplate, headers: List[str]) -> List[dict]:
    saved = _loads(template.columns_json, [])
    by_source = {str(item.get("source") or ""): item for item in saved if item.get("source")}
    by_key = {_norm_header(str(item.get("source") or "")): item for item in saved if item.get("source")}
    columns = []
    for header in headers:
        item = by_source.get(header) or by_key.get(_norm_header(header))
        target = str((item or {}).get("target") or "")
        if target and target not in registry.allowed_fields(template.module):
            target = ""
        columns.append(
            {
                "source": header,
                "target": target,
                "label": registry.field_label(template.module, target) if target else "",
                "confidence": 0.99 if target else 0.0,
                "source_type": "template" if target else "unmapped",
            }
        )
    return columns


def _summarize(module: str, columns: List[dict], warnings: List[str]) -> dict:
    mapped = [c["target"] for c in columns if c.get("target")]
    missing = [field for field in registry.required_fields(module) if field not in mapped]
    for field in missing:
        warnings.append("缺少必填字段「%s」对应的列" % registry.field_label(module, field))
    low = [c for c in columns if c.get("target") and c.get("confidence", 1) < 0.6]
    for column in low:
        warnings.append(
            "列「%s」映射到「%s」的置信度较低（%.0f%%），提交前请人工确认"
            % (column["source"], column["label"], column["confidence"] * 100)
        )
    return {
        "missing_required": missing,
        "low_confidence": [c["source"] for c in low],
    }


def resolve_segment(
    db: Session, module: str, file_type: str, segment: dict, use_llm: bool = True
) -> Tuple[dict, dict]:
    """解析片段的列映射：优先命中模板，其次规则/AI；返回 (映射结果, 模板信息)。"""
    headers = [str(h) for h in segment.get("headers") or []]
    result = mapping.map_headers(db, module, headers, use_llm=use_llm)
    partner = partner_info(module, segment)
    structure = structure_key(module, segment)
    info = {
        "status": "none",
        "id": None,
        "version": 0,
        "partner_key": partner["key"],
        "partner_name": partner["name"],
        "structure_key": structure,
        "warning": "",
    }
    template = find_template(db, module, file_type, partner["key"], structure)
    if template is not None:
        columns = _columns_from_template(template, headers)
        warnings: List[str] = []
        summary = _summarize(module, columns, warnings)
        result = {
            "module": module,
            "template_signature": mapping.template_signature(headers),
            "columns": columns,
            "warnings": warnings,
            **summary,
        }
        template.use_count = int(template.use_count or 0) + 1
        template.last_used_at = dt.datetime.now()
        db.add(template)
        info.update(
            {
                "status": "applied",
                "id": template.id,
                "version": template.version,
                "source": template.source,
            }
        )
    else:
        changed = find_changed_template(db, module, file_type, partner["key"], structure)
        if changed is not None:
            warning = (
                "检测到「%s」的模板结构已变化（模板版本 v%d），未自动套用旧映射，请人工确认列映射"
                % (partner["name"] or "该往来单位", int(changed.version or 1))
            )
            result["warnings"] = [warning] + list(result.get("warnings") or [])
            info.update(
                {
                    "status": "changed",
                    "id": changed.id,
                    "version": changed.version,
                    "warning": warning,
                }
            )
    return result, info


def learn_from_task(
    db: Session, task: DocumentImportTask, username: str, source: str = "import"
) -> int:
    """把任务当前确认过的列映射沉淀为模板；列映射变化时版本 +1。"""
    if not task.module or not registry.is_supported(task.module):
        return 0
    snapshot = _loads(task.mapping_json, {})
    if not isinstance(snapshot, dict):
        return 0
    learned = 0
    for source_name, segment_snapshot in (snapshot.get("segments") or {}).items():
        columns = (segment_snapshot or {}).get("columns") or []
        if not columns:
            continue
        template_info = (segment_snapshot or {}).get("template") or {}
        partner = (segment_snapshot or {}).get("partner") or {}
        layout = (segment_snapshot or {}).get("layout") or {}
        # 结构指纹基于模板信息里保存的值；缺失时按表头重建
        structure = template_info.get("structure_key") or ""
        if not structure:
            headers = [str(c.get("source") or "") for c in columns]
            structure = hashlib.sha1(
                _dumps({"module": task.module, "headers": sorted(_norm_header(h) for h in headers)}).encode(
                    "utf-8"
                )
            ).hexdigest()
        partner_key_value = str(partner.get("key") or template_info.get("partner_key") or "")
        partner_name = str(partner.get("name") or template_info.get("partner_name") or "")
        signature = mapping.template_signature([str(c.get("source") or "") for c in columns])
        stored_columns = [
            {
                "source": column.get("source"),
                "target": column.get("target"),
                "label": column.get("label"),
                "source_type": column.get("source_type"),
            }
            for column in columns
            if column.get("source")
        ]
        template = db.scalar(
            select(DocumentImportTemplate)
            .where(DocumentImportTemplate.module == task.module)
            .where(DocumentImportTemplate.file_type == task.file_type)
            .where(DocumentImportTemplate.partner_key == partner_key_value)
            .where(DocumentImportTemplate.structure_key == structure)
        )
        if template is None:
            template = DocumentImportTemplate(
                module=task.module,
                file_type=task.file_type,
                partner_key=partner_key_value,
                partner_name=partner_name[:120],
                structure_key=structure,
                template_signature=signature,
                version=1,
                columns_json=_dumps(stored_columns),
                layout_json=_dumps(layout),
                conversions_json=_dumps(_conversions_of(task.module)),
                status="active",
                source=source,
                use_count=0,
                created_by=username,
                updated_by=username,
            )
            db.add(template)
            db.flush()
            learned += 1
            continue
        previous = _loads(template.columns_json, [])
        previous_map = {
            str(item.get("source") or ""): str(item.get("target") or "") for item in previous
        }
        current_map = {
            str(item.get("source") or ""): str(item.get("target") or "") for item in stored_columns
        }
        if previous_map != current_map:
            template.columns_json = _dumps(stored_columns)
            template.version = int(template.version or 1) + 1
            template.source = source
            template.updated_by = username
            learned += 1
        if layout:
            template.layout_json = _dumps(layout)
        if partner_name and not template.partner_name:
            template.partner_name = partner_name[:120]
        template.template_signature = signature
        template.status = "active"
        db.add(template)
    db.flush()
    return learned


def serialize_template(template: DocumentImportTemplate) -> dict:
    return {
        "id": template.id,
        "module": template.module,
        "module_label": registry.MODULE_LABELS.get(template.module, template.module),
        "file_type": template.file_type,
        "partner_key": template.partner_key,
        "partner_name": template.partner_name,
        "structure_key": template.structure_key,
        "template_signature": template.template_signature,
        "version": template.version,
        "columns": _loads(template.columns_json, []),
        "layout": _loads(template.layout_json, {}),
        "conversions": _loads(template.conversions_json, {}),
        "status": template.status,
        "source": template.source,
        "use_count": template.use_count,
        "last_used_at": template.last_used_at,
        "created_by": template.created_by,
        "updated_by": template.updated_by,
        "created_at": template.created_at,
        "updated_at": template.updated_at,
    }
