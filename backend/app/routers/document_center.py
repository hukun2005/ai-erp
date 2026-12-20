"""智能单据中心接口：模板、识别、生成、打印与历史。"""
from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import record
from ..database import get_db
from ..deps import require_perm
from ..models import (
    DocumentFieldMapping,
    DocumentPrintRecord,
    DocumentRecognition,
    DocumentTemplate,
    DocumentTemplateVersion,
    GeneratedDocument,
    User,
)
from ..permissions import user_has_permission
from ..services.document_center import generation, mapping as mapping_service, ocr, parser, renderers
from ..services.document_center.registry import field_catalog, get_spec, list_specs
from ..services.document_center.resolver import resolve, search_records
from ..services.document_center.security import TemplateValidationError, validate_upload
from ..services.document_center.selection import candidates as selection_candidates
from ..services.document_center.selection import select_template
from ..services.files import save_template_bytes, upload_path

router = APIRouter(prefix="/api/document-center", tags=["智能单据中心"])

SCOPE_TYPES = [
    {"value": "global", "label": "全部范围"},
    {"value": "customer", "label": "指定客户"},
    {"value": "supplier", "label": "指定供应商"},
    {"value": "warehouse", "label": "指定仓库"},
    {"value": "organization", "label": "组织/分支机构"},
]
SOURCE_FORMATS = [
    {"value": "docx", "label": "Word"},
    {"value": "xlsx", "label": "Excel"},
    {"value": "xls", "label": "Excel 97-2003"},
    {"value": "pdf", "label": "PDF"},
    {"value": "image", "label": "图片/扫描件"},
    {"value": "config", "label": "系统内置版式"},
]


class TemplateUpdateIn(BaseModel):
    name: Optional[str] = None
    title: Optional[str] = None
    doc_type: Optional[str] = None
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None
    is_default: Optional[bool] = None
    enabled: Optional[bool] = None
    config: Optional[dict] = None


class MappingSaveIn(BaseModel):
    mappings: List[dict] = Field(default_factory=list)
    confirm: bool = False
    note: str = ""


class GenerateIn(BaseModel):
    doc_type: str
    record_id: int
    template_id: Optional[int] = None
    output_format: str = "pdf"
    copies: int = 1
    watermark: str = ""
    idempotency_key: str = ""


class PreviewIn(BaseModel):
    doc_type: Optional[str] = None
    record_id: Optional[int] = None
    template_id: Optional[int] = None
    output_format: str = "pdf"


class PrintRecordIn(BaseModel):
    printer_name: str = ""
    paper_size: str = "A4"
    orientation: str = "portrait"
    print_copies: int = 1
    print_status: str = "submitted"
    mode: str = "browser"
    detail: str = ""


class BatchPrintIn(BaseModel):
    ids: List[int] = Field(default_factory=list)
    watermark: str = ""


class CustomGenerateIn(BaseModel):
    title: str = "自定义单据"
    doc_no: str
    date: str = ""
    partner_name: str = ""
    partner_contact: str = ""
    partner_phone: str = ""
    partner_address: str = ""
    warehouse_name: str = ""
    remark: str = ""
    created_by: str = ""
    company: str = ""
    items: List[dict] = Field(default_factory=list)
    gross_amount: float = 0
    discount_amount: float = 0
    tax_amount: float = 0
    total_amount: float = 0
    signs: List[str] = Field(default_factory=list)
    template_id: Optional[int] = None
    output_format: str = "pdf"
    idempotency_key: str = ""


def _business_perm(user: User, doc_type: str) -> None:
    if doc_type == "custom":
        return
    spec = get_spec(doc_type)
    if not spec:
        raise HTTPException(status_code=400, detail="不支持的单据类型")
    if not user_has_permission(user, spec.permission):
        raise HTTPException(status_code=403, detail=f"当前角色无该业务查看权限（{spec.permission}）")


