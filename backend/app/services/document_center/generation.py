"""单据生成编排：真实数据 → 模板选择 → 字段映射 → 渲染 → 落盘 → 快照留痕。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import DocumentTemplate, GeneratedDocument, User
from .. import pdf_render
from . import mapping as mapping_service
from . import renderers
from .resolver import STANDARD_COLUMNS, resolve
from .selection import candidates as template_candidates
from .selection import select_template

MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def template_mappings(template: Optional[DocumentTemplate]) -> List[dict]:
    if not template:
        return []
    analysis = template.analysis or {}
    if analysis.get("mappings"):
        return analysis["mappings"]
    return mapping_service.normalize_mappings(analysis.get("fields") or [], [])


def _save_output(data: bytes, filename: str, output_format: str) -> Tuple[str, str]:
    now = datetime.now()
    folder = settings.UPLOAD_DIR / "generated" / now.strftime("%Y%m")
    folder.mkdir(parents=True, exist_ok=True)
    safe = filename.replace("/", "_").replace("\\", "_")
    name = f"{now.strftime('%H%M%S')}_{_hash(data)[:10]}_{safe}"
    path = folder / name
    path.write_bytes(data)
    return f"/uploads/generated/{now.strftime('%Y%m')}/{name}", name


def _page_count(data: bytes, output_format: str, items: int) -> int:
    if output_format == "pdf":
        try:
            from pypdf import PdfReader

            return len(PdfReader(__import__("io").BytesIO(data)).pages)
        except Exception:  # noqa: BLE001
            return 0
    if output_format == "docx":
        return max(1, (items + 14) // 15)
    return 1


def completeness(data: dict) -> dict:
    warnings = list(data.get("warnings") or [])
    missing = []
    if not data.get("doc_no"):
        missing.append("单据编号")
    if data.get("doc_type") not in ("transfer", "stocktake", "bom", "invoice", "payment", "supplier_payment"):
        if not (data.get("partner") or {}).get("name"):
            missing.append("往来单位")
    if not data.get("items") and data.get("doc_type") not in ("payment", "supplier_payment", "invoice", "statement", "supplier_statement"):
        missing.append("商品明细")
        warnings.append("该单据没有明细行，请确认业务数据是否完整。")
    return {
        "ready": not missing and not data.get("blocked"),
        "missing": missing,
        "warnings": warnings,
        "item_count": len(data.get("items") or []),
        "total_amount": (data.get("totals") or {}).get("total_amount", 0),
    }


def _build_from_data(
    db: Session,
    doc_type: str,
    data: dict,
    template_id: Optional[int],
    output_format: str,
    *,
    copies: int = 1,
    watermark: str = "",
) -> dict:
    if data.get("blocked"):
        raise ValueError("；".join(data.get("warnings") or ["该单据当前状态不允许生成正式单据"]))
    template = select_template(db, doc_type, data, template_id)
    mappings = template_mappings(template)
    mapping_values = mapping_service.apply_mapping(data, mappings)
    content, review, actual_format = renderers.render_output(
        template, data, mappings, mapping_values, output_format
    )
    return {
        "data": data,
        "template": template,
        "mappings": mappings,
        "mapping_values": mapping_values,
        "content": content,
        "review_required": review,
        "output_format": actual_format,
        "requested_format": output_format,
        "candidates": template_candidates(db, doc_type, data),
        "completeness": completeness(data),
    }


def _build(
    db: Session,
    doc_type: str,
    record_id: int,
    template_id: Optional[int],
    output_format: str,
    *,
    copies: int = 1,
    watermark: str = "",
) -> dict:
    data = resolve(db, doc_type, record_id)
    if not data:
        raise ValueError("业务单据不存在或该类型暂未接入")
    return _build_from_data(
        db, doc_type, data, template_id, output_format, copies=copies, watermark=watermark
    )


def preview(
    db: Session,
    doc_type: str,
    record_id: int,
    template_id: Optional[int] = None,
    output_format: str = "pdf",
) -> dict:
    built = _build(db, doc_type, record_id, template_id, output_format)
    data = built["data"]
    built["filename"] = f"{data.get('title', '单据')}_{data.get('doc_no', '')}.{built['output_format']}"
    return built


def generate(
    db: Session,
    doc_type: str,
    record_id: int,
    *,
    user: User,
    template_id: Optional[int] = None,
    output_format: str = "pdf",
    copies: int = 1,
    watermark: str = "",
    idempotency_key: str = "",
) -> GeneratedDocument:
    if idempotency_key:
        existing = db.scalar(
            select(GeneratedDocument)
            .where(GeneratedDocument.idempotency_key == idempotency_key)
            .where(GeneratedDocument.generation_status == "generated")
        )
        if existing:
            return existing
    built = _build(db, doc_type, record_id, template_id, output_format, copies=copies, watermark=watermark)
    data = built["data"]
    content = built["content"]
    template = built["template"]
    filename = f"{data.get('title', '单据')}_{data.get('doc_no', '')}.{built['output_format']}"
    url, stored_name = _save_output(content, filename, built["output_format"])
    snapshot = {
        "data": data,
        "mappings": built["mappings"],
        "template": {
            "id": template.id if template else None,
            "name": template.name if template else "",
            "version": template.template_version if template else 0,
            "source_format": template.source_format if template else "builtin",
        },
        "completeness": built["completeness"],
        "review_required": built["review_required"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    record = GeneratedDocument(
        doc_type=doc_type,
        business_record_id=record_id,
        business_no=data.get("doc_no", ""),
        template_id=template.id if template else None,
        template_version=template.template_version if template else 0,
        source_snapshot=snapshot,
        snapshot_hash=_hash(_canonical(snapshot).encode("utf-8")),
        output_format=built["output_format"],
        output_file=url,
        output_filename=stored_name,
        file_hash=_hash(content),
        page_count=_page_count(content, built["output_format"], len(data.get("items") or [])),
        size_bytes=len(content),
        generation_status="generated",
        idempotency_key=idempotency_key or "",
        created_by=user.username,
    )
    db.add(record)
    if template:
        template.usage_count = int(template.usage_count or 0) + 1
    db.commit()
    db.refresh(record)
    return record


def custom_data(payload: dict) -> dict:
    """自定义业务单据：数据由用户填写，不冒充任何正式业务记录。"""
    from datetime import date as date_cls

    def _float(value) -> float:
        try:
            return round(float(value or 0), 2)
        except (TypeError, ValueError):
            return 0.0

    items = []
    for index, item in enumerate(payload.get("items") or []):
        row = {
            "no": index + 1,
            "sku": str(item.get("sku") or ""),
            "name": str(item.get("name") or ""),
            "spec": str(item.get("spec") or ""),
            "unit": str(item.get("unit") or ""),
            "quantity": _float(item.get("quantity")),
            "unit_price": _float(item.get("unit_price")),
            "amount": _float(item.get("amount")),
            "remark": str(item.get("remark") or ""),
        }
        if not row["amount"] and row["quantity"] and row["unit_price"]:
            row["amount"] = round(row["quantity"] * row["unit_price"], 2)
        items.append(row)
    gross = sum(row["amount"] for row in items)
    partner_name = str(payload.get("partner_name") or "")
    doc_no = str(payload.get("doc_no") or "")
    date_text = str(payload.get("date") or date_cls.today().isoformat())
    totals = {
        "gross_amount": _float(payload.get("gross_amount") or gross),
        "discount_amount": _float(payload.get("discount_amount")),
        "tax_amount": _float(payload.get("tax_amount")),
        "total_amount": _float(payload.get("total_amount") or gross),
        "total_quantity": _float(sum(row["quantity"] for row in items)),
    }
    if not totals["total_amount"]:
        totals["total_amount"] = gross
    data = {
        "doc_type": "custom",
        "title": str(payload.get("title") or "自定义单据"),
        "doc_no": doc_no,
        "business_record_id": 0,
        "date": date_text,
        "datetime": f"{date_text} 00:00",
        "status": "custom",
        "status_text": "自定义单据（人工填写）",
        "formal": True,
        "blocked": False,
        "warnings": ["自定义单据数据由用户手工填写，请核对后再打印或归档。"],
        "created_by": str(payload.get("created_by") or ""),
        "company": str(payload.get("company") or ""),
        "remark": str(payload.get("remark") or ""),
        "warehouse_name": str(payload.get("warehouse_name") or ""),
        "location_code": str(payload.get("location_code") or ""),
        "partner": {
            "name": partner_name,
            "contact": str(payload.get("partner_contact") or ""),
            "phone": str(payload.get("partner_phone") or ""),
            "address": str(payload.get("partner_address") or ""),
        },
        "header": {
            "doc_no": doc_no,
            "date": date_text,
            "status_text": "自定义单据（人工填写）",
            "partner_name": partner_name,
            "partner_contact": str(payload.get("partner_contact") or ""),
            "partner_phone": str(payload.get("partner_phone") or ""),
            "partner_address": str(payload.get("partner_address") or ""),
            "remark": str(payload.get("remark") or ""),
            "warehouse_name": str(payload.get("warehouse_name") or ""),
        },
        "items": items,
        "columns": [dict(column) for column in STANDARD_COLUMNS],
        "rows": [dict(row) for row in items],
        "totals": totals,
        "totals_rows": [
            {"key": "gross_amount", "label": "商品金额", "value": f"¥ {totals['gross_amount']:,.2f}", "bold": False},
            {"key": "tax_amount", "label": "税额", "value": f"¥ {totals['tax_amount']:,.2f}", "bold": False},
            {"key": "total_amount", "label": "合计金额", "value": f"¥ {totals['total_amount']:,.2f}", "bold": True},
        ],
        "meta": [
            ("往来单位", partner_name),
            ("日期", date_text),
            ("仓库", str(payload.get("warehouse_name") or "")),
            ("制单人", str(payload.get("created_by") or "")),
        ],
        "signs": payload.get("signs") or ["制单", "审核"],
        "snapshot_meta": {"manual": True, "model": "custom"},
    }
    return data


def generate_custom(
    db: Session,
    payload: dict,
    *,
    user: User,
    template_id: Optional[int] = None,
    output_format: str = "pdf",
    idempotency_key: str = "",
) -> GeneratedDocument:
    data = custom_data(payload)
    if not data["doc_no"]:
        raise ValueError("自定义单据必须填写单据编号")
    built = _build_from_data(db, "custom", data, template_id, output_format)
    filename = f"{data['title']}_{data['doc_no']}.{built['output_format']}"
    url, stored_name = _save_output(built["content"], filename, built["output_format"])
    snapshot = {
        "data": data,
        "mappings": built["mappings"],
        "template": {
            "id": built["template"].id if built["template"] else None,
            "name": built["template"].name if built["template"] else "",
            "version": built["template"].template_version if built["template"] else 0,
            "source_format": built["template"].source_format if built["template"] else "builtin",
        },
        "completeness": built["completeness"],
        "review_required": built["review_required"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    record = GeneratedDocument(
        doc_type="custom",
        business_record_id=0,
        business_no=data["doc_no"],
        template_id=built["template"].id if built["template"] else None,
        template_version=built["template"].template_version if built["template"] else 0,
        source_snapshot=snapshot,
        snapshot_hash=_hash(_canonical(snapshot).encode("utf-8")),
        output_format=built["output_format"],
        output_file=url,
        output_filename=stored_name,
        file_hash=_hash(built["content"]),
        page_count=_page_count(built["content"], built["output_format"], len(data["items"])),
        size_bytes=len(built["content"]),
        generation_status="generated",
        idempotency_key=idempotency_key or "",
        created_by=user.username,
    )
    db.add(record)
    if built["template"]:
        built["template"].usage_count = int(built["template"].usage_count or 0) + 1
    db.commit()
    db.refresh(record)
    return record


def merge_generated(db: Session, ids: List[int], *, user: User, watermark: str = "") -> GeneratedDocument:
    """把多张已生成的 PDF 合并成一个文件，用于连续/批量打印。"""
    rows = []
    for generated_id in ids:
        row = db.get(GeneratedDocument, generated_id)
        if not row or row.generation_status != "generated":
            raise ValueError(f"生成记录 #{generated_id} 不存在或不可打印")
        if row.output_format != "pdf":
            raise ValueError("批量合并打印仅支持 PDF 文件")
        path = output_path(row)
        if not path or not path.is_file():
            raise ValueError(f"生成文件 {row.business_no} 已丢失，请重新生成")
        rows.append(row)
    if not rows:
        raise ValueError("请选择至少一张已生成单据")
    documents = []
    for row in rows:
        path = output_path(row)
        documents.append(path.read_bytes())
    merged = pdf_render.merge_pdfs(documents)
    filename = f"批量打印_{len(rows)}张.pdf"
    url, stored = _save_output(merged, filename, "pdf")
    snapshot = {
        "batch": True,
        "ids": ids,
        "documents": [
            {"id": row.id, "business_no": row.business_no, "doc_type": row.doc_type,
             "output_filename": row.output_filename}
            for row in rows
        ],
        "data": {},
        "template": {"id": None, "name": "批量合并", "version": 0, "source_format": "pdf"},
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    record = GeneratedDocument(
        doc_type=rows[0].doc_type,
        business_record_id=0,
        business_no=f"批量 {len(rows)} 张",
        template_id=None,
        template_version=0,
        source_snapshot=snapshot,
        snapshot_hash=_hash(_canonical(snapshot).encode("utf-8")),
        output_format="pdf",
        output_file=url,
        output_filename=stored,
        file_hash=_hash(merged),
        page_count=_page_count(merged, "pdf", 0),
        size_bytes=len(merged),
        generation_status="generated",
        created_by=user.username,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def serialize_generated(record: GeneratedDocument) -> dict:
    snapshot = record.source_snapshot or {}
    data = snapshot.get("data") or {}
    return {
        "id": record.id,
        "doc_type": record.doc_type,
        "business_record_id": record.business_record_id,
        "business_no": record.business_no,
        "template_id": record.template_id,
        "template_version": record.template_version,
        "template_name": (snapshot.get("template") or {}).get("name", ""),
        "output_format": record.output_format,
        "output_filename": record.output_filename,
        "download_url": f"/api/document-center/generated/{record.id}/file",
        "page_count": record.page_count,
        "size_bytes": record.size_bytes,
        "file_hash": record.file_hash,
        "snapshot_hash": record.snapshot_hash,
        "generation_status": record.generation_status,
        "error_message": record.error_message,
        "review_required": bool(snapshot.get("review_required")),
        "warnings": (snapshot.get("data") or {}).get("warnings") or [],
        "item_count": len(data.get("items") or []),
        "total_amount": (data.get("totals") or {}).get("total_amount", 0),
        "formal": bool(data.get("formal")),
        "status_text": data.get("status_text", ""),
        "created_by": record.created_by,
        "created_at": record.created_at.isoformat(timespec="seconds") if record.created_at else "",
    }


def output_path(record: GeneratedDocument) -> Optional[Path]:
    prefix = "/uploads/"
    if not record.output_file or not record.output_file.startswith(prefix):
        return None
    path = (settings.UPLOAD_DIR / record.output_file[len(prefix):]).resolve()
    if settings.UPLOAD_DIR.resolve() not in path.parents:
        return None
    return path


def sample_data(doc_type: str) -> dict:
    """映射编辑器在未选业务记录时使用的明确示例数据。"""
    from .registry import get_spec

    spec = get_spec(doc_type)
    partner = {
        "id": 0, "name": "示例客户/供应商", "contact": "张三", "phone": "13800000000",
        "email": "demo@example.com", "address": "示例地址", "level": "A", "credit_limit": 100000,
    }
    return {
        "doc_type": doc_type,
        "title": spec.label if spec else "示例单据",
        "doc_no": "DEMO-20261211-001",
        "business_record_id": 0,
        "date": "2026-12-11",
        "datetime": "2026-12-11 10:00",
        "status": "confirmed",
        "status_text": "已确认（示例）",
        "formal": True,
        "blocked": False,
        "warnings": ["当前使用示例数据，仅用于检查字段填充位置。"],
        "created_by": "demo",
        "company": "示例企业",
        "remark": "示例备注",
        "warehouse_name": "主仓",
        "location_code": "A-01",
        "partner": partner,
        "header": {
            "doc_no": "DEMO-20261211-001", "date": "2026-12-11", "status_text": "已确认（示例）",
            "created_by": "demo", "partner_name": partner["name"], "partner_contact": partner["contact"],
            "partner_phone": partner["phone"], "partner_address": partner["address"], "remark": "示例备注",
        },
        "items": [
            {"no": 1, "sku": "SKU-001", "name": "示例商品 A", "spec": "标准", "unit": "件",
             "quantity": 10, "unit_price": 88, "amount": 880, "remark": ""},
            {"no": 2, "sku": "SKU-002", "name": "示例商品 B", "spec": "加厚", "unit": "箱",
             "quantity": 2, "unit_price": 260, "amount": 520, "remark": ""},
        ],
        "columns": [
            {"key": "no", "label": "序号", "width": 0.6, "align": "center"},
            {"key": "sku", "label": "商品编码", "width": 1.2},
            {"key": "name", "label": "商品名称", "width": 2.6},
            {"key": "spec", "label": "规格", "width": 1.0},
            {"key": "unit", "label": "单位", "width": 0.7, "align": "center"},
            {"key": "quantity", "label": "数量", "width": 0.9, "align": "right"},
            {"key": "unit_price", "label": "单价", "width": 1.0, "align": "right", "format": "money"},
            {"key": "amount", "label": "金额", "width": 1.2, "align": "right", "format": "money"},
        ],
        "rows": [],
        "totals": {"gross_amount": 1400, "discount_amount": 0, "tax_amount": 0,
                   "total_amount": 1400, "total_quantity": 12},
        "totals_rows": [
            {"key": "gross_amount", "label": "商品金额", "value": "¥ 1,400.00", "bold": False},
            {"key": "total_amount", "label": "合计金额", "value": "¥ 1,400.00", "bold": True},
        ],
        "meta": [("往来单位", partner["name"]), ("日期", "2026-12-11"), ("状态", "示例")],
        "signs": list(spec.signs) if spec else ["制单", "审核"],
        "snapshot_meta": {"demo": True},
    }


def preview_template(template: DocumentTemplate, doc_type: str, output_format: str = "pdf",
                     record_id: Optional[int] = None, db: Optional[Session] = None) -> dict:
    data = resolve(db, doc_type, record_id) if db and record_id else None
    if not data:
        data = sample_data(doc_type)
    mappings = template_mappings(template)
    mapping_values = mapping_service.apply_mapping(data, mappings)
    content, review, actual_format = renderers.render_output(
        template, data, mappings, mapping_values, output_format
    )
    return {
        "content": content,
        "output_format": actual_format,
        "review_required": review,
        "mappings": mappings,
        "data": data,
        "filename": f"{data.get('title', '单据')}_{data.get('doc_no', '')}.{actual_format}",
    }
