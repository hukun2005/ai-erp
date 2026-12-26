"""智能重复单据识别 7.0：统一重复判定引擎。

三层识别统一收口在本模块，销售 / 采购 / 库存等业务模块不再各自实现判断逻辑：

1. 文件级：SHA-256 完全一致（同企业跨员工、同批次、跨时间）。
2. 内容级：解析后的规范化内容指纹（忽略列宽/字体/颜色/空白/数字与日期写法差异）。
3. 业务级：往来单位 + 单据编号 + 商品明细 + 金额等业务字段指纹（支持跨格式、忽略行顺序）。

判定结果只有三级：确定重复 / 高度疑似重复 / 正常新单据，且必须携带可解释依据：
命中的指纹类型、匹配的历史任务、匹配字段、差异字段、算法版本、提取置信度与最终原因。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...models import (
    BillOfMaterials,
    Customer,
    DocumentImportRow,
    DocumentImportTask,
    InboundOrder,
    Product,
    PurchaseOrder,
    Quotation,
    SalesOrder,
    Supplier,
)

CONTENT_FP_VERSION = "1"
BUSINESS_FP_VERSION = "1"

LEVEL_DUPLICATE = "duplicate"
LEVEL_SUSPECTED = "suspected"
LEVEL_NEW = "new"
LEVEL_LABELS = {
    LEVEL_DUPLICATE: "确定重复",
    LEVEL_SUSPECTED: "高度疑似重复",
    LEVEL_NEW: "正常新单据",
}
MATCH_TYPE_LABELS = {
    "sha256": "文件 SHA-256 完全一致",
    "content_fingerprint": "规范化内容指纹完全一致",
    "business_fingerprint": "业务字段指纹完全一致",
    "business_key": "同一往来单位 + 同一单据编号",
    "business_similarity": "同一往来单位 + 相同商品明细与金额",
    "formal_unique_doc_no": "正式业务单据编号已存在",
    "commit_key": "相同业务指纹正在/已经导入",
}
RESTRICTED_MESSAGE = "企业内已存在相同或疑似重复单据，请联系有权限人员核对。"

BUSINESS_MODULES = ("purchase_order", "sales_order", "quotation", "inbound", "bom")
ORDER_MODULES = ("purchase_order", "sales_order", "quotation")
DOC_NO_MODELS = {
    "purchase_order": (PurchaseOrder, "order_no", "采购单号"),
    "sales_order": (SalesOrder, "order_no", "销售单号"),
    "quotation": (Quotation, "quote_no", "报价单号"),
    "inbound": (InboundOrder, "inbound_no", "入库单号"),
    "bom": (BillOfMaterials, "bom_no", "BOM 编号"),
}
ENTITY_MODELS = {
    "Customer": Customer,
    "Supplier": Supplier,
    "Product": Product,
    "PurchaseOrder": PurchaseOrder,
    "SalesOrder": SalesOrder,
    "Quotation": Quotation,
    "InboundOrder": InboundOrder,
    "BillOfMaterials": BillOfMaterials,
}

_PLACEHOLDER_HEADER_RE = re.compile(r"^(?:col|column|列|字段|field)\s*\d+$", re.IGNORECASE)
_DATE_LIKE_RE = re.compile(
    r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:[ T](\d{1,2})[:：](\d{1,2})(?:[:：](\d{1,2}))?)?$"
)
_NUMBER_LIKE_RE = re.compile(r"^[¥￥$€£]?[-+]?[\d,]+(?:\.\d+)?%?$")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _loads(text, default):
    if isinstance(text, (dict, list)):
        return text
    try:
        value = json.loads(text or "")
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tenant_of(user_or_task: Any) -> str:
    value = getattr(user_or_task, "tenant_id", "") if user_or_task is not None else ""
    return str(value or "default")


def _fmt_dt(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value or "")[:19]


def _norm_space(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\u3000", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _norm_ident(value: Any) -> str:
    """业务标识（单据编号/商品编码/名称）：忽略大小写与空白差异。"""
    return _norm_space(value).replace(" ", "").upper()


def _canon_number(value: Any) -> str:
    text = _norm_space(value)
    if not text:
        return ""
    try:
        number = Decimal(text.replace(",", ""))
    except (InvalidOperation, ValueError):
        return text
    if number == number.to_integral():
        return str(number.quantize(Decimal(1)))
    normalized = format(number.normalize(), "f")
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def _num(value: Any, digits: int = 4) -> float:
    text = _norm_space(value)
    if not text:
        return 0.0
    try:
        return round(float(text.replace(",", "").replace("¥", "").replace("￥", "")), digits)
    except (TypeError, ValueError):
        return 0.0


def _money(value: Any) -> float:
    return round(_num(value, 4), 2)


def _money_str(value: float) -> str:
    return "%.2f" % round(float(value or 0), 2)


def _canonical_cell(value: Any) -> str:
    """单元格规范化：空白、日期写法、数字写法统一，不改变业务含义。"""
    text = _norm_space(value)
    if not text:
        return ""
    match = _DATE_LIKE_RE.match(text)
    if match:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            base = dt.date(year, month, day).isoformat()
        except ValueError:
            base = ""
        if base:
            if match.group(4) is not None:
                hour = int(match.group(4))
                minute = int(match.group(5) or 0)
                second = int(match.group(6) or 0)
                if hour == 0 and minute == 0 and second == 0:
                    return base
                return "%s %02d:%02d:%02d" % (base, hour, minute, second)
            return base
    if _NUMBER_LIKE_RE.match(text):
        percent = text.endswith("%")
        body = text.rstrip("%")
        for symbol in ("¥", "￥", "$", "€", "£"):
            body = body.replace(symbol, "")
        canonical = _canon_number(body)
        if canonical:
            return (canonical + "%") if percent else canonical
    return text


def _canonical_context(context: Any) -> List[List[str]]:
    if not isinstance(context, dict):
        return []
    pairs = []
    for key, value in context.items():
        k = _canonical_cell(key)
        v = _canonical_cell(value)
        if k and v:
            pairs.append([k, v])
    pairs.sort()
    return pairs


def _trim_matrix(headers: List[str], rows: List[List[str]]) -> Tuple[List[str], List[List[str]]]:
    """去掉尾部占位空列与全空行，避免 Excel 列宽/空白列影响内容指纹。"""
    cleaned_rows: List[List[str]] = []
    for row in rows:
        cells = list(row)
        while cells and cells[-1] == "":
            cells.pop()
        if any(cells):
            cleaned_rows.append(cells)
    width = max([len(headers)] + [len(row) for row in cleaned_rows] or [0])
    padded_headers = list(headers) + [""] * (width - len(headers))

    def _column_has_data(index: int) -> bool:
        return any(len(row) > index and row[index] != "" for row in cleaned_rows)

    # 尾部占位列（列N）或空列且整列为空 → 裁掉
    while padded_headers:
        last = padded_headers[-1]
        is_placeholder = last == "" or bool(_PLACEHOLDER_HEADER_RE.match(last))
        if not is_placeholder or _column_has_data(len(padded_headers) - 1):
            break
        padded_headers.pop()
    width = len(padded_headers)
    normalized_rows = []
    for row in cleaned_rows:
        cells = (list(row) + [""] * width)[:width]
        while cells and cells[-1] == "":
            cells.pop()
        if any(cells):
            normalized_rows.append(cells)
    return padded_headers, normalized_rows


# ---------------------------------------------------------------------------
# 第二层：内容指纹
# ---------------------------------------------------------------------------
def compute_content_fingerprint(document: dict, file_type: str = "") -> dict:
    """基于已解析文档结构生成规范化内容指纹（复用现有解析结果，不重复解析/OCR）。"""
    segments = document.get("segments") or []
    canonical_segments: List[dict] = []
    table_count = 0
    row_count = 0
    sources: List[str] = []
    for segment in segments:
        kind = str(segment.get("kind") or "table")
        source = _norm_space(segment.get("source") or "")
        if source:
            sources.append(source)
        if kind == "table":
            headers = [_canonical_cell(item) for item in (segment.get("headers") or [])]
            raw_rows = [
                [_canonical_cell(cell) for cell in (row or [])]
                for row in (segment.get("rows") or [])
            ]
            headers, rows = _trim_matrix(headers, raw_rows)
            table_count += 1
            row_count += len(rows)
            canonical_segments.append(
                {
                    "kind": "table",
                    "source": source,
                    "headers": headers,
                    "rows": rows,
                    "context": _canonical_context(segment.get("context")),
                    "metadata_context": _canonical_context(segment.get("metadata_context")),
                }
            )
        else:
            lines = [_norm_space(line) for line in (segment.get("lines") or []) if _norm_space(line)]
            canonical_segments.append({"kind": "text", "source": source, "lines": lines})
    has_content = any(
        (item.get("kind") == "table" and item.get("rows")) or (item.get("kind") == "text" and item.get("lines"))
        for item in canonical_segments
    )
    if not has_content:
        return {
            "fingerprint": "",
            "version": CONTENT_FP_VERSION,
            "kind": str(document.get("kind") or file_type or ""),
            "method": "none",
            "confidence": 0.0,
            "summary": {"segments": len(canonical_segments), "tables": table_count, "rows": row_count, "sources": sources[:20]},
        }
    payload = {
        "v": CONTENT_FP_VERSION,
        "segments": canonical_segments,
    }
    fingerprint = _sha256_text(_dumps(payload))
    return {
        "fingerprint": fingerprint,
        "version": CONTENT_FP_VERSION,
        "kind": str(document.get("kind") or file_type or ""),
        "method": "structured_parse",
        "confidence": 1.0,
        "summary": {
            "segments": len(canonical_segments),
            "tables": table_count,
            "rows": row_count,
            "sources": sources[:20],
        },
    }


# ---------------------------------------------------------------------------
# 第三层：业务指纹
# ---------------------------------------------------------------------------
def _row_entries(db: Optional[Session], task: DocumentImportTask) -> List[dict]:
    if db is not None:
        rows = db.scalars(
            select(DocumentImportRow)
            .where(DocumentImportRow.task_id == task.id)
            .order_by(DocumentImportRow.row_no, DocumentImportRow.id)
        ).all()
    else:
        rows = sorted(task.rows or [], key=lambda item: (item.row_no, item.id or 0))
    entries = []
    for row in rows:
        if row.excluded or row.status in ("excluded",):
            continue
        entries.append(
            {
                "row_no": row.row_no,
                "normalized": _loads(row.normalized_json, {}),
                "match": _loads(row.match_json, {}),
                "status": row.status,
            }
        )
    return entries


def _metadata_values(task: DocumentImportTask) -> Dict[str, str]:
    snapshot = _loads(task.mapping_json, {})
    if not isinstance(snapshot, dict):
        return {}
    result: Dict[str, str] = {}
    for item in (snapshot.get("document_metadata") or {}).get("fields") or []:
        key = str(item.get("key") or "").strip()
        value = _norm_space(item.get("value") or "")
        if key and value:
            result[key] = value
    return result


def _partner_key(entry: dict, raw_name: str) -> Tuple[str, str]:
    """往来单位业务键优先使用原始名称（稳定，不随主数据创建时间变化）。

    仅当原始名称为空时才回退到已匹配主体 id，避免同一文件在首次导入前后
    因主数据从“未匹配”变为“已匹配”而导致业务指纹漂移。
    """
    name = _norm_space(raw_name)
    if name:
        return "name:%s" % _norm_ident(name), name
    match = entry.get("match") or {}
    partner = match.get("partner") if isinstance(match.get("partner"), dict) else None
    if partner and partner.get("entity_id"):
        return "id:%s" % partner.get("entity_id"), _norm_space(partner.get("name") or "")
    return "", ""


def _item_key(entry: dict, name: str, sku: str) -> str:
    """商品业务键优先使用编码/名称（稳定），不随主数据匹配状态变化。"""
    if sku:
        return "s:%s" % _norm_ident(sku)
    if name:
        return "n:%s" % _norm_ident(name)
    match = entry.get("match") or {}
    product = match.get("product") if isinstance(match.get("product"), dict) else None
    if product and product.get("entity_id"):
        return "p:%s" % product.get("entity_id")
    return ""


def _profile_item(entry: dict, name_key: str, sku_key: str) -> dict:
    values = entry["normalized"]
    name = _norm_space(values.get(name_key) or "")
    sku = _norm_space(values.get(sku_key) or "")
    quantity = _num(values.get("item.quantity"), 6)
    unit_price = _money(values.get("item.unit_price"))
    amount_raw = values.get("item.amount")
    amount = _money(amount_raw) if _norm_space(amount_raw) != "" else round(quantity * unit_price, 2)
    return {
        "key": _item_key(entry, name, sku),
        "sku": _norm_ident(sku),
        "name": _norm_ident(name),
        "unit": _norm_ident(values.get("item.unit") or ""),
        "spec": _norm_ident(values.get("item.spec") or ""),
        "qty": _canon_number(quantity),
        "price": _money_str(unit_price),
        "amount": _money_str(amount),
        "_qty_num": quantity,
        "_amount_num": amount,
    }


def _public_item(item: dict) -> dict:
    return {key: value for key, value in item.items() if not key.startswith("_")}


def _sorted_items(items: List[dict]) -> List[dict]:
    return sorted(
        items,
        key=lambda item: (
            item.get("key") or "",
            item.get("unit") or "",
            float(item.get("_qty_num") or 0),
            item.get("price") or "",
            item.get("batch") or "",
        ),
    )


def _items_signature(items: List[dict]) -> str:
    canonical = [
        {
            "key": item.get("key"),
            "unit": item.get("unit"),
            "spec": item.get("spec"),
            "qty": item.get("qty"),
            "price": item.get("price"),
            "amount": item.get("amount"),
            "batch": item.get("batch", ""),
        }
        for item in _sorted_items(items)
    ]
    return _sha256_text(_dumps(canonical))


def compute_business_profile(module: str, entries: List[dict], metadata: Optional[dict] = None) -> dict:
    """把已识别的业务字段规范化为业务指纹与可对比摘要。"""
    metadata = metadata or {}
    entries = [item for item in (entries or []) if isinstance(item.get("normalized"), dict)]
    module = str(module or "")
    profile: Dict[str, Any] = {
        "version": BUSINESS_FP_VERSION,
        "module": module,
        "fingerprint": "",
        "key": "",
        "doc_no": "",
        "doc_no_field": "",
        "partner_key": "",
        "partner": "",
        "date": "",
        "items_key": "",
        "total_amount": 0.0,
        "quantity_total": 0.0,
        "item_count": 0,
        "items": [],
        "summary": {},
    }
    if not entries:
        return profile

    first = entries[0]
    first_values = first["normalized"]
    doc_no = ""
    doc_no_field = ""
    partner_key = ""
    partner_name = ""
    date_value = ""
    items: List[dict] = []
    total_amount = 0.0
    quantity_total = 0.0
    discount_amount = 0.0
    tax_rate = 0.0
    extra: Dict[str, Any] = {}

    if module in ORDER_MODULES:
        doc_no_field = "quote_no" if module == "quotation" else "order_no"
        doc_no = _norm_ident(first_values.get(doc_no_field) or "")
        raw_partner = first_values.get("supplier_name") if module == "purchase_order" else first_values.get("customer_name")
        partner_key, partner_name = _partner_key(first, raw_partner or "")
        date_value = _norm_space(first_values.get("order_date") or "")
        discount_amount = _money(first_values.get("discount_amount"))
        tax_rate = _num(first_values.get("tax_rate"), 4)
        for entry in entries:
            items.append(_profile_item(entry, "item.product_name", "item.sku"))
        total_amount = round(sum(item["_amount_num"] for item in items) - discount_amount, 2)
    elif module == "inbound":
        doc_no_field = "inbound_no"
        doc_no = _norm_ident(first_values.get("inbound_no") or metadata.get("inbound_no") or "")
        partner_key, partner_name = _partner_key(first, first_values.get("supplier_name") or "")
        date_value = _norm_space(first_values.get("receipt_date") or "")
        extra["warehouse"] = _norm_ident(first_values.get("warehouse_name") or "")
        for entry in entries:
            item = _profile_item(entry, "item.product_name", "item.sku")
            item["batch"] = _norm_ident(entry["normalized"].get("item.batch_no") or "")
            items.append(item)
        total_amount = round(sum(item["_amount_num"] for item in items), 2)
    elif module == "bom":
        doc_no_field = "bom_no"
        doc_no = _norm_ident(first_values.get("bom_no") or metadata.get("bom_no") or "")
        parent_sku = _norm_ident(first_values.get("parent_sku") or "")
        parent_name = _norm_ident(first_values.get("parent_name") or "")
        partner_key = "parent:%s" % (parent_sku or parent_name)
        partner_name = _norm_space(first_values.get("parent_name") or first_values.get("parent_sku") or "")
        date_value = ""
        extra["parent_sku"] = parent_sku
        extra["base_qty"] = _canon_number(first_values.get("base_qty") or 1)
        extra["version"] = _norm_ident(first_values.get("version") or "V1.0")
        for entry in entries:
            values = entry["normalized"]
            sku = _norm_space(values.get("sku") or "")
            name = _norm_space(values.get("product_name") or "")
            items.append(
                {
                    "key": _item_key(entry, name, sku),
                    "sku": _norm_ident(sku),
                    "name": _norm_ident(name),
                    "unit": _norm_ident(values.get("unit") or ""),
                    "spec": _norm_ident(values.get("spec") or ""),
                    "qty": _canon_number(values.get("quantity") or 0),
                    "price": "",
                    "amount": "",
                    "batch": "",
                    "loss": _canon_number(values.get("loss_rate") or 0),
                    "_qty_num": _num(values.get("quantity"), 6),
                    "_amount_num": 0.0,
                }
            )
        quantity_total = round(sum(item["_qty_num"] for item in items), 6)
    elif module == "inventory":
        for entry in entries:
            values = entry["normalized"]
            name = _norm_space(values.get("product_name") or "")
            sku = _norm_space(values.get("sku") or "")
            quantity = _num(values.get("quantity"), 6)
            items.append(
                {
                    "key": _item_key(entry, name, sku),
                    "sku": _norm_ident(sku),
                    "name": _norm_ident(name),
                    "unit": _norm_ident(values.get("unit") or ""),
                    "spec": "",
                    "qty": _canon_number(quantity),
                    "price": "",
                    "amount": "",
                    "batch": _norm_ident(values.get("batch_no") or ""),
                    "warehouse": _norm_ident(values.get("warehouse_name") or ""),
                    "expiry": _norm_space(values.get("expiry_date") or ""),
                    "_qty_num": quantity,
                    "_amount_num": 0.0,
                }
            )
        quantity_total = round(sum(item["_qty_num"] for item in items), 6)
    else:
        # 主数据等其它模块：按规范化字段生成内容指纹，不做业务编号判定
        canonical_rows = []
        for entry in entries:
            normalized = {
                key: _canonical_cell(value)
                for key, value in sorted(entry["normalized"].items())
                if _canonical_cell(value) != ""
            }
            canonical_rows.append(normalized)
        canonical_rows.sort(key=lambda item: _dumps(item))
        profile["fingerprint"] = _sha256_text(
            _dumps({"v": BUSINESS_FP_VERSION, "module": module, "rows": canonical_rows})
        )
        profile["item_count"] = len(canonical_rows)
        profile["items_key"] = profile["fingerprint"]
        profile["items"] = canonical_rows[:50]
        profile["summary"] = {
            "doc_no": "（无单据编号）",
            "partner": "",
            "date": "",
            "item_count": len(canonical_rows),
            "quantity_total": 0.0,
            "total_amount": 0.0,
            "items_text": "；".join(
                "%s=%s" % (key, value) for row in canonical_rows[:3] for key, value in list(row.items())[:4]
            )[:200],
            "items_key": profile["items_key"],
        }
        return profile

    sorted_items = _sorted_items(items)
    quantity_total = round(sum(item["_qty_num"] for item in items), 6)
    items_key = _items_signature(items)
    canonical = {
        "v": BUSINESS_FP_VERSION,
        "module": module,
        "doc_no": doc_no,
        "partner_key": partner_key,
        "date": date_value,
        "items": [_public_item(item) for item in sorted_items],
        "total_amount": _money_str(total_amount),
        "discount_amount": _money_str(discount_amount),
        "tax_rate": _canon_number(tax_rate),
        "extra": extra,
    }
    profile["fingerprint"] = _sha256_text(_dumps(canonical))
    profile["doc_no"] = doc_no
    profile["doc_no_field"] = doc_no_field
    profile["partner_key"] = partner_key
    profile["partner"] = partner_name
    profile["date"] = date_value
    profile["items_key"] = items_key
    profile["total_amount"] = total_amount
    profile["quantity_total"] = quantity_total
    profile["item_count"] = len(items)
    profile["items"] = [_public_item(item) for item in sorted_items][:100]
    if doc_no and partner_key:
        profile["key"] = ("%s|%s|%s" % (module, partner_key, doc_no))[:160]
    elif doc_no:
        profile["key"] = ("%s|%s" % (module, doc_no))[:160]
    profile["summary"] = {
        "doc_no": doc_no or "（未识别）",
        "doc_no_raw": doc_no,
        "partner": partner_name,
        "partner_key": partner_key,
        "date": date_value,
        "item_count": len(items),
        "quantity_total": quantity_total,
        "total_amount": total_amount,
        "items_text": "；".join(
            "%s×%s@%s" % (item["name"] or item["sku"] or "商品", item["qty"], item["price"] or "-")
            for item in sorted_items[:6]
        )[:300],
        "items_key": items_key,
        "warehouse": extra.get("warehouse", ""),
        "parent": partner_name if module == "bom" else "",
    }
    return profile


def task_business_profile(db: Optional[Session], task: DocumentImportTask) -> dict:
    return compute_business_profile(task.module, _row_entries(db, task), _metadata_values(task))


def apply_fingerprints(
    db: Session,
    task: DocumentImportTask,
    content_result: Optional[dict] = None,
    profile: Optional[dict] = None,
) -> dict:
    """写入内容指纹与业务指纹（解析完成 / 提交前均可调用，结果幂等）。"""
    if content_result:
        task.content_fingerprint = str(content_result.get("fingerprint") or "")
        task.content_fp_version = str(content_result.get("version") or "")
        task.content_kind = str(content_result.get("kind") or "")
        task.extract_method = str(content_result.get("method") or "")
        task.extract_confidence = float(content_result.get("confidence") or 0.0)
        task.fingerprint_summary = _dumps(content_result.get("summary") or {})
    if profile is None:
        profile = task_business_profile(db, task)
    task.business_fingerprint = str(profile.get("fingerprint") or "")
    task.business_fp_version = BUSINESS_FP_VERSION if profile.get("fingerprint") else ""
    task.business_key = str(profile.get("key") or "")
    task.business_summary_json = _dumps(
        {"summary": profile.get("summary") or {}, "items_key": profile.get("items_key") or ""}
    )
    task.fingerprint_at = dt.datetime.now()
    db.add(task)
    db.flush()
    return profile


def ensure_business_fingerprint(db: Session, task: DocumentImportTask) -> dict:
    """渐进式补齐历史任务的业务指纹：已有则直接复用，缺失时按已有预览行计算。"""
    if task.business_fingerprint and task.business_summary_json:
        stored = _loads(task.business_summary_json, {})
        if isinstance(stored, dict) and stored.get("summary"):
            return {
                "fingerprint": task.business_fingerprint,
                "key": task.business_key,
                "summary": stored.get("summary") or {},
                "items_key": stored.get("items_key") or "",
                "version": task.business_fp_version or BUSINESS_FP_VERSION,
            }
    profile = task_business_profile(db, task)
    if profile.get("fingerprint"):
        task.business_fingerprint = profile["fingerprint"]
        task.business_fp_version = BUSINESS_FP_VERSION
        task.business_key = profile.get("key") or ""
        task.business_summary_json = _dumps(
            {"summary": profile.get("summary") or {}, "items_key": profile.get("items_key") or ""}
        )
        if not task.fingerprint_at:
            task.fingerprint_at = dt.datetime.now()
        db.add(task)
        db.flush()
    return profile


def _stored_profile(task: DocumentImportTask) -> dict:
    stored = _loads(task.business_summary_json, {})
    if not isinstance(stored, dict):
        stored = {}
    return {
        "fingerprint": task.business_fingerprint or "",
        "key": task.business_key or "",
        "summary": stored.get("summary") or {},
        "items_key": stored.get("items_key") or "",
        "version": task.business_fp_version or BUSINESS_FP_VERSION,
    }


# ---------------------------------------------------------------------------
# 历史记录可见性与序列化
# ---------------------------------------------------------------------------
def can_view_task(db: Session, viewer: Any, task: DocumentImportTask) -> bool:
    if viewer is None:
        return True
    if getattr(viewer, "username", "") == task.username:
        return True
    try:
        from .. import access_control

        return access_control.has_permission(db, viewer, "document:manage")
    except Exception:  # noqa: BLE001 权限查询异常时按无权处理，绝不越权暴露
        return False


def _task_formal_documents(db: Session, task: DocumentImportTask) -> List[dict]:
    rows = db.scalars(
        select(DocumentImportRow)
        .where(DocumentImportRow.task_id == task.id)
        .where(DocumentImportRow.status == "imported")
        .order_by(DocumentImportRow.row_no)
    ).all()
    documents = []
    seen = set()
    for row in rows:
        key = (row.entity_type or "", row.entity_id, row.entity_no or "")
        if key in seen:
            continue
        seen.add(key)
        documents.append(
            {
                "entity_type": row.entity_type or "",
                "entity_id": row.entity_id,
                "entity_no": row.entity_no or "",
            }
        )
    return documents


def serialize_historical(db: Session, viewer: Any, task: DocumentImportTask) -> dict:
    if not can_view_task(db, viewer, task):
        return {"restricted": True, "message": RESTRICTED_MESSAGE}
    documents = _task_formal_documents(db, task)
    return {
        "restricted": False,
        "id": task.id,
        "task_no": task.task_no,
        "batch_no": task.batch_no,
        "filename": task.filename,
        "username": task.username,
        "created_at": task.created_at,
        "status": task.status,
        "status_label": task.status,
        "module": task.module,
        "module_label": task.module_label,
        "file_type": task.file_type,
        "file_size": task.file_size,
        "file_sha256": task.file_sha256,
        "has_formal_document": task.status in ("COMPLETED", "PARTIALLY_COMPLETED") or bool(documents),
        "formal_documents": documents[:20],
        "entity_no": documents[0]["entity_no"] if documents else "",
        "entity_type": documents[0]["entity_type"] if documents else "",
        "duplicate_of": task.duplicate_of,
    }


def duplicate_summary_for_upload(db: Session, viewer: Any, task: DocumentImportTask) -> dict:
    """上传阶段（文件级）返回给前端的重复提示，含权限过滤。"""
    historical = serialize_historical(db, viewer, task)
    entry = {
        "level": LEVEL_DUPLICATE,
        "label": LEVEL_LABELS[LEVEL_DUPLICATE],
        "match_type": "sha256",
        "match_label": MATCH_TYPE_LABELS["sha256"],
        "algorithm_version": {"content": CONTENT_FP_VERSION, "business": BUSINESS_FP_VERSION},
        "reason": "文件内容 SHA-256 完全一致，已存在历史导入任务",
        "restricted": bool(historical.get("restricted")),
        "historical": historical,
    }
    if historical.get("restricted"):
        entry["message"] = RESTRICTED_MESSAGE
        # 兼容旧前端字段：无权限时不泄露任何历史文件信息
        entry.update({"id": None, "task_no": "", "filename": "", "username": "", "status": ""})
    else:
        entry.update(
            {
                "id": historical.get("id"),
                "task_no": historical.get("task_no"),
                "filename": historical.get("filename"),
                "username": historical.get("username"),
                "created_at": historical.get("created_at"),
                "status": historical.get("status"),
                "module": historical.get("module"),
                "module_label": historical.get("module_label"),
                "has_formal_document": historical.get("has_formal_document"),
                "entity_no": historical.get("entity_no"),
                "message": "发现完全相同文件：原上传人 %s，上传时间 %s，当前状态 %s"
                % (
                    historical.get("username") or "-",
                    _fmt_dt(historical.get("created_at")),
                    historical.get("status") or "-",
                ),
            }
        )
    return entry


def batch_duplicate_decision(
    db: Session, task: DocumentImportTask, primary: DocumentImportTask, viewer: Any = None
) -> dict:
    """同一批次内重复文件（SHA-256 相同）的判定记录，关联主任务且不再重复解析。"""
    historical = serialize_historical(db, viewer, primary)
    return {
        "level": LEVEL_DUPLICATE,
        "label": LEVEL_LABELS[LEVEL_DUPLICATE],
        "match_type": "sha256",
        "match_label": MATCH_TYPE_LABELS["sha256"],
        "message": "同一批次内存在相同文件，已关联主任务 %s，不再重复解析" % primary.task_no,
        "reasons": ["同一批次内文件 SHA-256 完全一致"],
        "matched_fingerprint_type": "sha256",
        "algorithm_version": {"content": CONTENT_FP_VERSION, "business": BUSINESS_FP_VERSION},
        "confidence": 1.0,
        "extract_confidence": 0.0,
        "ocr_confidence": None,
        "matched_fields": [],
        "diff_fields": [],
        "comparison": [],
        "historical": historical,
        "restricted": bool(historical.get("restricted")),
        "evidence": {
            "file_sha256": task.file_sha256,
            "batch_no": task.batch_no,
            "primary_task_id": primary.id,
            "primary_task_no": primary.task_no,
            "primary_filename": primary.filename,
        },
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# 对比信息与判定
# ---------------------------------------------------------------------------
COMPARE_FIELDS = (
    ("doc_no", "单据编号"),
    ("partner", "客户/供应商"),
    ("date", "单据日期"),
    ("quantity_total", "商品数量"),
    ("total_amount", "单据金额"),
)


def _display_value(field: str, summary: dict) -> str:
    if field == "quantity_total":
        value = summary.get("quantity_total")
        return _canon_number(value if value not in (None, "") else 0)
    if field == "total_amount":
        value = summary.get("total_amount")
        return _money_str(value if value not in (None, "") else 0)
    if field == "doc_no":
        raw = summary.get("doc_no_raw")
        if raw is not None:
            return str(raw or "")
        text = str(summary.get("doc_no") or "")
        return "" if text == "（未识别）" else text
    return str(summary.get(field) or "")


def _compare_equal(field: str, left: str, right: str) -> bool:
    if field in ("doc_no",):
        return _norm_ident(left) == _norm_ident(right)
    if field in ("quantity_total", "total_amount"):
        return _canon_number(left) == _canon_number(right)
    if field == "partner":
        return _norm_ident(left) == _norm_ident(right)
    return _norm_space(left) == _norm_space(right)


def build_comparison(current: dict, historical: dict) -> Tuple[List[dict], List[dict], List[str]]:
    comparison = []
    diffs = []
    matched = []
    for field, label in COMPARE_FIELDS:
        left = _display_value(field, current)
        right = _display_value(field, historical)
        different = not _compare_equal(field, left, right)
        item = {
            "field": field,
            "label": label,
            "current": left or "—",
            "historical": right or "—",
            "different": different,
        }
        comparison.append(item)
        if different:
            diffs.append({"field": field, "label": label, "current": left or "—", "historical": right or "—"})
        else:
            matched.append(label)
    return comparison, diffs, matched


def _historical_candidates(
    db: Session,
    task: DocumentImportTask,
    column: Any,
    value: str,
    *,
    module_scoped: bool = True,
    statuses: Optional[Iterable[str]] = None,
    limit: int = 10,
) -> List[DocumentImportTask]:
    if not value:
        return []
    stmt = (
        select(DocumentImportTask)
        .where(DocumentImportTask.tenant_id == tenant_of(task))
        .where(column == value)
        .where(DocumentImportTask.id != task.id)
        .where(DocumentImportTask.stored_path != task.stored_path)
        .where(DocumentImportTask.status != "DUPLICATE")
    )
    if module_scoped and task.module:
        stmt = stmt.where(DocumentImportTask.module == task.module)
    if statuses:
        stmt = stmt.where(DocumentImportTask.status.in_(tuple(statuses)))
    # 优先主任务（持有 dedup_lock_key），其次最早记录
    rows = db.scalars(stmt.order_by(DocumentImportTask.id.asc()).limit(limit)).all()
    if not rows:
        return []
    rows.sort(key=lambda item: (0 if item.dedup_lock_key else 1, item.id))
    return rows


def _surviving_entities(db: Session, task: DocumentImportTask) -> bool:
    """历史任务导入的正式记录是否仍然存在（已撤销/被删除则允许重新导入）。"""
    if task.status == "CANCELLED":
        return False
    if task.status == "IMPORTING":
        return True
    rows = db.scalars(
        select(DocumentImportRow)
        .where(DocumentImportRow.task_id == task.id)
        .where(DocumentImportRow.status == "imported")
    ).all()
    if not rows:
        return False
    for row in rows:
        entity_type = row.entity_type or ""
        model = ENTITY_MODELS.get(entity_type)
        if model is not None and row.entity_id:
            if db.get(model, int(row.entity_id)) is not None:
                return True
            continue
        # StockLog 的 entity_id 是商品 ID，无法按日志主键反查；已导入且任务未取消视为存在
        if entity_type == "StockLog":
            return True
        if entity_type:
            return True
    return False


def _build_decision(
    level: str,
    match_type: str,
    reason: str,
    task: DocumentImportTask,
    historical: Optional[DocumentImportTask] = None,
    viewer: Any = None,
    db: Optional[Session] = None,
    current_summary: Optional[dict] = None,
    historical_summary: Optional[dict] = None,
    confidence: float = 0.0,
    evidence: Optional[dict] = None,
    restricted: bool = False,
    extra_reasons: Optional[List[str]] = None,
) -> dict:
    comparison: List[dict] = []
    diffs: List[dict] = []
    matched_fields: List[str] = []
    if historical is not None and db is not None:
        historical_summary = historical_summary or _stored_profile(historical).get("summary") or {}
        comparison, diffs, matched_fields = build_comparison(current_summary or {}, historical_summary)
    historical_data = (
        serialize_historical(db, viewer, historical) if historical is not None and db is not None else None
    )
    if restricted and historical_data is not None:
        historical_data = {"restricted": True, "message": RESTRICTED_MESSAGE}
        comparison = []
        diffs = []
    reasons = [reason] + list(extra_reasons or [])
    return {
        "level": level,
        "label": LEVEL_LABELS.get(level, level),
        "match_type": match_type,
        "match_label": MATCH_TYPE_LABELS.get(match_type, match_type),
        "message": reason,
        "reasons": reasons,
        "matched_fingerprint_type": match_type,
        "algorithm_version": {"content": CONTENT_FP_VERSION, "business": BUSINESS_FP_VERSION},
        "confidence": round(float(confidence), 3),
        "extract_confidence": round(float(task.extract_confidence or 0.0), 3),
        "ocr_confidence": None,
        "matched_fields": matched_fields,
        "diff_fields": diffs,
        "comparison": comparison,
        "historical": historical_data,
        "restricted": bool(restricted),
        "evidence": evidence or {},
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def _new_decision(task: DocumentImportTask, current_summary: Optional[dict] = None) -> dict:
    return _build_decision(
        LEVEL_NEW,
        "none",
        "未命中重复指纹，核心业务字段无重复证据",
        task,
        current_summary=current_summary,
        confidence=0.0,
    )


def evaluate_task_dedup(
    db: Session,
    task: DocumentImportTask,
    viewer: Any = None,
    persist: bool = True,
) -> dict:
    """解析完成后评估内容级 / 业务级重复，返回可解释判定并落库。"""
    tenant = tenant_of(task)
    if task.tenant_id != tenant:
        task.tenant_id = tenant
    profile = ensure_business_fingerprint(db, task)
    summary = profile.get("summary") or {}
    decision: Optional[dict] = None

    # 1) 文件级：同企业跨员工 / 跨时间 / 同批次
    file_candidates = _historical_candidates(db, task, DocumentImportTask.file_sha256, task.file_sha256 or "")
    for candidate in file_candidates:
        decision = _build_decision(
            LEVEL_DUPLICATE,
            "sha256",
            "文件内容 SHA-256 完全一致，属于同一文件",
            task,
            candidate,
            viewer,
            db,
            current_summary=summary,
            historical_summary=_stored_profile(candidate).get("summary") or summary,
            confidence=1.0,
            evidence={"file_sha256": task.file_sha256, "file_size": task.file_size, "file_type": task.file_type},
            restricted=not can_view_task(db, viewer, candidate),
        )
        break

    # 2) 内容级：规范化内容指纹完全一致（Excel 重新保存 / 改格式 / 改列宽等）
    if decision is None and task.content_fingerprint and float(task.extract_confidence or 0) >= 0.8:
        content_candidates = _historical_candidates(
            db,
            task,
            DocumentImportTask.content_fingerprint,
            task.content_fingerprint,
            module_scoped=False,
        )
        for candidate in content_candidates:
            if candidate.content_fp_version != task.content_fp_version:
                continue
            candidate_profile = _stored_profile(candidate)
            decision = _build_decision(
                LEVEL_DUPLICATE,
                "content_fingerprint",
                "规范化内容指纹完全一致（已忽略格式、样式、空白与写法差异）",
                task,
                candidate,
                viewer,
                db,
                current_summary=summary,
                historical_summary=candidate_profile.get("summary") or summary,
                confidence=1.0,
                evidence={
                    "content_fingerprint": task.content_fingerprint,
                    "content_fp_version": task.content_fp_version,
                    "extract_method": task.extract_method,
                    "extract_confidence": task.extract_confidence,
                },
                restricted=not can_view_task(db, viewer, candidate),
            )
            break

    # 3) 业务级：业务指纹完全一致（支持 Excel / Word 等不同格式的同一单据）
    if decision is None and task.business_fingerprint and task.module in BUSINESS_MODULES:
        exact_candidates = _historical_candidates(
            db,
            task,
            DocumentImportTask.business_fingerprint,
            task.business_fingerprint,
        )
        for candidate in exact_candidates:
            candidate_profile = ensure_business_fingerprint(db, candidate)
            if candidate.business_fp_version and candidate.business_fp_version != BUSINESS_FP_VERSION:
                continue
            decision = _build_decision(
                LEVEL_DUPLICATE,
                "business_fingerprint",
                "业务字段指纹完全一致：同一往来单位、单据编号、商品明细与金额",
                task,
                candidate,
                viewer,
                db,
                current_summary=summary,
                historical_summary=candidate_profile.get("summary") or {},
                confidence=0.98,
                evidence={
                    "business_fingerprint": task.business_fingerprint,
                    "business_fp_version": BUSINESS_FP_VERSION,
                    "business_key": task.business_key,
                    "extract_method": task.extract_method,
                },
                restricted=not can_view_task(db, viewer, candidate),
            )
            break

    # 4) 业务级：同一往来单位 + 同一单据编号，但明细/金额有差异 → 疑似，展示差异供核对
    if decision is None and task.business_key and task.module in BUSINESS_MODULES:
        key_candidates = _historical_candidates(db, task, DocumentImportTask.business_key, task.business_key)
        for candidate in key_candidates:
            candidate_profile = ensure_business_fingerprint(db, candidate)
            if candidate_profile.get("fingerprint") == task.business_fingerprint:
                continue
            decision = _build_decision(
                LEVEL_SUSPECTED,
                "business_key",
                "同一往来单位与单据编号已存在，但商品明细或金额存在差异，请核对后确认",
                task,
                candidate,
                viewer,
                db,
                current_summary=summary,
                historical_summary=candidate_profile.get("summary") or {},
                confidence=0.85,
                evidence={
                    "business_key": task.business_key,
                    "business_fingerprint": task.business_fingerprint,
                    "business_fp_version": BUSINESS_FP_VERSION,
                },
                restricted=not can_view_task(db, viewer, candidate),
            )
            break

    # 5) 业务级：同一往来单位 + 相同商品明细 + 相同金额（单据编号不同或缺失）→ 疑似
    if decision is None and task.module in BUSINESS_MODULES and task.business_fingerprint:
        if task.extract_confidence >= 0.8:
            stmt = (
                select(DocumentImportTask)
                .where(DocumentImportTask.tenant_id == tenant)
                .where(DocumentImportTask.module == task.module)
                .where(DocumentImportTask.business_fingerprint != "")
                .where(DocumentImportTask.id != task.id)
                .where(DocumentImportTask.stored_path != task.stored_path)
                .where(DocumentImportTask.status != "DUPLICATE")
                .order_by(DocumentImportTask.id.desc())
                .limit(100)
            )
            current_partner = summary.get("partner_key") or ""
            current_items_key = summary.get("items_key") or ""
            current_total = _money(summary.get("total_amount"))
            current_doc_no = _norm_ident(summary.get("doc_no_raw"))
            for candidate in db.scalars(stmt).all():
                candidate_profile = _stored_profile(candidate)
                c_summary = candidate_profile.get("summary") or {}
                if not current_partner or c_summary.get("partner_key") != current_partner:
                    continue
                if not current_items_key or c_summary.get("items_key") != current_items_key:
                    continue
                if _money(c_summary.get("total_amount")) != current_total:
                    continue
                if current_doc_no and _norm_ident(c_summary.get("doc_no_raw")) == current_doc_no:
                    continue  # 同编号已由第 4 步覆盖
                decision = _build_decision(
                    LEVEL_SUSPECTED,
                    "business_similarity",
                    "同一往来单位、相同商品明细与金额，疑似同一单据（单据编号不同或缺失）",
                    task,
                    candidate,
                    viewer,
                    db,
                    current_summary=summary,
                    historical_summary=c_summary,
                    confidence=0.75,
                    evidence={
                        "partner_key": current_partner,
                        "items_key": current_items_key,
                        "total_amount": current_total,
                        "business_fp_version": BUSINESS_FP_VERSION,
                    },
                    restricted=not can_view_task(db, viewer, candidate),
                )
                break

    if decision is None:
        decision = _new_decision(task, summary)
    decision["timings"] = {"evaluated_at": dt.datetime.now().isoformat(timespec="seconds")}
    if persist:
        task.tenant_id = tenant
        task.dedup_state = decision["level"]
        task.dedup_decision_json = _dumps(decision)
        db.add(task)
        db.flush()
    return decision


def serialize_decision(task: DocumentImportTask) -> dict:
    decision = _loads(task.dedup_decision_json, {})
    if not isinstance(decision, dict):
        decision = {}
    if not decision and task.dedup_state:
        decision = {"level": task.dedup_state, "label": LEVEL_LABELS.get(task.dedup_state, task.dedup_state)}
    return decision


# ---------------------------------------------------------------------------
# 提交阶段：统一防重守卫与数据库级幂等锁
# ---------------------------------------------------------------------------
def _record_manual_decision(task: DocumentImportTask, decision: str, username: str, note: str = "") -> None:
    snapshot = _loads(task.mapping_json, {})
    if not isinstance(snapshot, dict):
        snapshot = {}
    log = snapshot.get("audit_log")
    if not isinstance(log, list):
        log = []
    log.append(
        {
            "action": "duplicate_decision",
            "detail": "%s%s" % (note or decision, ("：" + note) if note and note != decision else ""),
            "username": username,
            "at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    snapshot["audit_log"] = log[-200:]
    task.mapping_json = _dumps(snapshot)


def _formal_doc_no_conflict(db: Session, task: DocumentImportTask, profile: dict) -> Optional[dict]:
    module = task.module
    doc_no = str(profile.get("doc_no") or "").strip()
    if not doc_no or module not in DOC_NO_MODELS:
        return None
    model, field, label = DOC_NO_MODELS[module]
    column = getattr(model, field)
    record = db.scalars(select(model).where(column == doc_no).limit(1)).first()
    if record is None:
        return None
    return {
        "entity_type": model.__name__,
        "entity_id": record.id,
        "entity_no": doc_no,
        "field_label": label,
        "message": "确定重复：%s %s 已存在，不能重复导入" % (label, doc_no),
    }


def _find_exact_business_duplicate(
    db: Session, task: DocumentImportTask, profile: dict
) -> Optional[DocumentImportTask]:
    """查找仍然有效的历史同指纹任务（正式记录仍存在或正在导入）。"""
    if not profile.get("fingerprint") or task.module not in BUSINESS_MODULES:
        return None
    stmt = (
        select(DocumentImportTask)
        .where(DocumentImportTask.tenant_id == tenant_of(task))
        .where(DocumentImportTask.module == task.module)
        .where(DocumentImportTask.business_fingerprint == profile["fingerprint"])
        .where(DocumentImportTask.id != task.id)
        .where(DocumentImportTask.stored_path != task.stored_path)
        .where(DocumentImportTask.status.in_(("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED")))
        .order_by(DocumentImportTask.id.asc())
        .limit(20)
    )
    for candidate in db.scalars(stmt).all():
        if candidate.business_fp_version and candidate.business_fp_version != BUSINESS_FP_VERSION:
            continue
        if _surviving_entities(db, candidate):
            return candidate
    return None


def _find_suspected_duplicate(
    db: Session, task: DocumentImportTask, profile: dict, summary: dict
) -> Optional[DocumentImportTask]:
    if task.module not in BUSINESS_MODULES or not profile.get("fingerprint"):
        return None
    partner_key = summary.get("partner_key") or ""
    items_key = summary.get("items_key") or ""
    total = _money(summary.get("total_amount"))
    doc_no = _norm_ident(summary.get("doc_no_raw"))
    if not partner_key or not items_key:
        return None
    stmt = (
        select(DocumentImportTask)
        .where(DocumentImportTask.tenant_id == tenant_of(task))
        .where(DocumentImportTask.module == task.module)
        .where(DocumentImportTask.business_fingerprint != "")
        .where(DocumentImportTask.id != task.id)
        .where(DocumentImportTask.stored_path != task.stored_path)
        .where(DocumentImportTask.status.in_(("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED")))
        .order_by(DocumentImportTask.id.desc())
        .limit(100)
    )
    for candidate in db.scalars(stmt).all():
        if candidate.business_fp_version and candidate.business_fp_version != BUSINESS_FP_VERSION:
            continue
        if not _surviving_entities(db, candidate):
            continue
        candidate_profile = _stored_profile(candidate)
        if candidate_profile.get("fingerprint") == profile.get("fingerprint"):
            continue  # 完全一致由确定重复分支处理
        c_summary = candidate_profile.get("summary") or {}
        if c_summary.get("partner_key") != partner_key:
            continue
        if c_summary.get("items_key") != items_key:
            continue
        if _money(c_summary.get("total_amount")) != total:
            continue
        if doc_no and _norm_ident(c_summary.get("doc_no_raw")) == doc_no:
            continue
        return candidate
    return None


def check_commit_duplicate(
    db: Session,
    task: DocumentImportTask,
    user: Any,
    options: Optional[dict] = None,
) -> dict:
    """提交前统一防重守卫。

    返回 {"blocked": bool, "requires_confirmation": bool, "decision": {...}}。
    - 确定重复（正式单号已存在 / 同内容或同业务指纹且历史正式记录仍存在）→ 始终阻止。
    - 高度疑似重复 → 未人工确认时要求确认；确认后记录依据并放行（正式唯一约束仍然生效）。
    """
    options = dict(options or {})
    task.tenant_id = tenant_of(task)
    # 提交前按当前预览行重新计算业务指纹（用户可能已人工修改行/元数据）
    profile = task_business_profile(db, task)
    apply_fingerprints(db, task, content_result=None, profile=profile)
    summary = profile.get("summary") or {}

    manual = str(options.get("duplicate_decision") or "").strip()
    if not manual and options.get("confirm_duplicate"):
        manual = "confirm_continue"
    explicit_manual = manual
    if not manual:
        persisted = _loads(task.options_json, {})
        if isinstance(persisted, dict):
            manual = str(persisted.get("duplicate_decision") or "").strip()
    if explicit_manual in ("confirm_continue", "mark_different"):
        if user is not None:
            _record_manual_decision(
                task,
                explicit_manual,
                getattr(user, "username", "user"),
                "人工确认继续导入" if explicit_manual == "confirm_continue" else "人工标记为不同单据",
            )
        stored_options = _loads(task.options_json, {})
        if not isinstance(stored_options, dict):
            stored_options = {}
        stored_options["duplicate_decision"] = explicit_manual
        stored_options["duplicate_decision_at"] = dt.datetime.now().isoformat(timespec="seconds")
        task.options_json = _dumps(stored_options)

    def _suspected_decision(candidate, match_type, reason, confidence):
        candidate_profile = ensure_business_fingerprint(db, candidate)
        return _build_decision(
            LEVEL_SUSPECTED,
            match_type,
            reason,
            task,
            candidate,
            user,
            db,
            current_summary=summary,
            historical_summary=candidate_profile.get("summary") or {},
            confidence=confidence,
            evidence={
                "business_key": task.business_key,
                "business_fingerprint": profile.get("fingerprint"),
                "items_key": summary.get("items_key"),
                "business_fp_version": BUSINESS_FP_VERSION,
            },
        )

    def _hold_for_confirmation(decision):
        decision["requires_confirmation"] = True
        task.dedup_state = LEVEL_SUSPECTED
        task.dedup_decision_json = _dumps(decision)
        db.add(task)
        db.flush()
        return {"blocked": False, "requires_confirmation": True, "decision": decision}

    # 1) 同一往来单位 + 同一单据编号，但明细/金额有差异 → 疑似，先展示差异交由人工复核
    #    （完全一致的业务指纹跳过，交给下方确定重复分支）
    suspected_decision: Optional[dict] = None
    if task.business_key and task.module in BUSINESS_MODULES:
        for candidate in _historical_candidates(db, task, DocumentImportTask.business_key, task.business_key):
            if candidate.status not in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED"):
                continue
            if not _surviving_entities(db, candidate):
                continue
            candidate_profile = ensure_business_fingerprint(db, candidate)
            if candidate_profile.get("fingerprint") == profile.get("fingerprint"):
                continue
            decision = _suspected_decision(
                candidate,
                "business_key",
                "同一往来单位与单据编号已存在，但商品明细或金额存在差异，请核对后确认",
                0.8,
            )
            if manual in ("confirm_continue", "mark_different"):
                decision["manual_decision"] = manual
                suspected_decision = decision
            else:
                return _hold_for_confirmation(decision)
            break

    # 2) 正式业务唯一编号（order_no / inbound_no / bom_no / quote_no）
    #    即使人工确认继续导入，也不能绕过正式业务唯一约束
    conflict = _formal_doc_no_conflict(db, task, profile)
    if conflict is not None:
        decision = _build_decision(
            LEVEL_DUPLICATE,
            "formal_unique_doc_no",
            conflict["message"],
            task,
            current_summary=summary,
            confidence=1.0,
            evidence={
                "doc_no": profile.get("doc_no"),
                "doc_no_field": profile.get("doc_no_field"),
                "formal_entity_type": conflict["entity_type"],
                "formal_entity_id": conflict["entity_id"],
                "formal_entity_no": conflict["entity_no"],
            },
        )
        if manual in ("confirm_continue", "mark_different"):
            decision["manual_decision"] = manual
        decision["formal_conflict"] = conflict
        task.dedup_state = LEVEL_DUPLICATE
        task.dedup_decision_json = _dumps(decision)
        db.add(task)
        db.flush()
        return {"blocked": True, "requires_confirmation": False, "decision": decision}

    # 3) 同内容指纹 + 同业务指纹且历史正式记录仍存在（同一文件被允许重新导入）
    if task.content_fingerprint and profile.get("fingerprint"):
        content_candidates = _historical_candidates(
            db,
            task,
            DocumentImportTask.content_fingerprint,
            task.content_fingerprint,
            module_scoped=False,
        )
        for candidate in content_candidates:
            if candidate.content_fp_version != task.content_fp_version:
                continue
            if candidate.status not in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED"):
                continue
            if not _surviving_entities(db, candidate):
                continue
            candidate_profile = ensure_business_fingerprint(db, candidate)
            if candidate_profile.get("fingerprint") != profile.get("fingerprint"):
                continue
            decision = _build_decision(
                LEVEL_DUPLICATE,
                "content_fingerprint",
                "确定重复：与历史任务 %s（%s，%s）内容一致，已导入的正式业务记录已存在，不能重复创建"
                % (candidate.task_no, candidate.username, _fmt_dt(candidate.created_at)),
                task,
                candidate,
                user,
                db,
                current_summary=summary,
                historical_summary=candidate_profile.get("summary") or {},
                confidence=1.0,
                evidence={
                    "content_fingerprint": task.content_fingerprint,
                    "business_fingerprint": profile.get("fingerprint"),
                    "content_fp_version": task.content_fp_version,
                    "business_fp_version": BUSINESS_FP_VERSION,
                },
            )
            return {"blocked": True, "requires_confirmation": False, "decision": decision}

    # 4) 业务指纹完全一致且历史正式记录仍存在（跨格式同一单据 / 无单号单据）
    exact = _find_exact_business_duplicate(db, task, profile)
    if exact is not None:
        exact_profile = ensure_business_fingerprint(db, exact)
        decision = _build_decision(
            LEVEL_DUPLICATE,
            "business_fingerprint",
            "确定重复：与历史任务 %s（%s，%s）业务字段完全一致，正式业务记录已存在，不能重复创建"
            % (exact.task_no, exact.username, _fmt_dt(exact.created_at)),
            task,
            exact,
            user,
            db,
            current_summary=summary,
            historical_summary=exact_profile.get("summary") or {},
            confidence=0.98,
            evidence={
                "business_fingerprint": profile.get("fingerprint"),
                "business_key": task.business_key,
                "business_fp_version": BUSINESS_FP_VERSION,
            },
        )
        return {"blocked": True, "requires_confirmation": False, "decision": decision}

    # 5) 同往来单位 + 相同商品明细与金额，但单号不同/缺失 → 疑似，不盲目阻止
    if suspected_decision is None:
        similar = _find_suspected_duplicate(db, task, profile, summary)
        if similar is not None:
            decision = _suspected_decision(
                similar,
                "business_similarity",
                "同一往来单位、相同商品明细与金额，疑似同一单据（单据编号不同或缺失），请核对后确认",
                0.75,
            )
            if manual in ("confirm_continue", "mark_different"):
                decision["manual_decision"] = manual
                suspected_decision = decision
            else:
                return _hold_for_confirmation(decision)

    # 6) 已人工确认的疑似重复 → 记录处理结果并放行
    if suspected_decision is not None:
        task.dedup_state = "confirmed_new" if manual == "mark_different" else "confirmed_continue"
        task.dedup_decision_json = _dumps(
            {
                **suspected_decision,
                "resolved_by": manual,
                "resolved_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
        )
        db.add(task)
        db.flush()
        return {"blocked": False, "requires_confirmation": False, "decision": suspected_decision}

    # 7) 正常新单据
    decision = _new_decision(task, summary)
    if manual in ("confirm_continue", "mark_different"):
        decision["manual_decision"] = manual
    task.dedup_state = LEVEL_NEW
    task.dedup_decision_json = _dumps(decision)
    db.add(task)
    db.flush()
    return {"blocked": False, "requires_confirmation": False, "decision": decision}


def commit_lock_key(task: DocumentImportTask) -> Optional[str]:
    """提交幂等锁键：同一租户同一业务指纹（缺失时回退内容指纹）只允许一个任务写入。"""
    fingerprint = task.business_fingerprint or task.content_fingerprint or ""
    if not fingerprint:
        return None
    return ("%s:%s" % (tenant_of(task), fingerprint))[:120]


def _surviving_conflict_task(db: Session, task: DocumentImportTask, key: str) -> Optional[DocumentImportTask]:
    return db.scalars(
        select(DocumentImportTask)
        .where(DocumentImportTask.commit_key == key)
        .where(DocumentImportTask.id != task.id)
        .order_by(DocumentImportTask.id.asc())
        .limit(5)
    ).first()


def acquire_commit_key(db: Session, task: DocumentImportTask) -> Optional[dict]:
    """数据库级提交幂等保护：唯一索引冲突时返回冲突信息，不依赖应用层互斥锁。"""
    key = commit_lock_key(task)
    if not key:
        return None
    # 必须在 savepoint 内部赋值并 flush：begin_nested() 可能触发自动 flush，
    # 放在外面会让唯一键冲突逃逸出 try/except，导致 400 原始数据库错误。
    savepoint = db.begin_nested()
    try:
        task.commit_key = key
        db.add(task)
        db.flush()
        savepoint.commit()
        return None
    except IntegrityError:
        savepoint.rollback()
        db.expire(task, ["commit_key"])
        conflict = _surviving_conflict_task(db, task, key)
        if conflict is None:
            return {"conflict_task_id": None, "conflict_task_no": "", "status": ""}
        # 历史任务已完成但正式记录已被撤销/删除 → 释放旧锁键后重试占用
        if conflict.status not in ("IMPORTING",) and not _surviving_entities(db, conflict):
            conflict.commit_key = None
            db.add(conflict)
            db.flush()
            retry_savepoint = db.begin_nested()
            try:
                task.commit_key = key
                db.add(task)
                db.flush()
                retry_savepoint.commit()
                return None
            except IntegrityError:
                retry_savepoint.rollback()
                db.expire(task, ["commit_key"])
        return {
            "conflict_task_id": conflict.id,
            "conflict_task_no": conflict.task_no,
            "status": conflict.status,
        }


def release_commit_key(task: DocumentImportTask) -> None:
    task.commit_key = None