def _serialize(template: DocumentTemplate, *, detail: bool = False) -> dict:
    analysis = template.analysis or {}
    mappings = generation.template_mappings(template)
    summary = mapping_service.mapping_status_summary(mappings)
    spec = get_spec(template.doc_type)
    result = {
        "id": template.id,
        "doc_type": template.doc_type,
        "doc_type_label": spec.label if spec else template.doc_type,
        "name": template.name,
        "title": template.title,
        "source_format": template.source_format or "config",
        "source_filename": template.source_filename,
        "template_version": template.template_version or 1,
        "scope_type": template.scope_type or "global",
        "scope_id": template.scope_id,
        "is_default": bool(template.is_default),
        "enabled": bool(template.enabled),
        "usage_count": int(template.usage_count or 0),
        "created_by": template.created_by,
        "updated_at": template.updated_at.isoformat(timespec="seconds") if template.updated_at else "",
        "detected_doc_type": analysis.get("detected_doc_type", ""),
        "document_name": analysis.get("document_name", ""),
        "confidence": analysis.get("field_confidence", 0),
        "warnings": analysis.get("warnings") or [],
        "field_count": len(analysis.get("fields") or []),
        "item_table": bool(analysis.get("items_table")),
        "page": analysis.get("page") or {},
        "needs_review": bool(analysis.get("needs_review")),
        "confirmed": bool(analysis.get("confirmed")),
        "mapping_summary": summary,
        "mappings": mappings,
        "fields": analysis.get("fields") or [],
        "signs": analysis.get("signs") or [],
        "summary": analysis.get("summary", ""),
    }
    if detail:
        result["layout"] = template.layout or {}
        result["analysis"] = analysis
        result["config"] = template.config or {}
        result["references"] = 0
        result["versions"] = []
    return result


def _template_reference_count(db: Session, template_id: int) -> int:
    return int(
        db.scalar(select(func.count()).select_from(GeneratedDocument).where(GeneratedDocument.template_id == template_id)) or 0
    )


def _save_version(db: Session, template: DocumentTemplate, version: int, user: User, note: str = "") -> None:
    db.add(
        DocumentTemplateVersion(
            template_id=template.id,
            version=version,
            source_format=template.source_format or "",
            source_file=template.source_file or "",
            layout=template.layout or {},
            analysis=template.analysis or {},
            mappings=(template.analysis or {}).get("mappings") or [],
            note=note,
            created_by=user.username,
        )
    )


def _replace_mapping_rows(db: Session, template: DocumentTemplate, version: int, mappings: List[dict]) -> None:
    db.query(DocumentFieldMapping).filter(DocumentFieldMapping.template_id == template.id).delete()
    for item in mappings:
        db.add(
            DocumentFieldMapping(
                template_id=template.id,
                template_version=version,
                source_field=item.get("source_field", ""),
                target_field=str(item.get("target_field", "")),
                label=item.get("label", ""),
                field_type=item.get("field_type", "text"),
                transform_rule=item.get("transform_rule", ""),
                required=bool(item.get("required")),
                confidence=float(item.get("confidence") or 0),
                mapping_status=item.get("mapping_status", "unmapped"),
            )
        )


def _apply_analysis(template: DocumentTemplate, analysis: dict, layout: dict) -> None:
    template.layout = layout
    template.analysis = analysis
    template.source_format = analysis.get("source_format", template.source_format)
    if analysis.get("document_name"):
        template.title = analysis["document_name"]
        if not template.name:
            template.name = analysis["document_name"]


def _create_template(
    db: Session,
    *,
    data: bytes,
    filename: str,
    doc_type: str,
    scope_type: str,
    scope_id: Optional[int],
    name: str,
    is_default: bool,
    user: User,
) -> DocumentTemplate:
    source_format, _ = validate_upload(data, filename)
    if source_format == "xls" and doc_type:
        pass
    analysis, layout, _ = _parse_only(data, filename, source_format)
    resolved_type = doc_type or analysis.get("detected_doc_type") or "custom"
    spec = get_spec(resolved_type)
    if not spec and resolved_type != "custom":
        resolved_type = analysis.get("detected_doc_type") or "custom"
    analysis["detected_doc_type"] = analysis.get("detected_doc_type") or resolved_type
    mappings = mapping_service.normalize_mappings(analysis.get("fields") or [], [])
    analysis["mappings"] = mappings
    analysis["needs_review"] = not bool(doc_type) and not bool(analysis.get("detected_doc_type"))
    analysis["confirmed"] = False
    url, stored_name = save_template_bytes(data, filename)
    has_default = db.scalar(
        select(func.count()).select_from(DocumentTemplate)
        .where(DocumentTemplate.doc_type == resolved_type)
        .where(DocumentTemplate.is_default == True)  # noqa: E712
    )
    template = DocumentTemplate(
        doc_type=resolved_type,
        name=(name or "").strip() or analysis.get("document_name") or stored_name,
        title=analysis.get("document_name") or (name or "").strip() or "单据模板",
        is_default=bool(is_default or not has_default),
        enabled=True,
        config={
            "company": "",
            "paper": (analysis.get("page") or {}).get("size", "A4"),
            "show_logo": True,
            "logo": "",
            "signs": analysis.get("signs") or ["制单", "审核"],
            "terms": "",
        },
        source_format=source_format,
        source_file=url,
        source_filename=filename,
        file_hash=__import__("hashlib").sha256(data).hexdigest(),
        template_version=1,
        scope_type=scope_type or "global",
        scope_id=scope_id if scope_type and scope_type != "global" else None,
        layout=layout,
        analysis=analysis,
        created_by=user.username,
        updated_by=user.username,
    )
    if template.is_default:
        _clear_default(db, resolved_type)
    db.add(template)
    db.flush()
    _save_version(db, template, 1, user, "首次上传并解析")
    _replace_mapping_rows(db, template, 1, mappings)
    return template


