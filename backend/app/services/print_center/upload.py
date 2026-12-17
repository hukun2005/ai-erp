"""打印模板上传与解析：docx / xlsx / pdf / 图片背景。

任务书 §10.1–§10.3 的落地口径：
- 上传只保存原文件与解析结果，不改业务数据；
- 自动识别常用单据字段（单号/日期/客户/供应商/商品/数量/单价/金额/税额/合计/仓库/批次/制单人/审核人），
  识别不到的字段由用户手动映射；
- 应用映射时生成正式打印模板（BusinessPrintTemplate），字段必须已注册且当前用户有打印权限；
- 图片模板只作为背景素材归档，不参与字段识别。
"""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Dict, List

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...models import PrintTemplateUpload, User
from ..field_registry import catalog, service as field_service
from . import service as print_service

SUPPORTED_EXT = {".docx", ".xlsx", ".pdf", ".png", ".jpg", ".jpeg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg"}
MAX_SIZE = 10 * 1024 * 1024
SUBDIR = "print_templates"

# 规范字段 → 识别关键词（顺序即优先级）
CANONICAL_LABELS: List[tuple] = [
    ("doc_no", ("单据编号", "单号", "订单号", "编号")),
    ("date", ("日期", "下单日期", "制单日期", "开单日期")),
    ("customer", ("客户", "客户名称", "购货单位", "需方")),
    ("supplier", ("供应商", "供货单位", "供方")),
    ("product", ("商品名称", "品名", "产品名称", "物料名称", "货品名称")),
    ("sku", ("商品编码", "物料编码", "料号", "规格型号", "编码")),
    ("quantity", ("数量",)),
    ("unit_price", ("单价",)),
    ("amount", ("金额",)),
    ("tax", ("税额", "税率")),
    ("total", ("合计", "总额", "价税合计", "总计")),
    ("warehouse", ("仓库", "库位")),
    ("batch", ("批次", "批号")),
    ("creator", ("制单人", "制单")),
    ("auditor", ("审核人", "审核")),
]

FIELD_KEY_HINTS = {
    "doc_no": ("no", "order_no", "doc_no", "code"),
    "date": ("date", "time", "at"),
    "customer": ("customer", "client"),
    "supplier": ("supplier", "vendor"),
    "product": ("product", "name", "item"),
    "sku": ("sku", "code", "spec", "model"),
    "quantity": ("qty", "quantity"),
    "unit_price": ("price", "unit_price"),
    "amount": ("amount", "total"),
    "tax": ("tax",),
    "total": ("total", "amount"),
    "warehouse": ("warehouse", "location"),
    "batch": ("batch", "lot"),
    "creator": ("created_by", "creator", "maker"),
    "auditor": ("auditor", "approved_by", "checked_by"),
}


def _extract_text(path: Path, ext: str) -> List[str]:
    """按文件类型抽取文本行，解析失败抛出可读错误。"""
    try:
        if ext == ".docx":
            import docx

            document = docx.Document(str(path))
            lines = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                for row in table.rows:
                    lines.append(" ".join(cell.text for cell in row.cells))
            return [line for line in lines if line and line.strip()]
        if ext == ".xlsx":
            import openpyxl

            workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            lines = []
            for sheet in workbook.worksheets:
                for row in sheet.iter_rows(values_only=True):
                    text = " ".join(str(cell) for cell in row if cell is not None)
                    if text.strip():
                        lines.append(text)
            workbook.close()
            return lines
        if ext == ".pdf":
            import pypdf

            reader = pypdf.PdfReader(str(path))
            lines = []
            for page in reader.pages:
                text = page.extract_text() or ""
                lines.extend(line for line in text.splitlines() if line.strip())
            return lines
    except Exception as error:  # noqa: BLE001 - 解析失败统一转成可读错误
        raise ValueError(f"模板文件解析失败：{error}") from error
    return []


def _detect_labels(lines: List[str]) -> List[dict]:
    text = "\n".join(lines)
    labels = []
    for key, keywords in CANONICAL_LABELS:
        matched = next((word for word in keywords if word in text), "")
        if not matched:
            continue
        sample = next((line for line in lines if matched in line), "")
        labels.append({"key": key, "keyword": matched, "sample": sample[:120]})
    return labels


def _auto_mapping(labels: List[dict], fields: List[dict]) -> Dict[str, str]:
    """按标签关键词与字段中文名/字段名相似度自动映射，识别不到留空由用户手动指定。"""
    mapping: Dict[str, str] = {}
    used = set()
    for label in labels:
        keywords = dict(CANONICAL_LABELS)[label["key"]]
        hints = FIELD_KEY_HINTS.get(label["key"], ())
        best = ""
        best_score = 0
        for field in fields:
            field_key = field["field_key"]
            if field_key in used:
                continue
            names = f"{field.get('label') or ''}{field.get('default_label') or ''}"
            score = 0
            if any(word in names for word in keywords):
                score = 3
            elif any(hint in field_key for hint in hints):
                score = 2
            if score > best_score:
                best, best_score = field_key, score
        if best:
            mapping[label["key"]] = best
            used.add(best)
    return mapping


def _print_fields(db: Session, user: User, module_key: str) -> List[dict]:
    return field_service.user_fields(db, user, module_key, capability="print")


