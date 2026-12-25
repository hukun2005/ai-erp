"""智能文档导入接口。

上传与解析分离：上传接口只做安全校验、落盘与建任务，解析在后台线程执行，
HTTP 请求不会被大文件解析阻塞；前端通过任务列表轮询真实状态。
"""
from __future__ import annotations

import mimetypes
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import record
from ..config import settings
from ..database import get_db
from ..deps import get_current_user, require_perm
from ..models import (
    DocumentImportMappingRule,
    DocumentImportRow,
    DocumentImportTask,
    DocumentImportTemplate,
    User,
)
from ..services import access_control
from ..services.doc_import import aliases as alias_service
from ..services.doc_import import dispatcher, registry, security, tasks, templates as template_service

router = APIRouter(prefix="/api/document-import", tags=["智能文档导入"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ReclassifyIn(BaseModel):
    module: str = ""


class RemapIn(BaseModel):
    overrides: Dict[str, Dict[str, str]] = Field(default_factory=dict)


class RowUpdateIn(BaseModel):
    values: Optional[Dict[str, Any]] = None
    excluded: Optional[bool] = None


class CommitIn(BaseModel):
    options: Dict[str, Any] = Field(default_factory=dict)


class CancelIn(BaseModel):
    reason: str = ""


class MetadataUpdateIn(BaseModel):
    values: Dict[str, Any] = Field(default_factory=dict)


class RowMatchIn(BaseModel):
    target: str
    entity_id: int
    learn_alias: bool = True
    supplier_name: str = ""


class AliasIn(BaseModel):
    product_id: int
    alias: str
    alias_type: str = "name"
    supplier_name: str = ""
    supplier_id: int = 0
    overwrite: bool = True


class AliasStatusIn(BaseModel):
    status: str = "disabled"


class TemplateStatusIn(BaseModel):
    status: str = "disabled"


def _can_manage_all_tasks(db: Session, user: User) -> bool:
    """是否可查看/管理全部账号的导入任务：由 document:manage 有效权限决定（管理员通配权限自动满足）。"""
    return access_control.has_permission(db, user, "document:manage")


def _task_or_404(db: Session, task_id: int, user: User) -> DocumentImportTask:
    task = db.get(DocumentImportTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="导入任务不存在")
    if not _can_manage_all_tasks(db, user) and task.username != user.username:
        raise HTTPException(status_code=403, detail="无权访问其他用户的导入任务")
    return task


def _fail(db: Session, exc: Exception) -> None:
    db.rollback()
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, dispatcher.PermissionDenied):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/status", summary="智能文档导入可用状态", dependencies=[Depends(require_perm("document:view"))])
def import_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    # allowed 必须按最终有效权限（角色模板 + 多角色 + 用户级 allow/deny）返回，
    # 前端入口与预选类型都以此为准，不能用静态角色表判断。
    effective = set(access_control.effective_permissions(db, user))
    wildcard = "*" in effective
    return {
        "enabled": True,
        "ai_enabled": settings.llm_enabled,
        "max_mb": settings.DOC_IMPORT_MAX_MB,
        "max_files": settings.DOC_IMPORT_MAX_FILES,
        "max_rows": settings.DOC_IMPORT_MAX_ROWS,
        "max_sheets": settings.DOC_IMPORT_MAX_SHEETS,
        "allow_low_confidence": settings.DOC_IMPORT_ALLOW_LOW_CONFIDENCE,
        "doc_converter": bool(security.resolve_doc_converter()),
        "file_types": list(security.ALLOWED_TYPES),
        "modules": [
            {
                "key": key,
                "label": meta["label"],
                "supported": meta["supported"],
                "permission": meta.get("permission", ""),
                "reason": meta.get("reason", ""),
                "fields": [
                    {
                        "key": field,
                        "label": field_meta.get("label", field),
                        "type": field_meta.get("type", "text"),
                        "required": bool(field_meta.get("required")),
                        "item": bool(field_meta.get("item")),
                        "enum": field_meta.get("enum", []),
                    }
                    for field, field_meta in (meta.get("fields") or {}).items()
                ],
                "allowed": bool(meta.get("permission"))
                and (wildcard or meta.get("permission") in effective),
            }
            for key, meta in registry.MODULES.items()
        ],
    }


def _ensure_target_module(db: Session, user: User, module: str) -> str:
    """校验入口预选/人工指定的目标业务类型存在、可导入且当前账号有最终权限。"""
    target = (module or "").strip()
    if not target:
        return ""
    meta = registry.module_meta(target)
    if not meta:
        raise HTTPException(status_code=400, detail="不支持的目标业务类型")
    if not meta.get("supported"):
        raise HTTPException(status_code=400, detail=meta.get("reason") or "该业务类型暂不支持导入")
    permission = meta.get("permission")
    if permission and not access_control.has_permission(db, user, permission):
        raise HTTPException(
            status_code=403,
            detail="当前账号无「%s」导入权限（%s）" % (meta.get("label"), permission),
        )
    return target


@router.post("/upload", summary="上传 Word / Excel / CSV 文件", dependencies=[Depends(require_perm("document:import"))])
async def upload_documents(
    request: Request,
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    allow_duplicate: bool = Form(False),
    module: str = Form(""),
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    if not files:
        raise HTTPException(status_code=400, detail="请选择要上传的文件")
    if len(files) > settings.DOC_IMPORT_MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail="一次最多上传 %d 个文件" % settings.DOC_IMPORT_MAX_FILES,
        )
    target_module = _ensure_target_module(db, user, module)

    payloads = []
    for upload in files:
        content = await upload.read()
        try:
            file_type = security.detect_type(upload.filename or "", content)
        except security.DocumentRejected as exc:
            raise HTTPException(status_code=400, detail="%s：%s" % (upload.filename, exc)) from exc
        payloads.append((upload.filename or "document", content, file_type))

    # 幂等：同一用户重复上传同一文件时先提示历史任务，不悄悄重复导入
    duplicates = []
    if not allow_duplicate:
        for filename, content, _file_type in payloads:
            previous = tasks.duplicate_task(db, security.sha256_hex(content), user.username)
            if previous is not None:
                duplicates.append(tasks.serialize_task(previous))
        if duplicates:
            return {
                "tasks": [],
                "duplicates": duplicates,
                "message": "检测到历史导入任务，请选择查看历史结果，或确认创建新任务",
            }

    batch_no = tasks.gen_batch_no()
    created = []
    for filename, content, _file_type in payloads:
        try:
            task, _previous = tasks.create_task(
                db,
                user,
                filename,
                content,
                batch_no,
                allow_duplicate=True,
                target_module=target_module,
            )
        except security.DocumentRejected as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail="%s：%s" % (filename, exc)) from exc
        created.append(task)

    db.commit()
    for task in created:
        record(
            username=user.username,
            role=user.role,
            action="上传智能文档",
            resource="智能文档导入",
            detail="%s（%s，%d 字节），任务 %s" % (task.filename, task.file_type, task.file_size, task.task_no),
            request=request,
        )
        background_tasks.add_task(tasks.process_task_by_id, task.id)

    return {
        "tasks": [tasks.serialize_task(task) for task in created],
        "duplicates": [],
        "batch_no": batch_no,
    }