def _parse_only(data: bytes, filename: str, source_format: str):
    analysis, layout = parser.parse_template(data, filename, source_format)
    return analysis, layout, source_format


def _clear_default(db: Session, doc_type: str, exclude_id: Optional[int] = None) -> None:
    rows = db.scalars(
        select(DocumentTemplate)
        .where(DocumentTemplate.doc_type == doc_type)
        .where(DocumentTemplate.is_default == True)  # noqa: E712
    ).all()
    for row in rows:
        if exclude_id and row.id == exclude_id:
            continue
        row.is_default = False


@router.get("/meta", summary="智能单据中心元数据")
def meta(_: User = Depends(require_perm("document:view"))):
    return {
        "business_types": list_specs(),
        "scope_types": SCOPE_TYPES,
        "source_formats": SOURCE_FORMATS,
        "ocr_engines": ocr.available_engines(),
        "field_catalog": field_catalog(),
        "max_upload_mb": 20,
        "note": "模板首次上传解析后即可长期复用；生成时自动选择模板并读取真实业务数据。",
    }


@router.get("/business-types", summary="已接入业务单据类型")
def business_types(_: User = Depends(require_perm("document:view"))):
    return list_specs()


@router.get("/field-catalog", summary="ERP 可映射字段目录")
def catalog(doc_type: str = Query(""), _: User = Depends(require_perm("document:view"))):
    return field_catalog(doc_type)


