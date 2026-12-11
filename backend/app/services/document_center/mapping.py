"""字段映射与自动填充。

映射以模板识别字段为左侧、ERP 数据路径为右侧；无法确定的字段保持 unmapped。
渲染前把真实业务数据按映射转换成填充值，金额、日期、数量在这里统一格式化。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from .registry import COMMON_FIELDS, ITEM_FIELDS, field_catalog, get_spec
from .resolver import resolve_path

_ALIAS_TO_FIELD: Dict[str, dict] = {}
for _field in COMMON_FIELDS + ITEM_FIELDS:
    for _alias in _field.get("aliases", []):
        _ALIAS_TO_FIELD.setdefault(_alias, _field)


def suggest_source(label: str, doc_type: str = "") -> dict:
    """按字段中文名建议 ERP 数据源；多候选时返回 ambiguous，不随便选一个。"""
    label = (label or "").strip().rstrip("：:")
    if not label:
        return {"source": "", "confidence": 0.0, "status": "unmapped", "candidates": []}
    candidates = []
    for alias, field in _ALIAS_TO_FIELD.items():
        if alias == label:
            candidates.append((1.0, field))
        elif alias in label or label in alias:
            candidates.append((0.65, field))
    if not candidates:
        return {"source": "", "confidence": 0.0, "status": "unmapped", "candidates": []}
    best = max(score for score, _ in candidates)
    best_fields = []
    seen = set()
    for score, field in candidates:
        if score == best and field["source"] not in seen:
            seen.add(field["source"])
            best_fields.append(field)
    if len(best_fields) > 1:
        return {
            "source": "",
            "confidence": round(best, 2),
            "status": "ambiguous",
            "candidates": [field["source"] for field in best_fields],
        }
    return {
        "source": best_fields[0]["source"],
        "confidence": round(best, 2),
        "status": "mapped" if best >= 0.9 else "suggested",
        "candidates": [best_fields[0]["source"]],
    }


def normalize_mappings(fields: List[dict], mappings: Optional[List[dict]] = None) -> List[dict]:
    """把模板识别字段与人工映射合并成统一的映射清单。"""
    by_target = {str(item.get("target_field") or item.get("id")): item for item in (mappings or [])}
    result: List[dict] = []
    for field in fields:
        target = str(field.get("id") or field.get("label"))
        existing = by_target.get(target) or by_target.get(str(field.get("label")))
        source = (existing or {}).get("source_field") or field.get("source") or ""
        status = (existing or {}).get("mapping_status") or field.get("status") or "unmapped"
        confidence = (existing or {}).get("confidence", field.get("confidence", 0.0))
        if existing and existing.get("source_field") is not None:
            source = existing.get("source_field")
            status = existing.get("mapping_status") or ("mapped" if source else "unmapped")
        if not source:
            status = "unmapped" if status not in ("needs_review", "ambiguous") else status
        result.append(
            {
                "target_field": target,
                "source_field": source,
                "label": field.get("label", ""),
                "field_type": (existing or {}).get("field_type") or field.get("type", "text"),
                "required": bool((existing or {}).get("required", field.get("required", False))),
                "confidence": round(float(confidence or 0), 2),
                "mapping_status": status,
                "anchor": field.get("anchor") or {},
                "note": field.get("note", ""),
            }
        )
    return result


def apply_mapping(data: dict, mappings: List[dict]) -> Dict[str, object]:
    """按映射返回 target_field → 值；未知来源保持空，不编造。"""
    values: Dict[str, object] = {}
    for mapping in mappings:
        source = mapping.get("source_field") or ""
        if not source or source == "items" or source.startswith("items."):
            continue
        value = resolve_path(data, source)
        if value is None:
            continue
        values[str(mapping.get("target_field") or mapping.get("label"))] = value
    return values


def money(value) -> str:
    try:
        return f"{float(value or 0):,.2f}"
    except (TypeError, ValueError):
        return str(value or "")


def docx_values(data: dict, company: str = "") -> Dict[str, object]:
    """兼容已有 Word 占位符约定的扁平值字典。"""
    header = data.get("header") or {}
    partner = data.get("partner") or {}
    totals = data.get("totals") or {}
    items = data.get("items") or []
    values = {
        "order_no": data.get("doc_no", ""),
        "doc_no": data.get("doc_no", ""),
        "order_date": data.get("datetime", ""),
        "order_day": data.get("date", ""),
        "doc_date": data.get("date", ""),
        "status": data.get("status", ""),
        "status_text": data.get("status_text", ""),
        "created_by": data.get("created_by", ""),
        "created_at": data.get("date", ""),
        "customer_name": partner.get("name", ""),
        "customer_contact": partner.get("contact", ""),
        "customer_phone": partner.get("phone", ""),
        "customer_email": partner.get("email", ""),
        "customer_address": partner.get("address", ""),
        "customer_level": partner.get("level", ""),
        "customer_credit_limit": money(partner.get("credit_limit", 0)),
        "supplier_name": partner.get("name", ""),
        "supplier_contact": partner.get("contact", ""),
        "supplier_phone": partner.get("phone", ""),
        "supplier_email": partner.get("email", ""),
        "supplier_address": partner.get("address", ""),
        "supply_category": partner.get("supply_category", ""),
        "warehouse_name": data.get("warehouse_name", "") or header.get("warehouse_name", ""),
        "location_code": data.get("location_code", "") or header.get("location_code", ""),
        "purchase_order_no": header.get("purchase_order_no", ""),
        "sales_order_no": header.get("sales_order_no", ""),
        "receipt_date": data.get("date", ""),
        "item_count": len(items),
        "total_quantity": money(totals.get("total_quantity", 0)),
        "gross_amount": money(totals.get("gross_amount", 0)),
        "discount_amount": money(totals.get("discount_amount", 0)),
        "tax_amount": money(totals.get("tax_amount", 0)),
        "total_amount": money(totals.get("total_amount", 0)),
        "remark": data.get("remark", ""),
        "company": company,
        "title": data.get("title", ""),
        "doc_type": data.get("doc_type", ""),
    }
    for key, value in header.items():
        values.setdefault(key, value)
    return values


def mapping_status_summary(mappings: List[dict]) -> dict:
    total = len(mappings)
    mapped = sum(1 for item in mappings if item.get("source_field"))
    ambiguous = sum(1 for item in mappings if item.get("mapping_status") == "ambiguous")
    required_missing = sum(
        1 for item in mappings if item.get("required") and not item.get("source_field")
    )
    return {
        "total": total,
        "mapped": mapped,
        "unmapped": total - mapped,
        "ambiguous": ambiguous,
        "required_missing": required_missing,
        "ready": bool(total) and mapped > 0 and required_missing == 0,
    }


def catalog(doc_type: str = "") -> dict:
    return field_catalog(doc_type)


def spec_label(doc_type: str) -> str:
    spec = get_spec(doc_type)
    return spec.label if spec else doc_type