@router.get("/tasks", summary="导入任务列表", dependencies=[Depends(require_perm("document:view"))])
def list_tasks(
    status: str = Query(""),
    module: str = Query(""),
    keyword: str = Query(""),
    batch_no: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(DocumentImportTask)
    manage_all = _can_manage_all_tasks(db, user)
    if not manage_all:
        stmt = stmt.where(DocumentImportTask.username == user.username)
    if status:
        stmt = stmt.where(DocumentImportTask.status == status)
    if module:
        stmt = stmt.where(DocumentImportTask.module == module)
    if batch_no:
        stmt = stmt.where(DocumentImportTask.batch_no == batch_no)
    if keyword:
        like = "%%%s%%" % keyword
        stmt = stmt.where(
            or_(
                DocumentImportTask.filename.like(like),
                DocumentImportTask.task_no.like(like),
                DocumentImportTask.source_label.like(like),
            )
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DocumentImportTask.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    status_counts = {
        status_name: count
        for status_name, count in db.execute(
            select(DocumentImportTask.status, func.count())
            .where(DocumentImportTask.username == user.username)
            .group_by(DocumentImportTask.status)
        ).all()
    } if not manage_all else {
        status_name: count
        for status_name, count in db.execute(
            select(DocumentImportTask.status, func.count()).group_by(DocumentImportTask.status)
        ).all()
    }
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [tasks.serialize_task(row) for row in rows],
        "status_counts": status_counts,
    }


@router.get("/tasks/{task_id}", summary="导入任务详情", dependencies=[Depends(require_perm("document:view"))])
def task_detail(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    return tasks.serialize_task(task)


@router.get(
    "/tasks/{task_id}/preview",
    summary="导入预览（分页 / 按状态筛选）",
    dependencies=[Depends(require_perm("document:view"))],
)
def task_preview(
    task_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: str = Query(""),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    task = _task_or_404(db, task_id, user)
    return tasks.preview(db, task, page=page, page_size=page_size, status=status)


@router.post(
    "/tasks/{task_id}/reclassify",
    summary="人工指定业务类型并重新映射",
    dependencies=[Depends(require_perm("document:import"))],
)
def reclassify(
    task_id: int,
    payload: ReclassifyIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    if task.status in ("IMPORTING", "COMPLETED", "PARTIALLY_COMPLETED"):
        raise HTTPException(status_code=400, detail="当前任务状态不允许重新识别")
    _ensure_target_module(db, user, payload.module)
    try:
        result = tasks.reclassify_task(db, task, payload.module, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入重新识别",
        resource="智能文档导入",
        detail="任务 %s 指定模块 %s" % (task.task_no, payload.module or "未识别"),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/remap",
    summary="修改字段映射并重新校验",
    dependencies=[Depends(require_perm("document:import"))],
)
def remap(
    task_id: int,
    payload: RemapIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.remap_task(db, task, payload.overrides, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入修改映射",
        resource="智能文档导入",
        detail="任务 %s 修改 %d 列" % (task.task_no, result.get("changed", 0)),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/validate",
    summary="重新匹配与校验",
    dependencies=[Depends(require_perm("document:import"))],
)
def validate(
    task_id: int,
    payload: Optional[CommitIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.validate_again(db, task, (payload.options if payload else {}))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/rows/{row_id}",
    summary="修改单行数据或排除该行",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_row(
    task_id: int,
    row_id: int,
    payload: RowUpdateIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    row = db.get(DocumentImportRow, row_id)
    if row is None or row.task_id != task.id:
        raise HTTPException(status_code=404, detail="预览行不存在")
    try:
        result = tasks.update_row(db, task, row, payload.values, payload.excluded, username=user.username)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return result


@router.post(
    "/tasks/{task_id}/rows/{row_id}/match",
    summary="人工纠正单行商品/往来单位/仓库匹配",
    dependencies=[Depends(require_perm("document:import"))],
)
def match_row(
    task_id: int,
    row_id: int,
    payload: RowMatchIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    row = db.get(DocumentImportRow, row_id)
    if row is None or row.task_id != task.id:
        raise HTTPException(status_code=404, detail="预览行不存在")
    try:
        result = tasks.update_row_match(
            db,
            task,
            row,
            payload.target,
            payload.entity_id,
            user.username,
            learn_alias=payload.learn_alias,
            supplier_name=payload.supplier_name,
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入人工匹配",
        resource="智能文档导入",
        detail="任务 %s 第 %d 行人工匹配 %s → %d"
        % (task.task_no, row.row_no, payload.target, payload.entity_id),
        request=request,
    )
    return {"row": result, "task": tasks.serialize_task(task)}


@router.post(
    "/tasks/{task_id}/metadata",
    summary="修改单据级历史元数据",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_metadata(
    task_id: int,
    payload: MetadataUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.update_document_metadata(db, task, payload.values, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="文档导入修改单据元数据",
        resource="智能文档导入",
        detail="任务 %s 修改单据元数据：%s"
        % (task.task_no, "、".join(sorted(payload.values.keys())) or "无"),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/commit",
    summary="执行导入（主数据 / 草稿单据 / 库存）",
    dependencies=[Depends(require_perm("document:import"))],
)
def commit(
    task_id: int,
    payload: CommitIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    options = payload.options or {}
    try:
        result = dispatcher.commit_task(db, task, user, options)
        task.options_json = tasks._dumps({**tasks._loads(task.options_json, {}), **options})
        db.add(task)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="执行文档导入",
        resource="智能文档导入",
        detail="任务 %s（%s）：成功 %d，跳过 %d，失败 %d"
        % (task.task_no, task.module_label or task.module, result["imported"], result["skipped"], result["failed"]),
        request=request,
        result="success" if result["failed"] == 0 else "failed",
    )
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/cancel",
    summary="取消导入任务",
    dependencies=[Depends(require_perm("document:import"))],
)
def cancel(
    task_id: int,
    payload: Optional[CancelIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = tasks.cancel_task(db, task, payload.reason if payload else "")
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/retry",
    summary="失败任务重试",
    dependencies=[Depends(require_perm("document:import"))],
)
def retry(
    task_id: int,
    payload: Optional[CommitIn] = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    options = payload.options if payload else {}
    try:
        if task.status == "FAILED" and not task.rows:
            task.status = "UPLOADED"
            task.error_message = ""
            db.add(task)
            db.flush()
            tasks.process_uploaded_task(db, task)
            db.commit()
            result = {"status": task.status}
        else:
            result = dispatcher.retry_failed(db, task, user, options)
            db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return {"task": tasks.serialize_task(task), **result}


@router.post(
    "/tasks/{task_id}/undo",
    summary="撤销本次导入",
    dependencies=[Depends(require_perm("document:import"))],
)
def undo(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    task = _task_or_404(db, task_id, user)
    try:
        result = dispatcher.undo_task(db, task, user)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="撤销文档导入",
        resource="智能文档导入",
        detail="任务 %s：撤销 %d 行，%d 行需人工处理"
        % (task.task_no, result["undone"], len(result["blocked"])),
        request=request,
    )
    return {"task": tasks.serialize_task(task), **result}


@router.get(
    "/tasks/{task_id}/report",
    summary="导入报告（JSON）",
    dependencies=[Depends(require_perm("document:view"))],
)
def report(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    return tasks.build_report(task)


@router.get(
    "/tasks/{task_id}/report.xlsx",
    summary="导入报告（Excel）",
    dependencies=[Depends(require_perm("document:view"))],
)
def report_xlsx(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    content = tasks.build_report_xlsx(task)
    filename = quote("文档导入报告_%s.xlsx" % task.task_no)
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": "attachment; filename*=UTF-8''%s" % filename},
    )


@router.get(
    "/mappings",
    summary="已学习的字段映射规则",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_mappings(
    module: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(DocumentImportMappingRule)
    if module:
        stmt = stmt.where(DocumentImportMappingRule.module == module)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DocumentImportMappingRule.success_count.desc(), DocumentImportMappingRule.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": row.id,
                "module": row.module,
                "module_label": registry.MODULE_LABELS.get(row.module, row.module),
                "source_key": row.source_key,
                "target_field": row.target_field,
                "target_label": registry.field_label(row.module, row.target_field),
                "success_count": row.success_count,
                "fail_count": row.fail_count,
                "version": row.version,
                "verified": row.verified,
                "source": row.source,
                "last_used_at": row.last_used_at,
            }
            for row in rows
        ],
    }


@router.get(
    "/tasks/{task_id}/file",
    summary="查看 / 下载原始文件",
    dependencies=[Depends(require_perm("document:view"))],
)
def original_file(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    task = _task_or_404(db, task_id, user)
    try:
        path = security.absolute_path(task.stored_path)
    except security.DocumentRejected as exc:
        raise HTTPException(status_code=404, detail="原始文件路径不合法") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="原始文件已不存在")
    media_type = mimetypes.guess_type(task.filename)[0] or "application/octet-stream"
    return FileResponse(
        path,
        media_type=media_type,
        filename=task.filename,
        content_disposition_type="inline",
    )


@router.get(
    "/duplicates",
    summary="按文件指纹查询历史任务",
    dependencies=[Depends(require_perm("document:view"))],
)
def find_duplicates(sha256: str = Query(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    previous = tasks.duplicate_task(db, sha256, user.username)
    return {"duplicate": tasks.serialize_task(previous) if previous else None}


@router.get(
    "/aliases",
    summary="已确认商品别名 / 供应商商品编码规则",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_aliases(
    product_id: int = Query(0),
    status: str = Query(""),
    keyword: str = Query(""),
    db: Session = Depends(get_db),
):
    return {"items": alias_service.list_aliases(db, product_id, status, keyword)}


@router.post(
    "/aliases",
    summary="确认或纠正商品别名",
    dependencies=[Depends(require_perm("document:import"))],
)
def create_alias(
    payload: AliasIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    try:
        result = alias_service.confirm_alias(
            db,
            product_id=payload.product_id,
            alias=payload.alias,
            alias_type=payload.alias_type,
            supplier_name=payload.supplier_name,
            supplier_id=payload.supplier_id,
            username=user.username,
            source="manual",
            overwrite=payload.overwrite,
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    record(
        username=user.username,
        role=user.role,
        action="确认商品别名",
        resource="智能文档导入",
        detail="别名「%s」→ 商品 %d（%s）" % (payload.alias, payload.product_id, result.get("status")),
        request=request,
    )
    return result


@router.post(
    "/aliases/{alias_id}/status",
    summary="启用/停用商品别名规则",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_alias_status(
    alias_id: int,
    payload: AliasStatusIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    try:
        result = alias_service.set_alias_status(db, alias_id, payload.status)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        _fail(db, exc)
    return result


@router.get(
    "/templates",
    summary="已记忆的单据导入模板",
    dependencies=[Depends(require_perm("document:view"))],
)
def list_templates(
    module: str = Query(""),
    status: str = Query(""),
    db: Session = Depends(get_db),
):
    stmt = select(DocumentImportTemplate).order_by(
        DocumentImportTemplate.use_count.desc(), DocumentImportTemplate.id.desc()
    )
    if module:
        stmt = stmt.where(DocumentImportTemplate.module == module)
    if status:
        stmt = stmt.where(DocumentImportTemplate.status == status)
    rows = db.scalars(stmt).all()
    return {"items": [template_service.serialize_template(row) for row in rows]}


@router.post(
    "/templates/{template_id}/status",
    summary="启用/停用单据导入模板",
    dependencies=[Depends(require_perm("document:import"))],
)
def update_template_status(
    template_id: int,
    payload: TemplateStatusIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_perm("document:import")),
):
    if payload.status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="模板状态只能是 active 或 disabled")
    template = db.get(DocumentImportTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    template.status = payload.status
    template.updated_by = user.username
    db.add(template)
    db.commit()
    return {"id": template.id, "status": template.status}