@router.get("/templates", summary="企业模板库")
def list_templates(
    doc_type: str = Query(""),
    enabled: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    stmt = select(DocumentTemplate).order_by(
        DocumentTemplate.doc_type, DocumentTemplate.is_default.desc(), DocumentTemplate.id
    )
    if doc_type:
        stmt = stmt.where(DocumentTemplate.doc_type == doc_type)
    if enabled is not None:
        stmt = stmt.where(DocumentTemplate.enabled == enabled)
    return [_serialize(row) for row in db.scalars(stmt).all()]


@router.post("/templates/upload", summary="上传并解析企业单据模板（支持多文件）")
async def upload_templates(
    request: Request,
    files: List[UploadFile] = File(...),
    doc_type: str = Form(""),
    scope_type: str = Form("global"),
    scope_id: Optional[int] = Form(None),
    name: str = Form(""),
    is_default: bool = Form(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    if scope_type not in {item["value"] for item in SCOPE_TYPES}:
        raise HTTPException(status_code=400, detail="适用范围不正确")
    if scope_type != "global" and not scope_id:
        raise HTTPException(status_code=400, detail="指定客户/供应商/仓库时必须选择具体对象")
    items = []
    errors = []
    for file in files:
        data = await file.read()
        try:
            template = _create_template(
                db, data=data, filename=file.filename or "template",
                doc_type=doc_type, scope_type=scope_type, scope_id=scope_id,
                name=name, is_default=is_default, user=user,
            )
            items.append(_serialize(template, detail=True))
        except (TemplateValidationError, parser.TemplateParseError) as exc:
            db.rollback()
            errors.append({"filename": file.filename, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 单个文件失败不影响其他模板
            db.rollback()
            errors.append({"filename": file.filename, "error": f"解析失败：{exc}"})
    if not items:
        raise HTTPException(status_code=400, detail=errors[0]["error"] if errors else "上传失败")
    db.commit()
    for item in items:
        record(
            username=user.username, role=user.role, action="create", resource="document_template",
            detail=f"上传并解析模板 {item['name']}（{item['source_format']}）", request=request,
        )
    return {"items": items, "errors": errors}


@router.get("/templates/{template_id}", summary="模板详情")
def get_template(
    template_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    result = _serialize(template, detail=True)
    result["references"] = _template_reference_count(db, template.id)
    versions = db.scalars(
        select(DocumentTemplateVersion)
        .where(DocumentTemplateVersion.template_id == template.id)
        .order_by(DocumentTemplateVersion.version.desc())
    ).all()
    result["versions"] = [
        {
            "version": row.version,
            "note": row.note,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
        }
        for row in versions
    ]
    return result


@router.put("/templates/{template_id}", summary="修改模板信息")
def update_template(
    template_id: int,
    payload: TemplateUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if payload.doc_type is not None:
        template.doc_type = payload.doc_type
    if payload.name is not None:
        template.name = payload.name.strip()
    if payload.title is not None:
        template.title = payload.title.strip()
    if payload.scope_type is not None:
        if payload.scope_type not in {item["value"] for item in SCOPE_TYPES}:
            raise HTTPException(status_code=400, detail="适用范围不正确")
        template.scope_type = payload.scope_type
    if payload.scope_id is not None:
        template.scope_id = payload.scope_id
    if template.scope_type == "global":
        template.scope_id = None
    if payload.config is not None:
        template.config = payload.config
    if payload.enabled is not None:
        template.enabled = payload.enabled
    if payload.is_default:
        _clear_default(db, template.doc_type, exclude_id=template.id)
        template.is_default = True
    elif payload.is_default is False:
        template.is_default = False
    template.updated_by = user.username
    db.commit()
    db.refresh(template)
    record(
        username=user.username, role=user.role, action="update", resource="document_template",
        detail=f"修改模板 {template.name}", request=request,
    )
    return _serialize(template, detail=True)


@router.post("/templates/{template_id}/reanalyze", summary="重新解析模板")
async def reanalyze_template(
    template_id: int,
    request: Request,
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    if file:
        data = await file.read()
        source_format, _ = validate_upload(data, file.filename or "template")
        url, stored = save_template_bytes(data, file.filename or "template")
        template.source_file = url
        template.source_filename = stored
        template.source_format = source_format
        template.file_hash = __import__("hashlib").sha256(data).hexdigest()
    else:
        path = upload_path(template.source_file)
        if not path or not path.is_file():
            raise HTTPException(status_code=400, detail="模板源文件不存在，请重新上传")
        data = path.read_bytes()
        source_format = template.source_format or "docx"
    try:
        analysis, layout = parser.parse_template(data, template.source_filename, source_format)
    except parser.TemplateParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    old_mappings = generation.template_mappings(template)
    analysis["mappings"] = mapping_service.normalize_mappings(analysis.get("fields") or [], old_mappings)
    analysis["confirmed"] = False
    analysis["needs_review"] = True
    _apply_analysis(template, analysis, layout)
    template.template_version = int(template.template_version or 1) + 1
    template.updated_by = user.username
    _save_version(db, template, template.template_version, user, "重新解析")
    _replace_mapping_rows(db, template, template.template_version, analysis["mappings"])
    db.commit()
    db.refresh(template)
    record(
        username=user.username, role=user.role, action="reanalyze", resource="document_template",
        detail=f"重新解析模板 {template.name} → V{template.template_version}", request=request,
    )
    return _serialize(template, detail=True)


@router.put("/templates/{template_id}/mappings", summary="保存字段映射")
def save_mappings(
    template_id: int,
    payload: MappingSaveIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    analysis = template.analysis or {}
    mappings = mapping_service.normalize_mappings(analysis.get("fields") or [], payload.mappings)
    analysis["mappings"] = mappings
    analysis["confirmed"] = bool(payload.confirm)
    analysis["needs_review"] = False if payload.confirm else analysis.get("needs_review", False)
    template.analysis = analysis
    template.template_version = int(template.template_version or 1) + 1
    template.updated_by = user.username
    _save_version(db, template, template.template_version, user, payload.note or "字段映射更新")
    _replace_mapping_rows(db, template, template.template_version, mappings)
    db.commit()
    db.refresh(template)
    record(
        username=user.username, role=user.role, action="update", resource="document_template_mapping",
        detail=f"保存字段映射 {template.name} → V{template.template_version}", request=request,
    )
    return _serialize(template, detail=True)


@router.post("/templates/{template_id}/duplicate", summary="复制模板")
def duplicate_template(
    template_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    source = db.get(DocumentTemplate, template_id)
    if not source:
        raise HTTPException(status_code=404, detail="模板不存在")
    copy = DocumentTemplate(
        doc_type=source.doc_type,
        name=f"{source.name} 副本",
        title=source.title,
        is_default=False,
        enabled=True,
        config=json.loads(json.dumps(source.config or {})),
        word_file=source.word_file,
        word_filename=source.word_filename,
        source_format=source.source_format,
        source_file=source.source_file,
        source_filename=source.source_filename,
        file_hash=source.file_hash,
        template_version=1,
        scope_type=source.scope_type,
        scope_id=source.scope_id,
        layout=json.loads(json.dumps(source.layout or {})),
        analysis=json.loads(json.dumps(source.analysis or {})),
        created_by=user.username,
        updated_by=user.username,
    )
    db.add(copy)
    db.flush()
    _save_version(db, copy, 1, user, f"复制自模板 {source.id}")
    _replace_mapping_rows(db, copy, 1, generation.template_mappings(copy))
    db.commit()
    db.refresh(copy)
    record(
        username=user.username, role=user.role, action="create", resource="document_template",
        detail=f"复制模板 {source.name} → {copy.name}", request=request,
    )
    return _serialize(copy, detail=True)


@router.post("/templates/{template_id}/default", summary="设为默认模板")
def set_default(
    template_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    _clear_default(db, template.doc_type)
    template.is_default = True
    template.enabled = True
    template.updated_by = user.username
    db.commit()
    record(
        username=user.username, role=user.role, action="update", resource="document_template",
        detail=f"设置默认模板 {template.name}", request=request,
    )
    return _serialize(template, detail=True)


@router.delete("/templates/{template_id}", summary="删除模板（检查历史引用）")
def delete_template(
    template_id: int,
    request: Request,
    force: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    reference_count = _template_reference_count(db, template.id)
    if reference_count and not force:
        raise HTTPException(
            status_code=400,
            detail=f"该模板已被 {reference_count} 张历史单据引用，不能直接删除；可停用或选择归档。",
        )
    if reference_count and force:
        template.enabled = False
        template.is_default = False
        template.updated_by = user.username
        db.commit()
        record(
            username=user.username, role=user.role, action="archive", resource="document_template",
            detail=f"归档模板 {template.name}（历史引用 {reference_count} 张）", request=request,
        )
        return {"ok": True, "archived": True, "references": reference_count}
    db.query(DocumentFieldMapping).filter(DocumentFieldMapping.template_id == template.id).delete()
    db.query(DocumentTemplateVersion).filter(DocumentTemplateVersion.template_id == template.id).delete()
    path = upload_path(template.source_file) if template.source_file else None
    shared = db.scalar(
        select(func.count()).select_from(DocumentTemplate)
        .where(DocumentTemplate.source_file == template.source_file)
        .where(DocumentTemplate.id != template.id)
    )
    if path and path.is_file() and not shared:
        path.unlink(missing_ok=True)
    db.delete(template)
    db.commit()
    record(
        username=user.username, role=user.role, action="delete", resource="document_template",
        detail=f"删除模板 {template.name}", request=request,
    )
    return {"ok": True, "archived": False}


@router.get("/templates/{template_id}/versions", summary="模板版本列表")
def template_versions(
    template_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    rows = db.scalars(
        select(DocumentTemplateVersion)
        .where(DocumentTemplateVersion.template_id == template_id)
        .order_by(DocumentTemplateVersion.version.desc())
    ).all()
    return [
        {
            "version": row.version,
            "source_format": row.source_format,
            "note": row.note,
            "mapping_count": len(row.mappings or []),
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
        }
        for row in rows
    ]


@router.post("/templates/{template_id}/versions/{version}/restore", summary="恢复历史版本")
def restore_version(
    template_id: int,
    version: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:manage")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    snapshot = db.scalar(
        select(DocumentTemplateVersion)
        .where(DocumentTemplateVersion.template_id == template_id)
        .where(DocumentTemplateVersion.version == version)
    )
    if not snapshot:
        raise HTTPException(status_code=404, detail="该版本不存在")
    template.layout = snapshot.layout or {}
    analysis = snapshot.analysis or {}
    analysis["mappings"] = snapshot.mappings or analysis.get("mappings") or []
    analysis["confirmed"] = True
    template.analysis = analysis
    template.source_format = snapshot.source_format or template.source_format
    template.source_file = snapshot.source_file or template.source_file
    template.template_version = int(template.template_version or 1) + 1
    template.updated_by = user.username
    _save_version(db, template, template.template_version, user, f"恢复自 V{version}")
    _replace_mapping_rows(db, template, template.template_version, analysis["mappings"])
    db.commit()
    db.refresh(template)
    record(
        username=user.username, role=user.role, action="restore", resource="document_template",
        detail=f"恢复模板 {template.name} 到 V{version}（新版本 V{template.template_version}）", request=request,
    )
    return _serialize(template, detail=True)


@router.get("/templates/{template_id}/file", summary="下载模板源文件")
def download_template(
    template_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    path = upload_path(template.source_file)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="模板源文件不存在")
    return Response(
        content=path.read_bytes(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(template.source_filename or path.name)}"},
    )


@router.post("/templates/{template_id}/preview", summary="用真实数据或示例数据预览模板")
def preview_template(
    template_id: int,
    payload: PreviewIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:view")),
):
    template = db.get(DocumentTemplate, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    doc_type = payload.doc_type or template.doc_type
    if payload.record_id:
        _business_perm(user, doc_type)
    try:
        built = generation.preview_template(
            template, doc_type, payload.output_format, record_id=payload.record_id, db=db
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    media = generation.MIME.get(built["output_format"], "application/octet-stream")
    return Response(
        content=built["content"],
        media_type=media,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(built['filename'])}",
            "X-Review-Required": "1" if built["review_required"] else "0",
            "Cache-Control": "no-store",
        },
    )


@router.get("/business-records", summary="搜索可生成单据")
def business_records(
    doc_type: str = Query(...),
    keyword: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:view")),
):
    _business_perm(user, doc_type)
    return search_records(db, doc_type, keyword)


@router.get("/business-records/{doc_type}/{record_id}", summary="单据真实数据与模板匹配")
def business_record_detail(
    doc_type: str,
    record_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:view")),
):
    _business_perm(user, doc_type)
    data = resolve(db, doc_type, record_id)
    if not data:
        raise HTTPException(status_code=404, detail="业务单据不存在或该类型暂未接入")
    template = select_template(db, doc_type, data)
    mappings = generation.template_mappings(template)
    return {
        "data": data,
        "completeness": generation.completeness(data),
        "template": _serialize(template) if template else None,
        "candidates": selection_candidates(db, doc_type, data),
        "mapping_summary": mapping_service.mapping_status_summary(mappings),
    }


@router.post("/generate", summary="按真实业务数据生成单据")
def generate_document(
    payload: GenerateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:generate")),
):
    _business_perm(user, payload.doc_type)
    if payload.output_format not in ("pdf", "docx", "xlsx"):
        raise HTTPException(status_code=400, detail="仅支持 PDF / Word / Excel 输出")
    try:
        generated = generation.generate(
            db, payload.doc_type, payload.record_id, user=user,
            template_id=payload.template_id, output_format=payload.output_format,
            copies=payload.copies, watermark=payload.watermark,
            idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        failed = GeneratedDocument(
            doc_type=payload.doc_type,
            business_record_id=payload.record_id,
            template_id=payload.template_id,
            output_format=payload.output_format,
            generation_status="failed",
            error_message=str(exc)[:2000],
            idempotency_key=payload.idempotency_key or "",
            created_by=user.username,
        )
        db.add(failed)
        db.commit()
        record(
            username=user.username, role=user.role, action="generate_failed",
            resource="generated_document", detail=f"生成失败：{exc}", result="failed", request=request,
        )
        raise HTTPException(status_code=400, detail=str(exc))
    record(
        username=user.username, role=user.role, action="generate", resource="generated_document",
        detail=f"生成 {payload.doc_type}#{payload.record_id} → {generated.output_filename}", request=request,
    )
    result = generation.serialize_generated(generated)
    result["idempotent"] = False
    return result


@router.post("/generate/custom", summary="生成用户自定义业务单据")
def generate_custom_document(
    payload: CustomGenerateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:generate")),
):
    if payload.output_format not in ("pdf", "docx", "xlsx"):
        raise HTTPException(status_code=400, detail="仅支持 PDF / Word / Excel 输出")
    try:
        generated = generation.generate_custom(
            db, payload.model_dump(), user=user, template_id=payload.template_id,
            output_format=payload.output_format, idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record(
        username=user.username, role=user.role, action="generate_custom", resource="generated_document",
        detail=f"生成自定义单据 {payload.doc_no} → {generated.output_filename}", request=request,
    )
    return generation.serialize_generated(generated)


@router.post("/generate/preview", summary="生成前预览（不落库）")
def preview_generated(
    payload: PreviewIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:generate")),
):
    doc_type = payload.doc_type or ""
    if not doc_type:
        raise HTTPException(status_code=400, detail="请选择单据类型")
    _business_perm(user, doc_type)
    if not payload.record_id:
        raise HTTPException(status_code=400, detail="请选择业务单据")
    try:
        built = generation.preview(
            db, doc_type, payload.record_id, payload.template_id, payload.output_format
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    media = generation.MIME.get(built["output_format"], "application/octet-stream")
    return Response(
        content=built["content"],
        media_type=media,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(built['filename'])}",
            "X-Review-Required": "1" if built["review_required"] else "0",
            "X-Missing-Fields": quote(",".join(built["completeness"].get("missing") or [])),
            "Cache-Control": "no-store",
        },
    )


@router.get("/generated", summary="生成历史")
def list_generated(
    doc_type: str = Query(""),
    status: str = Query(""),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    stmt = select(GeneratedDocument).order_by(GeneratedDocument.id.desc()).limit(limit)
    if doc_type:
        stmt = stmt.where(GeneratedDocument.doc_type == doc_type)
    if status:
        stmt = stmt.where(GeneratedDocument.generation_status == status)
    return [generation.serialize_generated(row) for row in db.scalars(stmt).all()]


@router.post("/generated/batch-print", summary="合并多张已生成 PDF 用于批量打印")
def batch_print(
    payload: BatchPrintIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:print")),
):
    try:
        row = generation.merge_generated(db, payload.ids, user=user, watermark=payload.watermark)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record(
        username=user.username, role=user.role, action="batch_print", resource="generated_document",
        detail=f"合并 {len(payload.ids)} 张单据为 {row.output_filename}", request=request,
    )
    return generation.serialize_generated(row)


@router.get("/generated/{generated_id}", summary="生成记录详情")
def get_generated(
    generated_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    row = db.get(GeneratedDocument, generated_id)
    if not row:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    result = generation.serialize_generated(row)
    result["source_snapshot"] = row.source_snapshot or {}
    return result


@router.get("/generated/{generated_id}/file", summary="下载已生成单据")
def download_generated(
    generated_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:view")),
):
    row = db.get(GeneratedDocument, generated_id)
    if not row or row.generation_status != "generated":
        raise HTTPException(status_code=404, detail="生成文件不存在")
    _business_perm(user, row.doc_type)
    path = generation.output_path(row)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="生成文件已丢失，请重新生成")
    record(
        username=user.username, role=user.role, action="download", resource="generated_document",
        detail=f"下载 {row.output_filename}", request=request,
    )
    disposition = "inline" if row.output_format == "pdf" else "attachment"
    return Response(
        content=path.read_bytes(),
        media_type=generation.MIME.get(row.output_format, "application/octet-stream"),
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row.output_filename)}",
            "Cache-Control": "no-store",
        },
    )


@router.post("/generated/{generated_id}/print", summary="记录打印 / 导出动作")
def record_print(
    generated_id: int,
    payload: PrintRecordIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:print")),
):
    row = db.get(GeneratedDocument, generated_id)
    if not row or row.generation_status != "generated":
        raise HTTPException(status_code=404, detail="生成文件不存在")
    _business_perm(user, row.doc_type)
    print_record = DocumentPrintRecord(
        generated_document_id=row.id,
        printer_name=payload.printer_name,
        paper_size=payload.paper_size,
        orientation=payload.orientation,
        print_copies=max(1, min(int(payload.print_copies or 1), 99)),
        print_status=payload.print_status or "submitted",
        mode=payload.mode or "browser",
        detail=payload.detail,
        operator_id=user.username,
    )
    db.add(print_record)
    db.commit()
    db.refresh(print_record)
    record(
        username=user.username, role=user.role, action="print", resource="generated_document",
        detail=f"打印 {row.output_filename}（{print_record.print_copies} 份 / {print_record.mode}）",
        request=request,
    )
    return {
        "id": print_record.id,
        "generated_document_id": row.id,
        "business_no": row.business_no,
        "print_status": print_record.print_status,
        "mode": print_record.mode,
        "print_copies": print_record.print_copies,
        "printed_at": print_record.printed_at.isoformat(timespec="seconds"),
    }


@router.get("/print-records", summary="打印记录")
def print_records(
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    rows = db.scalars(
        select(DocumentPrintRecord).order_by(DocumentPrintRecord.id.desc()).limit(limit)
    ).all()
    generated_ids = {row.generated_document_id for row in rows}
    docs = {
        row.id: row for row in db.scalars(
            select(GeneratedDocument).where(GeneratedDocument.id.in_(list(generated_ids)))
        ).all()
    } if generated_ids else {}
    result = []
    for row in rows:
        doc = docs.get(row.generated_document_id)
        result.append(
            {
                "id": row.id,
                "generated_document_id": row.generated_document_id,
                "business_no": doc.business_no if doc else "",
                "doc_type": doc.doc_type if doc else "",
                "output_filename": doc.output_filename if doc else "",
                "printer_name": row.printer_name,
                "paper_size": row.paper_size,
                "orientation": row.orientation,
                "print_copies": row.print_copies,
                "print_status": row.print_status,
                "mode": row.mode,
                "operator_id": row.operator_id,
                "printed_at": row.printed_at.isoformat(timespec="seconds") if row.printed_at else "",
            }
        )
    return result


# ── 识别中心 ───────────────────────────────────────────────────────
def _serialize_recognition(row: DocumentRecognition) -> dict:
    extracted = row.extracted or {}
    return {
        "id": row.id,
        "source_filename": row.source_filename,
        "source_file": row.source_file,
        "media_type": row.media_type,
        "doc_type": row.doc_type,
        "engine": row.engine,
        "status": row.recognition_status,
        "raw_text": row.raw_text[:5000] if row.raw_text else "",
        "fields": extracted.get("fields") or [],
        "items": extracted.get("items") or [],
        "confidence": row.confidence or {},
        "matching": row.matching or {},
        "error_details": row.error_details,
        "matched_type": row.matched_type,
        "matched_record_id": row.matched_record_id,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else "",
        "requires_authorization": True,
        "next_action": "识别结果只作为草稿参考；请进入对应业务模块核对后手工保存，系统不会自动生成正式单据。",
    }


@router.post("/recognize", summary="上传图片/PDF/Office 文件并识别")
async def recognize_document(
    request: Request,
    file: UploadFile = File(...),
    doc_type: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:recognize")),
):
    data = await file.read()
    try:
        source_format, _ = validate_upload(data, file.filename or "file")
    except TemplateValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    url, stored = save_template_bytes(data, file.filename or "file", folder="recognitions")
    result = ocr.recognize(data, file.filename or "", source_format)
    fields = result.get("fields") or []
    items = result.get("items") or []
    detected = doc_type or ""
    if not detected and result.get("raw_text"):
        from ..services.document_center.parser import _detect_doc_type

        detected, _, _ = _detect_doc_type(result["raw_text"])
    matching = ocr.match_fields(db, fields, items, detected)
    confidence = {field["key"]: field.get("confidence", 0) for field in fields}
    if items:
        confidence["items"] = round(
            sum((item.get("name") or {}).get("confidence", 0) for item in items) / len(items), 2
        )
    row = DocumentRecognition(
        source_file=url,
        source_filename=file.filename or stored,
        media_type=source_format,
        doc_type=detected,
        raw_text=result.get("raw_text", "")[:20000],
        extracted={"fields": fields, "items": items, "pages": result.get("pages") or []},
        confidence=confidence,
        matching=matching,
        engine=result.get("engine", ""),
        recognition_status=result.get("status", "failed"),
        error_details="；".join(result.get("errors") or [])[:2000],
        created_by=user.username,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    record(
        username=user.username, role=user.role, action="recognize", resource="document_recognition",
        detail=f"识别 {row.source_filename}（{row.engine or '无引擎'} / {row.recognition_status}）",
        request=request,
    )
    payload = _serialize_recognition(row)
    payload["warnings"] = result.get("warnings") or []
    payload["quality"] = result.get("quality") or {}
    return payload


@router.get("/recognitions", summary="识别历史")
def list_recognitions(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    rows = db.scalars(
        select(DocumentRecognition).order_by(DocumentRecognition.id.desc()).limit(limit)
    ).all()
    return [_serialize_recognition(row) for row in rows]


@router.get("/recognitions/{recognition_id}", summary="识别结果详情")
def get_recognition(
    recognition_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_perm("document:view")),
):
    row = db.get(DocumentRecognition, recognition_id)
    if not row:
        raise HTTPException(status_code=404, detail="识别记录不存在")
    return _serialize_recognition(row)


@router.post("/recognitions/{recognition_id}/retry", summary="重新识别")
def retry_recognition(
    recognition_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:recognize")),
):
    row = db.get(DocumentRecognition, recognition_id)
    if not row:
        raise HTTPException(status_code=404, detail="识别记录不存在")
    path = upload_path(row.source_file)
    if not path or not path.is_file():
        raise HTTPException(status_code=400, detail="原始文件不存在，无法重试")
    data = path.read_bytes()
    result = ocr.recognize(data, row.source_filename, row.media_type)
    fields = result.get("fields") or []
    items = result.get("items") or []
    matching = ocr.match_fields(db, fields, items, row.doc_type)
    row.raw_text = result.get("raw_text", "")[:20000]
    row.extracted = {"fields": fields, "items": items, "pages": result.get("pages") or []}
    row.confidence = {field["key"]: field.get("confidence", 0) for field in fields}
    row.matching = matching
    row.engine = result.get("engine", "")
    row.recognition_status = result.get("status", "failed")
    row.error_details = "；".join(result.get("errors") or [])[:2000]
    db.commit()
    db.refresh(row)
    record(
        username=user.username, role=user.role, action="recognize_retry", resource="document_recognition",
        detail=f"重新识别 {row.source_filename} → {row.recognition_status}", request=request,
    )
    payload = _serialize_recognition(row)
    payload["warnings"] = result.get("warnings") or []
    payload["quality"] = result.get("quality") or {}
    return payload