def serialize_upload(row: PrintTemplateUpload) -> dict:
    return {
        "id": row.id,
        "module_key": row.module_key,
        "filename": row.filename,
        "ext": row.ext,
        "size": row.size,
        "source_type": row.source_type,
        "stored_path": row.stored_path,
        "parsed_labels": row.parsed_labels or [],
        "mapping": row.mapping or {},
        "status": row.status,
        "template_id": row.template_id,
        "note": row.note,
        "uploaded_by": row.uploaded_by,
        "created_at": row.created_at,
    }


def create_upload(
    db: Session,
    user: User,
    *,
    module_key: str,
    filename: str,
    content: bytes,
) -> dict:
    module = catalog.module_of(module_key)
    if not module:
        raise HTTPException(status_code=400, detail="业务模块未注册")
    if not field_service.module_access(user, module_key):
        raise HTTPException(status_code=403, detail=f"当前角色无此业务模块权限（{module['permission']}）")
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXT:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的模板格式 {ext or '（无扩展名）'}，仅支持 docx / xlsx / pdf / png / jpg",
        )
    if not content:
        raise HTTPException(status_code=400, detail="模板文件为空")
    if len(content) > MAX_SIZE:
        raise HTTPException(status_code=400, detail="模板文件不能超过 10MB")

    directory = Path(settings.UPLOAD_DIR) / SUBDIR
    directory.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    path = directory / stored_name
    path.write_bytes(content)

    source_type = "image" if ext in IMAGE_EXT else "text"
    labels = [] if source_type == "image" else _detect_labels(_extract_text(path, ext))
    fields = _print_fields(db, user, module_key)
    mapping = _auto_mapping(labels, fields) if labels else {}

    row = PrintTemplateUpload(
        tenant_id=field_service.tenant_of(user),
        module_key=module_key,
        filename=(filename or stored_name)[:200],
        ext=ext,
        size=len(content),
        stored_path=f"/uploads/{SUBDIR}/{stored_name}",
        source_type=source_type,
        parsed_labels=labels,
        mapping=mapping,
        status="mapped" if mapping else "parsed",
        note="图片模板作为背景素材保存，字段需手动映射" if source_type == "image" else "",
        uploaded_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    data = serialize_upload(row)
    data["module_name"] = module["name"]
    data["candidate_fields"] = [
        {"field_key": field["field_key"], "label": field.get("label"), "scope": field["scope"]}
        for field in fields
    ]
    return data


def list_uploads(db: Session, user: User, module_key: str = "") -> List[dict]:
    stmt = select(PrintTemplateUpload).where(
        PrintTemplateUpload.tenant_id == field_service.tenant_of(user)
    )
    if module_key:
        stmt = stmt.where(PrintTemplateUpload.module_key == module_key)
    return [serialize_upload(row) for row in db.scalars(stmt.order_by(PrintTemplateUpload.id.desc())).all()]


def update_mapping(db: Session, user: User, upload_id: int, mapping: dict) -> dict:
    row = db.get(PrintTemplateUpload, upload_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        raise HTTPException(status_code=404, detail="模板上传记录不存在")
    if not isinstance(mapping, dict):
        raise HTTPException(status_code=400, detail="字段映射必须是键值对象")
    allowed_fields = {field["field_key"] for field in _print_fields(db, user, row.module_key)}
    label_keys = {item["key"] for item in (row.parsed_labels or [])}
    cleaned: Dict[str, str] = {}
    for label, field_key in mapping.items():
        if label_keys and label not in label_keys:
            raise HTTPException(status_code=400, detail=f"未识别的模板标签：{label}")
        if not field_key:
            continue
        if field_key not in allowed_fields:
            raise HTTPException(
                status_code=400,
                detail=f"字段 {field_key} 未注册或当前用户无打印权限",
            )
        cleaned[label] = field_key
    row.mapping = cleaned
    row.status = "mapped" if cleaned else "parsed"
    db.commit()
    db.refresh(row)
    return serialize_upload(row)


def apply_mapping(
    db: Session, user: User, upload_id: int, *, name: str = ""
) -> dict:
    """把上传模板的字段映射应用为正式打印模板。"""
    row = db.get(PrintTemplateUpload, upload_id)
    if not row or row.tenant_id != field_service.tenant_of(user):
        raise HTTPException(status_code=404, detail="模板上传记录不存在")
    mapping = row.mapping or {}
    if not mapping:
        raise HTTPException(status_code=400, detail="请先完成字段映射再生成打印模板")
    fields = {field["field_key"]: field for field in _print_fields(db, user, row.module_key)}
    header: List[str] = []
    items: List[str] = []
    for field_key in mapping.values():
        field = fields.get(field_key)
        if not field:
            raise HTTPException(status_code=400, detail=f"字段 {field_key} 已失效，请重新映射")
        target = header if field["scope"] == "header" else items
        if field_key not in target:
            target.append(field_key)
    if not header and not items:
        raise HTTPException(status_code=400, detail="映射结果没有可用打印字段")
    module = catalog.module_of(row.module_key)
    template = print_service.save_template(
        db,
        user,
        {
            "module_key": row.module_key,
            "name": name or f"{module['name'] if module else row.module_key}（上传模板）",
            "fields": {"header": header, "items": items},
            "layout": {},
            "options": {"company": "", "title": module["name"] if module else ""},
            "reason": f"由上传模板 {row.filename} 映射生成",
        },
    )
    row.template_id = template["id"]
    row.status = "applied"
    db.commit()
    db.refresh(row)
    data = serialize_upload(row)
    data["template"] = template
    return data
